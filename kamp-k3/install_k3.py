#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Talaxin
# Based on install_k2.py from KAMP-K2 (Copyright (C) 2025 Grant Harkness);
# see README for lineage.
"""
KAMP-K3 auto-installer.

Installs KAMP + the K3-specific `restore_bed_mesh` override onto a stock
Creality K3 over SSH. Idempotent: safe to re-run.

Usage:
    python install_k3.py --host 192.168.0.190
    python install_k3.py --host 192.168.0.190 --password MYPASS
    python install_k3.py --host 192.168.0.190 --dry-run
    python install_k3.py --host 192.168.0.190 --revert
    python install_k3.py --host 192.168.0.190 --enable-overlay
    python install_k3.py --host 192.168.0.190 --detect

Defaults:
    user=root, password=creality_5733 (Creality stock K3 credential)

What this does:
    1. Sanity-checks the target is a K3 (F039 header, prtouch wrapper,
       master-server, config dir) and reports overlay status.
    2. Ensures the SD-card virtual overlay is active (/usr + /etc writable,
       persistent across reboots). The K3 root is squashfs, so Klipper extras
       cannot be modified without it. Enabled only with --enable-overlay.
    3. Copies extras/restore_bed_mesh.py -> /usr/share/klipper/klippy/extras/
    4. Copies Configuration/{KAMP_Settings,Adaptive_Meshing,Line_Purge}.cfg
       -> /mnt/UDISK/printer_data/config/KAMP/
    5. Fixes KAMP_Settings.cfg include paths and enables Adaptive_Meshing +
       Line_Purge.
    6. Adds `[include KAMP/KAMP_Settings.cfg]` and `[restore_bed_mesh]` to
       printer.cfg.
    7. Hijacks `[gcode_macro G29]` and `[gcode_macro BED_MESH_CALIBRATE_START_PRINT]`
       to no-op handshake macros (master-server compatibility).
    8. Inserts a bare `BED_MESH_CALIBRATE` call into `[gcode_macro START_PRINT]`
       (KAMP picks it up and runs adaptive mesh). LINE_PURGE goes in the
       slicer start-gcode, not here -- see README.
    9. Backs up originals to /mnt/UDISK/printer_data/config/backups/
       (and to the PC with --local-backup-dir).
   10. Restarts Klippy and checks the log for the expected "KAMP mode" message.

Requires: paramiko (`pip install paramiko`).
"""
from __future__ import annotations

import argparse
import os
import posixpath
import re
import socket
import sys
import time

try:
    import paramiko
except ImportError:
    sys.stderr.write(
        "error: paramiko is required. Install with: pip install paramiko\n")
    sys.exit(2)

try:
    import kamp_k3_patch
except ImportError:
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "persist"))
    import kamp_k3_patch

MARKER = kamp_k3_patch.MARKER

# Creality Print K3 machine start gcode (CP7 and CP8). Replaces the stock
# static prime line with a blocking heat wait and KAMP's adaptive LINE_PURGE.
START_GCODE = """M140 S0
M104 S0
START_PRINT EXTRUDER_TEMP=[nozzle_temperature_initial_layer] BED_TEMP=[bed_temperature_initial_layer_single]
M104 S140
M104 S220 T[initial_no_support_extruder]
T[initial_no_support_extruder]
M104 S[nozzle_temperature_initial_layer]
M140 S[bed_temperature_initial_layer_single]
M109 S[nozzle_temperature_initial_layer]
M204 S2000
M83
LINE_PURGE
G92 E0"""

# ---------- constants --------------------------------------------------------

REPO_ROOT = os.path.dirname(os.path.abspath(__file__))

# (local_path_relative_to_repo, remote_path, mode)
FILES_TO_COPY = [
    ("extras/restore_bed_mesh.py",
     "/usr/share/klipper/klippy/extras/restore_bed_mesh.py", 0o644),
    ("Configuration/KAMP_Settings.cfg",
     "/mnt/UDISK/printer_data/config/KAMP/KAMP_Settings.cfg", 0o644),
    ("Configuration/Adaptive_Meshing.cfg",
     "/mnt/UDISK/printer_data/config/KAMP/Adaptive_Meshing.cfg", 0o644),
    ("Configuration/Line_Purge.cfg",
     "/mnt/UDISK/printer_data/config/KAMP/Line_Purge.cfg", 0o644),
]

PRINTER_CFG = "/mnt/UDISK/printer_data/config/printer.cfg"
GCODE_MACRO_CFG = "/mnt/UDISK/printer_data/config/gcode_macro.cfg"
KLIPPY_LOG = "/mnt/SDCARD/cxsw/printer_data/logs/klippy.log"
OVERLAY_APP = "/usr/bin/sdcard_virtual_overlay.sh"
OVERLAY_FLAG = "/mnt/SDCARD/overlay/enable.txt"

# ---------- helpers ----------------------------------------------------------

class Installer:
    def __init__(self, host: str, user: str, password: str,
                 dry_run: bool = False, verbose: bool = False,
                 local_backup_dir: str | None = None) -> None:
        self.host = host
        self.user = user
        self.password = password
        self.dry_run = dry_run
        self.verbose = verbose
        self.local_backup_dir = local_backup_dir
        self.ssh = None
        self.changes_made = []

    # ---- low-level ----
    def log(self, msg: str, level: str = "info") -> None:
        prefix = {"info": " ", "ok": "+", "warn": "!", "err": "x",
                  "step": "»", "dry": "~"}.get(level, " ")
        print(f"[{prefix}] {msg}")

    def connect(self) -> None:
        self.log(f"Connecting to {self.user}@{self.host}...", "step")
        self.ssh = paramiko.SSHClient()
        self.ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            self.ssh.connect(self.host, username=self.user,
                             password=self.password, timeout=10,
                             allow_agent=False, look_for_keys=False)
        except paramiko.AuthenticationException:
            self.log(f"SSH auth failed for {self.user}@{self.host}", "err")
            self.log("If you changed root's password, pass it with --password",
                     "err")
            sys.exit(1)
        except (socket.timeout, socket.error) as e:
            self.log(f"Cannot reach {self.host}: {e}", "err")
            sys.exit(1)
        # NOTE: the K3 runs dropbear, which does NOT support the SFTP
        # subsystem. All file I/O goes through exec_command + shell pipes.
        self.log("Connected.", "ok")

    def close(self) -> None:
        if self.ssh:
            self.ssh.close()

    def run(self, cmd: str, timeout: int | None = None) -> tuple[int, str, str]:
        assert self.ssh is not None
        stdin, stdout, stderr = self.ssh.exec_command(cmd, timeout=timeout)
        out = stdout.read().decode("utf-8", errors="replace")
        err = stderr.read().decode("utf-8", errors="replace")
        rc = stdout.channel.recv_exit_status()
        if self.verbose:
            self.log(f"  $ {cmd}  (rc={rc})", "info")
            if out.strip():
                self.log(f"    out: {out.strip()[:300]}", "info")
            if err.strip():
                self.log(f"    err: {err.strip()[:300]}", "info")
        return rc, out, err

    def remote_exists(self, path: str) -> bool:
        _, out, _ = self.run(f"test -e '{path}' && echo YES || echo NO")
        return "YES" in out

    def read_remote(self, path: str) -> str:
        assert self.ssh is not None
        stdin, stdout, stderr = self.ssh.exec_command(f"cat '{path}'")
        data = stdout.read()
        err = stderr.read().decode("utf-8", errors="replace")
        rc = stdout.channel.recv_exit_status()
        if rc != 0:
            raise FileNotFoundError(f"read_remote {path} failed: {err.strip()}")
        return data.decode("utf-8", errors="replace")

    def write_remote(self, path: str, content: str, mode: int = 0o644) -> None:
        if self.dry_run:
            self.log(f"[dry-run] would write {path} ({len(content)} bytes)",
                     "dry")
            return
        assert self.ssh is not None
        parent = posixpath.dirname(path)
        if parent:
            self.run(f"mkdir -p '{parent}'")
        octal_mode = oct(mode)[2:]
        raw = content.encode() if isinstance(content, str) else content
        stdin, stdout, stderr = self.ssh.exec_command(
            f"cat > '{path}' && chmod {octal_mode} '{path}'")
        stdin.write(raw)
        stdin.channel.shutdown_write()
        err = stderr.read().decode("utf-8", errors="replace")
        rc = stdout.channel.recv_exit_status()
        if rc != 0:
            self.log(f"write_remote {path} failed: {err.strip()}", "err")
            raise RuntimeError(f"write_remote failed for {path}")

    def copy_file(self, local: str, remote: str, mode: int = 0o644) -> None:
        with open(local, "rb") as f:
            content = f.read().decode("utf-8", errors="replace")
        if self.dry_run:
            self.log(f"[dry-run] would copy {local} -> {remote}", "dry")
            return
        self.write_remote(remote, content, mode)

    # ---- checks ----
    def sanity_check(self) -> None:
        """Verify this is a K3-ish Creality printer before doing anything."""
        checks = [
            ("klipper config dir",
             "test -d /mnt/UDISK/printer_data/config && echo yes"),
            ("klipper extras dir",
             "test -d /usr/share/klipper/klippy/extras && echo yes"),
            ("prtouch_v3 wrapper (Creality indicator)",
             "test -f /usr/share/klipper/klippy/extras/"
             "prtouch_v3_wrapper.cpython-39.so && echo yes"),
            ("master-server binary (Creality firmware)",
             "test -f /usr/bin/master-server && echo yes"),
        ]
        fails = []
        for label, cmd in checks:
            rc, out, _ = self.run(cmd)
            if "yes" not in out:
                fails.append(label)
                self.log(f"  check failed: {label}", "err")
            else:
                self.log(f"  check ok: {label}", "ok")
        if fails:
            self.log("This does not look like a stock Creality K3. Aborting.",
                     "err")
            self.log("Missing: " + ", ".join(fails), "err")
            sys.exit(1)

    def detect_board(self) -> str:
        cfg = self.read_remote(PRINTER_CFG)
        header = cfg[:500]
        m = re.search(r"^#\s*(F\d{3})\b", header, re.MULTILINE)
        if m:
            self.log(f"Board detected: {m.group(1)} (printer.cfg header)",
                     "ok")
            return m.group(1)
        self.log("Board not in printer.cfg header", "warn")
        return "unknown"

    def assert_k3(self) -> None:
        """Refuse to touch anything that is not a Creality K3 (F039)."""
        cfg = self.read_remote(PRINTER_CFG)
        header = cfg[:500]
        m = re.search(r"^#\s*(F\d{3})\b", header, re.MULTILINE)
        board = m.group(1) if m else "unknown"
        size = re.search(r"^#\s*Printer_size:\s*(\d+)\*(\d+)\*(\d+)",
                         header, re.MULTILINE)
        bed = size.group(1) if size else "?"
        if board != "F039" or bed != "260":
            self.log(f"This is a K3-only installer and {self.host} is not a "
                     f"K3 (board={board}, bed={bed}mm; expected F039, 260mm). "
                     f"Aborting.", "err")
            sys.exit(1)
        self.log(f"K3 confirmed (F039, {bed}mm bed)", "ok")

    def overlay_status(self) -> dict:
        _, out, _ = self.run(
            "grep -E '^overlay /(etc|usr) ' /proc/mounts; "
            "grep -E ' /overlay ' /proc/mounts; "
            f"test -f {OVERLAY_FLAG} && echo FLAG_PRESENT || echo FLAG_ABSENT")
        lines = [l for l in out.strip().splitlines() if l]
        return {
            "etc": any(l.startswith("overlay /etc ") for l in lines),
            "usr": any(l.startswith("overlay /usr ") for l in lines),
            "overlay_mounted": any(" /overlay " in l for l in lines),
            "flag": "FLAG_PRESENT" in lines,
        }

    def check_overlay_writable(self, enable: bool) -> None:
        """The K3 root is squashfs; /usr must come from the SD overlay."""
        st = self.overlay_status()
        self.log(f"overlay: /etc={st['etc']} /usr={st['usr']} "
                 f"img_mounted={st['overlay_mounted']} "
                 f"enable.txt={st['flag']}", "info")
        if st["usr"]:
            self.log("virtual overlay active (Klipper extras writable)", "ok")
            return
        if not enable:
            self.log("virtual overlay is NOT active -- /usr is read-only "
                     "squashfs, so restore_bed_mesh.py cannot be installed.",
                     "err")
            self.log("Re-run with --enable-overlay to enable it (creates a "
                     "512 MB ext4 image on the SD card, persists across "
                     "reboots).", "err")
            sys.exit(1)
        # Enable the flag, then start the service via procd (detached from
        # our SSH channel) and wait for the image + mounts.
        if not st["flag"]:
            self.run(f"mkdir -p /mnt/SDCARD/overlay && touch {OVERLAY_FLAG}")
            self.log("created /mnt/SDCARD/overlay/enable.txt", "ok")
        if not st["overlay_mounted"] or not st["usr"]:
            self.log("starting virtual_overlay service (first run creates "
                     "the 512 MB image; can take a few minutes)...", "step")
            self.run("/etc/init.d/virtual_overlay start")
            deadline = time.time() + 600
            while time.time() < deadline:
                time.sleep(10)
                st = self.overlay_status()
                if st["usr"] and st["etc"]:
                    break
            if not (st["usr"] and st["etc"]):
                self.log("virtual overlay did not come up -- check "
                         "`dmesg | grep virtual_overlay`", "err")
                sys.exit(1)
        # Write probe
        rc, out, _ = self.run(
            "touch /usr/share/klipper/klippy/extras/.kamp_write_test && "
            "echo WRITABLE && rm -f "
            "/usr/share/klipper/klippy/extras/.kamp_write_test")
        if "WRITABLE" not in out:
            self.log("/usr still not writable after overlay", "err")
            sys.exit(1)
        self.log("virtual overlay active (Klipper extras writable)", "ok")

    def exclude_object_section(self) -> bool:
        cfg = self.read_remote(PRINTER_CFG)
        return re.search(r"^\[exclude_object\]", cfg, re.MULTILINE) is not None

    def check_for_duplicates(self) -> None:
        """Refuse to install if includes/sections that must be unique are
        already doubled (usually from repeated runs without a clean revert)."""
        cmd = (
            "for f in "
            f"{PRINTER_CFG} {GCODE_MACRO_CFG} "
            "/mnt/UDISK/printer_data/config/KAMP/*.cfg "
            "; do "
            "[ -f \"$f\" ] && echo \"### FILE: $f\" && cat \"$f\"; "
            "done"
        )
        _, out, _ = self.run(cmd)

        checks = [
            (r"^\s*\[include\s+KAMP/KAMP_Settings\.cfg\]",
             "[include KAMP/KAMP_Settings.cfg]"),
            (r"^\s*\[include\s+Adaptive_Meshing\.cfg\]",
             "[include Adaptive_Meshing.cfg]"),
            (r"^\s*\[include\s+Line_Purge\.cfg\]",
             "[include Line_Purge.cfg]"),
            (r"^\s*rename_existing\s*:\s*_BMC_KAMP_INNER",
             "rename_existing: _BMC_KAMP_INNER"),
            (r"^\[gcode_macro\s+BED_MESH_CALIBRATE\]\s*$",
             "[gcode_macro BED_MESH_CALIBRATE]"),
            (r"^\[restore_bed_mesh\]\s*$",
             "[restore_bed_mesh]"),
        ]

        dupes = []
        for pattern, label in checks:
            matches = re.findall(pattern, out, re.MULTILINE)
            if len(matches) > 1:
                dupes.append((label, len(matches)))

        if not dupes:
            self.log("no duplicate sections / includes found", "ok")
            return

        self.log("Config duplicates detected -- refusing to install:", "err")
        for label, count in dupes:
            self.log(f"  - {label}: {count} occurrences (expected 1)", "err")
        self.log("Run this installer with --revert first, then re-run.", "err")
        sys.exit(1)

    def is_installed(self) -> bool:
        markers = [
            "/usr/share/klipper/klippy/extras/restore_bed_mesh.py",
            "/mnt/UDISK/printer_data/config/KAMP/KAMP_Settings.cfg",
        ]
        for path in markers:
            if self.remote_exists(path):
                return True
        try:
            cfg = self.read_remote(PRINTER_CFG)
            if "[restore_bed_mesh]" in cfg or "KAMP/KAMP_Settings.cfg" in cfg:
                return True
        except FileNotFoundError:
            pass
        return False

    def detect(self) -> None:
        """Print machine-readable status and exit."""
        self.sanity_check()
        installed = self.is_installed()
        board = "unknown"
        bed = "?"
        try:
            header = self.read_remote(PRINTER_CFG)[:500]
            m = re.search(r"^#\s*(F\d{3})\b", header, re.MULTILINE)
            board = m.group(1) if m else "unknown"
            size = re.search(r"^#\s*Printer_size:\s*(\d+)\*(\d+)\*(\d+)",
                             header, re.MULTILINE)
            bed = size.group(1) if size else "?"
        except Exception:
            pass
        st = self.overlay_status()
        print(f"KAMPK3_STATUS={'installed' if installed else 'fresh'}")
        print(f"KAMPK3_BOARD={board}")
        print(f"KAMPK3_BED={bed}")
        print(f"KAMPK3_MODEL={'K3' if board == 'F039' and bed == '260' else 'not-K3'}")
        print(f"KAMPK3_OVERLAY={'active' if st['usr'] else 'inactive'}")
        print(f"KAMPK3_HOST={self.host}")

    # ---- install steps ----
    def backup_configs(self) -> None:
        ts = time.strftime("%Y%m%d_%H%M%S")
        base = f"/mnt/UDISK/printer_data/config/backups/kamp_k3_backup_{ts}"
        self.log(f"Backing up current configs to {base}/", "step")
        if self.dry_run:
            self.log(f"[dry-run] would create {base} and copy configs", "dry")
            return
        self.run(f"mkdir -p '{base}'")
        self.run(f"cp {PRINTER_CFG} '{base}/printer.cfg'")
        self.run(f"cp {GCODE_MACRO_CFG} '{base}/gcode_macro.cfg'")
        self.run(f"[ -d /mnt/UDISK/printer_data/config/KAMP ] && "
                 f"cp -r /mnt/UDISK/printer_data/config/KAMP '{base}/KAMP' "
                 f"|| true")
        self.run(f"[ -f /usr/share/klipper/klippy/extras/restore_bed_mesh.py ]"
                 f" && cp /usr/share/klipper/klippy/extras/restore_bed_mesh.py "
                 f"'{base}/' || true")
        self.log(f"On-printer backup saved: {base}", "ok")

        if self.local_backup_dir:
            safe_host = re.sub(r"[^0-9A-Za-z_.-]", "_", self.host)
            local_dir = os.path.join(self.local_backup_dir,
                                     f"{safe_host}_{ts}")
            try:
                os.makedirs(local_dir, exist_ok=True)
                for name in ("printer.cfg", "gcode_macro.cfg"):
                    content = self.read_remote(
                        f"/mnt/UDISK/printer_data/config/{name}")
                    with open(os.path.join(local_dir, name), "w",
                              encoding="utf-8", newline="") as f:
                        f.write(content)
                self.log(f"Local PC backup saved: {local_dir}", "ok")
            except Exception as e:
                self.log(f"Local backup failed: {e}", "warn")

    def copy_files(self) -> None:
        self.log("Copying KAMP-K3 files to printer...", "step")
        for local_rel, remote, mode in FILES_TO_COPY:
            local = os.path.join(REPO_ROOT, local_rel)
            if not os.path.isfile(local):
                self.log(f"  missing local file: {local}", "err")
                sys.exit(1)
            self.copy_file(local, remote, mode)
            self.log(f"  {local_rel} -> {remote}", "ok")

    def fix_adaptive_meshing_rename(self) -> None:
        """Patch KAMP's Adaptive_Meshing.cfg to use a unique rename target
        (_BMC_KAMP_INNER) so it never collides with Creality's
        _BED_MESH_CALIBRATE registration."""
        path = "/mnt/UDISK/printer_data/config/KAMP/Adaptive_Meshing.cfg"
        src = self.read_remote(path)
        if "_BMC_KAMP_INNER" in src:
            self.log("Adaptive_Meshing.cfg: already patched, skipping", "ok")
            return
        new_src = src.replace(
            "rename_existing: _BED_MESH_CALIBRATE",
            "rename_existing: _BMC_KAMP_INNER",
        ).replace(
            "_BED_MESH_CALIBRATE mesh_min=",
            "_BMC_KAMP_INNER mesh_min=",
        )
        if new_src == src:
            self.log("Adaptive_Meshing.cfg: rename_existing target not found "
                     "(KAMP upstream format changed?)", "warn")
            return
        self.write_remote(path, new_src)
        self.log("Adaptive_Meshing.cfg: rename target -> _BMC_KAMP_INNER", "ok")

    def fix_kamp_settings(self) -> None:
        """Fix `./KAMP/...` includes and enable Adaptive_Meshing + Line_Purge."""
        path = "/mnt/UDISK/printer_data/config/KAMP/KAMP_Settings.cfg"
        src = self.read_remote(path)
        src = src.replace("#[include ./KAMP/Adaptive_Meshing.cfg]",
                          "[include Adaptive_Meshing.cfg]")
        src = src.replace("#[include ./KAMP/Line_Purge.cfg]",
                          "[include Line_Purge.cfg]")
        src = src.replace("[include ./KAMP/Adaptive_Meshing.cfg]",
                          "[include Adaptive_Meshing.cfg]")
        src = src.replace("[include ./KAMP/Line_Purge.cfg]",
                          "[include Line_Purge.cfg]")
        self.write_remote(path, src)
        self.log("KAMP_Settings.cfg: include paths fixed, "
                 "adaptive+purge enabled", "ok")

    def patch_printer_cfg(self) -> None:
        cfg = self.read_remote(PRINTER_CFG)
        new_cfg, changed = kamp_k3_patch.patch_printer_cfg(cfg, MARKER)
        if changed:
            self.write_remote(PRINTER_CFG, new_cfg)
            self.log("printer.cfg: added/repaired "
                     "[restore_bed_mesh] + KAMP include", "ok")
        else:
            self.log("printer.cfg: already contains includes, skipping", "ok")

    def patch_gcode_macro(self) -> None:
        cfg = self.read_remote(GCODE_MACRO_CFG)
        new_cfg, changed = kamp_k3_patch.patch_gcode_macro(cfg, MARKER)
        if changed:
            self.write_remote(GCODE_MACRO_CFG, new_cfg)
            self.log("gcode_macro.cfg: KAMP-K3 sections applied", "ok")
        else:
            self.log("gcode_macro.cfg: already patched, skipping", "ok")
        sp = re.search(r"^\[gcode_macro\s+START_PRINT\](.*?)(?=^\[)",
                       new_cfg, re.MULTILINE | re.DOTALL)
        if sp and re.search(r"^\s*LINE_PURGE", sp.group(1), re.MULTILINE):
            self.log("START_PRINT contains a LINE_PURGE call -- put "
                     "LINE_PURGE in the slicer start-gcode after T<n> "
                     "instead (see README)", "warn")

    def verify_parse(self) -> None:
        rc, out, err = self.run(
            "python3 -c 'import ast; "
            "ast.parse(open(\"/usr/share/klipper/klippy/extras/"
            "restore_bed_mesh.py\").read()); print(\"ok\")'"
        )
        if "ok" not in out:
            self.log(f"restore_bed_mesh.py parse FAILED: {err}", "err")
            sys.exit(1)
        self.log("restore_bed_mesh.py parse ok", "ok")

    def restart_klippy(self) -> None:
        if self.dry_run:
            self.log("[dry-run] would restart Klipper", "dry")
            return
        self.log("Restarting Klipper to pick up changes...", "step")
        self.run("/etc/init.d/klipper restart")
        self.log("Waiting for Klippy to come back ready (up to 120s)...",
                 "info")
        deadline = time.time() + 120
        ready = False
        while time.time() < deadline:
            rc, out, _ = self.run(
                "python3 -c \"import socket,json,time\n"
                "s=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)\n"
                "try: s.connect('/tmp/klippy_uds')\n"
                "except: exit(1)\n"
                "s.send((json.dumps({'id':1,'method':'info'})+chr(3)).encode())\n"
                "time.sleep(0.5);buf=b'';s.settimeout(2)\n"
                "try:\n"
                "  while True:\n"
                "    c=s.recv(65536)\n"
                "    if not c: break\n"
                "    buf+=c\n"
                "except: pass\n"
                "for fr in buf.split(chr(3).encode()):\n"
                "  if fr.strip():\n"
                "    r=json.loads(fr);print(r['result']['state']);break\" "
                "2>/dev/null")
            state = out.strip().splitlines()[-1] if out.strip() else ""
            if state == "ready":
                ready = True
                break
            if state == "error":
                self.log("Klippy entered error state!", "err")
                rc, out, _ = self.run(
                    f"tail -40 {KLIPPY_LOG} | grep -iE 'error|exception' "
                    "| tail -10")
                self.log(out, "err")
                sys.exit(1)
            time.sleep(2)
        if not ready:
            self.log("Klippy did not become ready within 120s -- check logs",
                     "warn")
        else:
            self.log("Klippy ready.", "ok")

    def verify_override(self) -> None:
        rc, out, _ = self.run(
            f"grep 'bed_mesh_override' {KLIPPY_LOG} | tail -3")
        if "KAMP mode" in out:
            self.log("Override active in KAMP mode (log confirms)", "ok")
        elif "re-registered to guarded upstream" in out:
            self.log("Override active in direct mode (KAMP not detected?)",
                     "warn")
        else:
            self.log("Override log message not found -- something went wrong",
                     "warn")
            self.log(f"log tail:\n{out}", "warn")

    # ---- revert ----
    def _list_backup_dirs(self, base: str) -> list[str]:
        rc, out, _ = self.run(
            f"(ls -1dt '{base}'/kamp_k3_backup_* 2>/dev/null; "
            f" ls -1dt '{base}'/kamp_k3_[0-9]* 2>/dev/null) "
            "| awk '!seen[$0]++'")
        return [p.strip() for p in out.splitlines() if p.strip()]

    def find_latest_backup(self) -> str | None:
        dirs = self._list_backup_dirs(
            "/mnt/UDISK/printer_data/config/backups")
        return dirs[0] if dirs else None

    def find_local_backup(self) -> str | None:
        if not self.local_backup_dir or not os.path.isdir(self.local_backup_dir):
            return None
        safe_host = re.sub(r"[^0-9A-Za-z_.-]", "_", self.host)
        candidates = []
        for name in os.listdir(self.local_backup_dir):
            full = os.path.join(self.local_backup_dir, name)
            if (os.path.isdir(full)
                    and name.startswith(f"{safe_host}_")
                    and os.path.isfile(os.path.join(full, "printer.cfg"))
                    and os.path.isfile(
                        os.path.join(full, "gcode_macro.cfg"))):
                candidates.append((os.path.getmtime(full), full))
        if not candidates:
            return None
        candidates.sort(reverse=True)
        return candidates[0][1]

    def revert(self) -> None:
        self.log("=== Sanity checks ===", "step")
        self.sanity_check()

        self.log("=== Finding latest backup ===", "step")
        backup = self.find_latest_backup()
        local_backup = self.find_local_backup()
        use_local = False
        if not backup:
            if local_backup:
                self.log(f"Found local PC backup: {local_backup}", "ok")
                backup = local_backup
                use_local = True
            else:
                self.log("No backup found (printer or PC). Aborting.", "err")
                sys.exit(1)
        else:
            self.log(f"Using on-printer backup: {backup}", "ok")

        if use_local:
            files = os.listdir(backup)
            out = "\n".join(files)
        else:
            rc, out, _ = self.run(f"ls '{backup}'")
        self.log(f"Backup contents: {out.strip().replace(chr(10), ', ')}",
                 "info")
        if "printer.cfg" not in out or "gcode_macro.cfg" not in out:
            self.log("Backup is missing printer.cfg or gcode_macro.cfg -- "
                     "aborting to avoid a half-revert.", "err")
            sys.exit(1)

        if self.dry_run:
            self.log(f"[dry-run] would restore from {backup}", "dry")
            return

        self.log("=== Restoring configs ===", "step")
        if use_local:
            for name, remote in (("printer.cfg", PRINTER_CFG),
                                 ("gcode_macro.cfg", GCODE_MACRO_CFG)):
                with open(os.path.join(backup, name), "r",
                          encoding="utf-8") as f:
                    self.write_remote(remote, f.read())
        else:
            self.run(f"cp '{backup}/printer.cfg' {PRINTER_CFG}")
            self.run(f"cp '{backup}/gcode_macro.cfg' {GCODE_MACRO_CFG}")
        self.log("printer.cfg + gcode_macro.cfg restored from backup", "ok")

        self.log("=== Removing KAMP-K3 installed files ===", "step")
        self.run("rm -f /usr/share/klipper/klippy/extras/restore_bed_mesh.py")
        self.run("rm -rf /mnt/UDISK/printer_data/config/KAMP")
        self.log("Removed restore_bed_mesh.py + KAMP/ directory", "ok")

        # Boot self-heal hook + payload (inside the SD overlay).
        self.run("rm -f /etc/init.d/S56kamp_k3 /etc/rc.d/S56kamp_k3")
        self.run("rm -rf /mnt/SDCARD/kamp_k3")
        self.log("Removed boot self-heal hook + payload", "ok")

        self.log("=== Restart ===", "step")
        self.restart_klippy()
        self.log("Revert complete. Printer is back to pre-install state.", "ok")

    # ---- persistence (boot self-heal) ----
    def persist(self) -> None:
        """Deploy the self-heal payload to the SD card and the boot hook to
        /etc/init.d (inside the overlay). Survives reboots and firmware
        updates that wipe /mnt/UDISK."""
        st = self.overlay_status()
        if not st["etc"]:
            self.log("the virtual overlay must be active for persistence to "
                     "survive firmware updates (use --enable-overlay)",
                     "err")
            sys.exit(1)
        self.log("=== Deploying payload to /mnt/SDCARD/kamp_k3 ===", "step")
        files = {
            "payload/extras/restore_bed_mesh.py":
                os.path.join(REPO_ROOT, "extras/restore_bed_mesh.py"),
            "payload/kamp_k3_patch.py":
                os.path.join(REPO_ROOT, "persist/kamp_k3_patch.py"),
        }
        for name in ("KAMP_Settings.cfg", "Adaptive_Meshing.cfg",
                     "Line_Purge.cfg"):
            files[f"payload/KAMP/{name}"] = \
                os.path.join(REPO_ROOT, "Configuration", name)
        for remote_rel, local in files.items():
            with open(local, "rb") as f:
                content = f.read().decode("utf-8", errors="replace")
            self.write_remote(f"/mnt/SDCARD/kamp_k3/{remote_rel}", content)
            self.log(f"  {remote_rel}", "ok")

        self.log("=== Installing boot hook /etc/init.d/S56kamp_k3 ===", "step")
        with open(os.path.join(REPO_ROOT, "persist/S56kamp_k3"), "rb") as f:
            hook = f.read().decode("utf-8", errors="replace")
        self.write_remote("/etc/init.d/S56kamp_k3", hook, 0o755)
        self.run("ln -sf /etc/init.d/S56kamp_k3 /etc/rc.d/S56kamp_k3")
        self.log("boot hook installed (runs after Klipper at S55)", "ok")
        self.log("Persistence enabled: KAMP-K3 is restored at boot if a "
                 "firmware update removes it.", "ok")

    def unpersist(self) -> None:
        self.run("rm -f /etc/init.d/S56kamp_k3 /etc/rc.d/S56kamp_k3")
        self.run("rm -rf /mnt/SDCARD/kamp_k3")
        self.log("boot self-heal hook + payload removed", "ok")


# ---------- main -------------------------------------------------------------

def main() -> None:
    ap = argparse.ArgumentParser(
        description="Install KAMP-K3 on a Creality K3 printer over SSH.")
    ap.add_argument("--host", required=True, help="Printer IP address")
    ap.add_argument("--user", default="root", help="SSH user (default: root)")
    ap.add_argument("--password", default="creality_5733",
                    help="SSH password (default: creality_5733)")
    ap.add_argument("--dry-run", action="store_true",
                    help="Show what would change without writing anything")
    ap.add_argument("--verbose", "-v", action="store_true",
                    help="Show remote command output")
    ap.add_argument("--revert", action="store_true",
                    help="Restore the most recent backup and remove all "
                         "KAMP-K3 installed files.")
    ap.add_argument("--enable-overlay", action="store_true",
                    help="Enable the SD-card virtual overlay (/usr + /etc "
                         "writable, persistent) if it is not active yet.")
    ap.add_argument("--detect", action="store_true",
                    help="Connect, report install state, board and overlay "
                         "status (machine-readable) and exit.")
    ap.add_argument("--persist", action="store_true",
                    help="Deploy the boot self-heal payload to the SD card "
                         "and install the /etc/init.d/S56kamp_k3 hook, so a "
                         "firmware update cannot remove KAMP-K3.")
    ap.add_argument("--unpersist", action="store_true",
                    help="Remove the boot self-heal hook and payload.")
    ap.add_argument("--local-backup-dir", default=None,
                    help="Also mirror the cfg backup to this directory on "
                         "the PC.")
    ap.add_argument("--yes", "-y", action="store_true",
                    help="Skip the confirmation prompt (non-interactive).")
    args = ap.parse_args()

    inst = Installer(args.host, args.user, args.password,
                     dry_run=args.dry_run, verbose=args.verbose,
                     local_backup_dir=args.local_backup_dir)
    try:
        inst.connect()

        if args.detect:
            inst.detect()
            return

        if args.revert:
            inst.revert()
            return

        if args.unpersist:
            inst.unpersist()
            return

        inst.log("=== Sanity checks ===", "step")
        inst.sanity_check()
        inst.log("=== Board detection ===", "step")
        inst.detect_board()
        inst.assert_k3()

        inst.log("=== Disclaimer ===", "step")
        inst.log("KAMP-K3 is experimental and still being tested. Use it at "
                 "your own risk, WITHOUT ANY WARRANTY (GPL-3.0 section 15).",
                 "warn")
        inst.log("This install edits Klipper config files, adds a Klipper "
                 "extras module, and enables the SD-card overlay (a "
                 "jailbreak-style unlock of the read-only file system) so "
                 "/usr and /etc become writable. It may also persist a boot "
                 "hook that re-applies everything after firmware updates.",
                 "warn")
        inst.log("A backup of the configs is taken first and --revert "
                 "restores it, but a failed or interrupted install could "
                 "still leave the printer unable to start. Creality support "
                 "may not help with a modified printer.", "warn")
        if not args.yes:
            answer = input("Continue with the install? [y/N] ").strip().lower()
            if answer not in ("y", "yes"):
                inst.log("Cancelled by user. Nothing was changed.", "info")
                return

        if not inst.exclude_object_section():
            inst.log("[exclude_object] not found in printer.cfg -- KAMP "
                     "adaptive meshing needs it. Aborting.", "err")
            sys.exit(1)
        inst.log("=== Overlay check ===", "step")
        inst.check_overlay_writable(args.enable_overlay)
        inst.log("=== Pre-install duplicate scan ===", "step")
        inst.check_for_duplicates()

        inst.log("=== Backup ===", "step")
        inst.backup_configs()

        inst.log("=== File copy ===", "step")
        inst.copy_files()

        inst.log("=== Config patches ===", "step")
        inst.fix_kamp_settings()
        inst.fix_adaptive_meshing_rename()
        inst.patch_printer_cfg()
        inst.patch_gcode_macro()

        inst.log("=== Verify ===", "step")
        inst.verify_parse()

        inst.log("=== Restart & verify override ===", "step")
        inst.restart_klippy()
        inst.verify_override()

        if args.persist:
            inst.persist()

        inst.log("Done. Slice a test print with object labeling enabled and "
                 "watch the gcode console for 'Adapted probe count' output.",
                 "ok")
        inst.log("Creality Print K3 machine start gcode (CP7 and CP8) -- "
                 "replace the stock start gcode with this:", "info")
        print()
        print(START_GCODE)
        print()
        inst.log("Also enable 'Label objects' in the process settings "
                 "(kamp-k3/patch_cp.py does it for you).", "info")
    finally:
        inst.close()


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
Creality Filament Presets - interactive installer.

Installs tuned filament presets (Overture / MarsWork / PolyDissolve S1) into:
  1. Creality Print (CP7 / CP8) as system presets, so Auto Mapping works;
  2. A Creality printer's material database (K3, K2 Plus, ...) over SSH;
  3. Optionally syncs the material libraries of two printers so both know
     every entry.

Run with no arguments for the interactive menu, or see --help for flags.

Tested on Windows with Creality Print 8 (K3 + K2 Plus). CP7 support is
best-effort: the script detects what is installed and tells you what it finds.
"""

import argparse
import copy
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENTRIES_FILE = HERE / "printer_entries.json"

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# ---------------------------------------------------------------------------
# Filament data (tuned from manufacturer TDS, 0.4 mm nozzle)
# name, material, vendor, density, cost, nozzle, first_layer, lo, hi, bed, flow
# ---------------------------------------------------------------------------
FILAMENTS = [
    ("MarsWork PLA Basic", "PLA", "MarsWork", 1.24, 20, 210, 215, 190, 230, 55, 23),
    ("MarsWork PLA Matte", "PLA", "MarsWork", 1.24, 20, 210, 215, 190, 230, 60, 20),
    ("MarsWork PLA Silk", "PLA", "MarsWork", 1.25, 20, 215, 215, 190, 230, 55, 12),
    ("Overture PLA Basic", "PLA", "Overture", 1.23, 20, 205, 210, 190, 220, 55, 23),
    ("Overture High Speed PLA", "PLA", "Overture", 1.23, 20, 210, 215, 190, 220, 55, 23),
    ("Overture Easy PLA", "PLA", "Overture", 1.23, 18, 205, 210, 190, 220, 55, 23),
    ("Overture PLA Pro", "PLA", "Overture", 1.23, 22, 215, 220, 190, 220, 55, 15),
    ("Overture PLA+", "PLA", "Overture", 1.23, 20, 215, 215, 190, 230, 55, 23),
    ("Overture Super PLA+", "PLA", "Overture", 1.23, 22, 215, 220, 190, 230, 55, 12),
    ("Overture Matte PLA", "PLA", "Overture", 1.24, 20, 215, 215, 190, 230, 60, 23),
    ("Overture Silk PLA", "PLA", "Overture", 1.24, 22, 215, 215, 200, 220, 55, 10),
    ("Overture Rock PLA", "PLA", "Overture", 1.24, 22, 215, 215, 190, 230, 60, 23),
    ("Overture PETG", "PETG", "Overture", 1.30, 25, 245, 245, 230, 260, 70, 14),
    ("Overture High Speed PETG", "PETG", "Overture", 1.30, 25, 245, 245, 230, 260, 70, 20),
    ("Overture TPU 95A", "TPU", "Overture", 1.20, 25, 225, 230, 210, 240, 45, 2),
    ("Overture High Speed TPU", "TPU", "Overture", 1.19, 25, 225, 230, 200, 240, 45, 4),
    ("Overture ABS", "ABS", "Overture", 1.15, 20, 255, 255, 245, 265, 90, 20),
    ("Overture ASA", "ASA", "Overture", 1.14, 20, 255, 255, 240, 270, 85, 20),
    ("Overture Easy Nylon", "PA", "Overture", 1.10, 25, 252, 252, 245, 260, 50, 15),
    ("Overture PC Professional", "PC", "Overture", 1.20, 25, 260, 260, 250, 270, 100, 15),
    ("PolyDissolve S1", "PVA", "Polymaker", 1.23, 55, 220, 220, 215, 225, 45, 8),
]
# extra keys for special filaments
EXTRA = {
    "PolyDissolve S1": {"filament_soluble": "1", "filament_is_support": "1"},
}

PLATE_KEYS = (
    "hot_plate_temp_initial_layer", "textured_plate_temp", "textured_plate_temp_initial_layer",
    "cool_plate_temp", "cool_plate_temp_initial_layer", "eng_plate_temp",
    "eng_plate_temp_initial_layer", "epoxy_resin_plate_temp",
    "epoxy_resin_plate_temp_initial_layer", "customized_plate_temp",
    "customized_plate_temp_initial_layer",
)

PRINTER_DEFAULTS = {
    "K3": {"host": "192.168.1.100", "password": "CHANGEME"},
    "K2": {"host": "192.168.1.100", "password": "CHANGEME"},
}
DB_PATH = "/mnt/UDISK/creality/userdata/box/material_database.json"

# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def ask(prompt, default=""):
    suffix = f" [{default}]" if default else ""
    try:
        v = input(f"{prompt}{suffix}: ").strip()
    except EOFError:
        print()
        raise SystemExit("input ended")
    return v or default


def ask_password(prompt):
    """Ask for a password; hides typing when attached to a real console."""
    if sys.stdin.isatty():
        try:
            import getpass
            return getpass.getpass(f"{prompt} (typing is hidden): ").strip()
        except Exception:
            pass
    return ask(prompt)


def ask_yes(prompt, default=True):
    d = "Y/n" if default else "y/N"
    v = ask(f"{prompt} ({d})", "")
    if not v:
        return default
    return v.lower() in ("y", "yes")


def choose(prompt, options, default_index=0):
    print(f"\n{prompt}")
    for i, o in enumerate(options, 1):
        print(f"  {i}) {o}")
    while True:
        v = ask("Choice", str(default_index + 1))
        if v.isdigit() and 1 <= int(v) <= len(options):
            return int(v) - 1


def info(msg):
    print(msg)


def warn(msg):
    print(f"WARNING: {msg}")


def die(msg, code=1):
    print(f"ERROR: {msg}")
    sys.exit(code)


# ---------------------------------------------------------------------------
# Creality Print (CP7 / CP8) preset install
# ---------------------------------------------------------------------------
def cp_install_roots():
    """Return a list of (label, profiles_dir) for installed Creality Print versions."""
    roots = []
    if os.name == "nt":
        bases = [Path(r"C:\Program Files\Creality"), Path(r"C:\Program Files (x86)\Creality")]
        for b in bases:
            if not b.is_dir():
                continue
            for d in sorted(b.glob("Creality Print*")):
                prof = d / "resources" / "profiles"
                if (prof / "Creality.json").is_file():
                    roots.append((d.name, prof))
    else:
        # Linux / macOS install locations (CP8 is Windows-only at the time of writing)
        for cand in ["/Applications/Creality Print.app/Contents/Resources/profiles",
                     Path.home() / "Applications" / "Creality Print" / "profiles"]:
            p = Path(cand)
            if (p / "Creality.json").is_file():
                roots.append((p.parent.name, p))
    return roots


def appdata_system_dir(profiles_dir):
    """Best-effort guess of the live %APPDATA% system copy (Windows)."""
    if os.name != "nt":
        return None
    base = Path(os.environ.get("APPDATA", "")) / "Creality" / "Creality Print"
    for d in sorted(base.glob("*")):
        sysdir = d / "system"
        if (sysdir / "Creality.json").is_file():
            yield sysdir


def _as_list(value, like):
    v = str(value)
    if isinstance(like, list):
        return [v] * len(like)
    return [v]


def find_base(vendor_filament_dir, machine, material):
    """Find the best base preset file for machine + material. Returns file stem or None."""
    files = [p.stem for p in vendor_filament_dir.glob("*.json")]
    candidates = []
    for f in files:
        if "@" not in f:
            continue
        stem, suffix = f.split("@", 1)
        if machine.lower() not in suffix.lower():
            continue
        candidates.append(f)
    # prefer type match
    type_tokens = {
        "PLA": ["PLA"], "PETG": ["PETG"], "TPU": ["TPU 95A", "TPU"], "ABS": ["ABS"],
        "ASA": ["ASA"], "PA": ["PA"], "PC": ["PC"], "PVA": ["PVA"],
    }.get(material, [material])
    for tok in type_tokens:
        for c in candidates:
            if c.lower().startswith(("generic " + tok).lower()):
                return c
    for c in candidates:
        if c.lower().startswith("hyper "):
            return c
    return candidates[0] if candidates else None


def make_preset(name, base_stem, base_json, machine):
    spec = next(f for f in FILAMENTS if f[0] == name)
    _, material, vendor, density, cost, nozzle, first, lo, hi, bed, flow = spec
    p = {
        "type": "filament",
        "name": name,
        "from": "system",
        "instantiation": "true",
        "inherits": base_stem,
        "filament_id": base_json.get("filament_id", "GFL99"),
        "setting_id": base_json.get("setting_id", "GFSA04"),
        "compatible_printers": [machine],
        "nozzle_temperature": _as_list(nozzle, base_json.get("nozzle_temperature")),
        "nozzle_temperature_initial_layer": _as_list(first, base_json.get("nozzle_temperature_initial_layer")),
        "nozzle_temperature_range_low": str(lo),
        "nozzle_temperature_range_high": str(hi),
        "hot_plate_temp": str(bed),
        "filament_max_volumetric_speed": _as_list(flow, base_json.get("filament_max_volumetric_speed")),
        "filament_density": str(density),
        "filament_cost": str(cost),
        "filament_vendor": [vendor],
    }
    for k in PLATE_KEYS:
        p[k] = str(bed)
    for k, v in EXTRA.get(name, {}).items():
        p[k] = v
    return p


def register_in_vendor(vendor_json, names):
    j = json.load(open(vendor_json, encoding="utf-8"))
    fl = j.setdefault("filament_list", [])
    existing = {e["name"] for e in fl}
    added = 0
    for n in names:
        if n not in existing:
            fl.append({"name": n, "sub_path": "filament/" + n + ".json"})
            added += 1
    if added:
        shutil.copy2(vendor_json, str(vendor_json) + ".bak-presets")
        with open(vendor_json, "w", encoding="utf-8") as f:
            json.dump(j, f, indent=4)
    return added, len(fl)


def install_cp(args, machine=None, dry_run=False):
    roots = cp_install_roots()
    if not roots:
        warn("No Creality Print install found (looked for resources/profiles/Creality.json).")
        return False
    if len(roots) > 1 and not args.yes:
        idx = choose("Which Creality Print install?", [r[0] for r in roots])
        roots = [roots[idx]]
    label, profiles = roots[0]
    info(f"Using {label}: {profiles}")
    vendor = profiles / "Creality"
    vf = vendor / "filament"
    if not vf.is_dir():
        warn(f"{vf} not found - is this a Creality Print install?")
        return False

    # machine selection
    machines = []
    cj = json.load(open(profiles / "Creality.json", encoding="utf-8"))
    for m in cj.get("machine_list", []):
        nm = m.get("name") if isinstance(m, dict) else m
        if nm:
            machines.append(nm)
    if machine and machine not in machines:
        warn(f"machine {machine!r} is not in Creality.json machine_list; using it anyway")
    if not machine:
        if args.yes:
            machine = "Creality K3" if "Creality K3" in machines else (machines[0] if machines else "Creality K3")
        else:
            pref = [m for m in machines if m in ("Creality K3", "Creality K2 Plus")] or machines
            idx = choose("Which printer model should the presets target?", pref[:30])
            machine = pref[idx]
    info(f"Target machine: {machine}")

    written, skipped = [], []
    for f in FILAMENTS:
        name = f[0]
        base_stem = find_base(vf, machine, f[1])
        if not base_stem:
            skipped.append((name, "no matching base profile"))
            continue
        base_json = json.load(open(vf / (base_stem + ".json"), encoding="utf-8"))
        preset = make_preset(name, base_stem, base_json, machine)
        if dry_run:
            written.append(name)
            continue
        try:
            with open(vf / (name + ".json"), "w", encoding="utf-8") as fh:
                json.dump(preset, fh, indent=4)
        except PermissionError:
            die(f"Permission denied writing to {vf}.\n"
                "On Windows, run PowerShell as Administrator and try again.")
        written.append(name)

    if dry_run:
        info(f"[dry-run] would write {len(written)} presets; skipped: {skipped}")
        return True

    added, total = register_in_vendor(profiles / "Creality.json", written)
    info(f"Wrote {len(written)} preset files; registered {added} new entries in Creality.json (total {total}).")
    if skipped:
        warn(f"Skipped: {skipped}")

    # mirror into the live appdata copy so it works without a version bump
    for sysdir in appdata_system_dir(profiles):
        dst_f = sysdir / "Creality" / "filament"
        if not dst_f.is_dir():
            continue
        for n in written:
            src = vf / (n + ".json")
            if src.is_file():
                shutil.copy2(src, dst_f / (n + ".json"))
        a, t = register_in_vendor(sysdir / "Creality.json", written)
        info(f"Mirrored to live copy {sysdir}: +{a} entries (total {t}).")
    info("Done. Restart Creality Print, then use Auto Mapping.")
    return True


# ---------------------------------------------------------------------------
# SSH / printer material database
# ---------------------------------------------------------------------------
def get_paramiko():
    try:
        import paramiko
        return paramiko
    except ImportError:
        warn("paramiko is not installed (needed for printer install / sync).")
        if ask_yes("Install it now with pip?", True):
            subprocess.check_call([sys.executable, "-m", "pip", "install", "paramiko"])
            import paramiko
            return paramiko
        return None


class Printer:
    def __init__(self, host, password, label="printer", user="root", port=22, timeout=15):
        paramiko = get_paramiko()
        if paramiko is None:
            die("paramiko is required.")
        self.label, self.host = label, host
        self.cli = paramiko.SSHClient()
        self.cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        self.cli.connect(host, port=port, username=user, password=password, timeout=timeout)

    def run(self, cmd, timeout=120):
        i, o, e = self.cli.exec_command(cmd, timeout=timeout)
        out = o.read().decode("utf-8", "replace")
        err = e.read().decode("utf-8", "replace")
        rc = o.channel.recv_exit_status()
        return rc, (out + err).rstrip()

    def read_db(self):
        rc, out = self.run(f"cat {DB_PATH}", timeout=180)
        if rc != 0:
            die(f"{self.label}: could not read {DB_PATH}: {out}")
        return json.loads(out)

    def write_db(self, db, dry_run=False):
        text = json.dumps(db, ensure_ascii=False)
        if dry_run:
            info(f"[dry-run] {self.label}: would write {len(db['result']['list'])} entries ({len(text)} bytes)")
            return True
        ts = time.strftime("%Y%m%d-%H%M%S")
        rc, out = self.run(f"cp {DB_PATH} {DB_PATH}.bak-presetsync-{ts} && ls -la {DB_PATH}.bak-presetsync-{ts}")
        info(f"{self.label}: backup -> {out.splitlines()[-1] if out else '?'}")
        # sanity: the backup must exist before we touch the live file
        rc2, _ = self.run(f"test -s {DB_PATH}.bak-presetsync-{ts} && echo ok")
        if rc2 != 0:
            die(f"{self.label}: backup failed, refusing to write")
        i, o, e = self.cli.exec_command(f"cat > /tmp/mdb.new", timeout=180)
        o.channel.sendall(text.encode("utf-8"))
        o.channel.shutdown_write()
        rc, out = self.run("python3 -c \"import json;d=json.load(open('/tmp/mdb.new'));print('valid, count =', d['result']['count'])\"")
        info(f"{self.label}: validate -> {out}")
        if rc != 0:
            die(f"{self.label}: generated database is not valid JSON, aborting")
        rc, out = self.run(f"mv /tmp/mdb.new {DB_PATH} && chmod 644 {DB_PATH} && echo installed")
        info(f"{self.label}: {out}")
        # restart the app stack if present so it reloads the db
        rc, out = self.run("test -x /etc/init.d/app3_0 && echo yes", timeout=15)
        if "yes" in out:
            info(f"{self.label}: restarting app3_0 ...")
            self.run("/etc/init.d/app3_0 restart", timeout=120)
            info(f"{self.label}: app stack restarted")
        return True

    def close(self):
        self.cli.close()


def connect_from_args(args, which="primary"):
    if which == "primary":
        host, pw, label = args.host, args.password, args.printer
    else:
        host, pw, label = args.host2, args.password2, args.printer2
    if not host:
        host = ask("Printer IP (e.g. 192.168.1.100)")
        label = label or "printer"
    if not pw:
        pw = ask_password("Root password")
    info(f"Connecting to {label} at {host} ...")
    return Printer(host, pw, label=label or host)


def target_profile(db):
    c = Counter((x.get("printerIntName"), x.get("printerName"), tuple(x.get("nozzleDiameter") or []))
                for x in db["result"]["list"])
    return c.most_common(1)[0][0] if c else ("", "", [])


def retarget(entry, profile, target_inherits):
    e = copy.deepcopy(entry)
    e["printerIntName"], e["printerName"] = profile[0], profile[1]
    if profile[2]:
        e["nozzleDiameter"] = list(profile[2])
    kv = e.setdefault("kvParam", {})
    inh = kv.get("inherits")
    if inh and "@" in inh and target_inherits and inh not in target_inherits:
        prefix = inh.split("@")[0]
        for cand in target_inherits:
            if cand.split("@")[0] == prefix:
                kv["inherits"] = cand
                break
    return e


def merge_entries(db, incoming, profile):
    lst = db["result"]["list"]
    names = {x["base"].get("name") for x in lst}
    inherits = {x["kvParam"].get("inherits") for x in lst if x["kvParam"].get("inherits")}
    added, skipped = [], []
    for e in incoming:
        n = e["base"].get("name")
        if not n or n in names:
            skipped.append(n or "<noname>")
            continue
        lst.append(retarget(e, profile, inherits))
        names.add(n)
        added.append(n)
    db["result"]["count"] = len(lst)
    return added, skipped


def install_to_printer(args, dry_run=False):
    p = connect_from_args(args)
    try:
        db = p.read_db()
        info(f"{p.label}: {len(db['result']['list'])} material entries")
        entries = json.load(open(ENTRIES_FILE, encoding="utf-8"))
        profile = target_profile(db)
        added, skipped = merge_entries(db, entries, profile)
        info(f"To add: {len(added)} | already present: {len(skipped)}")
        for a in added:
            info(f"  + {a}")
        if not added:
            info("Nothing to do.")
            return True
        if not args.yes and not dry_run and not ask_yes("Write these entries to the printer?", True):
            info("Cancelled.")
            return False
        return p.write_db(db, dry_run=dry_run)
    finally:
        p.close()


def sync_printers(args, dry_run=False):
    a = connect_from_args(args, "primary")
    b = connect_from_args(args, "secondary")
    try:
        da, dbb = a.read_db(), b.read_db()
        na = {x["base"].get("name") for x in da["result"]["list"]}
        nb = {x["base"].get("name") for x in dbb["result"]["list"]}
        only_a = sorted(n for n in na - nb if n)
        only_b = sorted(n for n in nb - na if n)
        info(f"\n{a.label}: {len(da['result']['list'])} entries | {b.label}: {len(dbb['result']['list'])} entries")
        info(f"\nOnly on {a.label} ({len(only_a)}):")
        for n in only_a:
            info(f"  {n}")
        info(f"\nOnly on {b.label} ({len(only_b)}):")
        for n in only_b:
            info(f"  {n}")
        if not only_a and not only_b:
            info("\nBoth printers already share the same material library.")
            return True
        if args.yes or ask_yes("\nCopy all of these to the other printer (both directions)?", True):
            # b -> a
            by_name = defaultdict(list)
            for x in dbb["result"]["list"]:
                by_name[x["base"].get("name")].append(x)
            incoming = [by_name[n][0] for n in only_b]
            added_b2a, _ = merge_entries(da, incoming, target_profile(da))
            # a -> b
            by_name = defaultdict(list)
            for x in da["result"]["list"]:
                by_name[x["base"].get("name")].append(x)
            incoming = [by_name[n][0] for n in only_a]
            added_a2b, _ = merge_entries(dbb, incoming, target_profile(dbb))
            info(f"\n{a.label} <- {b.label}: {len(added_b2a)} entries")
            info(f"{b.label} <- {a.label}: {len(added_a2b)} entries")
            if added_b2a:
                a.write_db(da, dry_run=dry_run)
            if added_a2b:
                b.write_db(dbb, dry_run=dry_run)
            if dry_run:
                info("\n[dry-run] Sync plan shown above; nothing was written.")
            else:
                info("\nSync complete. The printers' app stacks were restarted to reload the database.")
            return True
        info("Cancelled.")
        return False
    finally:
        a.close()
        b.close()


# ---------------------------------------------------------------------------
# root access instructions
# ---------------------------------------------------------------------------
ROOT_TEXT = """
How to get root on a Creality K-series printer
==============================================
These printers run Linux (Buildroot-ish) with a Dropbear SSH server.

1. Find the printer's IP: on the printer touchscreen look at Settings ->
   Network (or WLAN), or check your router's client list.
2. From a PC on the same network:
       ssh root@<printer-ip>
   (Windows 10/11: just use the ssh command in PowerShell.)
3. Default credentials seen in the field:
       K3 (F039):     root / CHANGEME
       K2 Plus (F008): root / CHANGEME
   The password may differ by firmware/model - if it is rejected, check
   Creality's community forum / wiki for your exact model and firmware.
4. If SSH is refused, it may be disabled in the printer settings
   (Settings -> System / General -> SSH or "Local network access").
   Enable it there, or search the Creality community wiki for your model.
5. IMPORTANT: change the password once you are in:  passwd
   and treat root access with care - a broken system file can brick the
   printer. This script always backs up files before writing.

The script only needs: python3 on your PC, network access to the printer,
and the root password. Nothing is uploaded anywhere.
"""


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="Creality filament preset installer")
    ap.add_argument("--action", choices=["cp", "printer", "sync", "root-info"], help="skip the interactive menu")
    ap.add_argument("--machine", help="printer model for CP presets, e.g. 'Creality K3'")
    ap.add_argument("--printer", default="K3", help="printer label: K3, K2 or a custom name")
    ap.add_argument("--host", help="printer IP (or default for --printer)")
    ap.add_argument("--password", help="root password")
    ap.add_argument("--printer2", default="K2", help="second printer label for --action sync")
    ap.add_argument("--host2", help="second printer IP")
    ap.add_argument("--password2", help="second printer root password")
    ap.add_argument("--dry-run", action="store_true", help="show what would happen, write nothing")
    ap.add_argument("--yes", action="store_true", help="accept all defaults (non-interactive)")
    args = ap.parse_args()

    if args.dry_run:
        info("DRY RUN: no files on your PC or printer will be changed.\n")

    actions = ["cp", "printer", "sync", "root-info", "exit"]
    while True:  # interactive mode keeps returning to the menu
        action = args.action
        if not action:
            idx = choose("What do you want to do?",
                         ["Install filament presets into Creality Print (CP7/CP8)",
                          "Install filament presets into a printer (K3/K2 via SSH)",
                          "Sync material libraries between two printers",
                          "Show how to get root on the printer",
                          "Exit"])
            action = actions[idx]

        if action == "exit":
            return
        try:
            if action == "root-info":
                print(ROOT_TEXT)
            elif action == "cp":
                install_cp(args, machine=args.machine, dry_run=args.dry_run)
            elif action == "printer":
                install_to_printer(args, dry_run=args.dry_run)
            elif action == "sync":
                sync_printers(args, dry_run=args.dry_run)
        except SystemExit as e:
            # a die() inside one action should not kill the whole session
            if args.action:
                raise
            if e.code:
                print(f"\n(action stopped: {e.code})\n")
        except Exception as e:
            if args.action:
                raise
            print(f"\n(action failed: {e})\n")
        if args.action:
            return


if __name__ == "__main__":
    main()

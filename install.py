#!/usr/bin/env python3
"""
Auto Filament Presets - interactive installer.

Installs tuned filament presets (Overture / MarsWork / Polymaker / Sunlu / Tecbears / eSUN) into:
  1. Creality Print (CP7 / CP8) as system presets, so Auto Mapping works;
  2. A Creality printer's material database (K3, K2 Plus, ...) over SSH.

Run with no arguments for the interactive menu, or see --help for flags.

Tested on Windows with Creality Print 8 (K3 + K2 Plus).
"""

import argparse
import copy
import json
import os
import re
import hashlib
import shutil
import socket
import subprocess
import sys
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
    ("MarsWork PLA Basic", "PLA", "MarsWork", 1.24, 20, 215, 215, 190, 230, 55, 23),
    ("MarsWork PLA Matte", "PLA", "MarsWork", 1.24, 20, 215, 215, 190, 230, 55, 23),
    ("MarsWork PLA Silk", "PLA", "MarsWork", 1.25, 20, 215, 215, 190, 230, 55, 16),
    ("Overture PLA Basic", "PLA", "Overture", 1.23, 20, 205, 210, 190, 220, 55, 23),
    ("Overture High Speed PLA", "PLA", "Overture", 1.23, 20, 215, 215, 200, 230, 55, 23),
    ("Overture Easy PLA", "PLA", "Overture", 1.23, 18, 205, 210, 190, 220, 55, 23),
    ("Overture PLA Pro", "PLA", "Overture", 1.23, 22, 210, 215, 195, 230, 55, 15),
    ("Overture PLA+", "PLA", "Overture", 1.23, 20, 210, 210, 190, 230, 55, 23),
    ("Overture Super PLA+", "PLA", "Overture", 1.23, 22, 210, 215, 190, 230, 55, 12),
    ("Overture Matte PLA", "PLA", "Overture", 1.24, 20, 215, 215, 200, 230, 60, 18),
    ("Overture Silk PLA", "PLA", "Overture", 1.24, 22, 210, 210, 200, 220, 55, 16),
    ("Overture Rock PLA", "PLA", "Overture", 1.24, 22, 210, 210, 190, 230, 60, 15),
    ("Overture PETG", "PETG", "Overture", 1.30, 25, 240, 240, 230, 250, 75, 12),
    ("Overture High Speed PETG", "PETG", "Overture", 1.30, 25, 245, 245, 235, 255, 75, 18),
    ("Overture TPU 95A", "TPU", "Overture", 1.20, 25, 210, 210, 200, 220, 40, 3),
    ("Overture High Speed TPU", "TPU", "Overture", 1.19, 25, 220, 220, 200, 240, 40, 5),
    ("Overture ABS", "ABS", "Overture", 1.15, 20, 250, 250, 240, 260, 95, 14),
    ("Overture ASA", "ASA", "Overture", 1.14, 20, 260, 260, 250, 270, 95, 14),
    ("Overture Easy Nylon", "PA", "Overture", 1.10, 25, 260, 260, 250, 270, 50, 8),
    ("Overture PC Professional", "PC", "Overture", 1.20, 25, 260, 260, 250, 270, 100, 8),
    ("PolyDissolve S1", "PVA", "Polymaker", 1.23, 55, 220, 220, 215, 225, 45, 8),
    ("Sunlu PLA+ 2.0", "PLA", "Sunlu", 1.21, 19, 215, 215, 205, 245, 55, 15),
    ("Sunlu PETG", "PETG", "Sunlu", 1.27, 24, 245, 245, 240, 260, 65, 12),
    ("eSUN PLA+", "PLA", "eSUN", 1.24, 20, 220, 220, 210, 230, 55, 15),
    ("eSUN PETG", "PETG", "eSUN", 1.27, 24, 245, 245, 230, 260, 80, 12),
    ("Tecbears PLA", "PLA", "Tecbears", 1.25, 18, 210, 210, 200, 230, 55, 12),
]
FILAMENT_BY_NAME = {f[0]: f for f in FILAMENTS}
VENDORS = ["Overture", "MarsWork", "Polymaker", "Sunlu", "Tecbears", "eSUN"]
# extra keys for special filaments
EXTRA = {
    "PolyDissolve S1": {"filament_soluble": "1"},
}

PLATE_KEYS = (
    "hot_plate_temp_initial_layer", "textured_plate_temp", "textured_plate_temp_initial_layer",
    "cool_plate_temp", "cool_plate_temp_initial_layer", "eng_plate_temp",
    "eng_plate_temp_initial_layer", "epoxy_resin_plate_temp",
    "epoxy_resin_plate_temp_initial_layer", "customized_plate_temp",
    "customized_plate_temp_initial_layer",
)

DB_PATH = "/mnt/UDISK/creality/userdata/box/material_database.json"
# Local edits from "Edit a preset". Kept in a persistent per-user folder, NOT next
# to install.py: the one-liner runs from a fresh temp download each time, so a file
# beside install.py would be thrown away between runs.
OVERRIDES_FILE = (Path(os.environ.get("AFP_HOME") or
                       Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "auto-filament-presets")
                  / "preset_overrides.json")
MODEL_NAMES = {  # printerIntName -> friendly model name
    "F039": "K3", "F008": "K2 Plus", "F012": "K2 Pro", "F021": "K2", "F018": "K1",
    "F029": "Ender-3 V3 KE", "F030": "Ender-3 V3 Plus", "F031": "K1C",
}
# Printer families the presets have actually been tried on. Anything else is
# offered too, but labelled "untested" - add a family here once someone
# confirms it works (see "Contributing" in the README).
TESTED_MACHINES = ("Creality K3", "Creality K2 Plus")
# Shown first in the machine picker, in this order (0.4 nozzle preferred).
MACHINE_FAMILIES = [
    "Creality K3",
    "Creality K2 Plus",
    "Creality K2 Pro",
    "Creality K2",
    "Creality K2 SE",
    "Creality K1 Max",
    "Creality K1C",
    "Creality K1 SE",
    "Creality K1",
]

# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
class Cancelled(Exception):
    """The user backed out of a prompt. Callers return to the menu."""


def ask(prompt, default="", allow_cancel=False):
    suffix = f" [{default}]" if default else ""
    hint = " (0 to cancel)" if allow_cancel else ""
    try:
        v = input(f"{prompt}{suffix}{hint}: ").strip()
    except EOFError:
        print()
        raise SystemExit("input ended")
    if allow_cancel and v == "0":
        raise Cancelled()
    return v or default


def ask_password(prompt, allow_cancel=False):
    hint = " (0 to cancel)" if allow_cancel else ""
    if sys.stdin.isatty():
        try:
            import getpass
            pw = getpass.getpass(f"{prompt} (typing is hidden){hint}: ").strip()
            if allow_cancel and pw == "0":
                raise Cancelled()
            if pw:
                return pw
            return ask(prompt, allow_cancel=allow_cancel)
        except Exception:
            pass
    return ask(prompt, allow_cancel=allow_cancel)


def ask_yes(prompt, default=True):
    d = "Y/n" if default else "y/N"
    v = ask(f"{prompt} ({d})", "")
    if not v:
        return default
    return v.lower() in ("y", "yes")


def choose(prompt, options, default_index=0, allow_cancel=False):
    print(f"\n{prompt}")
    for i, o in enumerate(options, 1):
        print(f"  {i}) {o}")
    if allow_cancel:
        print("  0) Cancel / back")
    while True:
        v = ask("Choice", str(default_index + 1))
        if allow_cancel and v == "0":
            raise Cancelled()
        if v.isdigit() and 1 <= int(v) <= len(options):
            return int(v) - 1
        warn(f"enter a number from 1 to {len(options)}" + (" (0 to cancel)" if allow_cancel else ""))


def info(msg):
    print(msg)


def warn(msg):
    print(f"WARNING: {msg}")


def warn_bold(msg):
    """A warning that stands out (bold red when the terminal supports colours)."""
    text = f"WARNING: {msg}"
    if sys.stdout.isatty() and os.environ.get("NO_COLOR") is None:
        text = f"\x1b[1;31m{text}\x1b[0m"
    print(text)


def die(msg, code=1):
    print(f"ERROR: {msg}")
    sys.exit(code)


def group_by_vendor(names):
    g = defaultdict(list)
    for n in names:
        g[FILAMENT_BY_NAME[n][2]].append(n)
    return g


# ---------------------------------------------------------------------------
# local preset overrides: edit a built-in preset without touching the repo
# ---------------------------------------------------------------------------
# preset_overrides.json (in %LOCALAPPDATA%\auto-filament-presets, or $AFP_HOME) looks like:
#   {"Overture PETG": {"cp": {"nozzle_temperature": "235"},
#                      "printer": {"hot_plate_temp": "70"}}}
# "cp" values are merged into the Creality Print preset, "printer" values into
# the printer library entry's kvParam, every time the preset is installed.
def load_overrides():
    if not OVERRIDES_FILE.is_file():
        return {}
    try:
        data = json.load(open(OVERRIDES_FILE, encoding="utf-8"))
    except Exception as e:
        warn(f"Ignoring {OVERRIDES_FILE.name}: {e}")
        return {}
    return data if isinstance(data, dict) else {}


def save_overrides(data):
    if not data:
        if OVERRIDES_FILE.is_file():
            OVERRIDES_FILE.unlink()
        return
    OVERRIDES_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(OVERRIDES_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)


def apply_cp_overrides(name, preset):
    edits = load_overrides().get(name, {}).get("cp") or {}
    if edits:
        preset.update(edits)
        for k, v in edits.items():
            if k.endswith("_plate_temp"):  # bed temp is stored per plate type
                for pk in PLATE_KEYS:
                    preset[pk] = v
    return preset


def apply_printer_overrides(name, entry):
    edits = load_overrides().get(name, {}).get("printer") or {}
    if edits:
        entry = copy.deepcopy(entry)  # never mutate printer_entries.json's in-memory data
        entry["kvParam"].update(edits)
        for k, v in edits.items():
            if k == "filament_density":
                entry["base"]["density"] = _to_number(v)
            elif k.endswith("_plate_temp"):  # bed temp is stored per plate type
                for pk in PRINTER_BED_KEYS:
                    if pk in entry["kvParam"]:
                        entry["kvParam"][pk] = v
    return entry


def _to_number(v):
    try:
        f = float(v)
        return int(f) if f.is_integer() else f
    except (TypeError, ValueError):
        return v


# ---------------------------------------------------------------------------
# interactive preset picker: space toggles, A all, D none, E expand, C collapse
# ---------------------------------------------------------------------------
def _read_key():
    """Return a key: 'up', 'down', ' ', 'a', 'd', 'e', 'c', 'enter', ...

    Falls back to reading a line when stdin is not a terminal (piped tests).
    """
    if not sys.stdin.isatty():
        line = sys.stdin.readline()
        if line == "":  # EOF: nothing more to read, treat as cancel
            return "esc"
        line = line.rstrip("\r\n")
        if line == "":
            return "enter"
        if line.strip() == "":
            return " "  # a line containing only spaces is the toggle key
        low = line.strip().lower()
        return {"w": "up", "s": "down"}.get(low, low[:1])
    if os.name == "nt":
        import msvcrt
        ch = msvcrt.getwch()
        if ch in ("\r", "\n"):
            return "enter"
        if ch in ("\x00", "\xe0"):  # arrow / function keys come as a 2-byte code
            code = msvcrt.getwch()
            return {"H": "up", "P": "down", "K": "left", "M": "right"}.get(code, "")
        if ch == "\x1b":
            return "esc"
        return ch.lower()
    import termios, tty
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = sys.stdin.read(1)
        if ch == "\x1b":  # escape sequences: ESC [ A/B/C/D
            seq = ""
            while True:
                nxt = sys.stdin.read(1)
                seq += nxt
                if nxt.isalpha() or len(seq) > 4:
                    break
            return {"[A": "up", "[B": "down", "[C": "right", "[D": "left"}.get(seq, "esc")
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
    if ch in ("\r", "\n"):
        return "enter"
    return ch.lower()


class _Screen:
    """In-place redraw: lines are overwritten in place, no full clear (no flicker).

    Only works on a real terminal; falls back to plain printing otherwise.
    """

    def __init__(self):
        self.live = sys.stdout.isatty()
        self.prev = []

    def _fit(self, line, width):
        line = line[:max(width - 1, 1)]
        return line + " " * (width - len(line))

    def draw(self, lines, focus=None):
        try:
            size = os.get_terminal_size()
        except OSError:
            size = os.terminal_size((100, 50))
        # window the list to the terminal height so the redraw never scrolls
        maxrows = max(size.lines - 2, 8)
        if len(lines) > maxrows:
            head, body = lines[:3], lines[3:]
            keep = maxrows - len(head)
            if focus is not None:
                fi = max(focus - len(head), 0)
                start = max(0, min(fi - keep // 2, len(body) - keep))
            else:
                start = 0
            lines = head + body[start:start + keep]
        if not self.live:
            self.prev = list(lines)  # only the final frame is printed by done()
            return
        out = []
        for i, line in enumerate(lines):
            old = self.prev[i] if i < len(self.prev) else None
            if old == line:
                out.append("\x1b[1B")  # unchanged line: just move down one row
            else:
                out.append(self._fit(line, size.columns) + "\r\n")
        for _ in range(len(self.prev) - len(lines)):  # wipe lines that disappeared
            out.append(self._fit("", size.columns) + "\r\n")
        total = len(lines) + max(0, len(self.prev) - len(lines))
        # draw the block, then return the cursor to its start for the next draw
        sys.stdout.write("".join(out) + (f"\x1b[{total}A" if total else ""))
        sys.stdout.flush()
        self.prev = list(lines)

    def done(self):
        if self.live:
            if self.prev:
                sys.stdout.write(f"\x1b[{len(self.prev)}B")
            sys.stdout.write("\r\n")
            sys.stdout.flush()
        elif self.prev:
            print("\n".join(self.prev))
            print()


def _rows_to_lines(rows, cursor, selected, expanded, title):
    lines = [title, "  UP/DOWN move | SPACE toggle | E expand | C collapse | A all | D none | ENTER done | ESC cancel", ""]
    for i, (kind, label, names) in enumerate(rows):
        mark = ">" if i == cursor else " "
        if kind == "vendor":
            on = sum(1 for n in names if n in selected)
            box = "[x]" if on == len(names) else ("[~]" if on else "[ ]")
            arrow = "v" if expanded[label] else ">"
            lines.append(f"{mark} {box} {arrow} {label} ({on}/{len(names)})")
        else:
            box = "[x]" if label in selected else "[ ]"
            spec = FILAMENT_BY_NAME[label]
            lines.append(f"{mark}   {box} {label}  ({spec[1]}, {spec[5]} C nozzle / {spec[9]} C bed)")
    return lines


def pick_presets(title, selected=None, available=None):
    """Let the user pick presets. Returns a set of names.

    available limits the list (e.g. to what a printer actually has installed).
    """
    available = list(available) if available is not None else [f[0] for f in FILAMENTS]
    all_names = set(available)
    selected = set(selected) if selected is not None else set(available)
    expanded = {v: False for v in VENDORS}
    cursor = 0
    by_vendor = {v: names for v, names in group_by_vendor(available).items()}
    screen = _Screen()
    try:
        while True:
            rows = []
            for v in VENDORS:
                if v not in by_vendor:
                    continue
                rows.append(("vendor", v, by_vendor[v]))
                if expanded[v]:
                    for n in by_vendor[v]:
                        rows.append(("item", n, None))
            cursor = min(cursor, len(rows) - 1)
            screen.draw(_rows_to_lines(rows, cursor, selected, expanded, title), focus=3 + cursor)
            key = _read_key()
            kind, label, names = rows[cursor]
            if key == " ":
                if kind == "vendor":
                    if all(n in selected for n in names):
                        selected -= set(names)
                    else:
                        selected |= set(names)
                else:
                    selected.symmetric_difference_update({label})
            elif key == "a":
                selected |= all_names
            elif key == "d":
                selected.clear()
            elif key == "e":
                if kind == "vendor":
                    expanded[label] = True
            elif key == "c":
                if kind == "vendor":
                    expanded[label] = False
            elif key == "enter":
                return selected
            elif key in ("esc", "q"):
                raise Cancelled()
            elif key == "up":
                cursor = (cursor - 1) % len(rows)
            elif key == "down":
                cursor = (cursor + 1) % len(rows)
    finally:
        screen.done()


def pick_one(title, names, details=None, all_label=None):
    """Pick one preset from the same collapsible brand list as pick_presets.

    Returns the chosen preset name, or all_label when that extra entry is picked.
    """
    names = list(names)
    details = details or {}
    by_vendor = {v: ns for v, ns in group_by_vendor(names).items()}
    expanded = {v: False for v in VENDORS}
    cursor = 0
    screen = _Screen()
    try:
        while True:
            rows = []
            for v in VENDORS:
                if v not in by_vendor:
                    continue
                rows.append(("vendor", v, by_vendor[v]))
                if expanded[v]:
                    for n in by_vendor[v]:
                        rows.append(("item", n, None))
            if all_label:
                rows.append(("all", all_label, None))
            cursor = min(cursor, len(rows) - 1)
            lines = [title, "  UP/DOWN move | ENTER choose | E expand | C collapse | ESC cancel", ""]
            for i, (kind, label, ns) in enumerate(rows):
                mark = ">" if i == cursor else " "
                if kind == "vendor":
                    arrow = "v" if expanded[label] else ">"
                    lines.append(f"{mark} {arrow} {label} ({len(ns)})")
                elif kind == "all":
                    lines.append(f"{mark}   {label}")
                else:
                    d = details.get(label)
                    lines.append(f"{mark}   {label}" + (f"   ({d})" if d else ""))
            screen.draw(lines, focus=3 + cursor)
            key = _read_key()
            kind, label, ns = rows[cursor]
            if key == " ":
                if kind == "vendor":
                    expanded[label] = not expanded[label]
                else:
                    return label
            elif key == "enter":
                if kind == "vendor":
                    expanded[label] = True
                else:
                    return label
            elif key == "e":
                if kind == "vendor":
                    expanded[label] = True
            elif key == "c":
                if kind == "vendor":
                    expanded[label] = False
            elif key in ("esc", "q"):
                raise Cancelled()
            elif key == "up":
                cursor = (cursor - 1) % len(rows)
            elif key == "down":
                cursor = (cursor + 1) % len(rows)
    finally:
        screen.done()
def cp_install_roots():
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
        for cand in ["/Applications/Creality Print.app/Contents/Resources/profiles",
                     Path.home() / "Applications" / "Creality Print" / "profiles"]:
            p = Path(cand)
            if (p / "Creality.json").is_file():
                roots.append((p.parent.name, p))
    return roots


def appdata_system_dirs():
    if os.name != "nt":
        return []
    base = Path(os.environ.get("APPDATA", "")) / "Creality" / "Creality Print"
    out = []
    for d in sorted(base.glob("*")):
        sysdir = d / "system"
        if (sysdir / "Creality.json").is_file():
            out.append(sysdir)
    return out


def _as_list(value, like):
    v = str(value)
    if isinstance(like, list):
        return [v] * len(like)
    return [v]


def find_base(vendor_filament_dir, machine, material):
    candidates = []
    for p in vendor_filament_dir.glob("*.json"):
        f = p.stem
        if "@" not in f:
            continue
        stem, suffix = f.split("@", 1)
        if machine.lower() in suffix.lower():
            candidates.append(f)
    type_tokens = {
        "PLA": ["PLA"], "PETG": ["PETG"], "TPU": ["TPU 95A", "TPU"], "ABS": ["ABS"],
        "ASA": ["ASA"], "PA": ["PA"], "PC": ["PC"], "PVA": ["PVA"],
    }.get(material, [material])

    def stem_tokens(c):
        # 'Generic PLA-Silk @...' -> {'PLA-SILK'}; no substring matches (PC must not match PCTG)
        first = c.split("@")[0].strip().upper().replace("GENERIC ", "").replace("HYPER ", "")
        return set(re.split(r"[\s\-]+", first))

    for tok in type_tokens:
        for c in candidates:
            if c.lower().startswith(("generic " + tok).lower()):
                return c
    # never fall back to a different material (e.g. a PLA base for PVA):
    # prefer any profile of the right material, then give up so the caller
    # can try another machine variant that does have one.
    for tok in type_tokens:
        for c in candidates:
            if tok.upper() in stem_tokens(c):
                return c
    return None
    return None


def make_preset(name, base_stem, base_json, machines):
    _, material, vendor, density, cost, nozzle, first, lo, hi, bed, flow = FILAMENT_BY_NAME[name]
    ftype = base_json.get("filament_type")
    if isinstance(ftype, list):
        ftype = ftype[0] if ftype else material
    p = {
        "type": "filament",
        "name": name,
        "from": "system",
        "instantiation": "true",
        "inherits": base_stem,
        "filament_type": [ftype or material],
        "filament_id": base_json.get("filament_id", "GFL99"),
        "setting_id": base_json.get("setting_id", "GFSA04"),
        "compatible_printers": list(machines),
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


def register_in_vendor(vendor_json, names, remove=False):
    j = json.load(open(vendor_json, encoding="utf-8"))
    fl = j.setdefault("filament_list", [])
    existing = {e["name"]: e for e in fl}
    changed = 0
    for n in names:
        if remove:
            if n in existing:
                fl.remove(existing[n])
                changed += 1
        elif n not in existing:
            fl.append({"name": n, "sub_path": "filament/" + n + ".json"})
            changed += 1
    if changed:
        shutil.copy2(vendor_json, str(vendor_json) + ".bak-presets")
        with open(vendor_json, "w", encoding="utf-8") as f:
            json.dump(j, f, indent=4)
    return changed, len(fl)


def _cp_running():
    """PIDs of a running Creality Print process (Windows)."""
    if os.name != "nt":
        return []
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq CrealityPrint.exe", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, timeout=20).stdout
    except Exception:
        return []
    pids = []
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split(",")]
        if len(parts) >= 2 and parts[0].lower() == "crealityprint.exe" and parts[1].isdigit():
            pids.append(int(parts[1]))
    return pids


def ensure_cp_closed(args=None):
    """Close Creality Print before we touch its files, so it can't overwrite our edits on save.

    Returns False if the user backed out.
    """
    pids = _cp_running()
    if not pids:
        return True
    warn_bold("Creality Print is running.")
    warn_bold("Save any open project first - unsaved changes will be lost if it is closed.")
    if args is not None and getattr(args, "yes", False):
        close = True
    else:
        close = ask_yes("Close Creality Print now?", True)
    if not close:
        info("Cancelled - close Creality Print yourself and try again.")
        return False
    for pid in pids:
        # a GUI app ignores a polite close request, so force it
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
    for _ in range(20):
        if not _cp_running():
            info("Creality Print closed.")
            return True
        time.sleep(0.5)
    warn_bold("Creality Print did not close - close it yourself and try again.")
    return False


def install_cp(args, machine=None, dry_run=False, remove=False, presets=None):
    if not dry_run and not ensure_cp_closed(args):
        return False
    roots = cp_install_roots()
    if not roots:
        warn("No Creality Print install found (looked for resources/profiles/Creality.json).")
        return False
    global _CP_PROFILES, _LAST_MACHINE
    if len(roots) > 1 and not args.yes:
        if _CP_PROFILES and any(r[0] == _CP_PROFILES[0] for r in roots):
            roots = [_CP_PROFILES]  # already asked earlier in this run
        else:
            idx = choose("Which Creality Print install?", [r[0] for r in roots], allow_cancel=True)
            roots = [roots[idx]]
            _CP_PROFILES = roots[0]
    label, profiles = roots[0]
    info(f"Using {label}: {profiles}")
    vf = profiles / "Creality" / "filament"
    if not vf.is_dir():
        warn(f"{vf} not found - is this a Creality Print install?")
        return False

    machines = []
    cj = json.load(open(profiles / "Creality.json", encoding="utf-8"))
    for m in cj.get("machine_list", []):
        nm = m.get("name") if isinstance(m, dict) else m
        if nm:
            machines.append(nm)
    if not machine:
        if args.yes:
            machine = ["Creality K3"] if "Creality K3" in machines else ([machines[0]] if machines else ["Creality K3"])
        elif _LAST_MACHINE:
            machine = _LAST_MACHINE  # already asked earlier in this run
            info(f"Using the printer model from before: {', '.join(machine)}")
        else:
            machine = choose_machine(machines, version=label.replace("Creality Print ", "").strip())
            _LAST_MACHINE = machine
    elif isinstance(machine, str):
        machine = [m.strip() for m in machine.split(",") if m.strip()]
    # a model covers every nozzle variant it has (selecting K2 Plus applies to 0.2/0.4/0.6/0.8)
    compat = [m for m in machines if any(m == model or m.startswith(model + " 0.") for model in machine)]
    if not compat:
        compat = list(machine)
    info(f"Target machine{'s' if len(machine) > 1 else ''}: {', '.join(machine)}"
         + (f" (all nozzles: {', '.join(compat)})" if len(compat) > len(machine) else ""))

    if presets:
        wanted = set(presets)
    elif args.presets:
        wanted = set(args.presets.split(","))
    elif args.yes:
        wanted = {f[0] for f in FILAMENTS}
    else:
        title = "Remove presets" if remove else "Select presets to install"
        wanted = pick_presets(title, selected=None if not remove else set())

    if remove:
        removed = []
        for n in sorted(wanted):
            p = vf / (n + ".json")
            if p.is_file():
                if not dry_run:
                    p.unlink()
                removed.append(n)
        if dry_run:
            info(f"[dry-run] would remove {len(removed)} presets: {sorted(removed)}")
            return True
        changed, total = register_in_vendor(profiles / "Creality.json", wanted, remove=True)
        for sysdir in appdata_system_dirs():
            for n in wanted:
                p = sysdir / "Creality" / "filament" / (n + ".json")
                if p.is_file():
                    p.unlink()
            register_in_vendor(sysdir / "Creality.json", wanted, remove=True)
        info(f"Removed {len(removed)} preset files; unregistered {changed} entries (total {total}).")
        info("Restart Creality Print to apply.")
        return True

    written, skipped = [], []
    for name in [f[0] for f in FILAMENTS if f[0] in wanted]:
        material = FILAMENT_BY_NAME[name][1]
        base_stem = None
        for model in machine:  # first the chosen models, then any of their nozzle variants
            base_stem = find_base(vf, model, material)
            if base_stem:
                break
        if not base_stem:
            for variant in compat:
                base_stem = find_base(vf, variant, material)
                if base_stem:
                    break
        if not base_stem:
            skipped.append((name, "no matching base profile"))
            continue
        base_json = json.load(open(vf / (base_stem + ".json"), encoding="utf-8"))
        preset = make_preset(name, base_stem, base_json, compat)
        preset = apply_cp_overrides(name, preset)
        if not dry_run:
            try:
                with open(vf / (name + ".json"), "w", encoding="utf-8") as fh:
                    json.dump(preset, fh, indent=4)
            except PermissionError:
                die(f"Permission denied writing to {vf}.\n"
                    "On Windows, run PowerShell as Administrator and try again.")
        written.append(name)

    if dry_run:
        info(f"[dry-run] would write {len(written)} presets: {written}; skipped: {skipped}")
        return True

    added, total = register_in_vendor(profiles / "Creality.json", written)
    info(f"Wrote {len(written)} preset files; registered {added} new entries in Creality.json (total {total}).")
    if skipped:
        warn(f"Skipped: {skipped}")
    for sysdir in appdata_system_dirs():
        dst = sysdir / "Creality" / "filament"
        if not dst.is_dir():
            continue
        for n in written:
            shutil.copy2(vf / (n + ".json"), dst / (n + ".json"))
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
    def __init__(self, host, password, user="root", port=22, timeout=15):
        paramiko = get_paramiko()
        if paramiko is None:
            die("paramiko is required.")
        self.host = host
        self.cli = paramiko.SSHClient()
        self.cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            self.cli.connect(host, port=port, username=user, password=password, timeout=timeout)
        except paramiko.AuthenticationException:
            die(f"Authentication failed for root@{host}.\n"
                "  - the root password is wrong (fix it with 'Forget a saved printer' and reconnect)\n"
                "  - root SSH is not enabled yet (menu option 3 explains how)")
        except paramiko.SSHException as e:
            if "not found in" in str(e) or "known_hosts" in str(e):
                die(f"SSH host key changed for {host}. If the printer was reset or replaced, "
                    f"remove the old key from ~/.ssh/known_hosts and retry.")
            raise
        except OSError as e:
            die(f"Cannot reach {host}:{port} ({e.strerror or e}). "
                "Check that the printer is on and the IP address is correct.")
        self.password = password
        self.label = self.detect_label()

    def run(self, cmd, timeout=120):
        i, o, e = self.cli.exec_command(cmd, timeout=timeout)
        out = o.read().decode("utf-8", "replace")
        err = e.read().decode("utf-8", "replace")
        return o.channel.recv_exit_status(), (out + err).rstrip()

    def detect_label(self):
        """Ask the printer itself what it is. Never trusted from an argument."""
        rc, out = self.run("hostname; cat /mnt/UDISK/creality/userdata/config/system_version.json 2>/dev/null", timeout=30)
        hw = ""
        hostname = out.splitlines()[0] if out else ""
        try:
            start = out.index("{")
            j = json.loads(out[start:out.rindex("}") + 1])
            hw = j.get("hw_version", "")
        except Exception:
            pass
        m = re.search(r"F\d{3}", hw) or re.search(r"F\d{3}", hostname)
        model = MODEL_NAMES.get(m.group(0), "") if m else ""
        if not model:  # hostnames look like K2Plus-xxxx, K2Pro-xxxx, K2-xxxx, K3-xxxx
            h = hostname.lower()
            for prefix, name in (("k2plus", "K2 Plus"), ("k2pro", "K2 Pro"), ("k2se", "K2 SE"),
                                 ("k2", "K2"), ("k3", "K3"), ("k1max", "K1 Max"), ("k1", "K1")):
                if h.startswith(prefix):
                    model = name
                    break
        if not model and "-" in hostname:
            model = hostname.split("-")[0]
        return model or hostname or self.host

    def print_state(self):
        """Current print state from Moonraker ('printing', 'paused', 'standby', ...) or '' if unknown."""
        rc, out = self.run(
            "python3 -c \"import json,urllib.request as u;"
            "print(json.load(u.urlopen('http://localhost:7125/printer/objects/query?print_stats',timeout=5))"
            "['result']['status']['print_stats']['state'])\" 2>/dev/null", timeout=30)
        state = out.strip().lower() if rc == 0 else ""
        if state in ("printing", "paused"):
            return state
        return ""

    def confirm_idle(self):
        """Refuse-by-default check: installing/removing presets reboots the printer."""
        state = self.print_state()
        if not state:
            return True
        filename = ""
        rc, out = self.run(
            "python3 -c \"import json,urllib.request as u;"
            "print(json.load(u.urlopen('http://localhost:7125/printer/objects/query?print_stats',timeout=5))"
            "['result']['status']['print_stats']['filename'])\" 2>/dev/null", timeout=30)
        if rc == 0 and out.strip():
            filename = f" ({out.strip()})"
        warn(f"{self.label} is {state.upper()}{filename}!")
        warn("Installing or removing presets REBOOTS the printer, which will kill that print.")
        return ask_yes("Continue anyway? The print will be lost", False)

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
        rc, out = self.run(f"cp {DB_PATH} {DB_PATH}.bak-presetsync-{ts}")
        rc2, _ = self.run(f"test -s {DB_PATH}.bak-presetsync-{ts} && echo ok")
        if rc2 != 0:
            die(f"{self.label}: backup failed, refusing to write")
        info(f"{self.label}: backed up to {DB_PATH}.bak-presetsync-{ts}")
        i, o, e = self.cli.exec_command("cat > /tmp/mdb.new", timeout=180)
        o.channel.sendall(text.encode("utf-8"))
        o.channel.shutdown_write()
        rc, out = self.run("python3 -c \"import json;d=json.load(open('/tmp/mdb.new'));print('valid, count =', d['result']['count'])\"")
        info(f"{self.label}: validate -> {out}")
        if rc != 0:
            die(f"{self.label}: generated database is not valid JSON, aborting")
        rc, out = self.run(f"mv /tmp/mdb.new {DB_PATH} && chmod 644 {DB_PATH} && echo installed")
        info(f"{self.label}: {out}")
        self.run("sync", timeout=30)
        # Always reboot after writing: restarting the app stack over SSH is not safe
        # (/etc/init.d/app runs kill_server.sh, which also kills wifi-server -
        # the printer drops off the network and needs a power cycle, seen on a K3),
        # and a partial restart can leave services (CFS, nozzles) half-started.
        # A reboot comes back with everything started in order on every model.
        self.reboot()
        return True

    def reboot(self, wait=True):
        info(f"{self.label}: rebooting so the new profiles show up ...")
        try:
            self.cli.exec_command("reboot", timeout=10)
        except Exception:
            pass
        self.cli.close()
        if not wait:
            return
        time.sleep(25)
        for _ in range(24):
            try:
                s = socket.create_connection((self.host, 22), timeout=5)
                s.close()
                info(f"{self.label}: back online.")
                return
            except OSError:
                time.sleep(10)
        warn(f"{self.label}: did not come back within ~5 minutes; check the printer.")

    def close(self):
        self.cli.close()


def config_path():
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA", "")) / "auto-filament-presets"
    else:
        base = Path.home() / ".config" / "auto-filament-presets"
    return base / "printers.json"


def load_saved_printers():
    p = config_path()
    if not p.is_file():
        return []
    try:
        data = json.load(open(p, encoding="utf-8"))
    except Exception:
        warn(f"could not read {p}; ignoring saved printers")
        return []
    return [d for d in data.get("printers", []) if d.get("host") and d.get("password")]


def save_printer(host, password, label=""):
    saved = [d for d in load_saved_printers() if d["host"] != host]
    saved.append({"host": host, "password": password, "label": label})
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump({"printers": saved}, f, indent=2)
    try:  # the file holds a root password: keep it private to the user
        if os.name != "nt":
            os.chmod(p, 0o600)
        else:
            subprocess.run(["icacls", str(p), "/inheritance:r",
                            "/grant:r", f"{os.environ.get('USERNAME')}:F"],
                           capture_output=True)
    except Exception:
        pass
    info(f"Saved {host} to {p} (kept for next time).")


def forget_printer(host):
    saved = [d for d in load_saved_printers() if d["host"] != host]
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump({"printers": saved}, f, indent=2)
    info(f"Forgot {host}.")


def connect_with_retry(host, pw, saved=None):
    """Connect, and if the password is rejected, let the user fix and re-save it."""
    while True:
        try:
            return Printer(host, pw)
        except SystemExit as e:  # Printer dies with a readable reason
            reason = str(e.code or "")
            if reason == "1":
                # die() exits with code 1 after printing its own ERROR line;
                # that is the wrong-password / unreachable cases from Printer.
                reason = ""
                if not ask_yes(f"Retry connecting to {host}?", True):
                    raise
            else:
                print(f"\n{reason}\n")
            if "Cannot reach" in reason:
                new_host = ask("Printer IP address (blank to give up)", host, allow_cancel=True)
                if not new_host:
                    raise
                host = new_host
            pw = ask_password(f"Root password for {host} (blank to give up)", allow_cancel=True)
            if not pw:
                raise
            if saved is not None and ask_yes(f"Update the saved password for {host}?", True):
                save_printer(host, pw)


def prompt_connection(args=None):
    """Connect to a printer.

    Saved printers are offered as choices (IP + password were stored the first
    time). --host / --password skip the prompts entirely (for scripting).
    The printer picked earlier in this run is reused without asking again.
    """
    global _LAST_HOST, _LAST_PW
    host = getattr(args, "host", None) or _LAST_HOST or ""
    pw = getattr(args, "password", None) or (_LAST_PW if _LAST_HOST else "") or ""
    saved = load_saved_printers()
    if not host:
        options = [f"{d.get('label') or 'printer'} at {d['host']}" for d in saved]
        options.append("A new printer (enter IP and password)")
        idx = choose("Which printer?", options, allow_cancel=True)
        if idx < len(saved):
            host, pw = saved[idx]["host"], saved[idx]["password"]
            if not pw:
                pw = ask_password(f"Root password for {host}", allow_cancel=True)
        else:
            host = ""
            while not host:
                host = ask("Printer IP address")
            pw = ""
            while not pw:
                pw = ask_password("Root password")
            if ask_yes(f"Remember {host} so you don't have to type this next time?", True):
                save_printer(host, pw)
    if not pw:
        pw = ask_password("Root password")
    _LAST_HOST, _LAST_PW = host, pw
    info(f"Connecting to {host} ...")
    printer = connect_with_retry(host, pw, saved=saved)
    _LAST_HOST, _LAST_PW = printer.host, pw
    for d in load_saved_printers():  # refresh the label with the model the printer reports
        if d["host"] == printer.host and d.get("label") != printer.label:
            save_printer(printer.host, d["password"], printer.label)
    return printer


def forget_saved_printer():
    saved = load_saved_printers()
    if not saved:
        info("No saved printers.")
        return
    idx = choose("Which saved printer should be forgotten?",
                 [f"{d.get('label') or 'printer'} at {d['host']}" for d in saved], allow_cancel=True)
    forget_printer(saved[idx]["host"])


def user_machines(version=None):
    """Machine models the user selected in Creality Print's printer dialog.

    The printer selection is stored in <version>\\Creality.conf under "models"
    (a list of model names with their nozzle diameters), so one model covers
    all its nozzles. version limits the scan to one install (e.g. '7.3').
    """
    if os.name != "nt":
        return []
    base = Path(os.environ.get("APPDATA", "")) / "Creality" / "Creality Print"
    names = []
    if version:  # '8.0 Beta' -> folder '8.0'
        m = re.match(r"\d+(?:\.\d+)*", version)
        version = m.group(0) if m else version
    for d in sorted(base.glob(f"{version}*" if version else "*")):
        conf = d / "Creality.conf"
        try:
            text = conf.read_text(encoding="utf-8", errors="replace")
            data = json.loads(text[:text.rindex("}") + 1])  # trailing comments after the JSON
            for m in data.get("models", []):
                n = m.get("model") if isinstance(m, dict) else None
                if n:
                    names.append(n)
        except Exception:
            pass
    return names


def printer_model_name(printer_name):
    """'Creality K2 Plus 0.4 nozzle' -> 'K2 Plus' (for matching against user presets)."""
    n = printer_name.replace("Creality ", "").replace("Default ", "")
    return n.split(" 0.")[0]


def user_has_model(model, user_names):
    for n in user_names:
        if printer_model_name(n) == model:
            return True
    return False


def is_tested(machine):
    return any(machine == t or machine.startswith(t + " ") for t in TESTED_MACHINES)


def machine_label(machine):
    return machine if is_tested(machine) else machine + "  (untested)"


def list_machines(machines):
    """Order machine names: known families first (0.4 nozzle first), then the rest."""
    def family_key(m):
        for i, fam in enumerate(MACHINE_FAMILIES):
            if m == fam or m.startswith(fam + " "):
                nozzle = "0.4" in m
                return (i, 0 if m == fam else 1, 0 if nozzle else 1, m)
        return (len(MACHINE_FAMILIES), 0, 0, m)
    return sorted(machines, key=family_key)


def choose_machine(machines, version=None):
    """Pick printer models. Nozzle variants are never offered: one model covers all its nozzles.

    Returns a list of model names; 0 at the 'your printers' prompt means all of them.
    """
    models = list(dict.fromkeys(re.sub(r" 0\.\d nozzle$", "", m) for m in machines))
    user_names = user_machines(version)
    yours = [m for m in models if any(printer_model_name(n) == m.replace("Creality ", "") for n in user_names)]
    if yours:  # one entry per model (sync_data can repeat entries)
        ordered_yours = list(dict.fromkeys(list_machines(yours)))
        print("\nYour printers (set up in Creality Print):")
        for i, m in enumerate(ordered_yours, 1):
            print(f"  {i}) {machine_label(m)}")
        v = ask("Which printer model should the presets target (number, 0 for all of these, or 'list' for every printer)", "1")
        if v.isdigit() and 1 <= int(v) <= len(ordered_yours):
            return [ordered_yours[int(v) - 1]]
        if v.isdigit() and int(v) == 0:
            return ordered_yours
    ordered = list_machines(models)
    shown = ordered[:30]
    print("\nWhich printer model should the presets target?")
    for i, m in enumerate(shown, 1):
        print(f"  {i}) {machine_label(m)}")
    print(f"  {len(shown) + 1}) Show all {len(models)} printers")
    print("  0) Cancel / back")
    v = ask("Choice", "1")
    if v == "0":
        raise Cancelled()
    if v.isdigit() and int(v) == len(shown) + 1:
        print("\nAll machines:")
        for i, m in enumerate(ordered, 1):
            print(f"  {i}) {machine_label(m)}")
        print("  0) Cancel / back")
        v = ask("Choice", "1")
        if v == "0":
            raise Cancelled()
        if v.isdigit() and 1 <= int(v) <= len(ordered):
            return [ordered[int(v) - 1]]
        return [ordered[0]]
    if v.isdigit() and 1 <= int(v) <= len(shown):
        return [shown[int(v) - 1]]
    return [shown[0]]


def target_profile(db):
    """The printer identity most of the entries already use, to retarget new ones to."""
    c = Counter((x.get("printerIntName"), x.get("printerName"), tuple(x.get("nozzleDiameter") or []))
                for x in db["result"]["list"])
    return c.most_common(1)[0][0] if c else ("", "", [])


def _inherits_material(inh):
    """The material token of an inherits string ('Generic PLA @...' -> 'PLA')."""
    if not inh:
        return ""
    first = inh.split("@")[0].strip().lower()
    first = first.replace("generic ", "").replace("fdm_filament_", "")
    return first.split()[0] if first.split() else ""


def retarget(entry, profile, target_inherits, material=None):
    e = copy.deepcopy(entry)
    e["printerIntName"], e["printerName"] = profile[0], profile[1]
    if profile[2]:
        e["nozzleDiameter"] = list(profile[2])
    kv = e.setdefault("kvParam", {})
    inh = kv.get("inherits")
    if inh and target_inherits:
        prefix = inh.split("@")[0]
        best = None
        if inh in target_inherits:
            best = inh
        else:
            for cand in target_inherits:
                if cand.split("@")[0] == prefix:
                    best = cand
                    break
        if best and material:
            # never keep a base of a different material (e.g. a PLA entry on fdm_filament_abs)
            want = material.lower().replace("+", "")
            got = _inherits_material(best).replace("+", "")
            if got and got != want and not got.startswith(want) and not want.startswith(got):
                for cand in sorted(target_inherits):
                    if _inherits_material(cand).startswith(want) and "@" in cand:
                        best = cand
                        break
        if best:
            kv["inherits"] = best
    return e


def _unique_ids(lst, changed):
    """Give every entry a distinct base.id (firmware keys materials by id).

    Entries in `changed` (just added/updated) keep their id if it is free;
    otherwise they get a stable 'U' + 4 hex digits hashed from their name.
    Pre-existing entries are never rewritten.
    """
    seen = set()
    for x in lst:
        if x not in changed:
            i = x["base"].get("id")
            if i:
                seen.add(i)
    fixed = []
    for x in lst:
        if x not in changed:
            continue
        base = x["base"]
        old = base.get("id")
        if old and old not in seen:
            seen.add(old)
            continue
        name = base.get("name") or ""
        n = 0
        while True:
            h = hashlib.sha1(f"{name}#{n}".encode("utf-8")).hexdigest()[:4].upper()
            new = "U" + h
            if new not in seen:
                break
            n += 1
        base["id"] = new
        seen.add(new)
        fixed.append((name, old, new))
    return fixed


def merge_entries(db, incoming, profile, replace=False):
    lst = db["result"]["list"]
    names = {x["base"].get("name"): x for x in lst}
    inherits = {x["kvParam"].get("inherits") for x in lst if x["kvParam"].get("inherits")}
    added, skipped, updated = [], [], []
    for e in incoming:
        n = e["base"].get("name")
        if not n:
            skipped.append("<noname>")
            continue
        material = e["kvParam"].get("filament_type") or e["base"].get("material") or ""
        if isinstance(material, list):
            material = material[0] if material else ""
        if n in names:
            if replace:  # explicit install (e.g. after editing): update the existing entry
                new = retarget(e, profile, inherits, material)
                old = names[n]
                idx = lst.index(old)
                lst[idx] = new
                names[n] = new
                updated.append(n)
            else:
                skipped.append(n)
            continue
        lst.append(retarget(e, profile, inherits, material))
        names[n] = lst[-1]
        added.append(n)
    changed = [x for x in lst if x["base"].get("name") in set(added) | set(updated)]
    fixed = _unique_ids(lst, changed)
    for name, old, new in fixed:
        info(f"  id {name}: {old} -> {new} (was already taken)")
    db["result"]["count"] = len(lst)
    return added, skipped, updated


def install_to_printer(args, dry_run=False, presets=None):
    p = prompt_connection(args)
    try:
        info(f"Connected: {p.label} ({p.host})")
        if not dry_run and not p.confirm_idle():
            info("Cancelled.")
            return False
        db = p.read_db()
        info(f"{p.label}: {len(db['result']['list'])} material entries")
        entries = json.load(open(ENTRIES_FILE, encoding="utf-8"))
        entries = [apply_printer_overrides(e["base"].get("name"), e) for e in entries]
        if presets:
            wanted = set(presets)
            entries = [e for e in entries if e["base"].get("name") in wanted]
        elif args.presets:
            wanted = set(args.presets.split(","))
            entries = [e for e in entries if e["base"].get("name") in wanted]
        elif not args.yes:
            present = {x["base"].get("name") for x in db["result"]["list"]}
            title = "Select presets to install on the printer"
            picked = pick_presets(title)
            entries = [e for e in entries if e["base"].get("name") in picked]
        profile = target_profile(db)
        # an explicit, single-preset install is a deliberate update: replace existing entries
        replace = bool(presets or args.presets)
        added, skipped, updated = merge_entries(db, entries, profile, replace=replace)
        info(f"To add: {len(added)} | updated: {len(updated)} | already present: {len(skipped)}")
        for a in added:
            info(f"  + {a}")
        for u in updated:
            info(f"  ~ {u} (updated)")
        if not added and not updated:
            info("Nothing to do.")
            return True
        if not args.yes and not dry_run and not ask_yes("Write these entries to the printer?", True):
            info("Cancelled.")
            return False
        return p.write_db(db, dry_run=dry_run)
    finally:
        p.close()


def remove_from_printer(args, dry_run=False):
    p = prompt_connection(args)
    try:
        info(f"Connected: {p.label} ({p.host})")
        if not dry_run and not p.confirm_idle():
            info("Cancelled.")
            return False
        db = p.read_db()
        lst = db["result"]["list"]
        info(f"{p.label}: {len(lst)} material entries")
        present = sorted({x["base"].get("name") for x in lst if x["base"].get("name") in FILAMENT_BY_NAME})
        if not present:
            info("None of the bundled presets are on this printer.")
            return True
        if args.presets:
            wanted = set(args.presets.split(","))
        elif args.yes:
            wanted = set(present)
        else:
            wanted = pick_presets("Select presets to remove from the printer", selected=set(), available=present)
        if not wanted:
            info("Nothing selected.")
            return True
        keep = [x for x in lst if x["base"].get("name") not in wanted]
        removed = len(lst) - len(keep)
        info(f"To remove: {removed} entries ({', '.join(sorted(wanted))})")
        if not removed:
            info("Nothing to do.")
            return True
        if not args.yes and not dry_run and not ask_yes("Remove these entries from the printer?", True):
            info("Cancelled.")
            return False
        db["result"]["list"] = keep
        db["result"]["count"] = len(keep)
        return p.write_db(db, dry_run=dry_run)
    finally:
        p.close()


def remove_presets(args, dry_run=False):
    where = choose("Remove from where?", ["Creality Print", "Printer (K3/K2 via SSH)"], allow_cancel=True)
    if where == 0:
        return install_cp(args, machine=args.machine, dry_run=dry_run, remove=True)
    return remove_from_printer(args, dry_run=dry_run)


def reboot_printer(args):
    p = prompt_connection(args)
    info(f"Connected: {p.label} ({p.host})")
    if not p.confirm_idle():
        info("Cancelled.")
        p.close()
        return False
    if not args.yes and not ask_yes(f"Reboot {p.label} now?", True):
        info("Cancelled.")
        p.close()
        return False
    p.reboot()
    return True


# ---------------------------------------------------------------------------
# edit a preset (advanced): local overrides for CP and/or the printer library
# ---------------------------------------------------------------------------
# shorthand names -> real keys, per target
FIELD_ALIASES = {
    "cp": {
        "nozzle_temperature": "nozzle_temperature", "nozzle": "nozzle_temperature", "temp": "nozzle_temperature",
        "first_layer_temperature": "nozzle_temperature_initial_layer",
        "hot_plate_temp": "hot_plate_temp", "bed": "hot_plate_temp", "bed_temperature": "hot_plate_temp",
        "nozzle_temperature_range_low": "nozzle_temperature_range_low", "min": "nozzle_temperature_range_low",
        "nozzle_temperature_range_high": "nozzle_temperature_range_high", "max": "nozzle_temperature_range_high",
        "filament_max_volumetric_speed": "filament_max_volumetric_speed", "flow": "filament_max_volumetric_speed",
        "filament_flow_ratio": "filament_flow_ratio", "flow_ratio": "filament_flow_ratio",
        "filament_retraction_length": "filament_retraction_length", "retraction": "filament_retraction_length",
        "filament_retraction_speed": "filament_retraction_speed", "retraction_speed": "filament_retraction_speed",
        "filament_density": "filament_density", "density": "filament_density",
        "filament_cost": "filament_cost", "cost": "filament_cost",
    },
    "printer": {
        "nozzle_temperature": "nozzle_temperature", "nozzle": "nozzle_temperature", "temp": "nozzle_temperature",
        "first_layer_temperature": "nozzle_temperature_initial_layer",
        "hot_plate_temp": "hot_plate_temp", "bed": "hot_plate_temp", "bed_temperature": "hot_plate_temp",
        "nozzle_temperature_range_low": "nozzle_temperature_range_low", "min": "nozzle_temperature_range_low",
        "nozzle_temperature_range_high": "nozzle_temperature_range_high", "max": "nozzle_temperature_range_high",
        "filament_max_volumetric_speed": "filament_max_volumetric_speed", "flow": "filament_max_volumetric_speed",
        "filament_flow_ratio": "filament_flow_ratio", "flow_ratio": "filament_flow_ratio",
        "filament_retraction_length": "filament_retraction_length", "retraction": "filament_retraction_length",
        "filament_retraction_speed": "filament_retraction_speed", "retraction_speed": "filament_retraction_speed",
        "filament_density": "filament_density", "density": "filament_density",
        "pressure_advance": "pressure_advance", "pa": "pressure_advance",
    },
}
# keys that exist in the printer entry twice: the "hot_plate_temp" family is
# stored per plate type, so a bed edit updates every plate temperature key.
PRINTER_BED_KEYS = ("hot_plate_temp", "textured_plate_temp", "cool_plate_temp", "eng_plate_temp",
                    "epoxy_resin_plate_temp", "customized_plate_temp")


BOOL_KEYS = {
    "filament_soluble", "filament_is_support", "enable_pressure_advance",
    "activate_chamber_temp_control", "activate_air_filtration", "activate_chamber_layer",
    "slow_down_for_layer_cooling", "material_flow_dependent_temperature",
}


def _is_bool_key(k):
    return k in BOOL_KEYS or k.startswith(("activate_", "enable_"))


def _show(v):
    """Display form of a profile value."""
    if isinstance(v, list):
        v = v[0] if len(set(map(str, v))) <= 1 else "[" + ", ".join(map(str, v)) + "]"
    return v


def _current_value(name, target, key):
    """The value the preset currently has (resolved or override), for display."""
    if target == "printer":
        e = next((x for x in json.load(open(ENTRIES_FILE, encoding="utf-8"))
                  if x["base"].get("name") == name), None)
        if not e:
            return ""
        e = apply_printer_overrides(name, e)
        if key == "filament_density":
            return e["base"].get("density", "")
        return _show(e["kvParam"].get(key, ""))
    resolved = _cp_resolved(name)
    if key in resolved:
        return _show(resolved[key])
    if key == "filament_density":
        return FILAMENT_BY_NAME[name][3]
    return ""


def _find_cp_profiles():
    """The Creality Print profiles dir (asks if several are installed, once per run)."""
    global _CP_PROFILES
    if _CP_PROFILES:
        return _CP_PROFILES
    roots = cp_install_roots()
    if not roots:
        warn("No Creality Print install found (looked for resources/profiles/Creality.json).")
        return None, None
    if len(roots) > 1 and not sys.stdin.isatty():
        roots = roots[:1]
    elif len(roots) > 1:
        idx = choose("Which Creality Print install?", [r[0] for r in roots], allow_cancel=True)
        roots = [roots[idx]]
    _CP_PROFILES = roots[0]
    return _CP_PROFILES


_CP_PROFILES = None
_LAST_MACHINE = None
_LAST_HOST = None
_LAST_PW = None


def _cp_profile_index(profiles):
    """{profile name: path} for every profile Creality Print ships (cached)."""
    global _CP_INDEX
    if _CP_INDEX is None:
        _CP_INDEX = {}
        for q in profiles.rglob("*.json"):
            _CP_INDEX.setdefault(q.stem, q)
    return _CP_INDEX


_CP_INDEX = None


def _cp_base_for(name, profiles):
    """The base profile a preset would inherit from, or (None, None)."""
    vf = profiles / "Creality" / "filament"
    if not vf.is_dir():
        return None, None
    material = FILAMENT_BY_NAME[name][1]
    machines = []
    cj = json.load(open(profiles / "Creality.json", encoding="utf-8"))
    for m in cj.get("machine_list", []):
        nm = m.get("name") if isinstance(m, dict) else m
        if nm:
            machines.append(nm)
    for machine in [m for m in machines if m.startswith("Creality K3")] or machines:
        stem = find_base(vf, machine, material)
        if stem:
            return vf, stem
    return vf, None


def _cp_preset_for(name):
    """What the Creality Print preset for this preset name would contain."""
    global _CP_PRESET_CACHE
    if name in _CP_PRESET_CACHE:
        return _CP_PRESET_CACHE[name]
    p = None
    try:
        _, profiles = _find_cp_profiles()
        if profiles:
            vf, stem = _cp_base_for(name, profiles)
            if stem:
                base_json = json.load(open(vf / (stem + ".json"), encoding="utf-8"))
                machines = []
                cj = json.load(open(profiles / "Creality.json", encoding="utf-8"))
                for m in cj.get("machine_list", []):
                    nm = m.get("name") if isinstance(m, dict) else m
                    if nm:
                        machines.append(nm)
                k3 = [m for m in machines if m.startswith("Creality K3")] or machines
                p = make_preset(name, stem, base_json, k3)
                p = apply_cp_overrides(name, p)
            elif (vf / (name + ".json")).is_file():
                # no base profile found: fall back to the preset already installed
                p = json.load(open(vf / (name + ".json"), encoding="utf-8"))
    except Exception:
        p = None
    _CP_PRESET_CACHE[name] = p
    return p


_CP_PRESET_CACHE = {}


def _cp_resolved(name):
    """The preset's settings with the whole inherits chain merged in."""
    global _CP_RESOLVED
    if name in _CP_RESOLVED:
        return _CP_RESOLVED[name]
    merged = {}
    try:
        _, profiles = _find_cp_profiles()
        if profiles:
            idx = _cp_profile_index(profiles)
            vf = profiles / "Creality" / "filament"
            start = None
            if (vf / (name + ".json")).is_file():
                start = json.load(open(vf / (name + ".json"), encoding="utf-8"))
            else:
                start = _cp_preset_for(name)
            chain, cur, seen = [], start, set()
            while isinstance(cur, dict):
                chain.append(cur)
                parent = cur.get("inherits")
                if not parent or parent in seen or parent not in idx:
                    break
                seen.add(parent)
                cur = json.load(open(idx[parent], encoding="utf-8"))
            for d in reversed(chain):  # parents first, the preset itself last
                for k, v in d.items():
                    if k not in ("inherits", "name", "type", "from", "instantiation"):
                        merged[k] = v
    except Exception:
        merged = {}
    _CP_RESOLVED[name] = merged
    return merged


_CP_RESOLVED = {}


def _cp_known_keys(profiles):
    """Every key any Creality Print filament profile uses (the full settings page)."""
    global _CP_KNOWN_CACHE
    if _CP_KNOWN_CACHE is not None:
        return _CP_KNOWN_CACHE
    keys = set()
    vf = profiles / "Creality" / "filament"
    for p in vf.glob("*.json"):
        try:
            keys.update(json.load(open(p, encoding="utf-8")))
        except Exception:
            continue
    _CP_KNOWN_CACHE = sorted(keys)
    return _CP_KNOWN_CACHE


_CP_KNOWN_CACHE = None


def _editable_values(name, target):
    """[(key, current value, is override)] of everything editable, sorted by key."""
    values = {}

    def add(k):
        if k in values:
            return
        v = _current_value(name, target, k)
        if _is_bool_key(k) and str(v) in ("0", "1"):
            v = "True" if str(v) == "1" else "False"
        values[k] = (v if v not in ("", None) else "(not set)", False)

    keys = set(FIELD_ALIASES[target].values())
    keys |= set(PRINTER_BED_KEYS if target == "printer" else PLATE_KEYS)
    if target == "printer":
        e = next((x for x in json.load(open(ENTRIES_FILE, encoding="utf-8"))
                  if x["base"].get("name") == name), None)
        keys |= set((e or {}).get("kvParam", {}))
    else:
        _, profiles = _find_cp_profiles()
        keys |= set(_cp_resolved(name))
        keys |= set(_cp_known_keys(profiles) if profiles else [])
    skip = ("type", "name", "from", "instantiation", "inherits", "compatible_printers",
            "filament_settings_id", "setting_id", "filament_id", "filament_nozzle_variant",
            "filament_extruder_variant", "filament_notes", "filament_end_gcode", "filament_start_gcode")
    for k in sorted(keys):
        if k not in skip:
            add(k)
    overrides = load_overrides().get(name, {}).get(target) or {}
    for k, v in overrides.items():
        values[k] = (v, True)
    return [(k, *values[k]) for k in sorted(values)]


def _edit_value(name, target, key):
    """Prompt for a single value (non-terminal fallback). Returns it or None."""
    cur = _current_value(name, target, key)
    hint = " (true/false)" if _is_bool_key(key) else ""
    while True:
        v = ask(f"{key}" + (f" (now {cur})" if cur not in ("", None) else "") + hint + " = new value",
                "", allow_cancel=True)
        if not v:
            return None
        v = v.strip()
        if not v:
            continue
        if _is_bool_key(key):
            low = v.lower()
            if low in ("true", "t", "yes", "y", "1"):
                return "1"
            if low in ("false", "f", "no", "n", "0"):
                return "0"
            warn("use true or false")
            continue
        return v


def _edit_fields(name, target):
    """Walk the preset's values in the terminal and edit them in place.

    Same keys as the preset picker: UP/DOWN move, ENTER edit, ESC done.
    Returns {key: value} for the values that were changed.
    """
    what = "Creality Print preset" if target == "cp" else "printer library entry"
    values = _editable_values(name, target)
    edits = {}
    cursor = 0
    editing = None  # [key, buffer, is_bool]
    screen = _Screen()
    title = f"Edit {name} ({what})"
    try:
        while True:
            cursor = max(0, min(cursor, len(values) - 1))
            hint = ("  UP/DOWN move | ENTER save this value | ESC cancel this value"
                    if editing else
                    "  UP/DOWN move | ENTER edit | SPACE toggles True/False | ESC done")
            lines = [title, hint, ""]
            for i, (k, v, is_override) in enumerate(values):
                mark = ">" if i == cursor else " "
                if editing and editing[0] == k:
                    shown = f"[ {editing[1]}_ ]" if not editing[2] else f"[ {editing[1]} ]"
                elif k in edits:
                    e = edits[k]
                    was = v
                    if _is_bool_key(k):
                        e = "True" if str(e) in ("1", "True") else "False"
                        was = "True" if str(was) in ("1", "True") else "False"
                    shown = f"{e}   (was {was})"
                elif is_override:
                    shown = f"{v}   (override)"
                else:
                    shown = v
                lines.append(f"{mark} {k:<38} {shown}")
            screen.draw(lines, focus=3 + cursor)
            key = _read_key()
            if editing:
                k, buf, is_bool = editing
                if key == "esc":
                    editing = None
                elif key == "enter":
                    val = ("1" if buf == "True" else "0") if is_bool else buf
                    if val != "":
                        edits[k] = val
                    editing = None
                elif is_bool and key in (" ", "up", "down", "left", "right"):
                    editing[1] = "False" if buf == "True" else "True"
                elif not is_bool and key in ("\x08", "\x7f", "backspace"):
                    editing[1] = buf[:-1]
                elif not is_bool and len(key) == 1 and key.isprintable():
                    editing[1] = buf + key
                continue
            if key in ("esc", "q"):
                break
            if key == "up":
                cursor = (cursor - 1) % len(values)
            elif key == "down":
                cursor = (cursor + 1) % len(values)
            elif key in ("enter", " "):
                k = values[cursor][0]
                if not sys.stdin.isatty():  # piped input: prompt below the list
                    screen.done()
                    new = _edit_value(name, target, k)
                    if new is not None:
                        edits[k] = new
                    screen = _Screen()
                    continue
                cur = _current_value(name, target, k)
                if _is_bool_key(k):
                    editing = [k, "True" if str(cur) in ("1", "True") else "False", True]
                else:
                    editing = [k, "" if cur in ("", "(not set)", None) else str(cur), False]
    finally:
        screen.done()
    if not edits:
        info("Nothing changed.")
        return {}
    info(f"{len(edits)} value(s) changed:")
    for k, v in edits.items():
        shown = v
        if _is_bool_key(k) and str(v) in ("0", "1"):
            shown = "True" if str(v) == "1" else "False"
        info(f"  {k} = {shown}")
    return edits


def edit_preset(args=None):
    """Advanced: edit a built-in preset into local overrides (CP and/or printer)."""
    data = load_overrides()
    name = pick_one("Which preset do you want to edit?", [f[0] for f in FILAMENTS])
    edits = data.get(name, {})
    for t in ("cp", "printer"):
        if edits.get(t):
            info(f"{name} ({t}) current overrides: " + ", ".join(f"{k}={v}" for k, v in edits[t].items()))
    where = choose("Edit it for...", ["Creality Print preset", "Printer library (K3/K2 via SSH)", "Both"],
                   allow_cancel=True)
    targets = ["cp", "printer"] if where == 2 else [["cp", "printer"][where]]
    if "cp" in targets and not (args and args.dry_run) and not ensure_cp_closed(args):
        return
    changed = False
    for t in targets:
        new = _edit_fields(name, t)
        if new:
            changed = True
            data.setdefault(name, {}).setdefault(t, {}).update(new)
    if not changed:
        info("Nothing changed.")
        return
    save_overrides(data)
    info(f"Saved to {OVERRIDES_FILE}.")
    info("These edits are applied automatically the next time you install the preset.")
    if ask_yes("Install it now with the new settings?", False):
        if "cp" in targets:
            install_cp(args, machine=args.machine, presets=[name], dry_run=args.dry_run)
        if "printer" in targets:
            install_to_printer(args, presets=[name], dry_run=args.dry_run)


def clear_overrides(args=None):
    """Advanced: reset one preset (or everything) back to the built-in settings."""
    data = load_overrides()
    if not data:
        info(f"No overrides saved ({OVERRIDES_FILE.name} is empty or missing) - every preset is already built-in.")
        return
    names = sorted(data)
    details = {}
    for n in names:
        parts = []
        for t, label in (("cp", "CP"), ("printer", "printer")):
            if data[n].get(t):
                parts.append(f"{label}: " + ", ".join(f"{k}={v}" for k, v in data[n][t].items()))
        details[n] = "; ".join(parts)
    picked = pick_one("Which preset do you want to reset to its built-in settings?",
                      names, details, all_label=f"Everything (delete {OVERRIDES_FILE.name})")
    if picked.startswith("Everything"):
        targets = list(data)
        if not ask_yes(f"Delete all overrides for {len(targets)} presets?", False):
            info("Nothing changed.")
            return
        data = {}
    else:
        name = picked
        targets = [name]
        if not ask_yes(f"Reset {name} to its built-in settings?", False):
            info("Nothing changed.")
            return
        data.pop(name, None)
    save_overrides(data)
    info(f"Cleared overrides for: {', '.join(targets)}.")
    if ask_yes("Reinstall these presets now with the built-in settings?", False):
        install_cp(args, machine=args.machine, presets=targets, dry_run=args.dry_run)
        install_to_printer(args, presets=targets, dry_run=args.dry_run)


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
3. You will be asked for the root password. Defaults differ by model and
   firmware and are not printed by this script - check the Creality
   community wiki/forum for your exact model if you do not know it.
4. If SSH is refused, it may be disabled in the printer settings
   (Settings -> System / General -> SSH or "Local network access").
5. IMPORTANT: change the password once you are in:  passwd
   and treat root access with care - a broken system file can brick the
   printer. This script always backs up files before writing.

The script only needs: python3 on your PC, network access to the printer,
and the root password. Nothing is uploaded anywhere.
"""


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
KAMP_K3_DIR = HERE / "kamp-k3"

KAMP_K3_OPTIONS = [
    ("install", "Install KAMP-K3 (full install + firmware-update persistence)"),
    ("update", "Update KAMP-K3 files + persistence payload (keeps settings)"),
    ("status", "Check KAMP-K3 status on the printer"),
    ("revert", "Revert KAMP-K3 (restore configs, remove files + boot hook)"),
    ("unpersist", "Remove only the boot self-heal hook"),
    ("cp8", "Patch Creality Print K3 profiles (CP7/CP8: start gcode + object labels)"),
    ("config", "Edit purge / wipe / mesh settings on the printer"),
]


def _kamp_k3_ssh(args):
    """Reuse this run's printer connection if present, else prompt for one.

    KAMP-K3 only supports the Creality K3: only K3 printers are offered,
    and a connection to anything else is refused.
    """
    host = getattr(args, "host", None) or _LAST_HOST
    pw = getattr(args, "password", None) or (_LAST_PW if _LAST_HOST else None)
    if not (host and pw):
        saved = [d for d in load_saved_printers()
                 if (d.get("label") or "").strip().lower() == "k3"]
        if not saved:
            warn("No saved K3 printer. KAMP-K3 only installs on the Creality K3.")
            return None, None
        options = [f"{d.get('label')} at {d['host']}" for d in saved]
        options.append("A new printer (enter IP and password)")
        idx = choose("Which K3 printer?", options, allow_cancel=True)
        if idx < len(saved):
            host, pw = saved[idx]["host"], saved[idx]["password"]
        else:
            host = ""
            while not host:
                host = ask("Printer IP address")
            pw = ask_password("Root password")
    p = prompt_connection(argparse.Namespace(host=host, password=pw))
    try:
        label = (p.label or "").strip()
        if not (label == "K3" or label.startswith("K3 ")):
            warn(f"{label or p.host} is not a K3. "
                 f"KAMP-K3 only installs on the Creality K3.")
            return None, None
        return p.host, pw
    finally:
        p.close()


def _kamp_k3_script():
    script = KAMP_K3_DIR / "install_k3.py"
    if not script.is_file():
        warn(f"KAMP-K3 installer not found at {script}")
        return None
    return script


def kamp_k3_config_editor(args):
    """Edit the purge / wipe / mesh settings in KAMP_Settings.cfg over SSH."""
    host, pw = _kamp_k3_ssh(args)
    try:
        import paramiko
    except ImportError:
        warn("paramiko is not installed (needed for printer access).")
        if not ask_yes("Install it now with pip?", True):
            return
        subprocess.check_call([sys.executable, "-m", "pip", "install", "paramiko"])
        import paramiko
    path = "/mnt/UDISK/printer_data/config/KAMP/KAMP_Settings.cfg"
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(host, username="root", password=pw, timeout=20,
              look_for_keys=False, allow_agent=False)
    try:
        _, out, _ = c.exec_command(f"cat {path}", timeout=30)
        text = out.read().decode(errors="replace")
        if "variable_" not in text:
            warn(f"{path} not found - is KAMP-K3 installed on {host}?")
            return
        lines = text.splitlines()
        keys = []
        for line in lines:
            m = re.match(r"variable_(\w+):", line)
            if m:
                keys.append(m.group(1))
        while True:
            try:
                idx = choose(f"KAMP settings on {host} - which one?",
                             keys + ["Back"], allow_cancel=True)
            except Cancelled:
                return
            if idx == len(keys):
                return
            key = keys[idx]
            old = next((ln.split(":", 1)[1].strip().split()[0] for ln in lines
                        if ln.startswith(f"variable_{key}:")), "")
            try:
                new = ask(f"variable_{key} (now {old}) = new value", "", allow_cancel=True)
            except Cancelled:
                return
            if not new:
                continue
            for i, ln in enumerate(lines):
                if ln.startswith(f"variable_{key}:"):
                    comment = ln.split("#", 1)[1] if "#" in ln else ""
                    lines[i] = (f"variable_{key}: {new.strip()}"
                                + (f"                # {comment}" if comment else ""))
            text = "\n".join(lines) + "\n"
            i, o, e = c.exec_command(f"cat > {path}", timeout=30)
            o.channel.sendall(text.encode("utf-8"))
            o.channel.shutdown_write()
            err = e.read().decode(errors="replace")
            if err.strip():
                warn(err.strip())
            info(f"variable_{key} = {new.strip()} saved.")
            if ask_yes("Restart Klipper so it takes effect?", True):
                c.exec_command("/etc/init.d/klipper restart", timeout=60)
                info("Klipper restarting ...")
    finally:
        c.close()


def kamp_k3_menu(args=None):
    """Sub-menu for KAMP-K3 setup, persistence and Creality Print patches."""
    while True:
        try:
            idx = choose("KAMP-K3 - what do you want to do?",
                         [label for _, label in KAMP_K3_OPTIONS] + ["Back"],
                         allow_cancel=True)
        except Cancelled:
            return
        if idx == len(KAMP_K3_OPTIONS):
            return
        action = KAMP_K3_OPTIONS[idx][0]
        if action == "cp8":
            script = HERE / "kamp-k3" / "patch_cp.py"
            if not script.is_file():
                warn(f"Not found: {script}")
                continue
            try:
                if choose("Patch Creality Print K3 profiles?",
                          ["Yes, edit and save the CP7/CP8 K3 profiles automatically",
                           "No, just show me the start gcode"],
                          allow_cancel=True) == 0:
                    subprocess.run([sys.executable, str(script)],
                                   cwd=str(KAMP_K3_DIR))
                else:
                    from importlib import util as _imp
                    spec = _imp.spec_from_file_location("patch_cp", script)
                    mod = _imp.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    print("\nK3 machine start gcode (CP7 and CP8):\n")
                    print(mod.NEW_START)
                    print()
            except Cancelled:
                print("\n(cancelled)\n")
            continue
        if action == "config":
            try:
                kamp_k3_config_editor(args)
            except Cancelled:
                print("\n(cancelled)\n")
            continue
        script = _kamp_k3_script()
        if not script:
            continue
        try:
            host, pw = _kamp_k3_ssh(args)
        except Cancelled:
            print("\n(cancelled)\n")
            continue
        if not host:
            continue
        cmd = [sys.executable, str(script), "--host", host, "--password", pw]
        if action == "install":
            cmd.append("--persist")
            if choose("Install KAMP-K3 on the K3? It jailbreaks the file "
                      "system (SD-card overlay) and edits Klipper configs. "
                      "No warranty - still being tested.",
                      ["Yes, continue (you will see a disclaimer and a final "
                       "confirm next)",
                       "No, cancel"], allow_cancel=True) == 1:
                continue
        elif action == "update":
            cmd.append("--persist")
            cmd.append("--yes")
        elif action == "status":
            cmd.append("--detect")
        elif action == "revert":
            cmd.append("--revert")
        elif action == "unpersist":
            cmd.append("--unpersist")
        if getattr(args, "dry_run", False):
            cmd.append("--dry-run")
        subprocess.run(cmd, cwd=str(KAMP_K3_DIR))


def advanced_menu(args=None):
    """Sub-menu for advanced tools. Returns to the main menu on Cancel / Back."""
    tools = [("kamp", "Install KAMP-K3 (adaptive mesh + purge)"),
             ("edit", "Edit a preset (Creality Print and/or printer library)"),
             ("clear", "Clear overrides for a preset (reset to built-in)")]
    while True:
        try:
            idx = choose("Advanced - what do you want to do?",
                         [label for _, label in tools] + ["Back"], allow_cancel=True)
        except Cancelled:
            return
        if idx == len(tools):
            return
        action = tools[idx][0]
        try:
            if action == "kamp":
                kamp_k3_menu(args)
            elif action == "edit":
                edit_preset(args)
            elif action == "clear":
                clear_overrides(args)
        except Cancelled:
            print("\n(cancelled)\n")


def main():
    ap = argparse.ArgumentParser(description="Auto filament presets installer")
    ap.add_argument("--action", choices=["cp", "printer", "root-info", "remove", "reboot", "advanced", "edit"],
                    help="skip the interactive menu")
    ap.add_argument("--machine", help="printer model for CP presets, e.g. 'Creality K3'")
    ap.add_argument("--presets", help="comma-separated preset names (skips the picker)")
    ap.add_argument("--host", help="printer IP (skips the IP prompt; never prefilled)")
    ap.add_argument("--password", help="root password (skips the password prompt; never prefilled)")
    ap.add_argument("--dry-run", action="store_true", help="show what would happen, write nothing")
    ap.add_argument("--yes", action="store_true", help="accept all defaults (non-interactive)")
    args = ap.parse_args()

    if args.dry_run:
        info("DRY RUN: no files on your PC or printer will be changed.\n")

    actions = ["cp", "printer", "root-info", "remove", "reboot", "advanced", "forget", "exit"]
    while True:  # interactive mode keeps returning to the menu
        action = args.action
        if not action:
            idx = choose("What do you want to do?",
                         ["Install filament presets into Creality Print (CP7/CP8)",
                          "Install filament presets into a printer (via SSH)",
                          "Show how to get root on the printer",
                          "Remove filament presets from Creality Print / Printer",
                          "Reboot the printer (if new profiles are not showing up)",
                          "Advanced...",
                          "Forget a saved printer (IP + password)",
                          "Exit"])
            action = actions[idx]
        if action == "exit":
            return
        try:
            if action == "root-info":
                print(ROOT_TEXT)
            elif action == "cp":
                install_cp(args, machine=args.machine, dry_run=args.dry_run)
            elif action == "remove":
                remove_presets(args, dry_run=args.dry_run)
            elif action == "reboot":
                reboot_printer(args)
            elif action == "forget":
                forget_saved_printer()
            elif action == "advanced":
                advanced_menu(args)
            elif action == "edit":
                edit_preset(args)
            elif action == "printer":
                install_to_printer(args, dry_run=args.dry_run)
        except Cancelled:
            print("\n(cancelled)\n")
        except SystemExit as e:
            if args.action:
                raise
            if e.code:
                print(f"\n(action stopped: {e.code})\n")
        except Exception as e:
            if args.action:
                raise
            print(f"\n(action failed: {e or type(e).__name__})\n")
        if args.action:
            return


if __name__ == "__main__":
    main()

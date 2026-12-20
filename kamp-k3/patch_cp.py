# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Talaxin
# Part of KAMP-K3.
"""Patch the Creality Print K3 profiles for KAMP-K3 (CP7 and CP8).

For every Creality Print version it finds (7.x and 8.x):
  * machine/Creality K3.json -> machine_start_gcode becomes the KAMP start
    gcode (blocking M109 + adaptive LINE_PURGE, no static prime line)
  * process/*@Creality K3.json -> gcode_label_objects: 1 (needed by KAMP
    adaptive meshing; exclude_object is already 1)

Both the install-dir copy (needs admin on Windows) and the %APPDATA% copy
(the live one) are patched when possible; .bak-kamp-k3 backups are kept.
Run it elevated and as many times as you like: it is idempotent.
"""
import glob
import json
import os
import shutil
import sys

NEW_START = """M140 S0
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


def cp_roots():
    """(label, profiles_dir) for every Creality Print install found."""
    roots = []
    if os.name == "nt":
        for base in (r"C:\Program Files\Creality",
                     r"C:\Program Files (x86)\Creality"):
            for d in sorted(glob.glob(os.path.join(base, "Creality Print*"))):
                prof = os.path.join(d, "resources", "profiles")
                if os.path.isfile(os.path.join(prof, "Creality.json")):
                    roots.append((os.path.basename(d), prof))
        appdata = os.path.join(os.environ.get("APPDATA", ""), "Creality",
                               "Creality Print")
        for d in sorted(glob.glob(os.path.join(appdata, "*"))):
            prof = os.path.join(d, "system")
            if os.path.isfile(os.path.join(prof, "Creality.json")):
                roots.append((f"{os.path.basename(d)} (live)", prof))
    else:
        for cand in ("/Applications/Creality Print.app/Contents/Resources/profiles",
                     os.path.expanduser("~/Applications/Creality Print/profiles")):
            if os.path.isfile(os.path.join(cand, "Creality.json")):
                roots.append((os.path.basename(os.path.dirname(cand)), cand))
    return roots


def patch_json(path, mutate):
    """Load, mutate and rewrite a profile json. Returns a result string."""
    try:
        with open(path, encoding="utf-8") as f:
            j = json.load(f)
    except (OSError, ValueError) as ex:
        return f"SKIP (unreadable: {ex})"
    before = json.dumps(j, sort_keys=True)
    mutate(j)
    if json.dumps(j, sort_keys=True) == before:
        return "already patched"
    try:
        shutil.copy2(path, path + ".bak-kamp-k3")
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(j, f, ensure_ascii=False, indent=4)
    except PermissionError:
        return "PERMISSION DENIED (run elevated / as admin)"
    return "patched"


def main():
    roots = cp_roots()
    if not roots:
        print("No Creality Print install found.")
        return 1
    for label, profiles in roots:
        print(f"== {label}: {profiles}")
        machine = os.path.join(profiles, "Creality", "machine",
                               "Creality K3.json")
        if os.path.isfile(machine):
            def set_start(j):
                j["machine_start_gcode"] = NEW_START
            print(f"  K3 start gcode: {patch_json(machine, set_start)}")
        else:
            print("  K3 machine profile: not found")
        n_patched = n_skip = 0
        for p in glob.glob(os.path.join(profiles, "Creality", "process",
                                       "*@Creality K3.json")):
            def set_label(j):
                if str(j.get("exclude_object")) == "1":
                    j["gcode_label_objects"] = "1"
            r = patch_json(p, set_label)
            if r == "patched":
                n_patched += 1
            else:
                n_skip += 1
        print(f"  object labels: {n_patched} process preset(s) patched, "
              f"{n_skip} already/denied")
    print("\nStart gcode to use (already applied above when it succeeded):")
    print(NEW_START)
    return 0


if __name__ == "__main__":
    sys.exit(main())

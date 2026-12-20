#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Talaxin
# Part of KAMP-K3.
"""
Idempotent KAMP-K3 config patcher, shared by install_k3.py and the
boot self-heal hook (persist/S56kamp_k3).

Two modes:
  apply  (default)  -- add the KAMP include + [restore_bed_mesh] to
                       printer.cfg and the KAMP-K3 hijacks/mesh call to
                       gcode_macro.cfg if they are missing.
  remove            -- undo exactly those changes (used by --revert), by
                       marker or by section, leaving a backup behind.

Everything it adds is tagged with MARKER so removal is exact and never
touches Creality's own macros beyond the sections it replaced.
"""
import argparse
import os
import re
import sys
import time

MARKER = "kamp_k3_managed"


def read(path):
    with open(path, "r", encoding="utf-8", errors="replace", newline="") as f:
        return f.read()


def write(path, content):
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(content)


def section_span(cfg, header_re):
    """Return (start, end) of a [section] block: from its header line to
    the next line starting with '[' (or EOF)."""
    m = re.search(header_re, cfg, re.MULTILINE)
    if not m:
        return None
    start = m.start()
    n = re.search(r"^\[", cfg[m.end():], re.MULTILINE)
    end = m.end() + n.start() if n else len(cfg)
    return start, end


# ---------- printer.cfg ------------------------------------------------------

def patch_printer_cfg(cfg, marker):
    changed = False
    has_restore = bool(re.search(r"^\s*\[restore_bed_mesh\]", cfg,
                                 re.MULTILINE))
    has_include = bool(re.search(
        r"^\s*\[include\s+KAMP/KAMP_Settings\.cfg\]", cfg, re.MULTILINE))
    if not has_include:
        snippet = (f"[restore_bed_mesh]  # {marker}\n\n"
                   f"[include KAMP/KAMP_Settings.cfg]  # {marker}")
        if "[exclude_object]" in cfg:
            cfg = cfg.replace("[exclude_object]", "[exclude_object]\n\n"
                              + snippet, 1)
        else:
            cfg = cfg.rstrip() + "\n\n" + snippet + "\n"
        changed = True
    elif not has_restore:
        cfg = re.sub(
            r"(^\s*\[include\s+KAMP/KAMP_Settings\.cfg\])",
            r"[restore_bed_mesh]\n\n\1", cfg, count=1, flags=re.MULTILINE)
        changed = True
    return cfg, changed


def unpatch_printer_cfg(cfg):
    cfg = re.sub(r"^\s*\[restore_bed_mesh\]\s*(#.*)?\n(\n)?", "",
                 cfg, flags=re.MULTILINE)
    cfg = re.sub(r"^\s*\[include\s+KAMP/KAMP_Settings\.cfg\]\s*(#.*)?\n",
                 "", cfg, flags=re.MULTILINE)
    return cfg


# ---------- gcode_macro.cfg --------------------------------------------------

def hijack_section(cfg, header, body, marker):
    """Replace the [gcode_macro X] section with our marker-tagged body."""
    span = section_span(cfg, r"^\[gcode_macro\s+" + header + r"\][^\n]*\n")
    if not span:
        return cfg, False
    start, end = span
    existing = cfg[start:end]
    if f"Hijacked by KAMP-K3" in existing:
        return cfg, False
    return cfg[:start] + body.replace("{MARKER}", marker) + "\n" + cfg[end:], True


def unpatch_sections(cfg):
    """Remove every section whose body carries our hijack marker, and the
    KAMP mesh block tagged with the marker."""
    spans = [(m.start(), m.end()) for m in
             re.finditer(r"^\[", cfg, re.MULTILINE)]
    if not spans:
        return cfg
    spans.append((len(cfg), len(cfg)))
    out = []
    for i in range(len(spans) - 1):
        start, _ = spans[i]
        end, _ = spans[i + 1]
        block = cfg[start:end]
        if "Hijacked by KAMP-K3" in block:
            continue
        out.append(block)
    cfg = "".join(out)
    cfg = re.sub(
        r"^  # KAMP-K3: adaptive mesh \(kamp_k3_managed\)\n"
        r"(?:^.*\n)*?"
        r"^  \{% endif %\}\n",
        "", cfg, flags=re.MULTILINE)
    return cfg


def patch_gcode_macro(cfg, marker):
    changed = False
    g29 = G29_HIJACK.replace("{MARKER}", marker)
    bmcsp = BMCSP_HIJACK.replace("{MARKER}", marker)
    cfg, c = hijack_section(cfg, "G29", g29, marker)
    changed |= c
    cfg, c = hijack_section(cfg, "BED_MESH_CALIBRATE_START_PRINT", bmcsp,
                            marker)
    changed |= c

    sp = re.search(r"^\[gcode_macro\s+START_PRINT\](.*?)(?=^\[)",
                   cfg, re.MULTILINE | re.DOTALL)
    body = sp.group(1) if sp else ""
    if body and not re.search(r"^\s*BED_MESH_CALIBRATE\s*(#.*)?$",
                              body, re.MULTILINE):
        anchor = re.compile(r"^(  M190 S\{params\.BED_TEMP\})", re.MULTILINE)
        if anchor.search(cfg):
            block = (f"  # KAMP-K3: adaptive mesh ({marker})\n"
                     f"  {{% if params.MESH|default(1)|int == 1 %}}\n"
                     f"    BED_MESH_CLEAR\n"
                     f"    BED_MESH_CALIBRATE\n"
                     f"  {{% else %}}\n"
                     f"    M118 Mesh skipped (MESH=0 from slicer)\n"
                     f"  {{% endif %}}\n")
            cfg = anchor.sub(block + r"\1", cfg, count=1)
            changed = True
    return cfg, changed


G29_HIJACK = """[gcode_macro G29]  # {MARKER}
description: Hijacked by KAMP-K3 - defers mesh to START_PRINT (adaptive). Emits fake [G29_TIME] so master-server is satisfied.
gcode:
  {% if 'PROBE_COUNT' in params|upper %}
    {% set get_count = ('PROBE_COUNT' + params.PROBE_COUNT) %}
  {%else %}
    {% set get_count = "" %}
  {% endif %}

  {% set bed_temp = printer.custom_macro.default_bed_temp %}
  {% set extruder_temp = printer.custom_macro.g28_ext_temp %}
  {% set nozzle_clear_temp = printer.custom_macro.default_extruder_temp %}

  {% if 'BED_TEMP' in params|upper and params.BED_TEMP|default(0)|int >= printer.custom_macro.default_bed_temp %}
    {% set bed_temp = params.BED_TEMP %}
  {% endif %}

  {% if 'EXTRUDER_TEMP' in params|upper %}
    {% set nozzle_clear_temp = params.EXTRUDER_TEMP %}
  {% endif %}
  {% set enabled = printer["filament_switch_sensor filament_sensor"].enabled %}
  {% if enabled %}
    SET_FILAMENT_SENSOR SENSOR=filament_sensor ENABLE=0
  {% endif %}
  M104 S{extruder_temp}
  M140 S{bed_temp}
  BOARD_FAN_ON
  {% if "xy" not in printer.toolhead.homed_axes %}
    G28
  {% endif %}
  SET_G29_FLAG VALUE=1
  G28 Z
  BED_MESH_CLEAR
  NOZZLE_CLEAR
  M104 S{extruder_temp}
  M190 S{bed_temp}
  M109 S{extruder_temp}
  ZDOWN_SWITCH ENABLE=1
  G28 Z
  BED_MESH_CLEAR
  Z_TILT_ADJUST WAITTIME=5
  NEXT_HOMEZ_NACCU
  G28 Z
  SET_G29_FLAG VALUE=0
  M118 G29 deferred: real mesh runs in START_PRINT (KAMP adaptive)
  M118 [G29_TIME]Execution time: 0.0 seconds, Time spent at each point: 0.0
  {% if enabled %}
    SET_FILAMENT_SENSOR SENSOR=filament_sensor ENABLE=1
  {% endif %}
"""

BMCSP_HIJACK = """[gcode_macro BED_MESH_CALIBRATE_START_PRINT]  # {MARKER}
description: Hijacked by KAMP-K3 - defers mesh to START_PRINT (adaptive). Emits fake [G29_TIME] so master-server is satisfied.
gcode:
  {% if 'GCODE_FILE' in params|upper %}
    {% set get_gcode_file = ("GCODE_FILE='"+ params.GCODE_FILE + "'") %}
  {%else %}
    {% set get_gcode_file = "" %}
  {% endif %}
  {action_respond_info("get_gcode_file = %s" % (get_gcode_file))}

  {% set bed_temp = printer.custom_macro.default_bed_temp %}
  {% set extruder_temp = printer.custom_macro.g28_ext_temp %}
  {% set nozzle_clear_temp = printer.custom_macro.default_extruder_temp %}

  {% if 'BED_TEMP' in params|upper and params.BED_TEMP|default(0)|int >= printer.custom_macro.default_bed_temp %}
    {% set bed_temp = params.BED_TEMP %}
  {% endif %}

  {% if 'EXTRUDER_TEMP' in params|upper %}
    {% set nozzle_clear_temp = params.EXTRUDER_TEMP %}
  {% endif %}
  {% set enabled = printer["filament_switch_sensor filament_sensor"].enabled %}

  M106 S0
  M104 S{extruder_temp}
  M140 S{bed_temp}
  BOARD_FAN_ON
  {% if "z" not in printer.toolhead.homed_axes %}
    G28
  {% endif %}

  {% if enabled %}
    SET_FILAMENT_SENSOR SENSOR=filament_sensor ENABLE=0
  {% endif %}

  M104 S{extruder_temp}
  M190 S{bed_temp}
  M109 S{extruder_temp}

  {% if printer['gcode_macro START_PRINT'].prepare|int == 0 %}
    PRINT_PREPARED
    BED_MESH_CLEAR
    NOZZLE_CLEAR
    NEXT_HOMEZ_NACCU
    G28 Z
  {% endif %}

  M204 S5000
  SET_VELOCITY_LIMIT ACCEL_TO_DECEL=5000
  M118 BED_MESH_CALIBRATE_START_PRINT deferred (KAMP adaptive in START_PRINT)
  M118 [G29_TIME]Execution time: 0.0 seconds, Time spent at each point: 0.0
  {% if enabled %}
    SET_FILAMENT_SENSOR SENSOR=filament_sensor ENABLE=1
  {% endif %}
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config-dir", default="/mnt/UDISK/printer_data/config")
    ap.add_argument("--extras", default="/usr/share/klipper/klippy/extras")
    ap.add_argument("--marker", default=MARKER)
    ap.add_argument("--remove", action="store_true")
    ap.add_argument("--no-backup", action="store_true")
    args = ap.parse_args()

    printer = os.path.join(args.config_dir, "printer.cfg")
    macro = os.path.join(args.config_dir, "gcode_macro.cfg")
    ts = time.strftime("%Y%m%d_%H%M%S")
    backup = os.path.join(args.config_dir, "backups",
                          f"kamp_k3_patch_{ts}")

    pcfg = read(printer)
    mcfg = read(macro)

    if args.remove:
        # Restore from the most recent patch backup when one exists: the
        # hijack replaces whole sections, so a textual unpatch cannot bring
        # back Creality's original macro bodies.
        backups_root = os.path.join(args.config_dir, "backups")
        candidates = []
        if os.path.isdir(backups_root):
            for name in os.listdir(backups_root):
                full = os.path.join(backups_root, name)
                if (name.startswith("kamp_k3_patch_")
                        and os.path.isfile(os.path.join(full, "printer.cfg"))
                        and os.path.isfile(
                            os.path.join(full, "gcode_macro.cfg"))):
                    candidates.append((os.path.getmtime(full), full))
        if candidates and not args.no_backup:
            candidates.sort(reverse=True)
            backup = candidates[0][1]
            print(f"restoring configs from pre-patch backup: {backup}")
            write(printer, read(os.path.join(backup, "printer.cfg")))
            write(macro, read(os.path.join(backup, "gcode_macro.cfg")))
            return 0

        new_p = unpatch_printer_cfg(pcfg)
        new_m = unpatch_sections(mcfg)
        if new_p != pcfg:
            write(printer, new_p)
            print("printer.cfg: KAMP-K3 entries removed")
        if new_m != mcfg:
            write(macro, new_m)
            print("gcode_macro.cfg: KAMP-K3 sections removed")
        return 0

    new_p, cp = patch_printer_cfg(pcfg, args.marker)
    new_m, cm = patch_gcode_macro(mcfg, args.marker)
    if not args.no_backup and (cp or cm):
        os.makedirs(backup, exist_ok=True)
        write(os.path.join(backup, "printer.cfg"), pcfg)
        write(os.path.join(backup, "gcode_macro.cfg"), mcfg)
        print(f"backup: {backup}")
    if cp:
        write(printer, new_p)
        print("printer.cfg: patched")
    if cm:
        write(macro, new_m)
        print("gcode_macro.cfg: patched")
    if not cp and not cm:
        print("nothing to do: already patched")
    return 0


if __name__ == "__main__":
    sys.exit(main())

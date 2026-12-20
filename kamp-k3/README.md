# KAMP-K3

Adaptive meshing & purging for the Creality K3 (F039, stock firmware 4.0.3.x).

An unofficial fork of [KAMP-K2](https://github.com/grant0013/KAMP-K2) by
Grant Harkness (grant0013), which itself forks
[KAMP](https://github.com/kyleisah/Klipper-Adaptive-Meshing-Purging) by
kyleisah.

Not affiliated with Creality.

**Modified Dec 2026** (GPL-3.0 section 5(a) modification notice).

## What it does

- **Adaptive bed mesh**: `BED_MESH_CALIBRATE` is wrapped by KAMP and reads the
  `EXCLUDE_OBJECT_DEFINE` polygons of the loaded gcode, so the K3 only probes
  the area around the actual print instead of the full 11x11 mesh.
- **Adaptive line purge**: `LINE_PURGE` in the slicer start-gcode draws the
  purge line just outside the print's bounding box instead of a fixed line.
- **master-server compatibility**: stock `G29` and
  `BED_MESH_CALIBRATE_START_PRINT` are hijacked into no-op handshakes that
  emit the fake `[G29_TIME]` line master-server expects. Their real work
  (heating, nozzle clean, Z homing) is preserved; only the mesh call moves
  into `START_PRINT`.

## How it differs from KAMP-K2

| | KAMP-K2 | KAMP-K3 |
|---|---|---|
| Target | K2 / K2 Plus (F021 / F008) | K3 (F039) |
| Root file system | overlayfs, writable `/usr` out of the box | squashfs (read-only) -- needs the SD-card virtual overlay |
| Klipper extras | writable | behind `/mnt/SDCARD/overlay` (`enable.txt` + overlay.img) |
| Mesh config | `mesh_max 255,255` (K2) / `345,345` (K2 Plus) | `mesh_min: 5,5`, `mesh_max: 255,255`, `probe_count: 11,11` |
| `G29` hijack | strips the whole macro | keeps the full K3 prep (nozzle clean, `Z_TILT_ADJUST` call, re-home), defers only the mesh |
| `BED_MESH_CALIBRATE_START_PRINT` | defers the mesh | same; it runs *before* `START_PRINT` on the K3 (confirmed in the logs) |
| START_PRINT mesh anchor | after `PRINT_PREPARE_CLEAR` | right before `BOX_FIRST_NOZZLE_HEATING` (after `M190`) |

## Install

```
python install_k3.py --host <printer-ip> --password <root-password> --enable-overlay
```

- `--enable-overlay` is required on a fresh K3: the root file system is
  squashfs, so `/usr/share/klipper/klippy/extras` is read-only until the
  SD-card overlay is active. The overlay is a 512 MB ext4 image at
  `/mnt/SDCARD/overlay/overlay.img`, enabled by
  `/mnt/SDCARD/overlay/enable.txt` and mounted over `/etc` and `/usr` at boot
  by the stock `virtual_overlay` service. The image is created on first use
  (can take a few minutes).
- Other flags: `--dry-run`, `--revert`, `--detect`, `--local-backup-dir DIR`,
  `--verbose`.

### Surviving firmware updates (`--persist`)

Creality firmware updates reflash the squashfs root and re-initialize
`/mnt/UDISK`, which removes the KAMP files and resets the config patches. The
SD card and the overlay image on it are kept, so the install can heal itself:

```
python install_k3.py --host <printer-ip> --password <root-password> --persist
```

This copies the KAMP files plus `kamp_k3_patch.py` to
`/mnt/SDCARD/kamp_k3/payload/` and installs `/etc/init.d/S56kamp_k3` (inside
the overlay). At every boot, after Klipper starts, the hook checks that
`restore_bed_mesh.py` exists and that `printer.cfg` / `gcode_macro.cfg` still
carry the KAMP patches. Only if something is missing does it restore from
the payload, back up the current configs to
`printer_data/config/backups/kamp_k3_autorestore_*`, re-apply the patches and
restart Klipper. A clean boot logs nothing and changes nothing (log:
`/mnt/SDCARD/kamp_k3/kamp_k3.log`). `--unpersist` removes the hook and
payload; `--revert` removes both as well.

## Slicer setup (Creality Print)

1. **Label objects** must be ON (Process settings -> search "label").
   `patch_cp8.py` sets `gcode_label_objects: 1` on the K3 process presets and
   installs the start-gcode below (run it elevated; it patches both the
   install-dir and `%APPDATA%` copies and keeps `.bak-kamp-k3` backups).
2. Machine start-gcode for Creality Print 8 (replaces the static prime line):

```gcode
M140 S0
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
G92 E0
```

   `START_PRINT` already heats for the mesh and first layer. The `M109` after
   `T<n>` guarantees the nozzle is hot before the purge. `LINE_PURGE` replaces
   the fixed `G1 X120 Y0 E15 ...` prime moves.
3. `LINE_PURGE` must run **after** `T<n>` -- the CFS only pulls filament on
   tool select, so purging before it produces an empty purge (KAMP-K2 issue #1).

## Files

- `Configuration/KAMP_Settings.cfg` -- KAMP variables (include fix, purge
  defaults 0.4 mm / 25 mm / 10 mm margin / 12 mm3/s).
- `Configuration/Adaptive_Meshing.cfg` -- adaptive mesh macro; renames the
  inner handler to `_BMC_KAMP_INNER` to avoid a collision with Creality's
  pre-registered `_BED_MESH_CALIBRATE`.
- `Configuration/Line_Purge.cfg` -- adaptive purge line.
- `extras/restore_bed_mesh.py` -- re-registers the upstream guarded
  `BED_MESH_CALIBRATE` after `klippy:ready` (Creality's wrapper ignores
  MESH_MIN/MESH_MAX and crashes with them).
- `install_k3.py` -- SSH installer (paramiko; dropbear has no SFTP).
- `persist/kamp_k3_patch.py` -- idempotent printer.cfg / gcode_macro.cfg
  patcher shared by the installer, `--revert` and the boot hook.
- `persist/S56kamp_k3` -- boot self-heal hook (installed with `--persist`).
- `patch_cp8.py` -- patches the Creality Print 8 K3 machine start-gcode and
  enables object labels on the K3 process presets.

## Rollback

`python install_k3.py --host <ip> --password <pw> --revert` restores the
latest `kamp_k3_backup_*` (or a local PC backup with
`--local-backup-dir`) and removes `restore_bed_mesh.py`, the `KAMP/`
directory, the boot self-heal hook and its payload. To disable the overlay
again, delete `/mnt/SDCARD/overlay/enable.txt` (the image can stay).

## Credits

- [kyleisah](https://github.com/kyleisah) -- KAMP
- [Grant Harkness (grant0013)](https://github.com/grant0013) -- KAMP-K2
- [Jacob10383](https://github.com/Jacob10383) -- k2-improvements
- Klipper, Moonraker, Creality Print

## License

GPL-3.0-or-later. See `LICENSE` (the full GPL-3.0 text, kept verbatim).

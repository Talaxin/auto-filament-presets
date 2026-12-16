# Creality Filament Presets

Tuned filament presets for Creality printers, plus a small interactive installer.

The presets cover **Overture** (17), **MarsWork** (3) and **PolyDissolve S1**
(Polymaker PVA), with temperatures, bed temperatures, flow limits and densities
taken from the manufacturers' technical data sheets for a 0.4 mm nozzle.

The script can:

1. **Install the presets into Creality Print** (CP7 / CP8) as *system* presets,
   so they appear in the filament list and **Auto Mapping** can match your CFS
   spools instead of falling back to Hyper PLA.
2. **Install the presets into a printer's material library** (K3, K2 Plus, ...)
   over SSH, so the touchscreen and the slicer agree on what is loaded.
3. **Sync the material libraries of two printers**, copying every entry that
   exists on one and not the other (both directions), so both know the same
   materials.
4. Print **instructions for getting root access** on the printer.

## Requirements

- Python 3.9+ on your PC
- `paramiko` (only for the printer steps; the script offers to install it)
- Network access to the printer and its root password

## Quick start (Windows)

One-liner (downloads the latest version and starts the installer):

```powershell
irm https://raw.githubusercontent.com/Talaxin/creality-filament-presets/main/install.ps1 | iex
```

Or clone it yourself:

```powershell
git clone https://github.com/Talaxin/creality-filament-presets
cd creality-filament-presets
python install.py
```

For the Creality Print install step, run PowerShell **as Administrator**
(or the writes to `C:\Program Files\...` will be denied). The printer (SSH)
steps work without it.

You get a menu:

```
What do you want to do?
  1) Install filament presets into Creality Print (CP7/CP8)
  2) Install filament presets into a printer (K3/K2 via SSH)
  3) Sync material libraries between two printers
  4) Show how to get root on the printer
  5) Exit
```

Installing into `C:\Program Files\Creality\...` needs **Administrator**: run
PowerShell as Administrator, or the writes will be denied.

## Non-interactive use

```powershell
python install.py --action cp --machine "Creality K3"
python install.py --action printer --printer K2 --host 192.168.1.100
python install.py --action sync --printer K3 --printer2 K2
python install.py --action printer --printer K2 --dry-run --yes   # preview only
```

`--dry-run` shows exactly what would be written and changes nothing.

## Root access on the printer

See option 4 in the script, or read below.

These printers run Linux with a Dropbear SSH server:

1. Find the printer IP on the touchscreen (Settings -> Network) or in your
   router's client list.
2. `ssh root@<printer-ip>` from a PC on the same network.
3. Default credentials seen in the field:
   - **K3 (F039):** `root` / `CHANGEME`
   - **K2 Plus (F008):** `root` / `CHANGEME`
   Passwords can change between firmware versions. If yours is rejected, check
   the Creality community wiki/forum for your exact model.
4. If SSH is refused, enable it in the printer settings first.
5. Change the password (`passwd`) once you are in.

Root access is powerful: a broken system file can brick the printer. Every write
the script does is preceded by a timestamped backup on the printer.

## Safety

- Creality Print config files are backed up as `*.bak-presets` next to the originals.
- The printer's `material_database.json` is backed up on the printer before any write,
  the new file is validated as JSON there, and only then moved into place.
- Nothing is uploaded anywhere. All work is local, PC <-> printer.

## Supported printers / slicers

| Thing | Status |
|-------|--------|
| Creality Print 8 | tested |
| Creality Print 7 | best-effort (detected automatically) |
| K3 | tested |
| K2 Plus | tested |

## License
\n[PolyForm Noncommercial 1.0.0](https://polyformproject.org/licenses/noncommercial/1.0.0): noncommercial use only.

PolyForm Noncommercial 1.0.0

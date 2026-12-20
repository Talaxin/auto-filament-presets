# Auto Filament Presets

Tuned filament presets for Creality printers, plus a small interactive installer.

The presets cover **Overture**, **MarsWork**, **Polymaker** (PolyDissolve S1
PVA), **Sunlu**, **Tecbears** and **eSUN**, with temperatures, bed temperatures, flow limits and
densities taken from the manufacturers' technical data sheets for a 0.4 mm
nozzle.

## What it does

- **Installs the presets into Creality Print** (CP7 / CP8) as system presets, so
  they appear in the filament list and **Auto Mapping** can match your CFS spools
  instead of falling back to Hyper PLA.
- **Removes presets** again from Creality Print or from the printer, if you change your mind.
- **Installs the presets into a printer's material library** (K3, K2 Plus, ...)
  over SSH, so the touchscreen and the slicer agree on what is loaded. After
  writing, the printer reboots (the only safe way to reload the database - a
  partial app-stack restart can take the printer off the network); the menu
  also has a "Reboot the printer" option. The script checks first and warns
  you if the printer is printing or paused, since the reboot would kill it.
- **Explains how to get root access** on the printer.

## Quick start (Windows)

One-liner (downloads the latest version and starts the installer):

```powershell
irm https://raw.githubusercontent.com/Talaxin/auto-filament-presets/main/install.ps1 | iex
```

To try the beta branch (the Advanced menu lives there), set the branch to
download - the script itself can come from either branch:

```powershell
$env:AFP_BRANCH = 'beta'; irm https://raw.githubusercontent.com/Talaxin/auto-filament-presets/beta/install.ps1 | iex
```

Unset it (`Remove-Item Env:AFP_BRANCH`) to go back to `main`.

Or clone it yourself:

```powershell
git clone https://github.com/Talaxin/auto-filament-presets
cd auto-filament-presets
git checkout beta   # optional: beta features (Advanced menu)
python install.py
```

Then pick what you want from the menu:

```
What do you want to do?
  1) Install filament presets into Creality Print (CP7/CP8)
  2) Install filament presets into a printer (via SSH)
  3) Show how to get root on the printer
  4) Remove filament presets from Creality Print / Printer
  5) Reboot the printer (if new profiles are not showing up)
  6) Advanced...
  7) Forget a saved printer (IP + password)
  8) Exit
```

> **Beta:** the "Advanced..." submenu is new and still being polished.
> Everything else on this page is stable.

### Advanced menu

`Advanced...` groups the tools that change how presets behave (more will be
added here):

```
Advanced - what do you want to do?
  1) Edit a preset (Creality Print and/or printer library)
  2) Clear overrides for a preset (reset to built-in)
  3) Back
```

Saved printers: the first time you connect to a printer, the script offers to
remember its IP and password (stored locally in
`%APPDATA%\auto-filament-presets\printers.json`, readable only by your
Windows user). Next time you just pick it from the list. Use menu option 6 to
forget one.

For option 1, run PowerShell **as Administrator** (it writes into
`C:\Program Files\Creality\...`). The printer steps work without it.

### Requirements

- Python 3.9+ on your PC
- `paramiko` for the printer steps (the script offers to install it)
- Network access to the printer and its root password

## Picking presets

Before anything is installed you get a picker:

```
  SPACE toggle | A all | D none | E expand | C collapse | ENTER done

> [x] v Overture (17/17)
    [x] Overture PLA Basic  (PLA, 205 C nozzle / 55 C bed)
    [ ] Overture Silk PLA  (PLA, 215 C nozzle / 55 C bed)
  [ ] > MarsWork (0/3)
  [x] > Polymaker (1/1)
```

Space toggles a brand (all its filaments) or a single filament, `A`/`D` select
all/none, `E`/`C` expand/collapse the focused brand, arrows (or `W`/`S`) move,
Enter finishes. Install only what you own, and remove single ones later with the
"Remove" menu entry.

## Editing a preset (advanced, beta)

Want different temperatures for a roll than the built-in preset uses? You do
not need to fork the repo or create a user profile in Creality Print. Under
**Advanced...** pick **Edit a preset**, choose the preset, choose where the edit
applies (**Creality Print preset**, **Printer library**, or **Both**), and type
the values you want:

```
key = value: temp = 235
key = value: bed = 70
key = value: retraction = 0.9
key = value: pressure_advance = 0.035
key = value: (empty line when done)
```

Short names work (`temp`, `bed`, `flow`, `retraction`, `density`, `cost`,
`pa`, ...) and any raw key can be used too (e.g. `filament_flow_ratio`). Your
edits are saved to `preset_overrides.json` next to `install.py` and applied on
top of the built-in values every time the preset is installed again - for
Creality Print and/or the printer library, whichever you chose.

To go back, use **Advanced... > Clear overrides for a preset**: it lists every
preset that has overrides (with the values), and resets one preset - or all of
them - to the built-in settings, then optionally reinstalls them.
The menu offers to install the preset right away with the new settings.

Non-interactive: `python install.py --action edit`.

## Non-interactive use

```powershell
python install.py --action cp --machine "Creality K3"
python install.py --action cp --machine "Creality K3,Creality K2 Plus"   # several models at once
python install.py --action cp --presets "Overture PLA Basic,Overture PETG"
python install.py --action remove --presets "Overture PETG"
python install.py --action printer --host 192.168.1.100
python install.py --action printer --dry-run --yes   # preview only
```

`--dry-run` shows exactly what would be written and changes nothing.
The printer is rebooted after writing so the new profiles load.

## Root access on the printer

These printers run Linux with a Dropbear SSH server:

1. Find the printer IP on the touchscreen (Settings -> Network) or in your
   router's client list.
2. `ssh root@<printer-ip>` from a PC on the same network.
3. You will be asked for the root password. Defaults differ by model and
   firmware, and this script does not print them. Check the Creality community
   wiki/forum for your exact model if you do not know it.
4. If SSH is refused, enable it in the printer settings first.
5. Change the password (`passwd`) once you are in.

Root access is powerful: a broken system file can brick the printer. Every write
the script does is preceded by a timestamped backup on the printer.

## Safety

- Creality Print config files are backed up as `*.bak-presets` next to the originals.
- The printer's `material_database.json` is backed up on the printer before any
  write, the new file is validated as JSON there, and only then moved into place.
- Nothing is uploaded anywhere. All work is local, PC <-> printer.

## Supported printers / slicers

| Thing | Status |
|-------|--------|
| Creality Print 8 | tested |
| Creality Print 7 | best-effort (detected automatically) |
| K3 | tested |
| K2 Plus | tested |
| K2, K2 Pro, K2 SE, K1 series, Ender series, ... | offered per model, marked "untested" in the picker |

The picker first lists the printers you have set up in Creality Print, then a
full list with the popular families on top. You pick a printer *model* only:
choosing, say, K2 Plus covers every nozzle size it has. If you test one of the
untested models and it works, add it to `TESTED_MACHINES` in `install.py`
(PRs welcome).

## Contributing

There are two easy ways to help, and both are welcome.

### 1. Ask for a profile (issue)

Missing a brand or filament? Open a [new issue](https://github.com/Talaxin/auto-filament-presets/issues/new/choose)
and use the "Profile request" template. Please include:

- the brand and exact filament name (as printed on the spool)
- the material type (PLA, PETG, TPU, ABS, ...)
- a link to the manufacturer's TDS (or the temperatures/speed limits from it)
- the printer and slicer you use

I'll add it to the built-in list and it will show up in the installer for everyone.

### 2. Send your own profile (pull request)

If you already tuned a profile for a brand that isn't included yet, you can
contribute it directly.

**What happens when you open a PR:**

1. GitHub shows the PR on the "Pull requests" tab with your branch and the
   template filled in. It stays open until it is merged or closed.
2. I (Talaxin) review the diff: the new entry in `FILAMENTS`, plausible values,
   and the checklist. I may comment and ask for changes.
3. Pushing more commits to the same branch updates the PR automatically.
4. When it looks good I click **Merge**, and your profile is on `main` for
   everyone (it also shows up in the next one-liner install).
5. If it is not a fit, I explain why and close it - nothing is lost, your fork
   keeps your work.

**How to prepare it:**

1. Fork this repository (the "Fork" button on GitHub).
2. Add your filament to `FILAMENTS` in `install.py` (name, material, vendor,
   density, cost, nozzle/bed temperatures, temperature range, volumetric speed).
   If it needs special flags, add them to `EXTRA` (see `PolyDissolve S1`).
3. Commit and push to your fork.
4. Open a pull request against `main` with the "Profile contribution" template.
5. I review it, click **Merge**, and it lands on GitHub for everyone.

By opening a pull request you agree that your contribution is licensed under
the same PolyForm Noncommercial license as the rest of the project.

Not sure how? Even a half-finished profile is useful. Open the PR and I'll help
clean it up.

## Note

This project was built with assistance from AI, but every change has been
thoroughly reviewed and tested on real hardware before release.

## License

[PolyForm Noncommercial 1.0.0](https://polyformproject.org/licenses/noncommercial/1.0.0):
free to use, modify and share for any noncommercial purpose (personal, hobby,
education, research, nonprofits, government). Commercial use and selling are
not allowed. See `LICENSE` for the full terms.

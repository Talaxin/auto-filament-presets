# One-liner bootstrap for creality-filament-presets:
#   irm https://raw.githubusercontent.com/Talaxin/creality-filament-presets/main/install.ps1 | iex
# Downloads the latest repo zip, and starts the interactive installer.
$ErrorActionPreference = 'Stop'
$zip = Join-Path $env:TEMP 'creality-filament-presets.zip'
$dir = Join-Path $env:TEMP 'creality-filament-presets-main'
$url = 'https://github.com/Talaxin/creality-filament-presets/archive/refs/heads/main.zip'

$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { $py = Get-Command py -ErrorAction SilentlyContinue }
if (-not $py) {
    Write-Host "Python was not found. Install it from https://www.python.org/downloads/ (tick 'Add to PATH') and run this again."
    return
}

Write-Host 'Downloading creality-filament-presets...'
Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
# If an earlier run left us inside the folder, step out so it can be replaced.
if ((Get-Location).Path -like "$dir*") { Set-Location $env:TEMP }
if (Test-Path $dir) { Remove-Item $dir -Recurse -Force }
Expand-Archive -Path $zip -DestinationPath $env:TEMP -Force
Set-Location $dir
& $py.Source install.py

# One-liner bootstrap for creality-filament-presets:
#   irm https://raw.githubusercontent.com/Talaxin/creality-filament-presets/main/install.ps1 | iex
# Downloads the latest repo zip into a fresh temp folder and starts the interactive installer.
$ErrorActionPreference = 'Stop'
$run = Join-Path $env:TEMP ('cfp-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
$zip = Join-Path $run 'repo.zip'
$url = 'https://github.com/Talaxin/creality-filament-presets/archive/refs/heads/main.zip'

$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { $py = Get-Command py -ErrorAction SilentlyContinue }
if (-not $py) {
    Write-Host "Python was not found. Install it from https://www.python.org/downloads/ (tick 'Add to PATH') and run this again."
    return
}

Write-Host 'Downloading creality-filament-presets...'
$origin = (Get-Location).Path
New-Item -ItemType Directory -Path $run -Force | Out-Null
Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
Expand-Archive -Path $zip -DestinationPath $run -Force
Set-Location (Join-Path $run 'creality-filament-presets-main')
# Run directly so the installer reads your keyboard. (Do not pipe $input here:
# when this script itself runs via `irm | iex`, $input is not empty.)
try {
    & $py.Source install.py
} finally {
    # leave the user back where they started, not in the downloaded copy
    Set-Location $origin
    Write-Host "Back in $origin"
}

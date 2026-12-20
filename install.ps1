# One-liner bootstrap for auto-filament-presets:
#   irm https://raw.githubusercontent.com/Talaxin/auto-filament-presets/beta/install.ps1 | iex   (beta)
#   irm https://raw.githubusercontent.com/Talaxin/auto-filament-presets/main/install.ps1 | iex   (stable)
# Downloads the latest repo zip into a fresh temp folder and starts the interactive installer.
# AFP_BRANCH picks which branch is downloaded (default: main).
param([string]$Branch = $env:AFP_BRANCH)
if (-not $Branch) { $Branch = 'main' }
$ErrorActionPreference = 'Stop'
$run = Join-Path $env:TEMP ('cfp-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
$zip = Join-Path $run 'repo.zip'
$url = "https://github.com/Talaxin/auto-filament-presets/archive/refs/heads/$Branch.zip"

$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { $py = Get-Command py -ErrorAction SilentlyContinue }
if (-not $py) {
    Write-Host "Python was not found. Install it from https://www.python.org/downloads/ (tick 'Add to PATH') and run this again."
    return
}

Write-Host "Downloading auto-filament-presets ($Branch)..."
$origin = (Get-Location).Path
New-Item -ItemType Directory -Path $run -Force | Out-Null
Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
Expand-Archive -Path $zip -DestinationPath $run -Force
Set-Location (Join-Path $run "auto-filament-presets-$Branch")
# Run directly so the installer reads your keyboard. (Do not pipe $input here:
# when this script itself runs via `irm | iex`, $input is not empty.)
try {
    & $py.Source install.py
} finally {
    # leave the user back where they started, not in the downloaded copy
    Set-Location $origin
    Write-Host "Back in $origin"
}

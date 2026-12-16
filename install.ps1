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
New-Item -ItemType Directory -Path $run -Force | Out-Null
Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
Expand-Archive -Path $zip -DestinationPath $run -Force
Set-Location (Join-Path $run 'creality-filament-presets-main')
# If answers were piped in, feed them line by line (prompts stay readable).
# Otherwise run normally so the installer reads your keyboard.
$answers = @($input)
if ($answers.Count -gt 0) {
    $answers | & $py.Source install.py
} else {
    & $py.Source install.py
}

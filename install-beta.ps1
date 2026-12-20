# One-liner for the beta branch:
#   irm https://raw.githubusercontent.com/Talaxin/auto-filament-presets/beta/install-beta.ps1 | iex
# Same installer as install.ps1, but downloads the beta code (Advanced menu etc.).
$ErrorActionPreference = 'Stop'
$had = Test-Path Env:AFP_BRANCH
$old = $env:AFP_BRANCH
$env:AFP_BRANCH = 'beta'
try {
    irm https://raw.githubusercontent.com/Talaxin/auto-filament-presets/beta/install.ps1 | iex
} finally {
    # leave your environment as it was
    if ($had) { $env:AFP_BRANCH = $old } else { Remove-Item Env:AFP_BRANCH -ErrorAction SilentlyContinue }
}

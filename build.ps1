# build.ps1 -- Full build script for Helminth Windows installer
#
# Prerequisites (BUILD machine only):
#   * Python 3.11+ with pip (and the project dev install)
#   * Inno Setup 6 -- free from https://jrsoftware.org/isdl.php
#     Default install path: C:\Program Files (x86)\Inno Setup 6\ISCC.exe
#
# Usage:
#   .\build.ps1
#
# Outputs:
#   dist\helminth.exe                 -- standalone frozen executable
#   dist\installer\HelminthSetup.exe  -- click-through Windows installer

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Write-Step([string]$msg) {
    Write-Host ""
    Write-Host "== $msg" -ForegroundColor Cyan
}
function Write-OK([string]$msg) {
    Write-Host "  OK: $msg" -ForegroundColor Green
}
function Write-Fail([string]$msg) {
    Write-Host "  FAIL: $msg" -ForegroundColor Red
    exit 1
}

# Locate the repo root
$RepoRoot = $PSScriptRoot
if (-not $RepoRoot) { $RepoRoot = (Get-Location).Path }
Set-Location $RepoRoot
Write-Host "Repo: $RepoRoot" -ForegroundColor DarkGray

# ---------------------------------------------------------------------------
# STEP 0 -- Install build dependencies
# ---------------------------------------------------------------------------
Write-Step "Installing build dependencies (Pillow, PyInstaller)"
pip install Pillow pyinstaller --quiet
if ($LASTEXITCODE -ne 0) { Write-Fail "pip install failed" }
Write-OK "Build deps ready"

# ---------------------------------------------------------------------------
# STEP 1 -- Generate icon if missing
# ---------------------------------------------------------------------------
Write-Step "Checking icon"
$IcoPath = Join-Path $RepoRoot "assets\helminth.ico"
if (-not (Test-Path $IcoPath)) {
    Write-Host "  Generating assets\helminth.ico ..." -ForegroundColor Yellow
    python assets\make_icon.py
    if ($LASTEXITCODE -ne 0) { Write-Fail "make_icon.py failed" }
}
Write-OK "Icon present: $IcoPath"

# ---------------------------------------------------------------------------
# STEP 2 -- PyInstaller freeze
# ---------------------------------------------------------------------------
Write-Step "Freezing with PyInstaller"
python -m PyInstaller helminth.spec --clean --noconfirm
if ($LASTEXITCODE -ne 0) { Write-Fail "PyInstaller build failed" }

$FrozenExe = Join-Path $RepoRoot "dist\helminth.exe"
if (-not (Test-Path $FrozenExe)) {
    Write-Fail "dist\helminth.exe not found after PyInstaller run"
}
$sizeMB = [math]::Round((Get-Item $FrozenExe).Length / 1MB, 1)
Write-OK "Frozen exe: $FrozenExe  ($sizeMB MB)"

# ---------------------------------------------------------------------------
# STEP 3 -- Quick smoke-test of the frozen exe
# ---------------------------------------------------------------------------
Write-Step "Smoke-testing frozen exe"

Write-Host "  Running: helminth.exe --version" -ForegroundColor DarkGray
$versionOut = & "$FrozenExe" --version 2>&1
Write-Host "  Output : $versionOut" -ForegroundColor White

Write-Host "  Running: helminth.exe --help" -ForegroundColor DarkGray
$helpOut = & "$FrozenExe" --help 2>&1
$helpStr = $helpOut -join " "
if ($helpStr -match "helminth") {
    Write-OK "Smoke test passed (--help returned expected output)"
} else {
    Write-Host "  Unexpected output: $helpStr" -ForegroundColor Yellow
    Write-Fail "Smoke test FAILED -- --help output did not contain 'helminth'"
}

# ---------------------------------------------------------------------------
# STEP 4 -- Find ISCC.exe (Inno Setup compiler)
# ---------------------------------------------------------------------------
Write-Step "Locating Inno Setup compiler (ISCC.exe)"

$IsccCandidates = @(
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    "C:\Program Files\Inno Setup 6\ISCC.exe",
    "C:\Program Files (x86)\Inno Setup 5\ISCC.exe",
    "C:\Program Files\Inno Setup 5\ISCC.exe"
)
$Iscc = $null
foreach ($c in $IsccCandidates) {
    if (Test-Path $c) { $Iscc = $c; break }
}
if (-not $Iscc) {
    $isccCmd = Get-Command ISCC -ErrorAction SilentlyContinue
    if ($isccCmd) { $Iscc = $isccCmd.Source }
}
if (-not $Iscc) {
    Write-Host ""
    Write-Host "  Inno Setup not found. Install it from:" -ForegroundColor Yellow
    Write-Host "  https://jrsoftware.org/isdl.php" -ForegroundColor Cyan
    Write-Host "  Then re-run build.ps1" -ForegroundColor Yellow
    Write-Fail "ISCC.exe not found"
}
Write-OK "Found: $Iscc"

# ---------------------------------------------------------------------------
# STEP 5 -- Compile installer with Inno Setup
# ---------------------------------------------------------------------------
Write-Step "Compiling installer with Inno Setup"
& "$Iscc" "installer.iss"
if ($LASTEXITCODE -ne 0) { Write-Fail "ISCC.exe failed" }

$InstallerExe = Join-Path $RepoRoot "dist\installer\HelminthSetup.exe"
if (-not (Test-Path $InstallerExe)) {
    Write-Fail "HelminthSetup.exe not found after ISCC run"
}
$iMB = [math]::Round((Get-Item $InstallerExe).Length / 1MB, 1)
Write-OK "Installer: $InstallerExe  ($iMB MB)"

# ---------------------------------------------------------------------------
# Done
# ---------------------------------------------------------------------------
Write-Host ""
Write-Host "=======================================================" -ForegroundColor Cyan
Write-Host "  BUILD COMPLETE" -ForegroundColor Green
Write-Host ""
Write-Host "  Standalone exe   : dist\helminth.exe" -ForegroundColor White
Write-Host "  Windows installer: dist\installer\HelminthSetup.exe" -ForegroundColor White
Write-Host "=======================================================" -ForegroundColor Cyan

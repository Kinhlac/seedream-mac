# Sets up and starts seedream on Windows. Run it through "Start Seedream.bat".
#
# First run: finds (or installs) Python 3.11+, creates .venv, installs the
# requirements and puts a "Seedream" shortcut on the desktop. Later runs just
# start the app and open it in the browser.

param([switch]$NoBrowser)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Venv = Join-Path $Root ".venv"
$VenvPython = Join-Path $Venv "Scripts\python.exe"
$Requirements = Join-Path $Root "requirements.txt"
$Marker = Join-Path $Venv ".requirements-installed"

function Fail($message) {
    Write-Host ""
    Write-Host "ERROR: $message" -ForegroundColor Red
    Write-Host ""
    Read-Host "Press Enter to close"
    exit 1
}

# A usable Python is 3.11+ and not the Microsoft Store stub, which only opens the Store.
function Test-Python($exe, $prefix) {
    try {
        $out = & $exe @prefix -c "import sys; print(sys.version_info >= (3, 11))" 2>$null
        return ($LASTEXITCODE -eq 0 -and "$out".Trim() -eq "True")
    } catch { return $false }
}

function Find-Python {
    $candidates = @(
        @{ Exe = "py"; Prefix = @("-3") },
        @{ Exe = "python"; Prefix = @() },
        @{ Exe = "python3"; Prefix = @() }
    )
    # Where winget/python.org put a per-user install, in case PATH is not refreshed yet.
    $installs = Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe" -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending
    foreach ($install in $installs) { $candidates += @{ Exe = $install.FullName; Prefix = @() } }

    foreach ($c in $candidates) {
        if (Test-Python $c.Exe $c.Prefix) { return $c }
    }
    return $null
}

Set-Location $Root
Write-Host "seedream" -ForegroundColor Cyan

if (-not (Test-Path $VenvPython)) {
    $python = Find-Python
    if (-not $python) {
        Write-Host "Python 3.11 or newer is not installed."
        if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
            Fail "Install Python from https://www.python.org/downloads/ (tick 'Add python.exe to PATH'), then run this again."
        }
        $answer = Read-Host "Install Python 3.12 now with winget? [Y/n]"
        if ($answer -match "^[nN]") { Fail "Python is required." }
        winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
        $python = Find-Python
        if (-not $python) { Fail "Python was installed but could not be found. Close this window and run Start Seedream again." }
    }

    Write-Host "Creating the virtual environment..."
    & $python.Exe @($python.Prefix) -m venv $Venv
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $VenvPython)) { Fail "Could not create $Venv" }
}

# Reinstall dependencies whenever requirements.txt changes.
$wanted = (Get-FileHash $Requirements -Algorithm SHA256).Hash
$have = if (Test-Path $Marker) { (Get-Content $Marker -Raw).Trim() } else { "" }
if ($wanted -ne $have) {
    Write-Host "Installing dependencies..."
    & $VenvPython -m pip install --disable-pip-version-check -q -r $Requirements
    if ($LASTEXITCODE -ne 0) { Fail "pip install failed (check your internet connection)." }
    Set-Content -Path $Marker -Value $wanted

    # First successful setup: add a desktop shortcut.
    $desktop = [Environment]::GetFolderPath("Desktop")
    $shortcutPath = Join-Path $desktop "Seedream.lnk"
    if (-not (Test-Path $shortcutPath)) {
        $shell = New-Object -ComObject WScript.Shell
        $shortcut = $shell.CreateShortcut($shortcutPath)
        $shortcut.TargetPath = Join-Path $Root "Start Seedream.bat"
        $shortcut.WorkingDirectory = $Root
        $shortcut.Description = "Start seedream"
        $shortcut.Save()
        Write-Host "Added a Seedream shortcut to your desktop."
    }
}

if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Host "note: ffmpeg not found, so video thumbnails are off (optional: winget install Gyan.FFmpeg)" -ForegroundColor DarkGray
}

Write-Host "Starting... keep this window open while you use seedream; close it to stop."
$appArgs = @((Join-Path $Root "seedream-web.py"))
if ($NoBrowser) { $appArgs += "--no-browser" }
& $VenvPython @appArgs
if ($LASTEXITCODE -ne 0) {
    Write-Host ""
    Write-Host "seedream stopped with an error (exit code $LASTEXITCODE)." -ForegroundColor Red
    Write-Host "If it says the port is in use, seedream is probably already running: open http://127.0.0.1:8754/"
    Read-Host "Press Enter to close"
}

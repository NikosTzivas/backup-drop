<#
  Backup Drop - Windows installer.

  Creates a private Python environment (.venv) inside the project folder, installs the
  dependencies, makes an icon and adds a Start Menu shortcut (and optionally a Desktop one).

  Run from the project folder, in PowerShell:
      powershell -ExecutionPolicy Bypass -File scripts\install-windows.ps1
      powershell -ExecutionPolicy Bypass -File scripts\install-windows.ps1 -Desktop
      powershell -ExecutionPolicy Bypass -File scripts\install-windows.ps1 -Uninstall
#>
param(
    [switch]$Desktop,
    [switch]$Uninstall
)
$ErrorActionPreference = "Stop"

$Root      = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Venv      = Join-Path $Root ".venv"
$PythonW   = Join-Path $Venv "Scripts\pythonw.exe"
$PythonExe = Join-Path $Venv "Scripts\python.exe"
$MainPy    = Join-Path $Root "app\main.py"
$Icon      = Join-Path $Root "app\ui\assets\logo.ico"
$StartMenu = Join-Path ([Environment]::GetFolderPath("Programs")) "Backup Drop.lnk"
$DesktopLnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "Backup Drop.lnk"

function Remove-Shortcuts {
    foreach ($lnk in @($StartMenu, $DesktopLnk)) {
        if (Test-Path $lnk) { Remove-Item $lnk -Force; Write-Host "Removed $lnk" }
    }
}

if ($Uninstall) {
    # Stop start-at-login first, then remove the shortcuts. Your settings and backups on Telegram are not touched.
    if (Test-Path $PythonExe) {
        & $PythonExe -I -c "import sys; sys.path.insert(0, r'$Root\app'); import autostart; autostart.disable()"
    }
    Remove-Shortcuts
    Write-Host "Backup Drop is uninstalled. Delete the project folder to remove the rest."
    Write-Host "Settings are kept in %APPDATA%\BackupDrop (delete it too if you want a clean slate)."
    exit 0
}

# 1. Find Python 3.10 or newer: the "py" launcher first, then "python" on PATH.
function Find-Python {
    $candidates = @(
        @{ Cmd = "py"; Args = @("-3") },
        @{ Cmd = "python"; Args = @() }
    )
    foreach ($c in $candidates) {
        if (-not (Get-Command $c.Cmd -ErrorAction SilentlyContinue)) { continue }
        try {
            $out = & $c.Cmd @($c.Args) -c "import sys; print(sys.version_info[0], sys.version_info[1])" 2>$null
            if ($LASTEXITCODE -ne 0) { continue }
            $parts = ($out | Select-Object -First 1).Trim().Split(" ")
            if ([int]$parts[0] -eq 3 -and [int]$parts[1] -ge 10) { return $c }
        } catch { continue }
    }
    return $null
}

$py = Find-Python
if (-not $py) {
    Write-Host "Python 3.10 or newer was not found." -ForegroundColor Red
    Write-Host "Install it from https://www.python.org/downloads/windows/ (tick 'Add python.exe to PATH'), then run this again."
    exit 1
}

# 2. Environment + dependencies.
if (-not (Test-Path $PythonExe)) {
    Write-Host "Creating the Python environment..."
    & $py.Cmd @($py.Args) -m venv $Venv
    if ($LASTEXITCODE -ne 0) { throw "Could not create the virtual environment." }
}
Write-Host "Installing dependencies (first time takes a minute)..."
& $PythonExe -m pip install --disable-pip-version-check --quiet --upgrade pip
& $PythonExe -m pip install --disable-pip-version-check --quiet -r (Join-Path $Root "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "pip could not install the dependencies." }

# 3. Icon (kept in the repo, but rebuilt here if it is missing).
if (-not (Test-Path $Icon)) {
    & $PythonExe -I -c "from PIL import Image; Image.open(r'$Root\app\ui\assets\logo.png').convert('RGBA').save(r'$Icon', sizes=[(16,16),(32,32),(48,48),(64,64),(128,128),(256,256)])"
}

# 4. Quick check that the app starts and prints its version.
$version = & $PythonExe -I $MainPy --version
if ($LASTEXITCODE -ne 0) { throw "The app did not start. Run:  $PythonExe $MainPy --version" }
Write-Host $version

# 5. Shortcuts. pythonw.exe = no console window.
function New-Shortcut($path) {
    $shell = New-Object -ComObject WScript.Shell
    $lnk = $shell.CreateShortcut($path)
    $lnk.TargetPath = $PythonW
    $lnk.Arguments = "-I `"$MainPy`""
    $lnk.WorkingDirectory = $Root
    $lnk.IconLocation = $Icon
    $lnk.Description = "Backup Drop"
    $lnk.Save()
    Write-Host "Created $path"
}
New-Shortcut $StartMenu
if ($Desktop) { New-Shortcut $DesktopLnk }

Write-Host ""
Write-Host "Done. Open 'Backup Drop' from the Start Menu."
Write-Host "Moving this folder breaks the shortcut: run this script again from the new place."

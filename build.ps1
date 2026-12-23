# Builds dist\ScreenRecorder-Setup-<version>.exe
# Usage:  powershell -ExecutionPolicy Bypass -File build.ps1 [-Version 1.0.0]
param([string]$Version = "1.0.0")
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# 1. Isolated Python environment with exactly the app's dependencies
if (-not (Test-Path ".build-venv\Scripts\python.exe")) {
    python -m venv .build-venv
    if ($LASTEXITCODE) { throw "Python 3.10+ (64-bit) is required to build." }
}
$py = ".build-venv\Scripts\python.exe"
& $py -m pip install --quiet --upgrade pip
& $py -m pip install --quiet -r requirements.txt pyinstaller
if ($LASTEXITCODE) { throw "pip install failed" }

# 2. Icon + version stamp
& $py installer\make_icon.py assets\icon.ico
$v = $Version.Split(".") + @("0", "0", "0")
$utf8 = New-Object System.Text.UTF8Encoding($false)   # UTF-8 without BOM
$vi = "$PSScriptRoot\installer\version_info.txt"
$txt = [IO.File]::ReadAllText($vi) `
    -replace "filevers=\([^)]*\)", "filevers=($($v[0]), $($v[1]), $($v[2]), 0)" `
    -replace "prodvers=\([^)]*\)", "prodvers=($($v[0]), $($v[1]), $($v[2]), 0)" `
    -replace "'(File|Product)Version', '[^']*'", "'`$1Version', '$Version'"
[IO.File]::WriteAllText($vi, $txt, $utf8)
$ap = "$PSScriptRoot\app.py"
$txt = [IO.File]::ReadAllText($ap) -replace 'APP_VERSION = "[^"]*"', "APP_VERSION = `"$Version`""
[IO.File]::WriteAllText($ap, $txt, $utf8)

# 3. Freeze the app (folder build: starts fast, fewer antivirus false alarms than one-file)
& $py -m PyInstaller installer\ScreenRecorder.spec --noconfirm --clean `
    --workpath build\pyinstaller\work --distpath build\pyinstaller\dist
if ($LASTEXITCODE) { throw "PyInstaller failed" }

# 4. Wrap it in a single setup .exe
$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
          "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
          "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 not found. Install it:  winget install JRSoftware.InnoSetup" }
& $iscc /Qp "/DAppVersion=$Version" installer\setup.iss
if ($LASTEXITCODE) { throw "Inno Setup failed" }

Get-Item "dist\ScreenRecorder-Setup-$Version.exe" | Select-Object Name, @{n="MB"; e={[math]::Round($_.Length / 1MB, 1)}}

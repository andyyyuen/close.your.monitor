# Build src\ScreenOff.py into a single-file exe:  <project root>\螢幕休眠器-Python版.exe
# Usage:  powershell -ExecutionPolicy Bypass -File src\build.ps1
# 用法：  powershell -ExecutionPolicy Bypass -File src\build.ps1
$ErrorActionPreference = "Stop"

$src  = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $src

# Output name is kept in ASCII here and assembled from code points, so this
# script stays readable no matter which code page PowerShell uses.
$exeName = -join ([char[]](0x87A2, 0x5E55, 0x4F11, 0x7720, 0x5668)) + "-Python" + (-join ([char[]](0x7248))) + ".exe"
$exe  = Join-Path $root $exeName
$proc = $exeName -replace '\.exe$', ''

$py = "C:\Users\andy8\AppData\Local\Programs\Python\Python314\python.exe"
if (-not (Test-Path $py)) { $py = "py" }
$pyArgsPrefix = @()
if ($py -eq "py") { $pyArgsPrefix = @("-3.14") }

$out  = Join-Path $env:TEMP "pyout"
$work = Join-Path $env:TEMP "pybuild"

# A running exe locks the file; close it first
Get-Process -Name $proc -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Milliseconds 300

& $py @pyArgsPrefix -m PyInstaller --noconfirm --onefile --noconsole `
    --icon (Join-Path $src "app.ico") --name ScreenOffPy `
    --distpath $out --workpath $work --specpath $work `
    (Join-Path $src "ScreenOff.py")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }

Copy-Item (Join-Path $out "ScreenOffPy.exe") $exe -Force

$info = Get-Item $exe
"OK -> {0}  ({1} MB)  {2}" -f $info.Name, [math]::Round($info.Length / 1MB, 1), $info.LastWriteTime

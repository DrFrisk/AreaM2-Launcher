# Сборка: портативный .exe и установщик  (запуск: powershell -ExecutionPolicy Bypass -File build_exe.ps1)
# Нужен Inno Setup 6: winget install JRSoftware.InnoSetup
Set-Location $PSScriptRoot
# версия берётся из launcher.py, чтобы не расходилась с установщиком
$Version = (Select-String -Path launcher.py -Pattern '^APP_VERSION = "([0-9.]+)"').Matches[0].Groups[1].Value
$tmp = Join-Path $env:TEMP "m2build"   # короткий путь: Inno Setup не открывает пути длиннее 260 символов
python -m venv build\venv
if (-not $?) { exit 1 }
& build\venv\Scripts\python.exe -m pip install --quiet -r requirements.txt pyinstaller
if ($LASTEXITCODE -ne 0) { exit 1 }

$common = @(
    "launcher.py", "--noconfirm", "--clean", "--windowed", "--name", "AreaM2Launcher",
    "--icon", "$PSScriptRoot\assets\icon.ico",
    "--add-data", "$PSScriptRoot\backgrounds;backgrounds",
    "--add-data", "$PSScriptRoot\assets;assets",
    "--add-data", "$PSScriptRoot\builds.json;.",
    "--collect-all", "customtkinter",
    "--collect-data", "minecraft_launcher_lib",
    "--collect-submodules", "dns",
    "--exclude-module", "PIL._avif",
    "--specpath", "build"
)
# 1) портативный .exe (один файл)
& build\venv\Scripts\pyinstaller.exe @common --onefile --workpath build\work --distpath dist
if ($LASTEXITCODE -ne 0) { exit 1 }
# 2) папка программы для установщика
& build\venv\Scripts\pyinstaller.exe @common --onedir --workpath "$tmp\work" --distpath "$tmp\app"
if ($LASTEXITCODE -ne 0) { exit 1 }

$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe") |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { Write-Error "Inno Setup не найден"; exit 1 }
Copy-Item installer.iss, assets\icon.ico -Destination $tmp -Force
& $iscc "/DAppVersion=$Version" /Qp "$tmp\installer.iss"
if ($LASTEXITCODE -ne 0) { exit 1 }
Copy-Item "$tmp\out\AreaM2Setup.exe" -Destination dist -Force

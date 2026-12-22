# Сборка лаунчера в один .exe  (запуск: powershell -ExecutionPolicy Bypass -File build_exe.ps1)
Set-Location $PSScriptRoot
python -m venv build\venv
if (-not $?) { exit 1 }
& build\venv\Scripts\python.exe -m pip install --quiet -r requirements.txt pyinstaller
if ($LASTEXITCODE -ne 0) { exit 1 }
& build\venv\Scripts\pyinstaller.exe launcher.py --noconfirm --clean --onefile --windowed --name AreaM2Launcher `
    --add-data "$PSScriptRoot\backgrounds;backgrounds" `
    --add-data "$PSScriptRoot\assets;assets" `
    --add-data "$PSScriptRoot\builds.json;." `
    --collect-all customtkinter `
    --collect-data minecraft_launcher_lib `
    --collect-submodules dns `
    --specpath build --workpath build\work --distpath dist
exit $LASTEXITCODE

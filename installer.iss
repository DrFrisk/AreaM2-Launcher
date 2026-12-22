; Установщик лаунчера (Inno Setup 6). Собирается скриптом build_exe.ps1
[Setup]
AppId={{6B0E3A52-7C1D-4E55-9C2A-A4E2F0C1B7D2}
AppName=AreaM2 Launcher
AppVersion={#AppVersion}
AppPublisher=AreaM2
DefaultDirName={localappdata}\Programs\AreaM2Launcher
DisableDirPage=no
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=out
OutputBaseFilename=AreaM2Setup
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\AreaM2Launcher.exe
Compression=lzma2/ultra64
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Messages]
ru.SelectDirLabel3=Лаунчер, игра и моды будут установлены в эту папку. Нужно около 2 ГБ свободного места.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "app\AreaM2Launcher\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\AreaM2 Launcher"; Filename: "{app}\AreaM2Launcher.exe"
Name: "{autodesktop}\AreaM2 Launcher"; Filename: "{app}\AreaM2Launcher.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\AreaM2Launcher.exe"; Description: "{cm:LaunchProgram,AreaM2 Launcher}"; Flags: nowait postinstall skipifsilent
; после тихого обновления из самого лаунчера — запустить его снова
Filename: "{app}\AreaM2Launcher.exe"; Flags: nowait skipifnotsilent

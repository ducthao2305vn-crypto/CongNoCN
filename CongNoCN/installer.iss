; Bộ cài đặt Windows cho CongNoCN (Inno Setup)
#define AppVer GetEnv("APP_VERSION")
[Setup]
AppId={{6A4E2C1B-5F3D-4C8E-9B7A-C0A9E1D2F3B4}
AppName=CongNoCN
AppVersion={#AppVer}
AppPublisher=CongNoCN
DefaultDirName={autopf}\CongNoCN
DefaultGroupName=CongNoCN
OutputDir=..\out
OutputBaseFilename=CongNoCN-Setup-{#AppVer}
Compression=lzma2
SolidCompression=yes
PrivilegesRequiredOverridesAllowed=dialog
UninstallDisplayIcon={app}\CongNoCN.exe
[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
[Tasks]
Name: "desktopicon"; Description: "Tạo biểu tượng ngoài Desktop"; GroupDescription: "Biểu tượng:"
[Files]
Source: "dist\CongNoCN\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
[Icons]
Name: "{group}\CongNoCN"; Filename: "{app}\CongNoCN.exe"
Name: "{autodesktop}\CongNoCN"; Filename: "{app}\CongNoCN.exe"; Tasks: desktopicon
[Run]
Filename: "{app}\CongNoCN.exe"; Description: "Mở CongNoCN"; Flags: nowait postinstall skipifsilent

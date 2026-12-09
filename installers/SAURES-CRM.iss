#define AppVersion "0.13.0"
[Setup]
AppId={{146D1E63-4882-4488-A37A-C02F021018C7}
AppName=SAURES CRM Desktop
AppVersion={#AppVersion}
AppPublisher=SAURES (project)
DefaultDirName={localappdata}\Programs\SAURES CRM
DefaultGroupName=SAURES CRM
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.19045
OutputDir=..\release
OutputBaseFilename=SAURES-CRM-Desktop-v0.13.0-Setup-x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\SAURES-CRM.exe
CloseApplications=yes
RestartApplications=no
[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"
[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked
[Files]
Source: "..\dist\SAURES-CRM\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\docs\DESKTOP-WORKFLOW.md"; DestDir: "{app}"; Flags: ignoreversion
[Icons]
Name: "{group}\SAURES CRM"; Filename: "{app}\SAURES-CRM.exe"
Name: "{autodesktop}\SAURES CRM"; Filename: "{app}\SAURES-CRM.exe"; Tasks: desktopicon
[Run]
Filename: "{app}\SAURES-CRM.exe"; Description: "{cm:LaunchProgram,SAURES CRM}"; Flags: nowait postinstall skipifsilent

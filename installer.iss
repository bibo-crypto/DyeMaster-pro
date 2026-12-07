#define ProjectRoot AddBackslash(SourcePath)
#define MyAppName "DyeMaster Pro"
#define MyAppVersion GetEnv("DYE_MASTER_VERSION")
#define MyAppPublisher "DyeMaster Pro"
#define MyAppExeName "DyeMasterPro.exe"
#define MyDistDir ProjectRoot + "dist\DyeMasterPro"

[Setup]
AppId={{E2A5D7B8-2F77-49D5-9B7D-5D7E706D4E91}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir={#ProjectRoot}installer_output
OutputBaseFilename=DyeMasterPro_Setup-{#MyAppVersion}
Compression=lzma
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop icon"; GroupDescription: "Additional icons:"

[Files]
; Copy the complete PyInstaller onedir output, including runtime files.
Source: "{#MyDistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
; Launch as the interactive user; installation does not require elevation.
; "unchecked": the box is offered but NOT ticked by default.  Starting a brand-new unsigned exe the
; instant ~1,600 files were written makes it race with the antivirus real-time/cloud scan of those
; files (Windows then reports "cannot access the specified device, path, or file").
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName}"; Flags: nowait postinstall skipifsilent runasoriginaluser unchecked

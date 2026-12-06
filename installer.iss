#define ProjectRoot AddBackslash(SourcePath)
#define MyAppName "DyeMaster Pro"
#define MyAppVersion GetEnv("DYE_MASTER_VERSION")
#if MyAppVersion == ""
  // Direct compilation falls back to the version embedded in the built application.
  #define MyAppVersion GetVersionNumbersString(AddBackslash(SourcePath) + "dist\DyeMasterPro\DyeMasterPro.exe")
  #define MyAppVersionInfo MyAppVersion
#else
  #define MyAppVersionInfo MyAppVersion + ".0"
#endif
#define MyAppPublisher "DyeMaster Pro"
#define MyAppContact "DyeMaster Pro support"
#define MyAppSupportURL "https://github.com/bibo-crypto/DyeMaster-pro"
#define MyAppUpdatesURL "https://github.com/bibo-crypto/DyeMaster-pro/releases"
#define MyAppExeName "DyeMasterPro.exe"
#define MyDistDir ProjectRoot + "dist\DyeMasterPro"

[Setup]
AppId={{E2A5D7B8-2F77-49D5-9B7D-5D7E706D4E91}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppSupportURL}
AppSupportURL={#MyAppSupportURL}
AppUpdatesURL={#MyAppUpdatesURL}
AppContact={#MyAppContact}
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
VersionInfoCompany={#MyAppPublisher}
VersionInfoProductName={#MyAppName}
VersionInfoDescription=DyeMaster Pro textile dyeing management application
VersionInfoCopyright=Copyright (C) DyeMaster Pro
VersionInfoVersion={#MyAppVersionInfo}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop icon"; GroupDescription: "Additional icons:"

[Files]
; Copy only the complete packaged application. Runtime data and databases are never source files.
Source: "{#MyDistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

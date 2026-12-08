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
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName}"; Flags: nowait postinstall skipifsilent runasoriginaluser unchecked; Check: CanLaunchNow

[Code]
{ Starting a brand-new, unsigned executable the moment ~1,600 files were written races with the antivirus
  (real-time scan / cloud analysis, e.g. Avast CyberCapture).  While the antivirus holds the file Windows
  answers CreateProcess with "code 5, Access is denied".  Instead of showing that raw error, wait until
  the executable can really be READ (a full SHA-1 read fails while it is held) and only offer the launch
  when it can.  Nothing here changes the files, the install location or any user data. }
var
  InstallFinished: Boolean;
  ExecutableReadable: Boolean;

function WaitUntilReadable(const FileName: String; Seconds: Integer): Boolean;
var
  Attempt: Integer;
  Digest: String;
begin
  Result := False;
  Attempt := 0;
  while (not Result) and (Attempt <= Seconds) do
  begin
    try
      Digest := GetSHA1OfFile(FileName);
      Result := True;
    except
      Log(Format('Not readable yet (attempt %d): %s - %s', [Attempt, FileName, GetExceptionMessage]));
    end;
    if not Result then
    begin
      Sleep(1000);
      Attempt := Attempt + 1;
    end;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ExePath: String;
begin
  if CurStep = ssPostInstall then
  begin
    ExePath := ExpandConstant('{app}\{#MyAppExeName}');
    ExecutableReadable := WaitUntilReadable(ExePath, 30);
    InstallFinished := True;
    if ExecutableReadable then
      Log('Executable readable after installation: ' + ExePath)
    else
    begin
      Log('Executable NOT readable after installation (antivirus hold?): ' + ExePath);
      if not WizardSilent then
        MsgBox('DyeMaster Pro was installed, but your antivirus is still checking DyeMasterPro.exe, so it ' +
               'cannot be started yet.' + #13#10#13#10 +
               'Start it from the Start menu or the desktop icon in a few minutes. If it stays blocked, ' +
               'allow it in your antivirus (restore it from quarantine / add an exception).',
               mbInformation, MB_OK);
    end;
  end;
end;

{ Used by the [Run] entry: before the installation has run (early evaluation) the option stays available. }
function CanLaunchNow: Boolean;
begin
  Result := (not InstallFinished) or ExecutableReadable;
end;

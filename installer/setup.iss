; Inno Setup script for AppDataCleaner-Setup.exe. Build dist\AppDataCleaner.exe first, then:
;   ISCC /DAppVersion=1.2.0 installer\setup.iss
; Installs for the current user only, so neither installing nor updating asks for
; administrator rights. The app's updater runs this same setup silently (updater.py).

#ifndef AppVersion
  #error Pass the version: ISCC /DAppVersion=1.2.0 installer\setup.iss
#endif
#ifndef NumericVersion
  #define NumericVersion "0.0.0.0"
#endif

#define AppName "AppData Cleaner"
#define AppExe "AppDataCleaner.exe"
#define AppUrl "https://github.com/LidoFen/appdata-cleaner"

[Setup]
; Never change AppId: Windows uses it to recognise an installed copy.
AppId={{A89A5F85-9BAE-4293-99F4-1AD4E3ADCC05}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=LidoFen
AppPublisherURL={#AppUrl}
AppSupportURL={#AppUrl}/issues
AppUpdatesURL={#AppUrl}/releases
VersionInfoVersion={#NumericVersion}
VersionInfoProductTextVersion={#AppVersion}
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#AppName}
DisableProgramGroupPage=yes
DisableDirPage=auto
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
SetupIconFile=..\icon.ico
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
; Close a copy that is still open instead of failing on the locked file. Not
; "force": that would also kill another program that is only reading the file.
CloseApplications=yes
RestartApplications=no
Compression=lzma2
SolidCompression=yes
OutputDir=..\dist
OutputBaseFilename=AppDataCleaner-Setup

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "pt"; MessagesFile: "compiler:Languages\Portuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "LidoFen.AppDataCleaner"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "LidoFen.AppDataCleaner"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: IsUpdate

[Registry]
; The app's own settings (window size, search depth): removed with the app.
Root: HKCU; Subkey: "Software\AppDataCleaner\AppDataCleaner"; Flags: dontcreatekey uninsdeletekey
Root: HKCU; Subkey: "Software\AppDataCleaner"; Flags: dontcreatekey uninsdeletekeyifempty

[UninstallDelete]
; What the app itself writes: drawn icons and downloaded updates.
Type: filesandordirs; Name: "{localappdata}\AppDataCleaner\ui"
Type: filesandordirs; Name: "{localappdata}\AppDataCleaner\updates"
Type: dirifempty; Name: "{localappdata}\AppDataCleaner"

[Code]
var
  Installed: Boolean;

function IsUpdate: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:relaunch|0}') = '1');
end;

{ A running .exe cannot be opened for writing. }
function AppIsRunning: Boolean;
var
  Exe: String;
  Stream: TFileStream;
begin
  Result := False;
  Exe := ExpandConstant('{app}\{#AppExe}');
  if not FileExists(Exe) then
    Exit;
  try
    Stream := TFileStream.Create(Exe, fmOpenReadWrite or fmShareDenyNone);
    Stream.Free;
  except
    Result := True;
  end;
end;

{ The updater starts this setup and then closes the app: give it time to finish
  on its own. If it does not, CloseApplications closes it. }
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Tries: Integer;
begin
  Result := '';
  Tries := 0;
  while IsUpdate and AppIsRunning and (Tries < 60) do
  begin
    Sleep(250);
    Tries := Tries + 1;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    Installed := True;
end;

{ An update that failed (a locked file, a full disk) must not leave the user
  without the app they had open: open the version that is still there. }
procedure DeinitializeSetup;
var
  Code: Integer;
begin
  if Installed or (ExpandConstant('{param:relaunch|0}') <> '1') then
    Exit;
  try
    Log('The update failed: opening the installed version again');
    Exec(ExpandConstant('{app}\{#AppExe}'), '', '', SW_SHOWNORMAL, ewNoWait, Code);
  except
    Log(GetExceptionMessage);
  end;
end;

{ Unlike the setup, the uninstaller does not close the app by itself. }
function InitializeUninstall: Boolean;
var
  Code: Integer;
begin
  Result := True;
  while Result and AppIsRunning do
  begin
    if UninstallSilent then
    begin
      Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM {#AppExe}', '', SW_HIDE, ewWaitUntilTerminated, Code);
      Sleep(1000);
      Exit;
    end;
    Result := MsgBox(FmtMessage(SetupMessage(msgUninstallAppRunningError), ['{#AppName}']),
      mbError, MB_OKCANCEL) = IDOK;
  end;
end;

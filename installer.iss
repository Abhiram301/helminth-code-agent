; installer.iss — Inno Setup 6 script for Helminth
;
; Produces: dist\installer\HelminthSetup.exe
; Compile with: ISCC.exe installer.iss
; (Inno Setup 6 must be installed on the BUILD machine only)

#define AppName     "Helminth"
#define AppVersion  "0.2.0"
#define AppPublisher "Helminth Project"
#define AppURL      "https://github.com/Abhiram301/helminth-code-agent"
#define AppExeName  "helminth.exe"

[Setup]
AppId={{A3F2B1C4-7E8D-4F9A-B2C3-D4E5F6A7B8C9}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
AppUpdatesURL={#AppURL}
; {localappdata}\Programs is the standard per-user install location on Windows
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
AllowNoIcons=yes
; Output to dist\installer\
OutputDir=dist\installer
OutputBaseFilename=HelminthSetup
SetupIconFile=assets\helminth.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName} {#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; No admin required — installs per-user, PATH goes to HKCU
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=commandline
; Tell Windows that PATH changed (broadcasts WM_SETTINGCHANGE)
ChangesEnvironment=yes
; Architecture
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Version info
VersionInfoVersion={#AppVersion}
VersionInfoDescription={#AppName} Installer
VersionInfoProductName={#AppName}
; Restart required message
CloseApplications=force

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
; Desktop shortcut — unchecked by default
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; The frozen standalone executable (built by PyInstaller)
Source: "dist\{#AppExeName}"; DestDir: "{app}"; Flags: ignoreversion
; Icon for shortcut use
Source: "assets\helminth.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
; Start Menu — launches helminth in a cmd window that stays open
Name: "{group}\{#AppName}"; Filename: "{cmd}"; Parameters: "/k ""{app}\{#AppExeName}"""; WorkingDir: "{userdesktop}"; IconFilename: "{app}\helminth.ico"; Comment: "Launch Helminth coding agent"
; Uninstaller entry in Start Menu
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
; Desktop shortcut (optional task above)
Name: "{autodesktop}\{#AppName}"; Filename: "{cmd}"; Parameters: "/k ""{app}\{#AppExeName}"""; IconFilename: "{app}\helminth.ico"; Tasks: desktopicon

[Registry]
; Add install dir to current user's PATH (no admin PATH to avoid UAC issues on per-user)
; Append {app} to HKCU\Environment\Path (do NOT set uninsdeletevalue — RemoveFromPath handles removal safely)
Root: HKCU; Subkey: "Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{app}"; Check: NeedsAddPath('{app}'); Flags: preservestringtype

[Run]
; "Launch Helminth now" checkbox on finish page
Filename: "{cmd}"; Parameters: "/k ""{app}\{#AppExeName}"""; Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent shellexec

[UninstallDelete]
; Remove any .pyc / cache files left behind inside {app}
Type: filesandordirs; Name: "{app}\__pycache__"
; Recursively remove the entire {app} directory to prevent leftover files from blocking reinstall
Type: filesandordirs; Name: "{app}"

[Code]
// ─── NeedsAddPath ──────────────────────────────────────────────────────────
// Returns True if Dir is not already present in the user PATH.
function NeedsAddPath(Dir: string): Boolean;
var
  OldPath: string;
begin
  if not RegQueryStringValue(HKCU, 'Environment', 'Path', OldPath) then
  begin
    Result := True;
    Exit;
  end;
  // Case-insensitive substring search
  Result := Pos(';' + Uppercase(Dir) + ';', ';' + Uppercase(OldPath) + ';') = 0;
end;

// ─── RemoveFromPath ─────────────────────────────────────────────────────────
// Safely removes exact {app} entries (case-insensitive, ';'-delimited) from user PATH on uninstall.
procedure RemoveFromPath(Dir: string);
var
  OldPath, Remaining, Entry, NewPath, NormDir: string;
  P: Integer;
begin
  if not RegQueryStringValue(HKCU, 'Environment', 'Path', OldPath) then Exit;
  NormDir := RemoveBackslashUnlessRoot(Trim(Dir));
  Remaining := OldPath;
  NewPath := '';

  while Remaining <> '' do
  begin
    P := Pos(';', Remaining);
    if P > 0 then
    begin
      Entry := Copy(Remaining, 1, P - 1);
      Delete(Remaining, 1, P);
    end
    else
    begin
      Entry := Remaining;
      Remaining := '';
    end;

    if CompareText(RemoveBackslashUnlessRoot(Trim(Entry)), NormDir) <> 0 then
    begin
      if NewPath <> '' then
        NewPath := NewPath + ';' + Entry
      else
        NewPath := Entry;
    end;
  end;

  if NewPath <> OldPath then
    RegWriteExpandStringValue(HKCU, 'Environment', 'Path', NewPath);
end;

// ─── Uninstall Prompt ────────────────────────────────────────────────────────
var
  RemoveData: Boolean;

function InitializeUninstall(): Boolean;
begin
  Result := True;
  // Prompt the user whether they want to remove saved data.
  // SuppressibleMsgBox safely defaults to 'idNo' if uninstall is run silently.
  if SuppressibleMsgBox('Do you want to remove Helminth configuration, credentials, and project history?' + #13#10#13#10 +
                        'If you choose Yes, the folder %USERPROFILE%\.helminth (API keys, project profiles, session history, and custom workflows) will be permanently deleted.' + #13#10 +
                        'Choose No if you plan to reinstall — your settings will be preserved.', 
                        mbConfirmation, MB_YESNO or MB_DEFBUTTON2, idNo) = idYes then
  begin
    RemoveData := True;
  end
  else
  begin
    RemoveData := False;
  end;
end;

// ─── CurUninstallStepChanged ─────────────────────────────────────────────────
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: string;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    // Remove {app} from user PATH
    RemoveFromPath(ExpandConstant('{app}'));

    // If user chose to delete all saved data, remove ~/.helminth/
    if RemoveData and (GetEnv('USERPROFILE') <> '') then
    begin
      // %USERPROFILE%\.helminth is the actual location used by the app
      DataDir := GetEnv('USERPROFILE') + '\.helminth';
      if DirExists(DataDir) then
        DelTree(DataDir, True, True, True);
    end;
  end;
end;

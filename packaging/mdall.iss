; Inno Setup: installs for the current user, without administrator rights.
#ifndef Version
  #error Run packaging/build.py, which passes the version
#endif

[Setup]
AppId={{8E0F6C3B-6C0B-4B0E-9B7D-2C1F0A6D5E41}
AppName=mdall
AppVersion={#Version}
AppPublisher=dennidalpos
AppPublisherURL=https://github.com/dennidalpos/mdall
DefaultDirName={autopf}\mdall
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
LicenseFile=..\dist\THIRD-PARTY.txt
OutputDir=..\dist
OutputBaseFilename=mdall-{#Version}-setup
SetupIconFile=..\src\mdall\gui\mdall.ico
UninstallDisplayIcon={app}\mdall-gui.exe
Compression=lzma2/normal
SolidCompression=yes
LZMANumBlockThreads=4
WizardStyle=modern
ChangesEnvironment=yes
CloseApplications=yes

[Languages]
Name: "it"; MessagesFile: "compiler:Languages\Italian.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
it.AddPath=Usa il comando "mdall" anche dal terminale
en.AddPath=Use the "mdall" command in the terminal too

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"
Name: "path"; Description: "{cm:AddPath}"

[InstallDelete]
; Files of an older version must not stay next to the new ones.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\mdall\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
Source: "..\dist\THIRD-PARTY.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\mdall"; Filename: "{app}\mdall-gui.exe"
Name: "{autodesktop}\mdall"; Filename: "{app}\mdall-gui.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{app}"; Tasks: path; Check: NotInPath

[Run]
Filename: "{app}\mdall-gui.exe"; Description: "{cm:LaunchProgram,mdall}"; Flags: nowait postinstall skipifsilent

[Code]
function UserPath(): String;
begin
  if not RegQueryStringValue(HKCU, 'Environment', 'Path', Result) then
    Result := '';
end;

function NotInPath(): Boolean;
begin
  Result := Pos(';' + Lowercase(ExpandConstant('{app}')) + ';', ';' + Lowercase(UserPath()) + ';') = 0;
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
var
  Value: String;
  At: Integer;
  Entry: String;
begin
  if Step <> usPostUninstall then
    exit;
  Entry := ';' + ExpandConstant('{app}');
  Value := UserPath();
  At := Pos(Lowercase(Entry) + ';', Lowercase(Value) + ';');
  if At > 0 then
  begin
    Delete(Value, At, Length(Entry));
    RegWriteExpandStringValue(HKCU, 'Environment', 'Path', Value);
  end;
end;

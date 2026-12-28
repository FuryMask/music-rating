[Setup]
AppId=MusicRating.FuryMask
AppName=Music Rating
AppVersion={#AppVersion}
AppPublisher=FuryMask
DefaultDirName={localappdata}\Programs\Music Rating
DefaultGroupName=Music Rating
UninstallDisplayIcon={app}\MusicRating.exe
SetupIconFile=..\app\resources\music-rating.ico
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
MinVersion=10.0
CloseApplications=yes
CloseApplicationsFilter=MusicRating.exe
RestartApplications=no
OutputDir=..\dist
OutputBaseFilename={#InstallerBase}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
russian.CloseMusicRating=Закройте Music Rating и повторите установку.
english.CloseMusicRating=Close Music Rating and try the installation again.

[Files]
Source: "..\dist\MusicRating.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\app\resources\music-rating.ico"; DestDir: "{app}"; Flags: ignoreversion

[Registry]
; Seed the last run for upgrades from builds which predate the news feed.
Root: HKCU; Subkey: "Software\Music Rating\Music Rating\news"; ValueType: string; ValueName: "lastVersion"; ValueData: "{code:InitialNewsVersion}"; Flags: createvalueifdoesntexist uninsdeletevalue

[Icons]
Name: "{autoprograms}\Music Rating"; Filename: "{app}\MusicRating.exe"; WorkingDir: "{app}"; IconFilename: "{app}\music-rating.ico"
Name: "{autodesktop}\Music Rating"; Filename: "{app}\MusicRating.exe"; WorkingDir: "{app}"; IconFilename: "{app}\music-rating.ico"

[Run]
Filename: "{app}\MusicRating.exe"; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,Music Rating}"; Flags: nowait postinstall skipifsilent runascurrentuser; BeforeInstall: ResetPythonEnvironment

[Code]
const
  ProcessQueryLimitedInformation = $1000;
  SynchronizeAccess = $100000;
  WM_CLOSE = $0010;
  WaitObject0 = 0;
  CloseTimeoutMs = 10000;

var
  TargetExecutable: String;
  RunningWindow: HWND;
  RunningProcess: THandle;
  PreviousVersion: String;

function EnumWindows(Callback, Param: NativeInt): BOOL;
  external 'EnumWindows@user32.dll stdcall';
function GetWindowText(Window: HWND; Text: String; Capacity: Integer): Integer;
  external 'GetWindowTextW@user32.dll stdcall';
function GetWindowThreadProcessId(Window: HWND; var ProcessId: DWORD): DWORD;
  external 'GetWindowThreadProcessId@user32.dll stdcall';
function OpenProcess(Access: DWORD; Inherit: BOOL; ProcessId: DWORD): THandle;
  external 'OpenProcess@kernel32.dll stdcall';
function QueryFullProcessImageName(Process: THandle; Flags: DWORD; Name: String; var Capacity: DWORD): BOOL;
  external 'QueryFullProcessImageNameW@kernel32.dll stdcall';
function CloseHandle(Handle: THandle): BOOL;
  external 'CloseHandle@kernel32.dll stdcall';
function PostMessage(Window: HWND; MessageId: UINT; WParam, LParam: NativeInt): BOOL;
  external 'PostMessageW@user32.dll stdcall';
function WaitForSingleObject(Handle: THandle; Milliseconds: DWORD): DWORD;
  external 'WaitForSingleObject@kernel32.dll stdcall';

function FindMusicRatingWindow(Window: HWND; Param: NativeInt): BOOL;
var
  Caption, ImagePath: String;
  CaptionLength: Integer;
  ProcessId, Capacity: DWORD;
  Process: THandle;
begin
  Result := True;
  SetLength(Caption, 64);
  CaptionLength := GetWindowText(Window, Caption, Length(Caption));
  if CompareText(Copy(Caption, 1, CaptionLength), 'Music Rating') <> 0 then
    Exit;
  if GetWindowThreadProcessId(Window, ProcessId) = 0 then
    Exit;
  Process := OpenProcess(ProcessQueryLimitedInformation or SynchronizeAccess, False, ProcessId);
  if Process = 0 then
    Exit;

  Capacity := 32768;
  SetLength(ImagePath, Capacity);
  if Boolean(QueryFullProcessImageName(Process, 0, ImagePath, Capacity)) and
     (CompareText(Copy(ImagePath, 1, Capacity), TargetExecutable) = 0) then
  begin
    RunningWindow := Window;
    RunningProcess := Process;
    Result := False;
  end
  else
    CloseHandle(Process);
end;

function InitialNewsVersion(Param: String): String;
begin
  Result := PreviousVersion;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Callback: NativeInt;
  WaitResult: DWORD;
begin
  Result := '';
  if not RegQueryStringValue(HKCU,
    'Software\Microsoft\Windows\CurrentVersion\Uninstall\MusicRating.FuryMask_is1',
    'DisplayVersion', PreviousVersion) then
    PreviousVersion := '{#AppVersion}';
  TargetExecutable := ExpandConstant('{app}\MusicRating.exe');
  Callback := CreateCallback(@FindMusicRatingWindow);
  repeat
    RunningProcess := 0;
    EnumWindows(Callback, 0);
    if RunningProcess = 0 then
      Exit;

    Log('Requesting a normal shutdown of ' + TargetExecutable);
    try
      PostMessage(RunningWindow, WM_CLOSE, 0, 0);
      WaitResult := WaitForSingleObject(RunningProcess, CloseTimeoutMs);
    finally
      CloseHandle(RunningProcess);
    end;
    if WaitResult <> WaitObject0 then
    begin
      Log('Music Rating did not exit before the installer deadline.');
      Result := CustomMessage('CloseMusicRating');
      Exit;
    end;
  until False;
end;

function SetEnvironmentVariable(lpName, lpValue: String): Boolean;
  external 'SetEnvironmentVariableW@kernel32.dll stdcall';

procedure ResetPythonEnvironment;
begin
  { Update installers started by older builds can inherit an expired extraction directory. }
  SetEnvironmentVariable('PYINSTALLER_RESET_ENVIRONMENT', '1');
end;

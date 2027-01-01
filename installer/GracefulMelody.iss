; 丝竹雅韵 (Graceful Melody) 0.5.0 — Commercial Lightweight Modular Windows Installer (Inno Setup 6)
; License: GNU General Public License v3.0 (GPL-3.0)
; Ultra-fast core installer (Native C++20/Qt6 + MuseScore 4.7.8 Core + Rust + HOMR OMR/Split/Jianpu) + In-App Extension Center

#define MyAppName "Graceful Melody"
#define MyAppDisplayNameZh "丝竹雅韵 (Graceful Melody)"
#define MyAppVersion "1.0.0-beta1"
#define MyAppPublisher "Wanyan Su"
#define MyAppURL "https://swy2018.github.io/graceful-melody-site/"
#define MyAppExeRel "bin\GracefulMelody.exe"
#define MyAppExeName "GracefulMelody.exe"
#define MyAppAssocExt1 ".musicxml"
#define MyAppAssocExt2 ".mxl"
#define MyAppAssocExt3 ".mscz"
#define MyAppAssocKey "GracefulMelody.ScoreFile"

[Setup]
AppId={{C94E8A12-5B7F-4D31-8E22-91F7A04C3B01}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL=https://afdian.com/a/swy2026
AppUpdatesURL=https://github.com/swy2018/graceful-melody-site/releases
VersionInfoVersion=0.9.99.12
VersionInfoTextVersion={#MyAppVersion}
VersionInfoCompany={#MyAppPublisher}
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion=0.9.99.12
VersionInfoProductTextVersion={#MyAppVersion}
VersionInfoDescription={#MyAppName} Native Studio Installer (x64)
VersionInfoCopyright=Copyright (C) 2026 Wanyan Su — 苏晚颜软件工作室出品 (GNU GPL v3.0)
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=auto
AllowNoIcons=yes
PrivilegesRequired=admin
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=GracefulMelody-1.0.0-beta1-Setup-x64
SetupIconFile=assets\app_icon.ico
UninstallDisplayIcon={app}\{#MyAppExeRel}
UninstallDisplayName={#MyAppDisplayNameZh}
Compression=lzma2/fast
SolidCompression=no
WizardStyle=modern
WizardImageFile=assets\wizard_side.bmp
WizardSmallImageFile=assets\wizard_small.bmp
WizardImageStretch=yes
WizardResizable=yes
WizardSizePercent=115,115
ShowLanguageDialog=yes
UsePreviousLanguage=no
UsePreviousTasks=no
ChangesAssociations=yes
CloseApplications=no
RestartApplications=no

[Languages]
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"; LicenseFile: "LICENSE_ZH.txt"
Name: "english"; MessagesFile: "compiler:Default.isl"; LicenseFile: "LICENSE_EN.txt"

[CustomMessages]
english.AssocScoreFiles=Associate .musicxml / .mxl / .mscz score files (double-click to open)
english.SaveAndClose=Cannot confirm the application is closed. Save your scores, exit Graceful Melody and retry.
chinesesimplified.SaveAndClose=无法确认程序已退出。请先保存乐谱并退出丝竹雅韵，再重试。
english.StatusCleaningOld=Cleaning previous runtime files before extraction, please wait...
chinesesimplified.StatusCleaningOld=正在清理旧版运行环境，随后开始释放文件，请稍候...
english.ConfirmRemoveUserData=Delete all files in the user data folders of this app as well?%n%nThese folders may contain exported scores, workspace files, extensions, soundfonts, settings and custom symbols. Yes permanently deletes these files. Confirm you have a backup first.%n%nChoose No to keep the files.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "assocfiles"; Description: "{cm:AssocScoreFiles}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; Clean legacy v0.1.x Flutter + duplicate MuseScore files cleanly on upgrade without touching %LOCALAPPDATA%\GracefulMelody\UserData
Type: files; Name: "{app}\graceful_melody.exe"
Type: files; Name: "{app}\flutter_windows.dll"
Type: files; Name: "{app}\url_launcher_windows_plugin.dll"
Type: files; Name: "{app}\file_selector_windows_plugin.dll"
Type: filesandordirs; Name: "{app}\data"
Type: filesandordirs; Name: "{app}\runtime\musescore4"
Type: filesandordirs; Name: "{app}\runtime\python"
Type: filesandordirs; Name: "{app}\runtime\app\src"
Type: filesandordirs; Name: "{app}\locale"
Type: filesandordirs; Name: "{app}\translations"
Type: filesandordirs; Name: "{app}\fonts\gracefulmelody"
Type: filesandordirs; Name: "{app}\runtime\audiveris"
Type: filesandordirs; Name: "{app}\runtime\app\models"

[Files]
Source: "stage_v2\*"; DestDir: "{app}"; Excludes: "*custom_symbols.json,*tier4*,*local_real*,*build_local_*,*.gguf,*symphony_score_studio*"; Flags: ignoreversion recursesubdirs createallsubdirs

[UninstallDelete]
; Remove runtime-generated caches inside {app} so uninstall leaves zero empty dirs
Type: filesandordirs; Name: "{app}\runtime\app\src"
Type: filesandordirs; Name: "{app}\runtime\python"

[Registry]
Root: HKA; Subkey: "Software\Classes\{#MyAppAssocExt1}\OpenWithProgids"; ValueType: string; ValueName: "{#MyAppAssocKey}"; ValueData: ""; Flags: uninsdeletevalue; Tasks: assocfiles
Root: HKA; Subkey: "Software\Classes\{#MyAppAssocExt2}\OpenWithProgids"; ValueType: string; ValueName: "{#MyAppAssocKey}"; ValueData: ""; Flags: uninsdeletevalue; Tasks: assocfiles
Root: HKA; Subkey: "Software\Classes\{#MyAppAssocExt3}\OpenWithProgids"; ValueType: string; ValueName: "{#MyAppAssocKey}"; ValueData: ""; Flags: uninsdeletevalue; Tasks: assocfiles
Root: HKA; Subkey: "Software\Classes\{#MyAppAssocKey}"; ValueType: string; ValueName: ""; ValueData: "Graceful Melody Sheet Music File"; Flags: uninsdeletekey; Tasks: assocfiles
Root: HKA; Subkey: "Software\Classes\{#MyAppAssocKey}\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\{#MyAppExeRel},0"; Tasks: assocfiles
Root: HKA; Subkey: "Software\Classes\{#MyAppAssocKey}\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeRel}"" ""%1"""; Tasks: assocfiles

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeRel}"; IconFilename: "{app}\{#MyAppExeRel}"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeRel}"; IconFilename: "{app}\{#MyAppExeRel}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeRel}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent

[Code]
const
  TH32CS_SNAPPROCESS = $00000002;
  PROCESS_QUERY_LIMITED_INFORMATION = $00001000;
  ERROR_NO_MORE_FILES = 18;
  INVALID_HANDLE_VALUE = $FFFFFFFF;

type
  TProcessEntry32W = record
    dwSize: DWORD;
    cntUsage: DWORD;
    th32ProcessID: DWORD;
    th32DefaultHeapID: DWORD;
    th32ModuleID: DWORD;
    cntThreads: DWORD;
    th32ParentProcessID: DWORD;
    pcPriClassBase: LongInt;
    dwFlags: DWORD;
    szExeFile: array[0..259] of WideChar;
  end;

function CreateToolhelp32Snapshot(dwFlags, th32ProcessID: DWORD): THandle;
  external 'CreateToolhelp32Snapshot@kernel32.dll stdcall';
function Process32FirstW(hSnapshot: THandle; var lppe: TProcessEntry32W): BOOL;
  external 'Process32FirstW@kernel32.dll stdcall';
function Process32NextW(hSnapshot: THandle; var lppe: TProcessEntry32W): BOOL;
  external 'Process32NextW@kernel32.dll stdcall';
function OpenProcess(dwDesiredAccess: DWORD; bInheritHandle: BOOL; dwProcessId: DWORD): THandle;
  external 'OpenProcess@kernel32.dll stdcall';
function QueryFullProcessImageNameW(hProcess: THandle; dwFlags: DWORD; lpExeName: string; var lpdwSize: DWORD): BOOL;
  external 'QueryFullProcessImageNameW@kernel32.dll stdcall';
function CloseHandle(hObject: THandle): BOOL;
  external 'CloseHandle@kernel32.dll stdcall';
function GetCurrentProcessId(): DWORD;
  external 'GetCurrentProcessId@kernel32.dll stdcall';

function EntryExeNameLower(const Entry: TProcessEntry32W): string;
var
  I: Integer;
begin
  Result := '';
  for I := 0 to 259 do
  begin
    if Entry.szExeFile[I] = #0 then
      Break;
    Result := Result + Entry.szExeFile[I];
  end;
  Result := LowerCase(Result);
end;

function IsKnownAppExe(const ExeNameLower: string): Boolean;
begin
  Result :=
    (ExeNameLower = 'gracefulmelody.exe') or
    (ExeNameLower = 'symscore_rs.exe') or
    (ExeNameLower = 'graceful_melody.exe');
end;

function TargetRunning(): Boolean;
var
  Snap, ProcHandle: THandle;
  Entry: TProcessEntry32W;
  SelfPid, BufSize, LastErr: DWORD;
  Buf, Prefix, Exe, BaseName: string;
  PathResolved: Boolean;
begin
  Result := True;
  SelfPid := GetCurrentProcessId();
  Prefix := LowerCase(AddBackslash(ExpandConstant('{app}')));
  Snap := CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
  if Snap = INVALID_HANDLE_VALUE then
  begin
    Log('Unable to verify running processes in target directory (snapshot failed)');
    Exit;
  end;
  try
    Entry.dwSize := SizeOf(Entry);
    if not Process32FirstW(Snap, Entry) then
    begin
      Log('Unable to verify running processes in target directory (Process32FirstW failed)');
      Exit;
    end;
    repeat
      if (Entry.th32ProcessID <> 0) and (Entry.th32ProcessID <> SelfPid) then
      begin
        BaseName := EntryExeNameLower(Entry);
        PathResolved := False;
        ProcHandle := OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, Entry.th32ProcessID);
        if ProcHandle <> 0 then
        begin
          try
            BufSize := 4096;
            SetLength(Buf, BufSize);
            if QueryFullProcessImageNameW(ProcHandle, 0, Buf, BufSize) then
            begin
              PathResolved := True;
              SetLength(Buf, BufSize);
              Exe := LowerCase(Buf);
              if (Pos(Prefix, Exe) = 1) and (Pos('unins', ExtractFileName(Exe)) <> 1) then
                Exit;
            end;
          finally
            CloseHandle(ProcHandle);
          end;
        end;
        // Fail closed if a known Graceful Melody binary cannot be inspected (e.g. cross-session/elevated)
        if (not PathResolved) and IsKnownAppExe(BaseName) then
        begin
          Log('Unable to inspect running known app process: ' + BaseName);
          Exit;
        end;
      end;
    until not Process32NextW(Snap, Entry);
    LastErr := DLLGetLastError;
    if LastErr = ERROR_NO_MORE_FILES then
      Result := False
    else
      Log('Process32NextW terminated abnormally, Win32 error=' + IntToStr(LastErr));
  finally
    CloseHandle(Snap);
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if TargetRunning() then
    Result := ExpandConstant('{cm:SaveAndClose}');
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
  begin
    WizardForm.StatusLabel.Caption := ExpandConstant('{cm:StatusCleaningOld}');
    WizardForm.FilenameLabel.Caption := '';
    WizardForm.Update;
  end;
end;

function InitializeUninstall(): Boolean;
begin
  Result := not TargetRunning();
  if not Result and not UninstallSilent then
    MsgBox(ExpandConstant('{cm:SaveAndClose}'), mbError, MB_OK);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  UserDataDir, RoamingConfigDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    UserDataDir := ExpandConstant('{localappdata}\GracefulMelody');
    RoamingConfigDir := ExpandConstant('{userappdata}\GracefulMelody');
    if (not UninstallSilent) and (DirExists(UserDataDir) or DirExists(RoamingConfigDir)) then
    begin
      if MsgBox(ExpandConstant('{cm:ConfirmRemoveUserData}'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      begin
        if DirExists(UserDataDir) then
          DelTree(UserDataDir, True, True, True);
        if DirExists(RoamingConfigDir) then
          DelTree(RoamingConfigDir, True, True, True);
      end;
    end;
  end;
end;

#define MyAppName "Lock账本"
#define MyAppVersion "1.3.10"
#define MyAppExeName "LockLedger.exe"
#ifndef AppSource
  #define AppSource "dist\LockLedger"
#endif
#ifndef GuardSource
  #define GuardSource "dist\LockLedgerBackup.exe"
#endif

[Setup]
AppId={{A1B2C3D4-5E6F-4A7B-8C9D-0E1F2A3B4C5D}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
VersionInfoVersion={#MyAppVersion}.0
AppPublisher=Lock Ledger
DefaultDirName={localappdata}\Programs\{#MyAppName}
UsePreviousAppDir=yes
DisableDirPage=auto
SetupMutex=LockLedger.Setup.122
DefaultGroupName={#MyAppName}
UninstallDisplayIcon={app}\{#MyAppExeName}
SetupIconFile=icon.ico
OutputDir=installer
OutputBaseFilename=LockLedgerSetup-{#MyAppVersion}
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
CloseApplications=no
RestartApplications=no
DisableProgramGroupPage=yes

[Languages]
Name: "chinesesimplified"; MessagesFile: "tools\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："

[Files]
Source: "{#GuardSource}"; Flags: dontcopy
Source: "{#AppSource}\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#AppSource}\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "启动 {#MyAppName}"; Flags: nowait postinstall skipifsilent unchecked
Filename: "{code:BackupFolder}"; Description: "打开备份文件夹"; Flags: shellexec nowait postinstall skipifsilent unchecked; Check: HasBackup

[Code]
var
  BackupName: String;
  SavedPath: TNewMemo;

function BackupFolder(Param: String): String;
begin
  Result := AddBackslash(GetEnv('APPDATA')) + 'GameLedger\backups';
end;

function HasBackup(): Boolean;
begin
  Result := BackupName <> '';
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Guard, Name, Database: String;
  Rc: Integer;
  Output: TExecOutput;
begin
  BackupName := '';
  Result := '未能完成账本检查，安装已暂停。原程序未替换，请检查权限和磁盘空间后重试。';
  if GetEnv('APPDATA') = '' then Exit;
  Database := AddBackslash(GetEnv('APPDATA')) + 'GameLedger\game_ledger.db';
  Guard := ExpandConstant('{tmp}\LockLedgerBackup.exe');
  try
    if not FileExists(Guard) then ExtractTemporaryFile('LockLedgerBackup.exe');
    if not ExecAndCaptureOutput(Guard, '', ExpandConstant('{tmp}'), SW_HIDE,
      ewWaitUntilTerminated, Rc, Output) then Exit;
    Log(Format('Ledger preflight result %d', [Rc]));
    case Rc of
      0: begin
        if Output.Error or (GetArrayLength(Output.StdOut) <> 1) then Exit;
        Name := Trim(Output.StdOut[0]);
        if Name = 'NO_LEDGER' then begin
          if FileExists(Database) then Exit;
          Log('No previous ledger. Setup will not create a database.');
        end else begin
          if (ExtractFileName(Name) <> Name) or
             (Pos('-before-install-{#MyAppVersion}-', Name) = 0) or (ExtractFileExt(Name) <> '.db') then Exit;
          if not FileExists(Database) or not FileExists(AddBackslash(BackupFolder('')) + Name) then Exit;
          BackupName := Name;
          Log('Verified ledger backup: ' + Name);
        end;
        Result := '';
      end;
      20: Result := 'Lock账本仍在运行。请先在窗口或系统托盘中选择「退出」，再重试安装。';
      21: Result := '账本正在使用中。请先关闭正在读写账本的程序，再重试安装。';
      22: Result := '账本不完整或格式不兼容。请保留整个 GameLedger 文件夹，使用原版核对。安装已暂停。';
      23: Result := '未能生成并核验完整备份。请检查磁盘空间、文件占用和备份目录权限，再重试。' + #13#10 + BackupFolder('');
      24: Result := '无法确认旧版是否已退出。请关闭账本后重新运行安装程序。';
    end;
  except
    Log('Ledger preflight failed: ' + GetExceptionMessage);
  end;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID <> wpFinished) or not HasBackup() then Exit;
  WizardForm.FinishedLabel.Caption := '旧账本已保留。可复制下方的完整备份路径。';
  WizardForm.AdjustLabelHeight(WizardForm.FinishedLabel);
  if not Assigned(SavedPath) then begin
    SavedPath := TNewMemo.Create(WizardForm);
    SavedPath.Parent := WizardForm.FinishedPage;
    SavedPath.Left := WizardForm.FinishedLabel.Left;
    SavedPath.Top := WizardForm.FinishedLabel.Top + WizardForm.FinishedLabel.Height + ScaleY(8);
    SavedPath.Width := WizardForm.FinishedLabel.Width;
    SavedPath.Height := ScaleY(82);
    SavedPath.ReadOnly := True;
    SavedPath.WordWrap := True;
    SavedPath.ScrollBars := ssVertical;
  end;
  SavedPath.Text := AddBackslash(BackupFolder('')) + BackupName;
  WizardForm.RunList.Top := SavedPath.Top + SavedPath.Height + ScaleY(12);
  WizardForm.RunList.Height := WizardForm.FinishedPage.ClientHeight - WizardForm.RunList.Top - ScaleY(8);
end;

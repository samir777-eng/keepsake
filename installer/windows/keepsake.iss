; keepsake for Windows: an unsigned Inno Setup 6 wizard.
; Welcome -> License (Apache-2.0) -> Options (Ollama) -> About you (name, pronoun) -> Project folders -> Vault
; -> Ready (Install) -> Installing -> What setup did (report) -> Done.
; Built by installer/windows/build.ps1 (CI only): it fills build\windows\plugin (the code-only payload from
; `minstall.py payload`), build\windows\python (the pinned, checksum-verified embeddable Python with python3.exe) and
; build\windows\app (the desktop app's keepsake.exe and its licences).
; Every step after copying files is `python3.exe -I minstall.py ...` (tested in test_install.py); this file only
; collects answers, copies files, puts the private Python on the user PATH where `minstall.py python-plan` says
; (first, last or not at all) and shows the report.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef BuildDir
  #define BuildDir "..\..\build\windows"
#endif
#define RepoDir "..\.."

[Setup]
AppId={{6F1B5C1E-3E0A-4C55-9C2B-6B0E5E2A7A41}
AppName=keepsake
AppVersion={#AppVersion}
AppVerName=keepsake {#AppVersion}
AppPublisher=keepsake contributors
AppComments=Local, private, human-approved long-term memory for Claude Code.
DefaultDirName={localappdata}\Programs\keepsake
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableWelcomePage=no
DisableReadyPage=no
PrivilegesRequired=lowest
LicenseFile={#RepoDir}\LICENSE
OutputDir={#BuildDir}\out
OutputBaseFilename=keepsake-setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ChangesEnvironment=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
UninstallDisplayName=keepsake
UninstallDisplayIcon={app}\app\keepsake.exe
SetupLogging=yes
; an upgrade replaces python3.exe and the plugin files, which a running hook, `mind serve` or Claude Code itself may
; hold open: Restart Manager names those programs and offers to close them (a silent install closes them), and a
; file still locked gets Inno's Retry / Ignore / Abort question; nothing is restarted afterwards
CloseApplications=yes
CloseApplicationsFilter=*.exe,*.dll,*.pyd,*.py
RestartApplications=no

[Messages]
WelcomeLabel2=This installs keepsake, local long-term memory for Claude Code, in your user account (no administrator rights).%n%nIt brings its own private Python, registers the keepsake plugin with Claude Code and asks a few setup questions. Your memory stays on this computer.%n%nClose Claude Code before you continue.
FinishedLabel=keepsake is installed. Restart Claude Code and open a new terminal so the hooks and the `mind` command are found.%n%nThe report on the previous page is saved as install-report.txt in [name]'s folder.

[InstallDelete]
; the payload and the private Python are replaced as a whole on an upgrade (code only: no data lives there)
Type: filesandordirs; Name: "{app}\plugin"
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\app"
Type: files; Name: "{app}\install-report.txt"

[Files]
Source: "{#BuildDir}\plugin\*"; DestDir: "{app}\plugin"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#BuildDir}\python\*"; DestDir: "{app}\python"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#BuildDir}\app\*"; DestDir: "{app}\app"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\keepsake"; Filename: "{app}\app\keepsake.exe"; Comment: "Review and approve Claude's memory rules"

[Run]
Filename: "{app}\app\keepsake.exe"; Parameters: "--hidden"; Description: "Start the keepsake app (it waits in the notification area)"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; the app first stops starting at login (its Run entry), then any copy still running from {app}\app is closed so its
; files can be deleted (only that path: another program called keepsake.exe is never touched)
Filename: "{app}\app\keepsake.exe"; Parameters: "--disable-autostart"; Flags: runhidden waituntilterminated; RunOnceId: "DisableAutostart"
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -NonInteractive -Command ""$exe = Join-Path $env:LOCALAPPDATA 'Programs\keepsake\app\keepsake.exe'; Get-Process -Name keepsake -ErrorAction SilentlyContinue | Where-Object {{ $_.Path -eq $exe } | Stop-Process -Force"""; Flags: runhidden waituntilterminated; RunOnceId: "CloseApp"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\plugin\__pycache__"
Type: filesandordirs; Name: "{app}\python\__pycache__"
Type: files; Name: "{app}\install-report.txt"

[Code]
var
  OptionsPage: TInputOptionWizardPage;
  NamePage: TInputQueryWizardPage;
  PronounPage: TInputOptionWizardPage;
  RootsPage: TInputQueryWizardPage;
  VaultAskPage: TInputOptionWizardPage;
  VaultDirPage: TInputDirWizardPage;
  ReportPage: TOutputMsgMemoWizardPage;

function Python3(): string;
begin
  Result := ExpandConstant('{app}\python\python3.exe');
end;

function Minstall(): string;
begin
  Result := '-I "' + ExpandConstant('{app}\plugin\minstall.py') + '" ';
end;

{ The user PATH (HKCU\Environment\Path) with every entry equal to Dir taken out, then Dir put first (Mode 1), last
  (Mode 2) or nowhere (Mode 0). The hooks run `python3`; review B4c I5: the private Python must not shadow a
  python3 of the user's own (Scoop, pyenv-win, conda) that can run keepsake. }
procedure SetUserPath(Dir: string; Mode: Integer);
var
  P, S, Part, Orig: string;
  I: Integer;
begin
  if not RegQueryStringValue(HKCU, 'Environment', 'Path', P) then
    P := '';
  Orig := P;
  S := '';
  P := P + ';';
  while P <> '' do
  begin
    I := Pos(';', P);
    Part := Copy(P, 1, I - 1);
    Delete(P, 1, I);
    if (Part <> '') and (Uppercase(RemoveBackslashUnlessRoot(Trim(Part))) <> Uppercase(Dir)) then
    begin
      if S <> '' then
        S := S + ';';
      S := S + Part;
    end;
  end;
  if Mode = 1 then
  begin
    if S <> '' then
      S := Dir + ';' + S
    else
      S := Dir;
  end;
  if Mode = 2 then
  begin
    if S <> '' then
      S := S + ';' + Dir
    else
      S := Dir;
  end;
  if S <> Orig then  { unchanged (or no Path value and nothing to add): leave the registry alone }
    RegWriteExpandStringValue(HKCU, 'Environment', 'Path', S);
end;

{ minstall.py python-plan decides (tested in test_install.py): exit 20 = the user's python3 works, PATH untouched;
  21 = none or the Store alias, private Python first; 22 = theirs cannot run keepsake, private Python last (the
  report says how to fix it). Anything else (it could not run): first, as before. }
procedure ApplyPythonPath(Report: string);
var
  Dir: string;
  ResultCode: Integer;
begin
  Dir := ExpandConstant('{app}\python');
  if not Exec(Python3(), Minstall() + 'python-plan --private "' + Dir + '" --report "' + Report + '"',
              ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    ResultCode := 21;
  Log('minstall python-plan exit code: ' + IntToStr(ResultCode));
  case ResultCode of
    20: SetUserPath(Dir, 0);
    22: SetUserPath(Dir, 2);
  else
    SetUserPath(Dir, 1);
  end;
end;

function ConfigExists(): Boolean;
var
  D: string;
begin
  { an approximation of keepsake's data dir rule, only to skip questions; minstall decides for real and never
    replaces an existing config }
  D := GetEnv('MIND_DATA_DIR');
  Result := ((D <> '') and FileExists(AddBackslash(D) + 'config.json'))
    or FileExists(ExpandConstant('{%USERPROFILE}\.claude\keepsake\config.json'))
    or FileExists(ExpandConstant('{%USERPROFILE}\.claude\mind\config.json'))
    or FileExists(ExpandConstant('{%USERPROFILE}\.claude\mind\index.db'));
end;

function NameProblem(N: string): string;
var
  I: Integer;
begin
  Result := '';
  N := Trim(N);
  if Length(N) > 40 then
  begin
    Result := 'The name is longer than 40 characters.';
    exit;
  end;
  for I := 1 to Length(N) do
    if Pos(N[I], '"`<>{}\[]()*#') > 0 then
    begin
      Result := 'The name cannot contain quotes, brackets, backslashes, * or #.';
      exit;
    end;
end;

procedure InitializeWizard();
begin
  OptionsPage := CreateInputOptionPage(wpLicense, 'Options', 'Recall by meaning (optional)',
    'keepsake finds memory notes by keywords. With Ollama and the embeddinggemma model (about 600 MB, ' +
    'installed with winget and downloaded now) it also finds them by meaning. Everything stays on this computer.',
    False, False);
  OptionsPage.Add('Install Ollama and download embeddinggemma');
  OptionsPage.Values[0] := False;

  NamePage := CreateInputQueryPage(OptionsPage.ID, 'About you', 'How should memory notes and dialogs call you?',
    'Leave it empty to be called "the user". You can change it later in config.json.');
  NamePage.Add('Your name:', False);

  PronounPage := CreateInputOptionPage(NamePage.ID, 'About you', 'Which pronoun should keepsake use for you?',
    'It is used in prompts and dialogs. It is never guessed from your name.', True, False);
  PronounPage.Add('they');
  PronounPage.Add('he');
  PronounPage.Add('she');
  PronounPage.SelectedValueIndex := 0;

  RootsPage := CreateInputQueryPage(PronounPage.ID, 'Project folders', 'Where do your projects live? (optional)',
    'Folders whose sub-folders are your projects, for example C:\Users\you\code. Leave the boxes empty to skip.');
  RootsPage.Add('Project folder 1:', False);
  RootsPage.Add('Project folder 2:', False);
  RootsPage.Add('Project folder 3:', False);

  VaultAskPage := CreateInputOptionPage(RootsPage.ID, 'Obsidian vault', 'Keep a browsable view of your memory? (optional)',
    'keepsake can keep an Obsidian vault in sync with your memory notes. You can add one later.', True, False);
  VaultAskPage.Add('No vault');
  VaultAskPage.Add('Yes, keep a vault in a folder I choose');
  VaultAskPage.SelectedValueIndex := 0;

  VaultDirPage := CreateInputDirPage(VaultAskPage.ID, 'Obsidian vault', 'Vault folder',
    'keepsake creates what it needs inside this folder.', False, '');
  VaultDirPage.Add('');
  VaultDirPage.Values[0] := ExpandConstant('{userdocs}\keepsake vault');

  ReportPage := CreateOutputMsgMemoPage(wpInstalling, 'What setup did', 'Read this before you close the wizard.',
    'If a step could not be done here, the exact command to run later is in this list.', '');
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := False;
  if (PageID = NamePage.ID) or (PageID = PronounPage.ID) or (PageID = RootsPage.ID) or (PageID = VaultAskPage.ID) or
     (PageID = VaultDirPage.ID) then
    Result := ConfigExists();
  if (PageID = VaultDirPage.ID) and (VaultAskPage.SelectedValueIndex <> 1) then
    Result := True;
end;

{ A project-folder box as typed or pasted: trimmed, without Explorer's "Copy as path" quotes, with \ separators. }
function CleanRoot(Value: string): string;
begin
  Result := Trim(Value);
  StringChangeEx(Result, '"', '', True);
  StringChangeEx(Result, '/', '\', True);
  Result := Trim(Result);
end;

{ A filled project-folder box must be a full path (C:\... or \\server\share); an empty box is skipped. }
function RootProblem(Value: string): string;
var
  V: string;
begin
  Result := '';
  V := CleanRoot(Value);
  if V = '' then
    Exit;
  if not (((Length(V) >= 3) and (Copy(V, 2, 2) = ':\') and (Pos(Uppercase(Copy(V, 1, 1)), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ') > 0))
          or (Copy(V, 1, 2) = '\\')) then
    Result := 'Project folders must be full paths, for example C:\Users\you\code. "' + V + '" is not.';
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Problem: string;
  I: Integer;
begin
  Result := True;
  if CurPageID = NamePage.ID then
  begin
    Problem := NameProblem(NamePage.Values[0]);
    if Problem <> '' then
    begin
      MsgBox(Problem, mbError, MB_OK);
      Result := False;
    end;
  end;
  if CurPageID = RootsPage.ID then
    for I := 0 to 2 do
    begin
      Problem := RootProblem(RootsPage.Values[I]);
      if Result and (Problem <> '') then
      begin
        MsgBox(Problem, mbError, MB_OK);
        Result := False;
      end;
    end;
  if (CurPageID = VaultDirPage.ID) and (Trim(VaultDirPage.Values[0]) = '') then
  begin
    MsgBox('Choose a folder for the vault, or go back and choose "No vault".', mbError, MB_OK);
    Result := False;
  end;
end;

procedure Put(var Lines: TArrayOfString; S: string);
var
  N: Integer;
begin
  N := GetArrayLength(Lines);
  SetArrayLength(Lines, N + 1);
  Lines[N] := S;
end;

procedure WriteAnswers(FileName: string);
var
  Lines: TArrayOfString;
  I: Integer;
begin
  SetArrayLength(Lines, 0);
  case PronounPage.SelectedValueIndex of
    1: Put(Lines, 'pronoun=he');
    2: Put(Lines, 'pronoun=she');
  else
    Put(Lines, 'pronoun=they');
  end;
  if Trim(NamePage.Values[0]) <> '' then
    Put(Lines, 'name=' + Trim(NamePage.Values[0]));
  for I := 0 to 2 do
    if CleanRoot(RootsPage.Values[I]) <> '' then
      Put(Lines, 'root=' + CleanRoot(RootsPage.Values[I]));
  if (VaultAskPage.SelectedValueIndex = 1) and (Trim(VaultDirPage.Values[0]) <> '') then
    Put(Lines, 'vault=' + Trim(VaultDirPage.Values[0]));
  if OptionsPage.Values[0] then
    Put(Lines, 'ollama=1');
  SaveStringsToUTF8File(FileName, Lines, False);
end;

{ The desktop app draws its window with Microsoft Edge WebView2. Microsoft's documented check ("Detect if a WebView2
  Runtime is already installed"): the pv value of the runtime's EdgeUpdate client key, per machine (32-bit view, which
  is WOW6432Node on 64-bit Windows) or per user, present and not empty or 0.0.0.0. Windows 11 and nearly every
  Windows 10 have it; when it is missing the report says so in one line. It never stops the install. }
function WebView2Installed(): Boolean;
var
  V: string;
begin
  Result := False;
  if RegQueryStringValue(HKLM32, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', V) then
    Result := (V <> '') and (V <> '0.0.0.0');
  if (not Result) and RegQueryStringValue(HKCU, 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', V) then
    Result := (V <> '') and (V <> '0.0.0.0');
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Answers, Report, Params: string;
  Lines: TArrayOfString;
  ResultCode, Show, I: Integer;
  Text: string;
begin
  if CurStep <> ssPostInstall then
    exit;
  Answers := ExpandConstant('{tmp}\answers.txt');
  Report := ExpandConstant('{app}\install-report.txt');
  WriteAnswers(Answers);
  ApplyPythonPath(Report);
  Params := Minstall() + 'setup --source "' + ExpandConstant('{app}\plugin') + '" --answers "' + Answers +
    '" --report "' + Report + '"';
  { the Ollama download shows its progress in a console window; otherwise nothing flashes on screen }
  if OptionsPage.Values[0] then
    Show := SW_SHOWNORMAL
  else
    Show := SW_HIDE;
  WizardForm.StatusLabel.Caption := 'Setting up keepsake and registering it with Claude Code...';
  if not Exec(Python3(), Params, ExpandConstant('{app}'), Show, ewWaitUntilTerminated, ResultCode) then
    SaveStringToFile(Report, 'The setup step could not start (' + SysErrorMessage(ResultCode) + ').' + #13#10 +
      'Run it later: "' + Python3() + '" ' + Params + #13#10, True);
  if not WebView2Installed() then
    SaveStringToFile(Report, 'The keepsake app needs Microsoft Edge WebView2, which is not installed: get the ' +
      'Evergreen Runtime from https://developer.microsoft.com/microsoft-edge/webview2/ (keepsake itself works without it).' + #13#10, True);
  Text := '';
  if LoadStringsFromFile(Report, Lines) then
    for I := 0 to GetArrayLength(Lines) - 1 do
      Text := Text + Lines[I] + #13#10;
  if Text = '' then
    Text := 'The setup step wrote no report (exit code ' + IntToStr(ResultCode) + ').';
  ReportPage.RichEditViewer.Lines.Text := Text;
  Log('minstall setup exit code: ' + IntToStr(ResultCode));
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  ResultCode: Integer;
begin
  if CurUninstallStep = usUninstall then
  begin
    { the same steps as `mind uninstall`: the plugin (only when it came from this folder), old hooks; data stays }
    if Exec(Python3(), Minstall() + 'unregister --source "' + ExpandConstant('{app}\plugin') + '"',
            ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ResultCode) and (ResultCode = 3) and
       not UninstallSilent() then
      MsgBox('keepsake could not remove itself from Claude Code (the claude command was not found or failed).' + #13#10 +
        'If it is still listed, run: claude plugin uninstall keepsake@keepsake', mbInformation, MB_OK);
    { the data question: a native dialog, Cancel (keep) is the default; never asked in a silent uninstall }
    if not UninstallSilent() then
      Exec(Python3(), Minstall() + 'purge-dialog', ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ResultCode);
  end;
  if CurUninstallStep = usPostUninstall then
    SetUserPath(ExpandConstant('{app}\python'), 0);
end;

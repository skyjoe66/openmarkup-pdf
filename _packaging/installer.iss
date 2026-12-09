; Inno Setup script for PeeDeeF.
; Build after PyInstaller:  iscc /DAppVersion=0.0.1 _packaging\installer.iss
; Output: _packaging\output\PeeDeeF-Setup-<version>.exe

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{8C3F5E2A-6B1D-4C8E-9A57-3E0D2B4F7A11}
AppName=PeeDeeF
AppVersion={#AppVersion}
AppPublisher=PeeDeeF
DefaultDirName={autopf}\PeeDeeF
DefaultGroupName=PeeDeeF
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=output
OutputBaseFilename=PeeDeeF-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\PeeDeeF.exe
SetupIconFile=..\peedeef\resources\peedeef.ico
; Tell Explorer to refresh file icons and the Open with list after install.
ChangesAssociations=yes
; Offer to close a running PeeDeeF so its files can be replaced.
CloseApplications=yes
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked
Name: "pdfassoc"; Description: "Add PeeDeeF to the ""Open with"" list for PDF files"; GroupDescription: "File types:"
; Adding a printer needs administrator rights, so this task alone shows a
; Windows permission prompt. The rest of the install stays per-user.
Name: "printer"; Description: "Add a ""PeeDeeF"" printer so any program can print into PeeDeeF (Windows asks for permission)"; GroupDescription: "Printer:"

[Files]
Source: "output\dist\PeeDeeF\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "printer.ps1"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
; The ID matches the one the app sets at start, so the pinned shortcut and the
; running window share one taskbar button.
Name: "{group}\PeeDeeF"; Filename: "{app}\PeeDeeF.exe"; AppUserModelID: "PeeDeeF.PeeDeeF"
Name: "{autodesktop}\PeeDeeF"; Filename: "{app}\PeeDeeF.exe"; AppUserModelID: "PeeDeeF.PeeDeeF"; Tasks: desktopicon

[Registry]
; Registers PeeDeeF as a PDF handler without taking over the default app.
; Windows 11 lets the user pick it under Settings > Apps > Default apps
; (File > Settings in PeeDeeF opens that page).
; File type: what a .pdf looks like and how it opens when PeeDeeF is the default.
Root: HKA; Subkey: "Software\Classes\PeeDeeF.Document"; ValueType: string; ValueName: ""; ValueData: "PDF Document"; Flags: uninsdeletekey; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Classes\PeeDeeF.Document"; ValueType: string; ValueName: "FriendlyTypeName"; ValueData: "PDF Document"; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Classes\PeeDeeF.Document\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: """{app}\PeeDeeF.exe"",0"; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Classes\PeeDeeF.Document\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\PeeDeeF.exe"" ""%1"""; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Classes\.pdf\OpenWithProgids"; ValueType: string; ValueName: "PeeDeeF.Document"; ValueData: ""; Flags: uninsdeletevalue; Tasks: pdfassoc
; App entry: name and icon in the Open with list.
Root: HKA; Subkey: "Software\Classes\Applications\PeeDeeF.exe"; ValueType: string; ValueName: "FriendlyAppName"; ValueData: "PeeDeeF"; Flags: uninsdeletekey; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Classes\Applications\PeeDeeF.exe\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: """{app}\PeeDeeF.exe"",0"; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Classes\Applications\PeeDeeF.exe\SupportedTypes"; ValueType: string; ValueName: ".pdf"; ValueData: ""; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Classes\Applications\PeeDeeF.exe\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\PeeDeeF.exe"" ""%1"""; Tasks: pdfassoc
; Default apps page. Kept apart from Software\PeeDeeF\PeeDeeF, where the app
; stores its settings, so uninstalling removes only what the installer added.
Root: HKA; Subkey: "Software\PeeDeeF\Capabilities"; ValueType: string; ValueName: "ApplicationName"; ValueData: "PeeDeeF"; Flags: uninsdeletekey; Tasks: pdfassoc
Root: HKA; Subkey: "Software\PeeDeeF\Capabilities"; ValueType: string; ValueName: "ApplicationDescription"; ValueData: "Read, mark up, redact and fill PDF files."; Tasks: pdfassoc
Root: HKA; Subkey: "Software\PeeDeeF\Capabilities"; ValueType: string; ValueName: "ApplicationIcon"; ValueData: """{app}\PeeDeeF.exe"",0"; Tasks: pdfassoc
Root: HKA; Subkey: "Software\PeeDeeF\Capabilities\FileAssociations"; ValueType: string; ValueName: ".pdf"; ValueData: "PeeDeeF.Document"; Tasks: pdfassoc
Root: HKA; Subkey: "Software\RegisteredApplications"; ValueType: string; ValueName: "PeeDeeF"; ValueData: "Software\PeeDeeF\Capabilities"; Flags: uninsdeletevalue; Tasks: pdfassoc
; Printer helper starts at sign-in. Per user, because the printer writes into
; this user's PeeDeeF folder.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "PeeDeeF Printer Helper"; ValueData: """{app}\PeeDeeFPrint.exe"""; Flags: uninsdeletevalue; Tasks: printer

[Run]
Filename: "{app}\PeeDeeFPrint.exe"; Flags: nowait runasoriginaluser; Tasks: printer
Filename: "{app}\PeeDeeF.exe"; Description: "Launch PeeDeeF"; Flags: nowait postinstall skipifsilent
Filename: "ms-settings:defaultapps?registeredAppUser=PeeDeeF"; Description: "Open Windows Settings to make PeeDeeF the default PDF app"; Flags: shellexec nowait postinstall skipifsilent unchecked; Tasks: pdfassoc

[UninstallDelete]
Type: filesandordirs; Name: "{localappdata}\PeeDeeF\PeeDeeF\print"

[Code]
const
  PrinterKey = 'SYSTEM\CurrentControlSet\Control\Print\Printers\PeeDeeF';

{ Folder the printer writes to: the app's own data folder, so the helper and
  PeeDeeF can read it without extra permissions. }
function PrintFolder(): String;
begin
  Result := ExpandConstant('{localappdata}\PeeDeeF\PeeDeeF\print');
end;

function PortPath(): String;
begin
  Result := PrintFolder() + '\PeeDeeF-print.pdf';
end;

function PrinterExists(): Boolean;
begin
  Result := RegKeyExists(HKLM, PrinterKey);
end;

{ True when the printer is already set up for this user, so an update does
  not ask for permission again. }
function PrinterIsCurrent(): Boolean;
var
  Port: String;
begin
  Result := RegQueryStringValue(HKLM, PrinterKey, 'Port', Port) and
    (CompareText(Port, PortPath()) = 0);
end;

procedure StopPrinterHelper();
var
  Code: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM PeeDeeFPrint.exe', '', SW_HIDE,
    ewWaitUntilTerminated, Code);
end;

{ Runs printer.ps1 with administrator rights. Shows the Windows permission
  prompt unless setup is already elevated. }
function RunPrinterScript(const Args: String): Boolean;
var
  Code: Integer;
  Shell, Params: String;
begin
  ForceDirectories(PrintFolder());
  Shell := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
  Params := '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' +
    ExpandConstant('{app}\printer.ps1') + '" ' + Args +
    ' -LogPath "' + PrintFolder() + '\printer-setup.log"';
  if IsAdmin() then
    Result := Exec(Shell, Params, '', SW_HIDE, ewWaitUntilTerminated, Code)
  else
    Result := ShellExec('runas', Shell, Params, '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  { The helper runs from the install folder; stop it so it can be replaced. }
  StopPrinterHelper();
  Result := '';
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep <> ssPostInstall then
    Exit;
  if WizardIsTaskSelected('printer') then
  begin
    if PrinterIsCurrent() then
      Log('PeeDeeF printer already set up')
    else
    begin
      RunPrinterScript('-Action Install -PortPath "' + PortPath() + '"');
      if not PrinterExists() then
        SuppressibleMsgBox('The PeeDeeF printer was not added.' + #13#10#13#10 +
          'To add it, run this installer again, keep "Add a PeeDeeF printer" checked, ' +
          'and choose Yes when Windows asks for permission.' + #13#10#13#10 +
          'Details: ' + PrintFolder() + '\printer-setup.log', mbInformation, MB_OK, IDOK);
    end;
  end
  else if PrinterExists() then
    { The user unticked the printer on an update: take it away again. }
    RunPrinterScript('-Action Uninstall');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep <> usUninstall then
    Exit;
  StopPrinterHelper();
  if PrinterExists() then
  begin
    RunPrinterScript('-Action Uninstall');
    if PrinterExists() then
      SuppressibleMsgBox('The PeeDeeF printer could not be removed. You can remove it in ' +
        'Settings > Bluetooth & devices > Printers & scanners.', mbInformation, MB_OK, IDOK);
  end;
end;

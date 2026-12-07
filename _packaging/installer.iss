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

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked
Name: "pdfassoc"; Description: "Add PeeDeeF to the ""Open with"" list for PDF files"; GroupDescription: "File types:"

[Files]
Source: "output\dist\PeeDeeF\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\PeeDeeF"; Filename: "{app}\PeeDeeF.exe"
Name: "{autodesktop}\PeeDeeF"; Filename: "{app}\PeeDeeF.exe"; Tasks: desktopicon

[Registry]
; Registers PeeDeeF as a PDF handler without taking over the default app.
; Windows 11 lets the user pick it under Settings > Apps > Default apps.
Root: HKA; Subkey: "Software\Classes\PeeDeeF.Document"; ValueType: string; ValueName: ""; ValueData: "PDF Document"; Flags: uninsdeletekey; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Classes\PeeDeeF.Document\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\PeeDeeF.exe"" ""%1"""; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Classes\.pdf\OpenWithProgids"; ValueType: string; ValueName: "PeeDeeF.Document"; ValueData: ""; Flags: uninsdeletevalue; Tasks: pdfassoc

[Run]
Filename: "{app}\PeeDeeF.exe"; Description: "Launch PeeDeeF"; Flags: nowait postinstall skipifsilent

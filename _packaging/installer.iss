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
AppPublisher=Joe Caridi
AppCopyright=Copyright (C) 2026 Joe Caridi
AppPublisherURL=https://github.com/skyjoe66/peedeef
AppSupportURL=https://github.com/skyjoe66/peedeef/issues
AppUpdatesURL=https://github.com/skyjoe66/peedeef/releases
VersionInfoVersion={#AppVersion}
VersionInfoCompany=Joe Caridi
VersionInfoCopyright=Copyright (C) 2026 Joe Caridi
VersionInfoDescription=PeeDeeF Setup
; GNU AGPL v3 shown before install. build.ps1 writes this CRLF copy of LICENSE.
LicenseFile=output\LICENSE.txt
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

[Files]
Source: "output\dist\PeeDeeF\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; License and notices next to PeeDeeF.exe as well as inside _internal, where the app reads them.
Source: "output\LICENSE.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\licenses\THIRD_PARTY_NOTICES.txt"; DestDir: "{app}"; Flags: ignoreversion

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

[Run]
Filename: "{app}\PeeDeeF.exe"; Description: "Launch PeeDeeF"; Flags: nowait postinstall skipifsilent
Filename: "ms-settings:defaultapps?registeredAppUser=PeeDeeF"; Description: "Open Windows Settings to make PeeDeeF the default PDF app"; Flags: shellexec nowait postinstall skipifsilent unchecked; Tasks: pdfassoc

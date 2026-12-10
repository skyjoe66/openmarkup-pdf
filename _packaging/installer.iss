; Inno Setup script for OpenMarkup PDF.
; Build after PyInstaller:  iscc /DAppVersion=0.0.1 _packaging\installer.iss
; Output: _packaging\output\OpenMarkupPDF-Setup-<version>.exe

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{8C3F5E2A-6B1D-4C8E-9A57-3E0D2B4F7A11}
AppName=OpenMarkup PDF
AppVersion={#AppVersion}
AppPublisher=Joe Caridi
AppCopyright=Copyright (C) 2026 Joe Caridi
AppPublisherURL=https://github.com/skyjoe66/openmarkup-pdf
AppSupportURL=https://github.com/skyjoe66/openmarkup-pdf/issues
AppUpdatesURL=https://github.com/skyjoe66/openmarkup-pdf/releases
VersionInfoVersion={#AppVersion}
VersionInfoCompany=Joe Caridi
VersionInfoCopyright=Copyright (C) 2026 Joe Caridi
VersionInfoDescription=OpenMarkup PDF Setup
; GNU AGPL v3 shown before install. build.ps1 writes this CRLF copy of LICENSE.
LicenseFile=output\LICENSE.txt
DefaultDirName={autopf}\OpenMarkup PDF
DefaultGroupName=OpenMarkup PDF
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=output
OutputBaseFilename=OpenMarkupPDF-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\OpenMarkupPDF.exe
SetupIconFile=..\openmarkup\resources\openmarkup.ico
; Tell Explorer to refresh file icons and the Open with list after install.
ChangesAssociations=yes
; Offer to close a running OpenMarkup PDF so its files can be replaced.
CloseApplications=yes
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked
Name: "pdfassoc"; Description: "Add OpenMarkup PDF to the ""Open with"" list for PDF files"; GroupDescription: "File types:"

[Files]
Source: "output\dist\OpenMarkupPDF\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; License and notices next to OpenMarkupPDF.exe as well as inside _internal, where the app reads them.
Source: "output\LICENSE.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\licenses\THIRD_PARTY_NOTICES.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
; The ID matches the one the app sets at start, so the pinned shortcut and the
; running window share one taskbar button.
Name: "{group}\OpenMarkup PDF"; Filename: "{app}\OpenMarkupPDF.exe"; AppUserModelID: "OpenMarkupPDF.OpenMarkupPDF"
Name: "{autodesktop}\OpenMarkup PDF"; Filename: "{app}\OpenMarkupPDF.exe"; AppUserModelID: "OpenMarkupPDF.OpenMarkupPDF"; Tasks: desktopicon

[Registry]
; Registers OpenMarkup PDF as a PDF handler without taking over the default app.
; Windows 11 lets the user pick it under Settings > Apps > Default apps
; (File > Settings in OpenMarkup PDF opens that page).
; File type: what a .pdf looks like and how it opens when OpenMarkup PDF is the default.
Root: HKA; Subkey: "Software\Classes\OpenMarkupPDF.Document"; ValueType: string; ValueName: ""; ValueData: "PDF Document"; Flags: uninsdeletekey; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Classes\OpenMarkupPDF.Document"; ValueType: string; ValueName: "FriendlyTypeName"; ValueData: "PDF Document"; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Classes\OpenMarkupPDF.Document\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: """{app}\OpenMarkupPDF.exe"",0"; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Classes\OpenMarkupPDF.Document\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\OpenMarkupPDF.exe"" ""%1"""; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Classes\.pdf\OpenWithProgids"; ValueType: string; ValueName: "OpenMarkupPDF.Document"; ValueData: ""; Flags: uninsdeletevalue; Tasks: pdfassoc
; App entry: name and icon in the Open with list.
Root: HKA; Subkey: "Software\Classes\Applications\OpenMarkupPDF.exe"; ValueType: string; ValueName: "FriendlyAppName"; ValueData: "OpenMarkup PDF"; Flags: uninsdeletekey; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Classes\Applications\OpenMarkupPDF.exe\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: """{app}\OpenMarkupPDF.exe"",0"; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Classes\Applications\OpenMarkupPDF.exe\SupportedTypes"; ValueType: string; ValueName: ".pdf"; ValueData: ""; Tasks: pdfassoc
Root: HKA; Subkey: "Software\Classes\Applications\OpenMarkupPDF.exe\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\OpenMarkupPDF.exe"" ""%1"""; Tasks: pdfassoc
; Default apps page. Kept apart from Software\OpenMarkupPDF\OpenMarkupPDF, where the app
; stores its settings, so uninstalling removes only what the installer added.
Root: HKA; Subkey: "Software\OpenMarkupPDF\Capabilities"; ValueType: string; ValueName: "ApplicationName"; ValueData: "OpenMarkup PDF"; Flags: uninsdeletekey; Tasks: pdfassoc
Root: HKA; Subkey: "Software\OpenMarkupPDF\Capabilities"; ValueType: string; ValueName: "ApplicationDescription"; ValueData: "Read, mark up, redact and fill PDF files."; Tasks: pdfassoc
Root: HKA; Subkey: "Software\OpenMarkupPDF\Capabilities"; ValueType: string; ValueName: "ApplicationIcon"; ValueData: """{app}\OpenMarkupPDF.exe"",0"; Tasks: pdfassoc
Root: HKA; Subkey: "Software\OpenMarkupPDF\Capabilities\FileAssociations"; ValueType: string; ValueName: ".pdf"; ValueData: "OpenMarkupPDF.Document"; Tasks: pdfassoc
Root: HKA; Subkey: "Software\RegisteredApplications"; ValueType: string; ValueName: "OpenMarkupPDF"; ValueData: "Software\OpenMarkupPDF\Capabilities"; Flags: uninsdeletevalue; Tasks: pdfassoc

[Run]
Filename: "{app}\OpenMarkupPDF.exe"; Description: "Launch OpenMarkup PDF"; Flags: nowait postinstall skipifsilent
Filename: "ms-settings:defaultapps?registeredAppUser=OpenMarkupPDF"; Description: "Open Windows Settings to make OpenMarkup PDF the default PDF app"; Flags: shellexec nowait postinstall skipifsilent unchecked; Tasks: pdfassoc

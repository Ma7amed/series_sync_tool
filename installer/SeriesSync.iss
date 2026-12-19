; Inno Setup script for the Series Sync installer.
; Packs the PyInstaller build (dist\VideoSync, made by build_exe.ps1) into SeriesSync-Setup.exe.
; Build:  ISCC.exe /DAppVersion=1.2.0 installer\SeriesSync.iss   ->  dist\SeriesSync-Setup.exe
; The release workflow (.github/workflows/release.yml) does this on every version tag.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppName "Series Sync"
#define AppExe "VideoSync.exe"

[Setup]
; Never change AppId: it is how Windows knows a new installer upgrades this app
AppId={{C247B257-4B95-4A11-838D-7BC3A8D0D31B}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Ma7amed
AppPublisherURL=https://github.com/Ma7amed/series_sync_tool
AppSupportURL=https://github.com/Ma7amed/series_sync_tool/issues
AppUpdatesURL=https://github.com/Ma7amed/series_sync_tool/releases
; Per-user install by default (no admin prompt): %LOCALAPPDATA%\Programs\Series Sync.
; The wizard still offers "install for all users" to people who have admin rights.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
SetupIconFile=..\assets\icon.ico
LicenseFile=..\LICENSE
OutputDir=..\dist
OutputBaseFilename=SeriesSync-Setup
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Close a running copy before upgrading or uninstalling
CloseApplications=yes
VersionInfoVersion={#AppVersion}

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\VideoSync\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; An upgrade replaces the bundled runtime completely, so no stale files of an older version stay behind
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; IconFilename: "{app}\{#AppExe}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; IconFilename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

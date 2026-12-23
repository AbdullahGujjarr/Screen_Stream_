; Inno Setup script: builds the single-file installer ScreenRecorder-Setup-<version>.exe
; Run through build.ps1 (it passes /DAppVersion and builds the app first).

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#define AppName "Screen Recorder"
#define AppExe "ScreenRecorder.exe"

[Setup]
AppId={{6F3B2A71-9C4E-4D8A-B5E2-3A1C7F9D0E42}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppName}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppExe}
SetupIconFile=..\assets\icon.ico
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
OutputDir=..\dist
OutputBaseFilename=ScreenRecorder-Setup-{#AppVersion}
; Installs without an admin password ("just for me"); the user may choose "all users" instead.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
; 64-bit Windows 10 / 11 only (the app uses Windows 10 capture APIs)
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
; Ask to close the app if it is running during install/uninstall
AppMutex=ScreenRecorder_SingleInstance_Mutex
CloseApplications=yes
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\build\pyinstaller\dist\ScreenRecorder\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; remove leftovers of an older version before copying the new one
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  { Settings live in %APPDATA%. Videos and screenshots are NEVER deleted. }
  if CurUninstallStep = usPostUninstall then
    if DirExists(ExpandConstant('{userappdata}\{#AppName}')) then
      if UninstallSilent or (MsgBox('Also remove your Screen Recorder settings?' + #13#10 +
         '(Your videos and screenshots are kept.)', mbConfirmation, MB_YESNO) = IDYES) then
        DelTree(ExpandConstant('{userappdata}\{#AppName}'), True, True, True);
end;

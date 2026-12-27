; Inno Setup script for "YSSVirus Assistant Setup.exe". build.ps1 makes a copy with the #defines on top
; (AppVersion, Pkg, OutDir, OutName, Icon, GuiArgs) and compiles it with ISCC.exe; don't compile this file alone.
;
; Inno is only the wrapper, like IExpress was: it unpacks Setup's files (install.ps1, setup-gui.ps1,
; payload.zip) into its own temporary folder and opens the Setup window, which does the work. Inno's own
; wizard never opens. Inno installs nothing, needs no administrator rights, adds no uninstaller (the Apps &
; features entry comes from install.ps1) and makes nothing start at sign-in. It deletes its temporary folder
; when the window closes.

[Setup]
AppId=YSSVirusAssistant
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} ({#AppVersion})
AppPublisher=YSSVirus
VersionInfoCompany=YSSVirus
VersionInfoDescription={#AppName} Setup
VersionInfoProductName={#AppName}
VersionInfoCopyright=YSSVirus
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CreateAppDir=no
Uninstallable=no
CloseApplications=no
RestartApplications=no
WizardStyle=modern
SetupIconFile={#Icon}
OutputDir={#OutDir}
OutputBaseFilename={#OutName}
Compression=lzma2/max
SolidCompression=yes

[Files]
; dontcopy: unpacked only by ExtractTemporaryFiles below, never "installed" anywhere by Inno
Source: "{#Pkg}\*"; DestDir: "{tmp}"; Flags: ignoreversion dontcopy

[Code]
{ Inno shows no wizard at all: it unpacks Setup's files into its temporary folder, opens the Setup window,
  waits for it, and ends. PowerShell starts minimised, not hidden: Windows hands that start setting to the
  process's first window too, so the Setup window restores itself when it appears (setup-gui.ps1, Shown). }
function InitializeSetup(): Boolean;
var
  Code: Integer;
begin
  ExtractTemporaryFiles('{tmp}\*');
  if not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
              '-NoProfile -ExecutionPolicy RemoteSigned -File "' + ExpandConstant('{tmp}\setup-gui.ps1') + '"{#GuiArgs}',
              ExpandConstant('{tmp}'), SW_SHOWMINNOACTIVE, ewWaitUntilTerminated, Code) then
    MsgBox('The Setup window could not be opened: ' + SysErrorMessage(Code), mbError, MB_OK);
  Result := False;  { done: the Setup window did the work, so Inno's own wizard never opens }
end;

; PasSend installer - compiled by build.py (python build.py --installer)
#ifndef AppVersion
  #define AppVersion "1.0.1"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\PasSend"
#endif
#ifndef OutputDir
  #define OutputDir "..\dist"
#endif

[Setup]
AppId={{920CCF15-63C1-4A3D-89B2-7A7E04277A9A}
AppName=PasSend
AppVersion={#AppVersion}
AppPublisher=PasSend
DefaultDirName={autopf}\PasSend
DisableProgramGroupPage=yes
UninstallDisplayName=PasSend
UninstallDisplayIcon={app}\PasSend.exe
OutputDir={#OutputDir}
OutputBaseFilename=PasSend-Setup
#ifdef IconFile
SetupIconFile={#IconFile}
#endif
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Installs for all users in Program Files; the wizard offers "only for me" (no admin) as an alternative.
PrivilegesRequired=admin
PrivilegesRequiredOverridesAllowed=dialog
CloseApplications=yes
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\PasSend"; Filename: "{app}\PasSend.exe"
Name: "{autodesktop}\PasSend"; Filename: "{app}\PasSend.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\PasSend.exe"; Description: "Launch PasSend"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Helpers downloaded after install (cloudflared, dufs) live in bin\ and are not in the install manifest.
Type: filesandordirs; Name: "{app}\bin"
Type: dirifempty; Name: "{app}"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    { helper copy used when the install folder is read-only }
    DelTree(ExpandConstant('{localappdata}\Handova'), True, True, True);
    { settings are stored in the Handova folder (kept for compatibility); ask before deleting, default No }
    if not UninstallSilent then
      if MsgBox('Also delete your PasSend settings and history?', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(ExpandConstant('{userappdata}\Handova'), True, True, True);
  end;
end;

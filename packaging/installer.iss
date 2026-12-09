; Inno Setup script for hfoct (Windows x64)
; Invoked by CI with:
;   iscc /DMyAppVersion=0.1.0 /DDistDir=..\dist\entrypoint.dist packaging\installer.iss

#ifndef MyAppVersion
  #define MyAppVersion "0.1.1"
#endif

#ifndef DistDir
  #define DistDir "..\dist\entrypoint.dist"
#endif

#define MyAppName "hfoct"
#define MyAppExeName "hfoct.exe"
#define MyAppPublisher "high-frequency-oct"
#define MyAppURL "https://github.com/JoaquinTerzano/high-frequency-oct"

[Setup]
AppId={{9F4E8C3B-6D2A-4A5E-8B1C-3E7F2A1D9C4B}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=hfoct-{#MyAppVersion}-setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
DisableProgramGroupPage=auto

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\{#MyAppName} (Simulador)"; Filename: "{app}\{#MyAppExeName}"; Parameters: "--sim"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

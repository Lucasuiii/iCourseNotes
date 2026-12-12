#ifndef Payload
  #error Payload must be provided using /DPayload=...
#endif
[Setup]
AppId={{EFD42D9B-2E34-49B3-A895-7466D85B4771}
AppName=iCourseNotes
AppVersion=1.0.0
DefaultDirName={localappdata}\Programs\iCourseNotes
DefaultGroupName=iCourseNotes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
OutputBaseFilename=iCourseNotes-Setup
Compression=lzma2/fast
SolidCompression=no
DiskSpanning=yes
DiskSliceSize=1073741824
WizardStyle=modern
UninstallDisplayName=iCourseNotes

[Files]
Source: "{#Payload}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\iCourseNotes"; Filename: "{app}\runtime\pythonw.exe"; Parameters: "-m windows_app"; WorkingDir: "{app}"
Name: "{autodesktop}\iCourseNotes"; Filename: "{app}\runtime\pythonw.exe"; Parameters: "-m windows_app"; WorkingDir: "{app}"; Tasks: desktopicon

[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"; Flags: unchecked

[Run]
Filename: "{app}\runtime\pythonw.exe"; Parameters: "-m windows_app"; WorkingDir: "{app}"; Description: "Launch iCourseNotes"; Flags: nowait postinstall skipifsilent

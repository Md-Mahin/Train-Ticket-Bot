; Train Ticket Bot Windows installer.
; Build the PyInstaller one-folder targets first, then compile this file with
; the Inno Setup Compiler (ISCC.exe).

[Setup]
AppId={{C2D4D9F1-60BE-4AE2-9A53-3BC0E39A7104}
AppName=Train Ticket Bot
AppVersion=1.0.0
AppVerName=Train Ticket Bot 1.0.0
AppPublisher=Train Ticket Bot
DefaultDirName={autopf}\Train Ticket Bot
DefaultGroupName=Train Ticket Bot
UninstallDisplayName=Train Ticket Bot
UninstallDisplayIcon={app}\GUI\TrainTicketBot.exe
OutputDir=installer_output
OutputBaseFilename=TrainTicketBotSetup
SetupLogging=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.10240
WizardStyle=modern
Compression=lzma2
SolidCompression=yes

[Tasks]
Name: "desktopicon"; Description: "Create a Desktop shortcut for Train Ticket Bot"; GroupDescription: "Additional shortcuts:"; Flags: unchecked

[Files]
; Only the two PyInstaller output directories are packaged. Explicit excludes
; also protect against sensitive material accidentally copied into dist.
Source: "dist\TrainTicketBot\*"; DestDir: "{app}\GUI"; Excludes: "*booking_config.json,*profile*,*cookie*,*secret*,*venv*,*.git*"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "dist\TrainTicketCLI\*"; DestDir: "{app}\CLI"; Excludes: "*booking_config.json,*profile*,*cookie*,*secret*,*venv*,*.git*"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Train Ticket Bot"; Filename: "{app}\GUI\TrainTicketBot.exe"; WorkingDir: "{app}\GUI"
Name: "{group}\Train Ticket CLI"; Filename: "{app}\CLI\TrainTicketCLI.exe"; WorkingDir: "{app}\CLI"
Name: "{autodesktop}\Train Ticket Bot"; Filename: "{app}\GUI\TrainTicketBot.exe"; WorkingDir: "{app}\GUI"; Tasks: desktopicon

; The application stores writable settings under %APPDATA%\TrainTicketBot and
; its browser profile under %LOCALAPPDATA%\TrainTicketBot. This installer does
; not install, upgrade, or remove files in either per-user data directory.

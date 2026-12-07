; Inno Setup script for ASM230 Skener (Windows 10/11, 64-bit).
; Built by .github/workflows/build.yml:
;   ISCC.exe /DAppVersion=<ver> /DDistDir=<dir with the two exes> /DWdiSimple=<path to wdi-simple.exe> installer\asm230-skener.iss
; Result: installer\Output\ASM230-Skener-Setup.exe
;
; The installer copies the program, makes Start menu and desktop shortcuts, and installs the
; WinUSB driver for the scanner (USB 0638:2D50) with libwdi's wdi-simple, the same library
; Zadig uses. The scanner does not need to be plugged in: libwdi then stages the driver in the
; Windows driver store and Windows uses it the next time the scanner is connected.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef DistDir
  #define DistDir "..\dist"
#endif
#ifndef WdiSimple
  #define WdiSimple "..\libwdi-src\x64\Release\examples\wdi-simple.exe"
#endif

[Setup]
AppId={{01A81F4F-8644-476D-B6F3-FCD2439C8A50}
AppName=ASM230 Skener
AppVersion={#AppVersion}
AppPublisher=ASM230 Skener
DefaultDirName={autopf}\ASM230 Skener
DefaultGroupName=ASM230 Skener
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=Output
OutputBaseFilename=ASM230-Skener-Setup
UninstallDisplayIcon={app}\ASM230-Skener.exe
UninstallDisplayName=ASM230 Skener
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupLogging=yes

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "{#DistDir}\ASM230-Skener.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#DistDir}\asm230scan.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#WdiSimple}"; DestDir: "{app}\driver"; Flags: ignoreversion

[Icons]
Name: "{group}\ASM230 Skener"; Filename: "{app}\ASM230-Skener.exe"
Name: "{group}\Uninstall ASM230 Skener"; Filename: "{uninstallexe}"
Name: "{autodesktop}\ASM230 Skener"; Filename: "{app}\ASM230-Skener.exe"

[Run]
Filename: "{app}\ASM230-Skener.exe"; Description: "Start ASM230 Skener"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\driver"

[Code]
const
  DriverArgs = '--vid 0x0638 --pid 0x2D50 --type 0 --name "ASM230 Scanner" --manufacturer "Avision" --inf asm230.inf --timeout 120000 --log 2';

procedure InstallScannerDriver();
var
  DriverDir, LogFile, Params: String;
  ResultCode: Integer;
begin
  DriverDir := ExpandConstant('{app}\driver');
  LogFile := DriverDir + '\driver-install.log';
  // cmd /c lets us keep wdi-simple's output in a log file for support.
  Params := '/c ""' + DriverDir + '\wdi-simple.exe" ' + DriverArgs +
            ' --dest "' + DriverDir + '\package" > "' + LogFile + '" 2>&1"';
  Log('Driver install: cmd.exe ' + Params);
  if not Exec(ExpandConstant('{cmd}'), Params, DriverDir, SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    ResultCode := -999;
  Log('Driver install exit code: ' + IntToStr(ResultCode));
  if ResultCode <> 0 then
    SuppressibleMsgBox('The scanner USB driver (WinUSB) could not be installed (code ' + IntToStr(ResultCode) + ').' + #13#10 +
      'Details: ' + LogFile + #13#10#13#10 +
      'Unplug the scanner, run this setup again, then plug the scanner back in.',
      mbError, MB_OK, IDOK);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    WizardForm.StatusLabel.Caption := 'Installing the scanner USB driver (WinUSB), please wait...';
    InstallScannerDriver();
  end;
end;

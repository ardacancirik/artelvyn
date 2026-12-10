Unicode true
RequestExecutionLevel user
ManifestDPIAware true
SetCompressor /SOLID zlib

!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "WinVer.nsh"
!include "x64.nsh"
!include "${PAYLOAD_REMOVAL}"

!ifndef APP_NAME
  !define APP_NAME "Artelvyn"
!endif
!ifndef APP_KEY
  !define APP_KEY "Artelvyn"
!endif

!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_KEY}"
!define SHORTCUT "$SMPROGRAMS\${APP_NAME}.lnk"

!macro ClaimSetup
  System::Call 'kernel32::CreateMutexW(p 0, i 0, w "Local\${APP_KEY}.Setup") p.r9 ?e'
  Pop $0
  ${If} $9 == 0
  ${OrIf} $0 == 183
    MessageBox MB_OK|MB_ICONSTOP "Another ${APP_NAME} setup or uninstall is already running." /SD IDOK
    SetErrorLevel 2
    Quit
  ${EndIf}
!macroend

Name "${APP_NAME}"
OutFile "${SETUP_FILE}"
InstallDir "$LOCALAPPDATA\Programs\${APP_NAME}"
VIProductVersion "${APP_VERSION}.0"
VIAddVersionKey "ProductName" "${APP_NAME}"
VIAddVersionKey "ProductVersion" "${APP_VERSION}"
VIAddVersionKey "FileDescription" "${APP_NAME} Setup"
VIAddVersionKey "FileVersion" "${APP_VERSION}.0"
VIAddVersionKey "LegalCopyright" "Copyright Artelvyn contributors"

!define MUI_PAGE_CUSTOMFUNCTION_LEAVE ValidateDestination
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Function .onInit
  SetShellVarContext current
  SetRegView 64
  !insertmacro ClaimSetup
  ${IfNot} ${AtLeastWin10}
  ${OrIfNot} ${IsNativeAMD64}
    MessageBox MB_OK|MB_ICONSTOP "${APP_NAME} requires Windows 10 or later on x64." /SD IDOK
    SetErrorLevel 2
    Quit
  ${EndIf}
  ReadRegStr $0 HKCU "${UNINSTALL_KEY}" "InstallLocation"
  ${If} $0 != ""
    MessageBox MB_OK|MB_ICONSTOP "${APP_NAME} is registered at $0. Uninstall it before installing this build." /SD IDOK
    SetErrorLevel 2
    Quit
  ${EndIf}
FunctionEnd

Function ValidateDestination
  StrCmp $INSTDIR "" unavailable
  GetFullPathName $5 "$INSTDIR"
  StrCmp $5 "" scan
  StrCpy $INSTDIR $5
  scan:
  StrLen $1 "$INSTDIR"
  IntCmp $1 ${MAX_INSTALL_DIRECTORY} find find too_long
  too_long:
    MessageBox MB_OK|MB_ICONSTOP "Choose an installation path of at most ${MAX_INSTALL_DIRECTORY} characters so the program files fit within Windows path limits." /SD IDOK
    SetErrorLevel 2
    Abort
  find:
  ClearErrors
  FindFirst $0 $1 "$INSTDIR\*"
  IfErrors usable
  check:
    StrCmp $1 "" close
    StrCmp $1 "." next
    StrCmp $1 ".." next
    FindClose $0
  unavailable:
    MessageBox MB_OK|MB_ICONSTOP "Choose an empty folder for ${APP_NAME}." /SD IDOK
    SetErrorLevel 2
    Abort
  next:
    ClearErrors
    FindNext $0 $1
    IfErrors close check
  close:
    FindClose $0
  usable:
    ClearErrors
FunctionEnd

Section "Artelvyn"
  Call ValidateDestination
  StrCpy $R0 "extracting the program files"
  StrCpy $R1 "10"
  SetOutPath "$INSTDIR"
  IfErrors failed
  File /r "${PAYLOAD}\*"
  IfErrors failed
  StrCpy $R0 "creating the uninstaller"
  StrCpy $R1 "11"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  IfErrors failed
  StrCpy $R0 "creating the Start Menu shortcut"
  StrCpy $R1 "12"
  CreateShortcut "${SHORTCUT}" "$INSTDIR\Artelvyn.exe"
  IfErrors failed
  StrCpy $R0 "registering the installed application"
  StrCpy $R1 "13"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayName" "${APP_NAME}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "Publisher" "Artelvyn contributors"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\Artelvyn.exe"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${UNINSTALL_KEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoRepair" 1
  IfErrors failed complete

  failed:
    SetOutPath "$TEMP"
    !insertmacro RemovePayload
    Delete "$INSTDIR\artelvyn-install.json"
    Delete "$INSTDIR\Uninstall.exe"
    RMDir "$INSTDIR"
    Delete "${SHORTCUT}"
    DeleteRegKey HKCU "${UNINSTALL_KEY}"
    SetErrorLevel $R1
    Abort "Installation failed while $R0. Check the destination permissions and available space."
  complete:
    SetErrorLevel 0
SectionEnd

Function un.onInit
  SetShellVarContext current
  SetRegView 64
  GetFullPathName $5 "$INSTDIR"
  StrCmp $5 "" invalid
  StrCpy $INSTDIR $5
  ReadRegStr $0 HKCU "${UNINSTALL_KEY}" "InstallLocation"
  StrCmp $0 "$INSTDIR" 0 invalid
  IfFileExists "$INSTDIR\artelvyn-install.json" valid
  invalid:
    MessageBox MB_OK|MB_ICONSTOP "This folder does not match the registered ${APP_NAME} installation." /SD IDOK
    SetErrorLevel 2
    Quit
  valid:
FunctionEnd

Section "Uninstall"
  !insertmacro ClaimSetup
  SetOutPath "$TEMP"
  ${If} ${FileExists} "$INSTDIR\runtime\python.exe"
    System::Call 'kernel32::CreateFileW(w "$INSTDIR\runtime\python.exe", i 0x40000000, i 0, p 0, i 3, i 0x80, p 0) p.r1'
    StrCmp $1 "-1" locked
    System::Call 'kernel32::CloseHandle(p r1)'
  ${EndIf}
  !insertmacro RemovePayload
  StrCmp $2 "0" removed
  locked:
    MessageBox MB_OK|MB_ICONSTOP "Close ${APP_NAME} and any Artelvyn commands, then try uninstalling again." /SD IDOK
    SetErrorLevel 3
    Abort
  removed:
  Delete "$INSTDIR\artelvyn-install.json"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  Delete "${SHORTCUT}"
  DeleteRegKey HKCU "${UNINSTALL_KEY}"
SectionEnd

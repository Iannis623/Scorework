Unicode true
RequestExecutionLevel user
ManifestDPIAware true
SetCompressor /SOLID lzma
!include "MUI2.nsh"
!include "x64.nsh"
!include "FileFunc.nsh"

Name "Scorework ${VERSION}"
OutFile "${OUTPUT}"
BrandingText "Scorework  |  Local music transcription"
ShowInstDetails show
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "Scorework"
VIAddVersionKey "FileDescription" "Scorework online installer"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "Scorework contributors"
!define MUI_ICON "${ICON}"
!define MUI_WELCOMEFINISHPAGE_BITMAP "${BANNER}"
!define MUI_WELCOMEPAGE_TITLE "Install Scorework ${VERSION}"
!define MUI_WELCOMEPAGE_TEXT "Transcribe music and edit scores on this PC.$\r$\n$\r$\nClose any other Scorework windows. Setup downloads about 1.1 GiB for the audio engine and playback sounds. Allow 5 GiB of free space.$\r$\n$\r$\nYour projects, settings and models are kept. Extra voices and instruments are available under Models.$\r$\n$\r$\nScorework opens when setup finishes."
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipWelcome
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Var IsUpdate

Function .onInit
  ${IfNot} ${IsNativeAMD64}
    MessageBox MB_OK|MB_ICONSTOP "Scorework needs Windows 10 or later on an x64 PC." /SD IDOK
    SetErrorLevel 1
    Abort
  ${EndIf}
  ${GetParameters} $0
  StrCpy $IsUpdate "no"
  StrCmp $0 "/UPDATE" 0 +2
    StrCpy $IsUpdate "yes"
FunctionEnd

Function SkipWelcome
  StrCmp $IsUpdate "yes" 0 +2
    Abort
FunctionEnd

Section "Scorework"
  InitPluginsDir
  SetOutPath "$PLUGINSDIR\source"
  SetDetailsPrint none
  File /r "${SOURCE}\*.*"
  SetDetailsPrint both
  DetailPrint "Preparing the local runtime and playback sounds..."
  DetailPrint "First setup can take several minutes. Leave this window open."
  ; This is a 32-bit bootstrap. Launch native x64 cmd and avoid cmd AutoRun.
  nsExec::ExecToLog '"$WINDIR\Sysnative\cmd.exe" /D /V:OFF /S /C "Install.cmd --release"'
  Pop $0
  StrCmp $0 "0" installed
    DetailPrint "Setup stopped (exit $0). Check the last message above."
    SetErrorLevel 1
    Abort "Setup did not finish. Close Scorework, check your connection and try again."
  installed:
  DetailPrint "Ready. You can open Scorework from Start."
  SetAutoClose true
  IfSilent done
  SetOutPath "$LOCALAPPDATA\Scorework"
  Exec '"$LOCALAPPDATA\Scorework\env\pythonw.exe" -I -B -X utf8 "$LOCALAPPDATA\Scorework\app\scorework"'
  done:
  SetErrorLevel 0
SectionEnd

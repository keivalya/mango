; Offline per-user installer. WebView2 must already be available on this PC.
Unicode true
RequestExecutionLevel user
Name "Mango"
OutFile "${OUTPUT}"
InstallDir "$LOCALAPPDATA\Programs\Mango"
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "Mango"
VIAddVersionKey "FileDescription" "Mango Setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "Mango contributors"
SetCompressor /SOLID lzma
Icon "icon.ico"
!ifdef CERTIFICATE
  !uninstfinalize 'signtool sign /sha1 ${CERTIFICATE} /fd SHA256 /tr ${TIMESTAMP_URL} /td SHA256 "%1"' = 0
!endif
Page directory
Page instfiles
UninstPage uninstConfirm
UninstPage instfiles

Section
  IfFileExists "$INSTDIR\*.*" 0 fresh
    MessageBox MB_OK|MB_ICONSTOP "Choose a new folder for Mango." /SD IDOK
    SetErrorLevel 2
    Abort
  fresh:
  SetOutPath "$INSTDIR"
  File /r "Mango\*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  IfSilent done
    CreateShortCut "$SMPROGRAMS\Mango.lnk" "$INSTDIR\mango-desktop.exe"
  done:
SectionEnd

Section "Uninstall"
  IfSilent files
    Delete "$SMPROGRAMS\Mango.lnk"
  files:
  !include "remove.nsh"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd

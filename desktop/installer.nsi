; Offline per-user installer. WebView2 must already be available on this PC.
Unicode true
RequestExecutionLevel user
Name "Mango"
OutFile "${OUTPUT}"
InstallDir "$LOCALAPPDATA\Programs\Mango"
!define APPKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\com.keivalya.mango"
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
  SetShellVarContext current
  SetRegView 64
  ; The private packaging check uses /S /D=... and must leave the real user profile alone.
  IfSilent checkdir
    ReadRegStr $0 HKCU "${APPKEY}" "InstallLocation"
    StrCmp $0 "" 0 occupied
    IfFileExists "$SMPROGRAMS\Mango.lnk" occupied checkdir
  occupied:
    MessageBox MB_OK|MB_ICONSTOP "Mango is already installed. Remove it before installing this version."
    SetErrorLevel 2
    Abort
  checkdir:
  IfFileExists "$INSTDIR\*.*" 0 fresh
    MessageBox MB_OK|MB_ICONSTOP "Choose a new folder for Mango." /SD IDOK
    SetErrorLevel 2
    Abort
  fresh:
  ClearErrors
  SetOutPath "$INSTDIR"
  File /r "Mango\*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  IfErrors 0 copied
    MessageBox MB_OK|MB_ICONSTOP "Mango could not finish installing the application files." /SD IDOK
    SetErrorLevel 3
    Abort
  copied:
  IfSilent done
    ClearErrors
    CreateShortCut "$SMPROGRAMS\Mango.lnk" "$INSTDIR\mango-desktop.exe"
    WriteRegStr HKCU "${APPKEY}" "DisplayName" "Mango"
    WriteRegStr HKCU "${APPKEY}" "DisplayVersion" "${VERSION}"
    WriteRegStr HKCU "${APPKEY}" "InstallLocation" "$INSTDIR"
    WriteRegStr HKCU "${APPKEY}" "DisplayIcon" "$INSTDIR\mango-desktop.exe"
    WriteRegStr HKCU "${APPKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
    WriteRegDWORD HKCU "${APPKEY}" "NoModify" 1
    WriteRegDWORD HKCU "${APPKEY}" "NoRepair" 1
    IfErrors 0 done
    DeleteRegKey HKCU "${APPKEY}"
    Delete "$SMPROGRAMS\Mango.lnk"
    MessageBox MB_OK|MB_ICONSTOP "Could not register Mango for this account. Run Uninstall.exe before retrying."
    SetErrorLevel 3
    Abort
  done:
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  SetRegView 64
  ReadRegStr $0 HKCU "${APPKEY}" "InstallLocation"
  StrCmp $0 "$INSTDIR" 0 files
    Delete "$SMPROGRAMS\Mango.lnk"
    DeleteRegKey HKCU "${APPKEY}"
  files:
  !include "remove.nsh"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd

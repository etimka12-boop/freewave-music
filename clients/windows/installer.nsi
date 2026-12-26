!include "MUI2.nsh"

Name "FreeWave"
OutFile "FreeWave-Windows-Setup.exe"
InstallDir "$LOCALAPPDATA\FreeWave"
RequestExecutionLevel user
SetCompressor /SOLID lzma
Unicode true

!define MUI_ABORTWARNING
!define MUI_ICON "icons\icon.ico"
!define MUI_UNICON "icons\icon.ico"
!define MUI_FINISHPAGE_RUN "$INSTDIR\freewave.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Запустить FreeWave"

!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "Russian"

Section "Install"
  ; Gracefully close previous FreeWave instance before replacing binary
  nsExec::ExecToLog 'taskkill /F /IM freewave.exe'
  Sleep 400

  SetOutPath "$INSTDIR"
  File "target\release\freewave.exe"

  WriteUninstaller "$INSTDIR\uninstall.exe"
  CreateShortCut "$SMPROGRAMS\FreeWave.lnk" "$INSTDIR\freewave.exe" "" "$INSTDIR\freewave.exe" 0

  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\FreeWave" "DisplayName" "FreeWave"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\FreeWave" "DisplayVersion" "2.0.0"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\FreeWave" "Publisher" "FreeWave"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\FreeWave" "DisplayIcon" "$INSTDIR\freewave.exe"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\FreeWave" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\FreeWave" "NoModify" 1
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\FreeWave" "NoRepair" 1
SectionEnd

Section "Uninstall"
  nsExec::ExecToLog 'taskkill /F /IM freewave.exe'
  Sleep 300
  Delete "$SMPROGRAMS\FreeWave.lnk"
  Delete "$INSTDIR\freewave.exe"
  Delete "$INSTDIR\uninstall.exe"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\FreeWave"
SectionEnd

!macro NSIS_HOOK_POSTINSTALL
  ${If} $NoShortcutMode != 1
  ${AndIfNot} ${FileExists} "$SMPROGRAMS\MotionCapture (Simulation).lnk"
    CreateShortcut "$SMPROGRAMS\MotionCapture (Simulation).lnk" "$INSTDIR\MotionCapture.exe" "--simulate" "$INSTDIR\MotionCapture.exe" 0
  ${EndIf}
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  !insertmacro IsShortcutTarget "$SMPROGRAMS\MotionCapture (Simulation).lnk" "$INSTDIR\MotionCapture.exe"
  Pop $ShortcutTargetMatches
  ${If} $ShortcutTargetMatches = 1
  ${AndIf} $UpdateMode != 1
    Delete "$SMPROGRAMS\MotionCapture (Simulation).lnk"
  ${EndIf}
!macroend

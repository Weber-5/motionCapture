!macro NSIS_HOOK_POSTINSTALL
  CreateShortcut "$SMPROGRAMS\MotionCapture (Simulation).lnk" "$INSTDIR\MotionCapture.exe" "--simulate" "$INSTDIR\MotionCapture.exe" 0
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  Delete "$SMPROGRAMS\MotionCapture (Simulation).lnk"
!macroend

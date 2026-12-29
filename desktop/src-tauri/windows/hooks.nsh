; Before Evokai Desktop is removed: the AI tools go back to how they were, and it no longer starts with the computer.
!macro NSIS_HOOK_PREUNINSTALL
  ${If} $UpdateMode <> 1
    ExecWait '"$INSTDIR\evokai-desktop.exe" --quit'
    ExecWait '"$INSTDIR\evokai-desktop.exe" --restore'
    DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "Evokai Desktop"
  ${EndIf}
!macroend

@echo off
rem Stickboard installer
set "TARGET=%LOCALAPPDATA%\Programs\Stickboard"
if not exist "%~dp0Stickboard\Stickboard.exe" (
  echo Please extract the zip file first, then run install.bat from the extracted folder.
  pause
  exit /b 1
)
taskkill /im Stickboard.exe /f >nul 2>&1
timeout /t 2 /nobreak >nul
xcopy "%~dp0Stickboard" "%TARGET%" /e /i /y /q >nul || (echo Copy failed. & pause & exit /b 1)
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Programs')+'\Stickboard.lnk'); $s.TargetPath=$env:TARGET+'\Stickboard.exe'; $s.Save()"
"%TARGET%\Stickboard.exe" --autostart
start "" "%TARGET%\Stickboard.exe"
echo Installed. The board is on your desktop; you can also find "Stickboard" in the Start menu.
pause

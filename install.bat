@echo off
rem Stickboard installer
set "TARGET=%LOCALAPPDATA%\Programs\Stickboard"
if not exist "%~dp0Stickboard\Stickboard.exe" (
  echo Stickboard.exe was not found next to install.bat.
  echo.
  echo If you used "Code - Download ZIP" on GitHub, that is only the source code. Get the app here:
  echo https://github.com/ekarakus7/stickboard/releases/latest/download/Stickboard-Windows.zip
  echo.
  echo If you already have Stickboard-Windows.zip, choose "Extract All" first.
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

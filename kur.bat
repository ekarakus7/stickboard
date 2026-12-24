@echo off
rem Masa Panosu kurulumu
set "HEDEF=%LOCALAPPDATA%\Programs\MasaPanosu"
if not exist "%~dp0MasaPanosu\MasaPanosu.exe" (
  echo Once zip dosyasini klasore cikarin, sonra kur.bat dosyasini calistirin.
  pause
  exit /b 1
)
taskkill /im MasaPanosu.exe /f >nul 2>&1
timeout /t 2 /nobreak >nul
xcopy "%~dp0MasaPanosu" "%HEDEF%" /e /i /y /q >nul || (echo Kopyalama basarisiz. & pause & exit /b 1)
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Programs')+'\Masa Panosu.lnk'); $s.TargetPath=$env:HEDEF+'\MasaPanosu.exe'; $s.Save()"
"%HEDEF%\MasaPanosu.exe" --otomatik
start "" "%HEDEF%\MasaPanosu.exe"
echo Kuruldu. Pano masaustunde; Baslat menusunde "Masa Panosu" olarak da bulunur.
pause

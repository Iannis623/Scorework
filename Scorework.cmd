@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "SWROOT=%LOCALAPPDATA%\Scorework"
if not exist "%SWROOT%\env\pythonw.exe" goto :missing
if not exist "%SWROOT%\app\scorework" goto :missing
start "" "%SWROOT%\env\pythonw.exe" -I -B -X utf8 "%SWROOT%\app\scorework" %*
exit /b %ERRORLEVEL%
:missing
echo Scorework is not installed yet. Run Install.cmd in the extracted source folder.
pause
exit /b 1

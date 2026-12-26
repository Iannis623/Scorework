@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem A per-user Windows x64 installation. No administrator access needed.
set "SWSTAGE="
set "SWRESULT=1"
if not defined LOCALAPPDATA goto :unsupported
if not defined TEMP set "TEMP=%LOCALAPPDATA%\Temp"
if /i not "%PROCESSOR_ARCHITECTURE%"=="AMD64" goto :unsupported
set "SWROOT=%LOCALAPPDATA%\Scorework"
set "SWPY=%SWROOT%\env\python.exe"
set "SWSYS=%SystemRoot%\System32"
set "SWURL=https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.11.18%%2B20261215-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
set "SWSHA=6d08094757f2f7a0dc7bd6f64bdbd4cab2210c4ba203344cd496b1d506c0379e"
set "SWCACHE=%SWROOT%\cache\setup"
set "SWOFFLINE="
set "SWREBUILD="
set "SWIMPORT="
call :options %*
if not defined SWREBUILD if exist "%SWPY%" goto :run
if not exist "%SWSYS%\tar.exe" goto :unsupported
if not exist "%SWSYS%\certutil.exe" goto :unsupported
set "SWFILE=%SWCACHE%\%SWSHA%"
if defined SWIMPORT if exist "%SWIMPORT%\%SWSHA%" set "SWFILE=%SWIMPORT%\%SWSHA%"
set "SWTEMP=%TEMP%\Scorework-%RANDOM%-%RANDOM%"
mkdir "%SWTEMP%" || goto :done
set "SWSTAGE=%SWTEMP%"
if exist "%SWFILE%" goto :verify
if defined SWOFFLINE goto :missing
if not exist "%SWSYS%\curl.exe" goto :unsupported
if not exist "%SWCACHE%\" mkdir "%SWCACHE%" || goto :done
echo Preparing Scorework for Windows. Downloading the private Python runtime...
"%SWSYS%\curl.exe" -q --proto =https --proto-redir =https -fSL --retry 3 --connect-timeout 25 --max-time 900 --max-filesize 25522169 -o "%SWSTAGE%\python.tgz" "%SWURL%"
if errorlevel 1 goto :done
set "SWFILE=%SWSTAGE%\python.tgz"
:verify
echo Checking Python against the pinned SHA-256...
"%SWSYS%\certutil.exe" -hashfile "%SWFILE%" SHA256 >"%SWSTAGE%\digest.txt"
if errorlevel 1 goto :badfile
"%SWSYS%\findstr.exe" /i /x /c:"%SWSHA%" "%SWSTAGE%\digest.txt" >nul
if errorlevel 1 goto :badfile
"%SWSYS%\tar.exe" -xzf "%SWFILE%" -C "%SWSTAGE%"
if errorlevel 1 goto :done
if exist "%SWSTAGE%\python.tgz" move /y "%SWSTAGE%\python.tgz" "%SWCACHE%\%SWSHA%" >nul
set "SWPY=%SWSTAGE%\python\python.exe"
:run
"%SWPY%" -I -B -X utf8 "%~dp0install" %*
set "SWRESULT=%ERRORLEVEL%"
goto :done

:options
if "%~1"=="" exit /b 0
if /i "%~1"=="--offline" set "SWOFFLINE=1"
if /i "%~1"=="--remove" set "SWOFFLINE=1"
if /i "%~1"=="--remove-saved" set "SWOFFLINE=1"
if /i "%~1"=="--app-only" set "SWOFFLINE=1"
if /i "%~1"=="--rebuild-worker" set "SWREBUILD=1"
if /i "%~1"=="--release" set "SWREBUILD=1"
if /i "%~1"=="--cache" set "SWIMPORT=%~2"
shift
goto :options

:unsupported
echo Scorework needs 64-bit Windows 10 or 11 with the built-in curl, tar and certutil tools.
goto :done
:missing
echo Offline setup needs the Python archive named %SWSHA% in the cache.
goto :done
:badfile
echo The Python archive failed verification. No code from it was run.
echo Check the cached archive at "%SWFILE%".
:done
if defined SWSTAGE rmdir /s /q "%SWSTAGE%"
if not "%~1"=="" exit /b %SWRESULT%
if "%SWRESULT%"=="0" goto :open
echo Setup stopped. See docs\WINDOWS.md for help.
pause
exit /b %SWRESULT%
:open
call "%SWROOT%\Scorework.cmd"
exit /b %ERRORLEVEL%

@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "ARCH=%PROCESSOR_ARCHITECTURE%"
if defined PROCESSOR_ARCHITEW6432 set "ARCH=%PROCESSOR_ARCHITEW6432%"
if /I "%ARCH%"=="AMD64" goto x64
if /I "%ARCH%"=="ARM64" goto arm64
echo Aurea supports Windows x64 and ARM64.
goto failed

:x64
set "VARIANT=Windows-x64"
goto prepare

:arm64
set "VARIANT=Windows-arm64"

:prepare
set "CACHE=%LOCALAPPDATA%\Aurea\runtimes\portable-v1.1.1"
if not defined LOCALAPPDATA set "CACHE=%USERPROFILE%\AppData\Local\Aurea\runtimes\portable-v1.1.1"
set "INSTALL=%CACHE%\%VARIANT%"
set "PYTHON=%INSTALL%\Aurea\runtime\pythonw.exe"
if exist "%PYTHON%" goto launch

set "UNPACK=%SystemRoot%\System32\tar.exe"
if exist "%SystemRoot%\Sysnative\tar.exe" set "UNPACK=%SystemRoot%\Sysnative\tar.exe"
if not exist "%UNPACK%" (
    echo Aurea requires the archive tool included with current Windows 10 and 11.
    goto failed
)
if not exist "%CACHE%" mkdir "%CACHE%"
set "STAGING=%CACHE%\.aurea-%RANDOM%-%RANDOM%"
mkdir "%STAGING%" || goto failed
"%UNPACK%" -xf "%~dp0portable\Aurea-%VARIANT%.zip" -C "%STAGING%" || goto cleanup_failed
if not exist "%STAGING%\Aurea\runtime\pythonw.exe" goto cleanup_failed
ren "%STAGING%" "%VARIANT%" 2>nul
if exist "%STAGING%" rd /s /q "%STAGING%"
if not exist "%PYTHON%" goto failed

:launch
start "Aurea" "%PYTHON%" -E -s -B "%INSTALL%\Aurea\launcher.py"
if errorlevel 1 goto failed
exit /b 0

:cleanup_failed
rd /s /q "%STAGING%"

:failed
echo Aurea could not start. Extract the full GitHub ZIP before opening Aurea.cmd.
pause
exit /b 1

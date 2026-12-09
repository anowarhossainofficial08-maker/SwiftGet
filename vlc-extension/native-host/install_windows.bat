@echo off
rem Installs the "Play in VLC" helper for Firefox (current user, no admin rights needed).
rem Run with --uninstall to remove it.
setlocal
set "HERE=%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 "%HERE%install.py" %*
  goto done
)
where python >nul 2>nul
if %errorlevel%==0 (
  python "%HERE%install.py" %*
  goto done
)
echo Python 3 was not found. Install it from https://www.python.org/downloads/
echo (tick "Add python.exe to PATH"), then run this file again.
:done
echo.
pause

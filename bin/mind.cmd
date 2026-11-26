@echo off
rem keepsake's `mind` command on Windows. Claude Code puts this folder on the tool PATH while the plugin is enabled.
rem Tries the Windows installer's private Python first (beside the installed payload, or at the installer's
rem fixed folder when Claude Code runs its cached copy), then the Python launcher (py -3), python3, python.
setlocal
set "MIND_PY=%~dp0..\mind.py"
if exist "%~dp0..\..\python\python3.exe" (
  "%~dp0..\..\python\python3.exe" -I "%MIND_PY%" %*
  exit /b
)
if exist "%LOCALAPPDATA%\Programs\keepsake\python\python3.exe" (
  "%LOCALAPPDATA%\Programs\keepsake\python\python3.exe" -I "%MIND_PY%" %*
  exit /b
)
where py >nul 2>nul
if not errorlevel 1 goto use_py
where python3 >nul 2>nul
if not errorlevel 1 goto use_python3
where python >nul 2>nul
if not errorlevel 1 goto use_python
echo keepsake: Python 3 was not found. Install it from https://www.python.org/downloads/ and open a new terminal. 1>&2
exit /b 9009
:use_py
py -3 -I "%MIND_PY%" %*
exit /b %ERRORLEVEL%
:use_python3
python3 -I "%MIND_PY%" %*
exit /b %ERRORLEVEL%
:use_python
python -I "%MIND_PY%" %*
exit /b %ERRORLEVEL%

@echo off
rem X2 On-Prem (read-only mapping and localization) - double-click to start, close this window to stop it.
rem The first run creates .venv and installs requirements.txt (needs the internet once). Every start checks the
rem packages again, so an interrupted first install repairs itself. To start over: delete .venv.
rem Options go through to run.py, e.g.  Start-OnPrem.bat --bridge ws://192.168.88.88:8765
setlocal
cd /d "%~dp0"
title X2 On-Prem
if not exist "run.py" goto :notextracted

set "PIPQUIET=-q"
if exist ".venv\Scripts\python.exe" goto :packages
set "PIPQUIET="
echo First run: creating the Python environment (.venv) ...
python --version || goto :nopython
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" || goto :oldpython
python -m venv .venv || goto :venvfail
".venv\Scripts\python.exe" -m pip install --upgrade pip

:packages
".venv\Scripts\python.exe" --version
echo Checking the Python packages in requirements.txt ...
".venv\Scripts\python.exe" -m pip install %PIPQUIET% --disable-pip-version-check -r requirements.txt || goto :pipfail
echo Starting X2 On-Prem ... (close this window to stop it)
".venv\Scripts\python.exe" run.py %*
pause
exit /b

:notextracted
echo run.py is not next to this file: the downloaded ZIP has not been extracted yet.
echo Right-click the ZIP, choose "Extract All", then double-click Start-OnPrem.bat in the extracted folder.
pause
exit /b 1

:nopython
echo Python was not found. Install Python 3.12 (3.10 or newer works) from https://www.python.org/downloads/
echo and tick "Add python.exe to PATH" in the installer, then run this file again.
pause
exit /b 1

:oldpython
echo This Python is too old: X2 On-Prem needs Python 3.10 or newer (3.12 recommended).
pause
exit /b 1

:venvfail
echo Creating the Python environment (.venv) in this folder failed - see the message above.
echo Check that the folder is writable and the disk has free space, delete a half-made .venv folder, then try again.
pause
exit /b 1

:pipfail
echo Installing the Python packages failed - pip's message is above. Usual causes: no internet connection, or a
echo Python version with no ready-made packages yet (use Python 3.12). Delete the .venv folder and try again.
pause
exit /b 1

@echo off
title Double-O Edge setup
cd /d "%~dp0"
set "LOCAL=%LOCALAPPDATA%\Double-O Edge"
set "VENV=%LOCAL%\venv"
set "PYEXE="
echo Setting up Double-O Edge. This only takes a minute and only happens once.
echo.

rem 1. Find Python. Newer than 3.13 may not have the game-data add-on yet, so look for a good one first.
call :findpy
if defined PYEXE goto havepy

rem 2. No Python: install it for the player (Windows 10 and 11 have winget).
echo Python was not found on this PC. Installing it now, this takes about a minute...
echo.
where winget >nul 2>nul
if errorlevel 1 goto nowinget
winget install -e --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements
call :findpy
if defined PYEXE goto havepy

:nowinget
echo.
echo Double-O Edge could not install Python by itself.
echo A web page will open. Download Python, run it, TICK "Add python.exe to PATH" on the first screen,
echo click Install Now, then double-click Double-O Edge again.
start "" "https://www.python.org/downloads/"
pause
exit /b 1

:havepy
if not exist "%VENV%\Scripts\python.exe" (pushd "%LOCALAPPDATA%" & "%PYEXE%" -m venv "%VENV%" & popd)
if not exist "%VENV%\Scripts\python.exe" (echo Could not create the Python environment. Try double-clicking Double-O Edge again. & pause & exit /b 1)
"%VENV%\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt || (echo Install failed. Check your internet connection, then try again. & pause & exit /b 1)
copy /y requirements.txt "%LOCAL%\installed.txt" >nul
if /i not "%GRPC_CLIENT_SERVER_ENABLED%"=="true" (
  setx GRPC_CLIENT_SERVER_ENABLED true >nul
  echo.
  echo One more step: game data was just turned on.
  echo Fully quit the RSI Launcher, or restart your PC, before starting the game.
  echo.
  pause
)
exit /b 0

:findpy
rem Sets PYEXE to a real python.exe, or leaves it empty. Tries 3.12, 3.13, 3.11, 3.10, then whatever "py -3" is, then the usual install folders.
for %%V in (3.12 3.13 3.11 3.10) do (
  if not defined PYEXE for /f "delims=" %%P in ('py -%%V -c "import sys;print(sys.executable)" 2^>nul') do set "PYEXE=%%P"
)
if not defined PYEXE for /f "delims=" %%P in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do set "PYEXE=%%P"
if not defined PYEXE for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python31*") do if exist "%%D\python.exe" set "PYEXE=%%D\python.exe"
if not defined PYEXE for /d %%D in ("%ProgramFiles%\Python31*") do if exist "%%D\python.exe" set "PYEXE=%%D\python.exe"
exit /b 0

@echo off
title Double-O Edge setup
cd /d "%~dp0"
where py >nul 2>nul || (echo Python is not installed. Get it from python.org, then double-click Double-O Edge again. & pause & exit /b 1)
set "LOCAL=%LOCALAPPDATA%\Double-O Edge"
set "VENV=%LOCAL%\venv"
echo Setting up Double-O Edge. This only takes a minute and only happens once.
echo.
if not exist "%VENV%\Scripts\python.exe" (pushd "%LOCALAPPDATA%" & py -3 -m venv "%VENV%" & popd)
if not exist "%VENV%\Scripts\python.exe" (echo Could not create the Python environment. & pause & exit /b 1)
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

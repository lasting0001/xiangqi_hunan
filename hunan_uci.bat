@echo off
setlocal
cd /d "%~dp0"

set "PYEXE="
where python >nul 2>nul
if not errorlevel 1 set "PYEXE=python"
if not defined PYEXE (
  where py >nul 2>nul
  if not errorlevel 1 set "PYEXE=py -3"
)
if not defined PYEXE (
  if exist "C:/envs/Python313/python.exe" set "PYEXE=C:/envs/Python313/python.exe"
)
if not defined PYEXE (
  echo [hunan] python not found, add it to PATH 1>&2
  exit /b 1
)

%PYEXE% -m xq.uci_engine

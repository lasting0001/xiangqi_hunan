@echo off
rem ============================================================================
rem  Build HunanSampler.exe with the in-box .NET Framework 4.x compiler.
rem  No SDK, no NuGet, no MSBuild: one csc.exe invocation, one output file.
rem
rem  Usage:  build_cs.bat            (build dist_cs\HunanSampler.exe)
rem          build_cs.bat clean      (delete dist_cs first)
rem ============================================================================
setlocal
cd /d "%~dp0"

if /i "%~1"=="clean" if exist dist_cs rmdir /s /q dist_cs

set "CSC="
if exist "%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe" (
  set "CSC=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
) else if exist "%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe" (
  set "CSC=%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe"
)

if not defined CSC (
  echo [ERROR] csc.exe not found. .NET Framework 4.x is required.
  echo         Looked in %%WINDIR%%\Microsoft.NET\Framework64\v4.0.30319\
  exit /b 1
)

for %%i in ("%CSC%") do set "FWDIR=%%~dpi"

if not exist "data\book.bin" (
  echo [ERROR] data\book.bin is missing.
  echo         Run:  python tools\convert_book.py
  exit /b 1
)
if not exist "data\selftest.txt" (
  echo [ERROR] data\selftest.txt is missing.
  echo         Run:  python tools\convert_book.py
  exit /b 1
)

if not exist dist_cs mkdir dist_cs

echo [1/2] compiling ...
"%CSC%" /nologo /target:exe /platform:anycpu /optimize+ /warn:4 /codepage:65001 ^
  /out:dist_cs\HunanSampler.exe ^
  /reference:"%FWDIR%System.dll" ^
  /reference:"%FWDIR%System.Core.dll" ^
  /resource:data\book.bin,book.bin.gz ^
  /resource:data\selftest.txt,selftest.txt ^
  cs\Board.cs cs\Engine.cs cs\Book.cs cs\Params.cs cs\Util.cs cs\Win.cs cs\Stdio.cs cs\Sampler.cs cs\Program.cs
if errorlevel 1 (
  echo [ERROR] compile failed.
  exit /b 1
)

echo [2/2] done.
for %%f in ("dist_cs\HunanSampler.exe") do echo       %%~ff  %%~zf bytes

echo.
echo Next steps:
echo   dist_cs\HunanSampler.exe --version
echo   dist_cs\HunanSampler.exe --selftest      ^(golden data check, no engine needed^)
echo   dist_cs\HunanSampler.exe --diag          ^(startup timings, needs engine^)
echo   python tools\test_engine.py --exe dist_cs\HunanSampler.exe
endlocal

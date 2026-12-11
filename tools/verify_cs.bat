@echo off
rem ============================================================================
rem  One-shot verification for the C# build.
rem    1) compile with the in-box csc.exe
rem    2) golden-data self test (Zobrist / legal moves / prior table)
rem    3) full 50-item UCI-UCCI protocol suite
rem
rem  Usage:  tools\verify_cs.bat
rem  Exit code 0 means everything passed.
rem ============================================================================
setlocal
cd /d "%~dp0.."

call build_cs.bat
if errorlevel 1 (
  echo.
  echo [FAIL] build
  exit /b 1
)

echo.
echo === 1/3  version ===
dist_cs\HunanSampler.exe --version

echo.
echo === 2/3  selftest (golden data, no engine needed) ===
dist_cs\HunanSampler.exe --selftest
if errorlevel 1 (
  echo.
  echo [FAIL] selftest - the C# port does not match the Python reference.
  exit /b 1
)

echo.
echo === 3/3  protocol suite ===
python tools\test_engine.py --exe dist_cs\HunanSampler.exe
if errorlevel 1 (
  echo.
  echo [FAIL] protocol suite
  exit /b 1
)

echo.
echo [OK] all checks passed.
endlocal

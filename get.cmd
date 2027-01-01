@echo off
rem Codex Chat Mover: downloads one step from the old PC and runs it.   Usage: get <step> [options]
if "%~1"=="" (
  echo Usage: get look ^| aside ^| pull all ^| link ^| switch
  exit /b 1
)
curl.exe -sS -f -o "%~dp0%~1.ps1" "__BASE__/s/%~1.ps1"
if errorlevel 1 (
  echo Could not get "%~1" from the old PC. Is codex_mover.py still running there?
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0%~1.ps1" %2 %3 %4

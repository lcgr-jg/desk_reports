@echo off
REM China fuels daily: refresh landing tables, then email.
REM Prefer Coding\.venv (has blpapi). On BBG failure still send with --bbg-fetch-failed.
REM Suggested Task Scheduler: weekdays 09:30 — can replace the separate 09:20 ingest task.

cd /d "%~dp0"

set "INGEST=%~dp0..\..\oil_data_ingest"
set "CODING=%~dp0..\.."

set "PY="
REM Prefer shared Coding venv — oil_data_ingest\.venv often lacks blpapi.
if exist "%CODING%\.venv\Scripts\python.exe" set "PY=%CODING%\.venv\Scripts\python.exe"
if not defined PY if exist "%~dp0..\.venv\Scripts\python.exe" set "PY=%~dp0..\.venv\Scripts\python.exe"
if not defined PY if exist "%INGEST%\.venv\Scripts\python.exe" set "PY=%INGEST%\.venv\Scripts\python.exe"
if not defined PY set "PY=python"

set "BBG_FLAG="
set "ERR_SUN=0"
set "ERR_BBG=0"

echo [%DATE% %TIME%] Using: %PY%
echo [%DATE% %TIME%] SunSirs fetch...
"%PY%" "%INGEST%\scripts\fetch_sunsirs.py"
set ERR_SUN=%ERRORLEVEL%
if %ERR_SUN% NEQ 0 echo [%DATE% %TIME%] WARN: SunSirs fetch exit %ERR_SUN%

echo [%DATE% %TIME%] China BBG fetch...
"%PY%" "%INGEST%\scripts\fetch_jlc_cracks.py"
set ERR_BBG=%ERRORLEVEL%
if %ERR_BBG% NEQ 0 (
  echo [%DATE% %TIME%] WARN: BBG fetch exit %ERR_BBG% — will email with stalled-data banner
  set "BBG_FLAG=--bbg-fetch-failed"
)

echo [%DATE% %TIME%] Building + sending China fuels report...
"%PY%" report.py %BBG_FLAG%
set ERR=%ERRORLEVEL%
echo [%DATE% %TIME%] Report exit %ERR% (SunSirs=%ERR_SUN% BBG=%ERR_BBG%)
exit /b %ERR%

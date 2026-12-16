@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>nul
if not errorlevel 1 (
  py -3 -B skills\1688-photo-finder\scripts\photo_entry.py setup
  goto done
)
where python >nul 2>nul
if errorlevel 1 (
  echo No local Python 3 was found. Nothing was configured or sent.
  goto done
)
python -B skills\1688-photo-finder\scripts\photo_entry.py setup
:done
pause

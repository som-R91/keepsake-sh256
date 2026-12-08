@echo off
rem Double-click to start Keepsake on Windows.
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
where python >nul 2>nul || (echo Python is not installed. See the guide: Before you start. & pause & exit /b 1)
python -m keepsake
pause

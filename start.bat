@echo off
cd /d "%~dp0"
set "PY=C:\ServBay\packages\python\current\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" main.py
echo.
pause

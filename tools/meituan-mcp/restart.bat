@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0manage.ps1" -Action restart
exit /b %errorlevel%

@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0manage.ps1" -Action stop
exit /b %errorlevel%

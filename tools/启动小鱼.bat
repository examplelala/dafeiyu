@echo off
chcp 65001 >nul
set "PYW=E:\Python3.10\pythonw.exe"
if not exist "%PYW%" set "PYW=pythonw.exe"
start "" "%PYW%" "%~dp0..\companion\launcher.py"

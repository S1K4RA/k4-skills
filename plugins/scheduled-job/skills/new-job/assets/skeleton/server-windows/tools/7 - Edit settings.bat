@echo off
rem __APP__: Settings. Keep this file next to __APP__-tools.ps1.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0__APP__-tools.ps1" -Action Settings

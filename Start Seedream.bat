@echo off
rem Double-click to set up (first time) and start seedream. No terminal needed:
rem a small seedream window shows the progress and then runs the app.
start "" powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0scripts\seedream-launcher.ps1"

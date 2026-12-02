@echo off
rem Double-click to set up (first time) and start seedream.
title seedream
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-seedream.ps1" %*

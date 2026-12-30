@echo off
chcp 65001 > nul
title Accu-Chek Glucose Analytics
cd /d "%~dp0"
python -X utf8 desktop_app.py
if errorlevel 1 pause

@echo off
cd /d "%~dp0"
python -m gmailpro
if errorlevel 1 pause

@echo off
title cli-doctor
python "%~dp0windows\cli_doctor.py" %*
if errorlevel 1 pause

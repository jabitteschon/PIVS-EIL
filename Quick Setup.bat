@echo off
rem Opens the EIL Webmap Quick Setup window. Needs Python 3 on PATH.
python "%~dp0quick_setup_gui.py"
if errorlevel 1 pause

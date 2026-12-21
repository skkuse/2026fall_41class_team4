@echo off
cd /d "%~dp0"
echo http://127.0.0.1:18765/
python -B serve.py --bind 127.0.0.1 --port 18765
if errorlevel 1 pause

@echo off
:: Блокування клавіш потребує прав адміністратора
net session >nul 2>&1 || (powershell -Command "Start-Process '%~f0' -Verb RunAs" & exit /b)
cd /d "%~dp0"
python -m pip install -q -r requirements.txt
python analog_pad.py
pause

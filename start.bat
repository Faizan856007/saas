@echo off
cd /d "%~dp0"
if not exist run.py (echo Is file ko telepulse folder ke andar rakhiye, run.py ke saath. & pause & exit /b 1)
set PY=python
where py >nul 2>nul && set PY=py -3
%PY% --version || (echo Python nahi mila. python.org se install karein aur "Add python.exe to PATH" tick karein. & pause & exit /b 1)
if not exist .venv\Scripts\python.exe %PY% -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt || (echo Install fail hua. Upar ka error bhejiye. & pause & exit /b 1)
echo.
echo Browser mein kholiye: http://127.0.0.1:8000    (ye window band mat karna)
.venv\Scripts\python.exe run.py
pause

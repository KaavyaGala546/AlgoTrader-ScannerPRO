@echo off
REM Builds dist\RangeTrigger.exe on Windows. Needs Python 3.10+ from python.org ("Add python.exe to PATH" ticked).
cd /d "%~dp0"

where py >nul 2>nul && (set PY=py -3) || (set PY=python)

echo Creating build environment...
%PY% -m venv .buildenv || goto :fail
call .buildenv\Scripts\activate.bat || goto :fail

echo Installing packages (first run takes a few minutes)...
python -m pip install --upgrade pip >nul
python -m pip install -r requirements.txt || goto :fail

echo Building RangeTrigger.exe...
nicegui-pack --onefile --windowed --name RangeTrigger levels_desk_app.py || goto :fail

echo.
echo Done: %~dp0dist\RangeTrigger.exe
echo Copy RangeTrigger.exe to any Windows PC and double-click it. config.json is created next to it on first run.
pause
exit /b 0

:fail
echo.
echo BUILD FAILED - see the messages above.
pause
exit /b 1

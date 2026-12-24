@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo Python was not found. Please run install.bat after installing Python 3.10+.
    pause
    exit /b 1
)

for /f "delims=" %%P in ('python -c "import sys, pathlib; p=pathlib.Path(sys.executable).with_name('pythonw.exe'); print(p if p.exists() else sys.executable)"') do set "PYW=%%P"

start "" "%PYW%" "%~dp0main.py" %*
exit /b 0

@echo off
setlocal
title Skyglass Installer
cd /d "%~dp0"

echo ========================================
echo   Skyglass - Windows Dependency Setup
echo ========================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python was not found in PATH.
    echo Please install Python 3.10 or newer from https://www.python.org/downloads/
    echo Be sure to check "Add python.exe to PATH" during installation.
    echo.
    pause
    exit /b 1
)

python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 (
    echo [ERROR] Python 3.10 or newer is required.
    python --version
    echo.
    pause
    exit /b 1
)

echo [1/3] Detected Python:
python --version
echo.

echo [2/3] Upgrading pip and installing / updating all required packages...
python -m pip install --upgrade pip --quiet
python -m pip install --upgrade -r "%~dp0requirements.txt"
if errorlevel 1 (
    echo.
    echo [ERROR] Failed to install dependencies. Check your internet connection and retry.
    echo.
    pause
    exit /b 1
)

echo.
echo [3/3] Verifying installation (including MP3 neural voice support)...
python -c "import google.genai, httpx, PyQt6.QtWidgets, PyQt6.QtNetwork, mss, PIL, cv2, numpy, pyautogui, pynput, pythoncom, win32com.client, win32con, win32gui, pyperclip, sounddevice, edge_tts, soundfile; assert 'MP3' in soundfile.available_formats(), 'soundfile MP3 codec missing'; print('All libraries ready!')"
if errorlevel 1 (
    echo [ERROR] Verification failed. Try re-running install.bat as a normal user.
    echo.
    pause
    exit /b 1
)

echo.
echo ========================================
echo   Setup Complete!
echo   - Launch:  double-click start.bat (or Skyglass.vbs)
echo   - Close:   double-click stop.bat (or right-click tray icon -> Quit)
echo   - Provider: pick Gemini, OpenAI, Claude, OpenRouter, Groq, or Ollama in Settings
echo ========================================
echo.
pause
exit /b 0

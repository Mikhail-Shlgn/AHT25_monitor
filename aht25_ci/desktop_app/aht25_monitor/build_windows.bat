@echo off
setlocal
cd /d "%~dp0"

REM Build is intended for CPython 3.13 x64 on Windows.
where py >nul 2>nul
if errorlevel 1 (
    echo ERROR: Python Launcher (py.exe) was not found.
    echo Install Python 3.13 x64 from python.org and enable the Python Launcher.
    pause
    exit /b 1
)

py -3.13 -c "import sys; print(sys.version)" >nul 2>nul
if errorlevel 1 (
    echo ERROR: Python 3.13 was not found by the Python Launcher.
    echo Check that Python 3.13 x64 is installed. You do not need Python 3.11.
    pause
    exit /b 1
)

REM Recreate the virtual environment if it was made with another Python version.
if exist .venv-build\Scripts\python.exe (
    .venv-build\Scripts\python.exe -c "import sys; raise SystemExit(0 if sys.version_info[:2] == (3,13) else 1)" >nul 2>nul
    if errorlevel 1 rmdir /s /q .venv-build
)

if not exist .venv-build\Scripts\python.exe (
    py -3.13 -m venv .venv-build
    if errorlevel 1 goto :error
)

call .venv-build\Scripts\activate.bat
if errorlevel 1 goto :error

python -m pip install --upgrade pip
if errorlevel 1 goto :error

REM These releases provide Python 3.13-compatible Windows wheels.
python -m pip install PySide6==6.12.1 pyqtgraph==0.14.0 pyserial==3.5 pyinstaller==6.22.3
if errorlevel 1 goto :error

python -m PyInstaller --noconfirm --clean --onefile --windowed --name AHT25_Monitor --collect-all PySide6 --collect-all pyqtgraph --collect-all serial main.py
if errorlevel 1 goto :error

echo.
echo Build complete: dist\AHT25_Monitor.exe
echo Copy this EXE to a Windows PC and run it. No Python installation is required there.
pause
exit /b 0

:error
echo.
echo Build failed. Read the error messages above.
pause
exit /b 1

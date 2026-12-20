@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul || (echo Python Launcher not found. Install Python 3.11-64 (64-bit). & pause & exit /b 1)
py -3.11-64 -c "import struct,sys; print(sys.version); assert struct.calcsize('P')*8 == 64" || (echo Wrong Python version or architecture. & pause & exit /b 1)
if exist .venv-build\Scripts\python.exe rmdir /s /q .venv-build
py -3.11-64 -m venv .venv-build || goto :error
call .venv-build\Scripts\activate.bat || goto :error
python -m pip install --upgrade "pip<25"
if errorlevel 1 goto :error
python -m pip install -r requirements.txt pyinstaller==6.11.1
if errorlevel 1 goto :error
python -m PyInstaller --noconfirm --clean --onefile --windowed --name AHT25_Monitor_Windows10plus --collect-all PySide6 --collect-all pyqtgraph --collect-all serial main.py
if errorlevel 1 goto :error
echo Build complete: dist\AHT25_Monitor_Windows10plus.exe
pause
exit /b 0
:error
echo Build failed.
pause
exit /b 1

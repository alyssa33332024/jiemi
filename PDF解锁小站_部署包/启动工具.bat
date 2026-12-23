@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

where py >nul 2>nul
if %errorlevel%==0 (set "PYCMD=py") else (set "PYCMD=python")

%PYCMD% --version >nul 2>nul
if errorlevel 1 (
  echo [!] Python not found. Install Python 3.11+ first: https://www.python.org/downloads/
  pause
  exit /b 1
)

%PYCMD% -c "import flask, pymupdf" >nul 2>nul
if errorlevel 1 (
  echo [*] First run: installing flask and pymupdf, please wait ...
  %PYCMD% -m pip install --quiet --upgrade pip
  %PYCMD% -m pip install --quiet flask pymupdf
)

echo [*] Starting PDF unlock server at http://127.0.0.1:8765
echo [*] Keep this window open. Close it to stop.
%PYCMD% pdf_unlock_app.py
pause

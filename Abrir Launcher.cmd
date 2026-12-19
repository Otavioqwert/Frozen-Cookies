@echo off
setlocal
cd /d "%~dp0"

where pythonw >nul 2>&1
if %errorlevel%==0 (
    start "" pythonw "%~dp0launcher.py"
    exit /b 0
)

where py >nul 2>&1
if %errorlevel%==0 (
    start "" py -3 "%~dp0launcher.py"
    exit /b 0
)

where python >nul 2>&1
if %errorlevel%==0 (
    start "" python "%~dp0launcher.py"
    exit /b 0
)

echo.
echo [ERRO] Python nao encontrado neste computador.
echo Instale o Python 3.11+ (marcando "Add Python to PATH").
echo.
pause
exit /b 1

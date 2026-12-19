@echo off
setlocal
cd /d "%~dp0"

if exist "%~dp0dist\FrozenCookies\FrozenCookies.exe" (
    start "" "%~dp0dist\FrozenCookies\FrozenCookies.exe" %*
    exit /b 0
)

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
echo [ERRO] Nenhum executavel ou Python encontrado.
echo Instale o Python 3.11+ ou execute "Instalar e Compilar.cmd".
echo.
pause
exit /b 1

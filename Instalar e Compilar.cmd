@echo off
setlocal
cd /d "%~dp0"
title Frozen Cookies - Instalacao e Build

echo ================================================
echo   Frozen Cookies - Instalador Plug-and-Play
echo ================================================
echo.

set "PYCMD="
where py >nul 2>&1 && set "PYCMD=py -3"
if not defined PYCMD (
    where python >nul 2>&1 && set "PYCMD=python"
)

if not defined PYCMD (
    echo [ERRO] Python nao encontrado. Instale o Python 3.11+ marcando "Add Python to PATH".
    pause
    exit /b 1
)

echo [1/4] Instalando dependencias (cryptography, PySide6, PyInstaller)...
%PYCMD% -m pip install --upgrade pip
%PYCMD% -m pip install cryptography PySide6 PyInstaller
if errorlevel 1 (
    echo [ERRO] Falha ao instalar dependencias.
    pause
    exit /b 1
)

echo.
echo [2/4] Limpando artefatos legados (salt.bin e *.enc)...
%PYCMD% "%~dp0core.py" --cleanup-legacy

echo.
echo [3/4] Rodando selftest de integridade e criptografia...
%PYCMD% "%~dp0core.py" --selftest
if errorlevel 1 (
    echo [ERRO] Selftest falhou. Verifique as mensagens acima.
    pause
    exit /b 1
)

echo.
echo [4/4] Compilando executavel portatil (dist\FrozenCookies\FrozenCookies.exe)...
%PYCMD% "%~dp0build_windows.py"
if errorlevel 1 (
    echo [ERRO] Falha no build do executavel.
    pause
    exit /b 1
)

echo.
echo [OK] Tudo pronto! Clique duas vezes em "Iniciar Frozen Cookies.cmd" para navegar.
echo.
pause
exit /b 0

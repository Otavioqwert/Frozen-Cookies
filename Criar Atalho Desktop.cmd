@echo off
setlocal
cd /d "%~dp0"
title Frozen Cookies - Criar Atalho na Area de Trabalho

set "SCRIPT_DIR=%~dp0"
set "TARGET=%SCRIPT_DIR%Iniciar Frozen Cookies.cmd"
set "ICON_FILE=%SCRIPT_DIR%frozen_cookies.ico"

if not exist "%TARGET%" (
    echo [ERRO] "%TARGET%" nao encontrado.
    pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "$ws = New-Object -ComObject WScript.Shell; " ^
    "$desktop = [Environment]::GetFolderPath('Desktop'); " ^
    "$lnk = $ws.CreateShortcut((Join-Path $desktop 'Frozen Cookies.lnk')); " ^
    "$lnk.TargetPath = '%TARGET%'; " ^
    "$lnk.WorkingDirectory = '%SCRIPT_DIR%'; " ^
    "$lnk.Description = 'Frozen Cookies - Navegador local focado em privacidade'; " ^
    "if (Test-Path '%ICON_FILE%') { $lnk.IconLocation = '%ICON_FILE%,0'; } " ^
    "$lnk.Save(); " ^
    "Write-Host '[OK] Atalho criado em:' (Join-Path $desktop 'Frozen Cookies.lnk')"

echo.
pause
exit /b 0

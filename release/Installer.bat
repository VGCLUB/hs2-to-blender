@echo off
setlocal
title HS2 to Blender / Unity - Installateur
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install_HS2_Pipeline.ps1" %*
if errorlevel 1 (
    echo.
    echo L'installation a rencontre une erreur (code %errorlevel%).
    pause
)
endlocal

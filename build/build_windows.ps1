#requires -Version 5.1
<#
.SYNOPSIS
    Compila Stock & ETF Screener en un paquete ejecutable de Windows (--onedir) con PyInstaller.
.DESCRIPTION
    Ejecuta PyInstaller dentro del entorno gestionado por uv, empaquetando Streamlit,
    los metadatos necesarios, la carpeta data/ y la configuracion .streamlit/.
    El resultado queda en dist\StockETFScreener\, listo para compilar con build\installer.iss.
#>

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

Write-Host "==> Sincronizando entorno con uv..." -ForegroundColor Cyan
uv sync

Write-Host "==> Compilando ejecutable con PyInstaller (--onedir)..." -ForegroundColor Cyan
uv run --with pyinstaller pyinstaller `
    --name "StockETFScreener" `
    --onedir `
    --noconfirm `
    --clean `
    --collect-all streamlit `
    --collect-all altair `
    --copy-metadata streamlit `
    --add-data "data;data" `
    --add-data ".streamlit;.streamlit" `
    --add-data "ui;ui" `
    --add-data "core;core" `
    --hidden-import "core" `
    --hidden-import "ui" `
    run_app.py

Write-Host ""
Write-Host "==> Compilacion completada en: $ProjectRoot\dist\StockETFScreener\" -ForegroundColor Green
Write-Host "    Siguiente paso: compila build\installer.iss con Inno Setup para generar el instalador .exe." -ForegroundColor Gray

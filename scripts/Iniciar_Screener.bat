@echo off
setlocal enabledelayedexpansion

title Stock ^& ETF Screener — Lanzador Portable

:: Ir a la raiz del proyecto (carpeta padre de scripts\)
cd /d "%~dp0.."

echo ========================================================
echo   Stock ^& ETF Screener (Dashboard Local Portable)
echo ========================================================
echo.

:: Verificar si uv esta disponible en PATH o rutas estandar
set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%PATH%"
where uv >nul 2>&1
if %errorlevel% neq 0 (
    echo [1/3] No se encontro 'uv'. Instalando automaticamente...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
    set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%PATH%"
    where uv >nul 2>&1
    if %errorlevel% neq 0 (
        echo.
        echo [ERROR] No se pudo instalar o detectar 'uv'.
        echo Verifica tu conexion a internet o instala uv manualmente desde https://docs.astral.sh/uv/
        pause
        exit /b 1
    )
) else (
    echo [1/3] 'uv' detectado correctamente.
)

echo [2/3] Preparando entorno Python y dependencias (uv sync)...
uv sync
if %errorlevel% neq 0 (
    echo.
    echo [ERROR] Fallo la preparacion de dependencias con 'uv sync'.
    pause
    exit /b 1
)

echo [3/3] Iniciando Stock ^& ETF Screener en tu navegador...
echo       (Cierra esta ventana cuando quieras detener el dashboard)
echo.
uv run python run_app.py
if %errorlevel% neq 0 (
    echo.
    echo [ERROR] La aplicacion termino con codigo de error %errorlevel%.
    pause
)

endlocal

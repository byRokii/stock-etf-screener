@echo off
setlocal enabledelayedexpansion

title Stock ^& ETF Screener — Actualizar desde ZIP

cd /d "%~dp0.."

echo ========================================================
echo   Stock ^& ETF Screener — Actualizador Seguro desde ZIP
echo ========================================================
echo.
echo   Conserva intactos: config\ (API keys, tickers propios)
echo   y tu cache SQLite local (market_cache.db).
echo.

set "ZIP_FILE=%~1"
if "%ZIP_FILE%"=="" (
    echo Arrastra y suelta el archivo .zip descargado de GitHub
    echo sobre este script, o escribe la ruta completa al .zip:
    echo.
    set /p "ZIP_FILE=Ruta del archivo .zip: "
)

:: Quitar comillas si el usuario las pego
set "ZIP_FILE=%ZIP_FILE:"=%"

if not exist "%ZIP_FILE%" (
    echo.
    echo [ERROR] No se encontro el archivo: "%ZIP_FILE%"
    pause
    exit /b 1
)

set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%PATH%"
echo [1/2] Aplicando actualizacion desde "%ZIP_FILE%"...
uv run python -m core.updater "%ZIP_FILE%"
if %errorlevel% neq 0 (
    echo.
    echo [ERROR] No se pudo aplicar la actualizacion.
    pause
    exit /b 1
)

echo.
echo [2/2] Sincronizando dependencias ^(uv sync^)...
uv sync
if %errorlevel% neq 0 (
    echo.
    echo [AVISO] La actualizacion se copio, pero 'uv sync' reporto un error.
    pause
    exit /b 1
)

echo.
echo ========================================================
echo   Actualizacion completada. Ya puedes abrir Iniciar_Screener.bat
echo ========================================================
pause
endlocal

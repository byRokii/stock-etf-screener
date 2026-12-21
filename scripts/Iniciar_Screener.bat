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
    echo [1/4] No se encontro 'uv'. Instalando automaticamente...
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
    echo [1/4] 'uv' detectado correctamente.
)

:: Auto-actualizacion segura (si existe .git o un archivo update.zip en la raiz)
if exist ".git" (
    where git >nul 2>&1
    if !errorlevel! equ 0 (
        echo [2/4] Buscando actualizaciones en GitHub ^(git pull --ff-only^)...
        git pull --ff-only >nul 2>&1
        if !errorlevel! equ 0 (
            echo       Repositorio actualizado correctamente.
        ) else (
            echo       Sin conexion o con cambios locales; continuando con la version actual.
        )
    ) else (
        echo [2/4] Git no instalado; continuando con la version actual.
    )
) else if exist "update.zip" (
    echo [2/4] Detectado 'update.zip'. Aplicando actualizacion de forma segura...
    uv run python -m core.updater "update.zip"
    if !errorlevel! equ 0 (
        del /f /q "update.zip" >nul 2>&1
    )
) else (
    echo [2/4] Modo carpeta portable ^(puedes actualizar desde Configuracion o arrastrando un ZIP a Actualizar_desde_ZIP.bat^).
)

echo [3/4] Preparando entorno Python y dependencias ^(uv sync^)...
uv sync
if %errorlevel% neq 0 (
    echo.
    echo [ERROR] Fallo la preparacion de dependencias con 'uv sync'.
    pause
    exit /b 1
)

echo [4/4] Iniciando Stock ^& ETF Screener en tu navegador...
echo       ^(Cierra esta ventana cuando quieras detener el dashboard^)
echo.
uv run python run_app.py
if %errorlevel% neq 0 (
    echo.
    echo [ERROR] La aplicacion termino con codigo de error %errorlevel%.
    pause
)

endlocal

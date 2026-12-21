#!/usr/bin/env bash
set -euo pipefail

# Ir a la raiz del proyecto (carpeta padre de scripts/)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${PROJECT_ROOT}"

echo "========================================================"
echo "  Stock & ETF Screener (Dashboard Local Portable)"
echo "========================================================"
echo ""

export PATH="${HOME}/.local/bin:${HOME}/.cargo/bin:${PATH}"

if ! command -v uv >/dev/null 2>&1; then
  echo "[1/4] No se encontro 'uv'. Instalando automaticamente..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="${HOME}/.local/bin:${HOME}/.cargo/bin:${PATH}"
  if ! command -v uv >/dev/null 2>&1; then
    echo ""
    echo "[ERROR] No se pudo instalar o detectar 'uv'."
    echo "Instala uv manualmente desde https://docs.astral.sh/uv/"
    read -r -p "Presiona Enter para cerrar..."
    exit 1
  fi
else
  echo "[1/4] 'uv' detectado correctamente."
fi

# Auto-actualizacion segura (si existe .git o update.zip)
if [ -d ".git" ] && command -v git >/dev/null 2>&1; then
  echo "[2/4] Buscando actualizaciones en GitHub (git pull --ff-only)..."
  if git pull --ff-only >/dev/null 2>&1; then
    echo "      Repositorio actualizado correctamente."
  else
    echo "      Sin conexion o con cambios locales; continuando con la version actual."
  fi
elif [ -f "update.zip" ]; then
  echo "[2/4] Detectado 'update.zip'. Aplicando actualizacion de forma segura..."
  if uv run python -m core.updater "update.zip"; then
    rm -f "update.zip"
  fi
else
  echo "[2/4] Modo carpeta portable (puedes actualizar desde Configuracion -> Actualizacion de la App)."
fi

echo "[3/4] Preparando entorno Python y dependencias (uv sync)..."
uv sync

echo "[4/4] Iniciando Stock & ETF Screener en tu navegador..."
echo "      (Presiona Ctrl+C o cierra esta terminal para detener el dashboard)"
echo ""
uv run python run_app.py

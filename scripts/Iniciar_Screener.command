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
  echo "[1/3] No se encontro 'uv'. Instalando automaticamente..."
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
  echo "[1/3] 'uv' detectado correctamente."
fi

echo "[2/3] Preparando entorno Python y dependencias (uv sync)..."
uv sync

echo "[3/3] Iniciando Stock & ETF Screener en tu navegador..."
echo "      (Presiona Ctrl+C o cierra esta terminal para detener el dashboard)"
echo ""
uv run python run_app.py

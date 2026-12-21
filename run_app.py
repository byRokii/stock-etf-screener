"""Bridge launcher for Stock & ETF Screener compatible with both `uv run` and PyInstaller."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def resolve_bundle_root() -> Path:
    """Resolve base path for bundled assets (supports PyInstaller sys._MEIPASS)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def main() -> None:
    bundle_root = resolve_bundle_root()
    app_script = bundle_root / "ui" / "app.py"

    if not app_script.exists():
        raise FileNotFoundError(f"No se encontró la interfaz Streamlit en: {app_script}")

    # Ensure root is on sys.path and cwd points to bundle_root so .streamlit/config.toml loads
    if str(bundle_root) not in sys.path:
        sys.path.insert(0, str(bundle_root))
    os.chdir(bundle_root)

    port = os.environ.get("SCREENER_PORT", "8501")
    headless = os.environ.get("SCREENER_HEADLESS", "false").strip().lower()
    if headless not in ("true", "false"):
        headless = "false"

    from streamlit.web import cli as stcli

    sys.argv = [
        "streamlit",
        "run",
        str(app_script),
        "--global.developmentMode=false",
        f"--server.headless={headless}",
        f"--server.port={port}",
        "--browser.gatherUsageStats=false",
    ]
    sys.exit(stcli.main())


if __name__ == "__main__":
    main()

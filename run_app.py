"""Bridge launcher for Stock & ETF Screener compatible with both `uv run` and PyInstaller."""

from __future__ import annotations

import os
import socket
import sys
from pathlib import Path


def resolve_bundle_root() -> Path:
    """Resolve base path for bundled assets (supports PyInstaller sys._MEIPASS)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def _is_port_available(port: int, host: str = "127.0.0.1") -> bool:
    """Return True if a TCP socket can bind cleanly to (host, port)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
            return True
        except OSError:
            return False


def find_available_port(preferred_port: int = 8501, max_attempts: int = 50) -> int:
    """Return preferred_port if free, otherwise scan upward for the next open port.

    Prevents crashes on Windows when port 8501 is already used by another instance,
    another app, or reserved by Hyper-V / WinNAT excluded port ranges.
    """
    for candidate in range(preferred_port, preferred_port + max_attempts):
        if _is_port_available(candidate, "127.0.0.1") and _is_port_available(candidate, "0.0.0.0"):
            return candidate

    # Last resort: ask the OS for any free ephemeral port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def main() -> None:
    bundle_root = resolve_bundle_root()
    app_script = bundle_root / "ui" / "app.py"

    if not app_script.exists():
        raise FileNotFoundError(f"No se encontró la interfaz Streamlit en: {app_script}")

    # Ensure root is on sys.path and cwd points to bundle_root so .streamlit/config.toml loads
    if str(bundle_root) not in sys.path:
        sys.path.insert(0, str(bundle_root))
    os.chdir(bundle_root)

    raw_port = os.environ.get("SCREENER_PORT", "8501").strip()
    try:
        preferred_port = int(raw_port)
    except ValueError:
        preferred_port = 8501

    port = find_available_port(preferred_port=preferred_port)
    if port != preferred_port:
        print(
            f"[INFO] El puerto {preferred_port} ya esta en uso o reservado por Windows; "
            f"iniciando en el puerto disponible {port}..."
        )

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

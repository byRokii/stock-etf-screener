"""Safe self-updater for portable (ZIP) installations of Stock & ETF Screener.

Supports two frictionless update flows for users who downloaded the project as a ZIP:
1. Offline/Private ZIP apply: upload or drop a GitHub "Download ZIP" archive and apply it safely.
2. Direct GitHub download: fetch the latest branch ZIP directly from GitHub (supports both
   public repos without tokens and private repos with a user-provided local read-only token).

Protected local paths (`config/`, `*.db`, `.venv/`, `.git/`) are NEVER overwritten.
"""

from __future__ import annotations

import io
import os
import stat
import sys
import tomllib
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Optional

import requests

from core.models import get_bundle_dir

# Only these top-level folders/files may be updated from a release/branch ZIP.
ALLOWED_TOP_LEVEL_DIRS = {
    "core",
    "ui",
    "scripts",
    "build",
    "tests",
    ".streamlit",
}
ALLOWED_EXACT_FILES = {
    "data/catalog_etfs.json",
    "run_app.py",
    "pyproject.toml",
    "uv.lock",
    "README.md",
    ".gitignore",
}
PROTECTED_PREFIXES = ("config/", ".venv/", ".git/", "dist/", "build/output/", "build/work/")
PROTECTED_SUFFIXES = (".db", ".db-wal", ".db-shm", ".db-journal")


@dataclass
class UpdateResult:
    """Outcome summary after applying an application update."""

    success: bool
    message: str
    updated_files: list[str] = field(default_factory=list)
    skipped_files: list[str] = field(default_factory=list)
    new_version: Optional[str] = None


def get_app_version(project_root: Optional[Path] = None) -> str:
    """Read the installed app version from pyproject.toml."""
    root = project_root or get_bundle_dir()
    pyproject_path = root / "pyproject.toml"
    if not pyproject_path.exists():
        return "unknown"
    try:
        data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        return str(data.get("project", {}).get("version") or "unknown")
    except (OSError, tomllib.TOMLDecodeError):
        return "unknown"


def _strip_common_archive_root(names: list[str]) -> str:
    """Detect GitHub's single top-level wrapper folder (e.g. 'stock-etf-screener-main/')."""
    top_parts: set[str] = set()
    for name in names:
        clean = name.lstrip("/")
        if not clean:
            continue
        first = clean.split("/", 1)[0]
        if first:
            top_parts.add(first)

    if len(top_parts) == 1:
        sole = next(iter(top_parts))
        if sole not in ALLOWED_TOP_LEVEL_DIRS and sole not in ("data",):
            return f"{sole}/"
    return ""


def _is_allowed_relative_path(rel_posix: str) -> bool:
    """Allowlist check ensuring protected user data and arbitrary paths are never touched."""
    if not rel_posix or rel_posix.endswith("/"):
        return False

    pure = PurePosixPath(rel_posix)
    if pure.is_absolute() or ".." in pure.parts:
        return False

    normalized = pure.as_posix()
    lower = normalized.lower()

    if any(lower.startswith(prefix) for prefix in PROTECTED_PREFIXES):
        return False
    if any(lower.endswith(suffix) for suffix in PROTECTED_SUFFIXES):
        return False
    if "__pycache__" in pure.parts:
        return False

    if normalized in ALLOWED_EXACT_FILES:
        return True
    if pure.parts and pure.parts[0] in ALLOWED_TOP_LEVEL_DIRS:
        return True
    return False


def apply_update_from_zip_bytes(
    zip_bytes: bytes,
    target_dir: Optional[Path] = None,
) -> UpdateResult:
    """Safely extract allowed app files from a ZIP archive into target_dir."""
    if getattr(sys, "frozen", False):
        return UpdateResult(
            success=False,
            message=(
                "Esta instalación es un ejecutable compilado (.exe). "
                "Para actualizarla, ejecuta el nuevo instalador StockETFScreener_Setup.exe."
            ),
        )

    dest_root = (target_dir or get_bundle_dir()).resolve()
    if not dest_root.exists():
        return UpdateResult(success=False, message=f"Directorio destino no existe: {dest_root}")

    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile:
        return UpdateResult(
            success=False,
            message="El archivo proporcionado no es un ZIP válido o está corrupto.",
        )

    with zf:
        infos = [info for info in zf.infolist() if not info.is_dir()]
        if not infos:
            return UpdateResult(success=False, message="El archivo ZIP está vacío.")

        prefix = _strip_common_archive_root([info.filename for info in infos])
        candidates: list[tuple[zipfile.ZipInfo, str]] = []
        skipped: list[str] = []

        for info in infos:
            raw_name = info.filename.replace("\\", "/").lstrip("/")
            rel_name = raw_name[len(prefix) :] if (prefix and raw_name.startswith(prefix)) else raw_name
            if _is_allowed_relative_path(rel_name):
                candidates.append((info, rel_name))
            else:
                skipped.append(rel_name)

        # Sanity check: ensure this ZIP actually looks like Stock & ETF Screener
        candidate_paths = {rel for _, rel in candidates}
        if not ("run_app.py" in candidate_paths or "pyproject.toml" in candidate_paths):
            return UpdateResult(
                success=False,
                message=(
                    "El ZIP no contiene los archivos esperados del proyecto "
                    "(falta run_app.py o pyproject.toml). No se modificó ningún archivo."
                ),
            )

        updated: list[str] = []
        locked_files: list[str] = []
        for info, rel_name in candidates:
            target_path = (dest_root / rel_name).resolve()
            # Guard against Zip Slip traversal
            try:
                target_path.relative_to(dest_root)
            except ValueError:
                skipped.append(rel_name)
                continue

            target_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                target_path.write_bytes(zf.read(info))
            except OSError:
                locked_files.append(rel_name)
                continue

            if rel_name.endswith((".command", ".sh")) and os.name != "nt":
                current_mode = target_path.stat().st_mode
                target_path.chmod(current_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

            updated.append(rel_name)

    if not updated and locked_files:
        return UpdateResult(
            success=False,
            message=(
                "Windows bloqueó la escritura de los archivos mientras la app estaba abierta "
                f"({', '.join(locked_files[:5])}). Cierra el dashboard y arrastra el ZIP sobre "
                "scripts\\Actualizar_desde_ZIP.bat."
            ),
            skipped_files=sorted(skipped + locked_files),
        )

    new_version = get_app_version(dest_root)
    locked_note = (
        f" (Omitidos por estar en uso: {', '.join(locked_files)})." if locked_files else ""
    )
    return UpdateResult(
        success=True,
        message=(
            f"Actualización aplicada correctamente ({len(updated)} archivos actualizados, "
            f"versión v{new_version}).{locked_note} Tu carpeta config/ y tu caché SQLite se "
            "conservaron intactas. Cierra la ventana del lanzador y vuelve a abrir "
            "Iniciar_Screener.bat para cargar la nueva versión."
        ),
        updated_files=sorted(updated),
        skipped_files=sorted(skipped + locked_files),
        new_version=new_version,
    )


def apply_update_from_zip_file(
    zip_path: Path,
    target_dir: Optional[Path] = None,
) -> UpdateResult:
    """Apply an update from a local .zip file path."""
    path = Path(zip_path).expanduser().resolve()
    if not path.exists() or not path.is_file():
        return UpdateResult(success=False, message=f"No se encontró el archivo ZIP: {path}")
    try:
        data = path.read_bytes()
    except OSError as exc:
        return UpdateResult(success=False, message=f"No se pudo leer el archivo ZIP: {exc}")
    return apply_update_from_zip_bytes(data, target_dir=target_dir)


def _github_headers(github_token: str = "") -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "StockETFScreener-Updater",
    }
    token = (github_token or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def check_github_latest_commit(
    repo_slug: str,
    branch: str = "main",
    github_token: str = "",
    timeout: float = 8.0,
) -> tuple[bool, str]:
    """Query GitHub API for the latest commit on the configured branch."""
    slug = (repo_slug or "").strip().strip("/")
    if not slug or "/" not in slug:
        return False, "Formato de repositorio inválido (usa 'usuario/repositorio')."

    url = f"https://api.github.com/repos/{slug}/commits/{branch.strip() or 'main'}"
    try:
        resp = requests.get(url, headers=_github_headers(github_token), timeout=timeout)
        if resp.status_code in (401, 403):
            return False, (
                "Acceso denegado por GitHub (HTTP 401/403). Si el repositorio es privado, "
                "ingresa un Personal Access Token de solo lectura o actualiza subiendo el ZIP."
            )
        if resp.status_code == 404:
            return False, (
                "Repositorio o rama no encontrados (HTTP 404). En repositorios privados "
                "se requiere un token de lectura, o bien usar 'Actualizar desde ZIP'."
            )
        resp.raise_for_status()
        data = resp.json()
        sha = str(data.get("sha") or "")[:7]
        commit = data.get("commit") or {}
        date_str = str((commit.get("committer") or {}).get("date") or "")
        msg_line = str(commit.get("message") or "").splitlines()[0][:80]
        return True, f"Último commit en `{slug}@{branch}`: `{sha}` ({date_str}) — {msg_line}"
    except requests.RequestException as exc:
        return False, f"Error consultando GitHub: {exc}"


def download_and_apply_github_update(
    repo_slug: str,
    branch: str = "main",
    github_token: str = "",
    target_dir: Optional[Path] = None,
    timeout: float = 25.0,
) -> UpdateResult:
    """Download branch zipball from GitHub and apply it safely over the portable folder."""
    slug = (repo_slug or "").strip().strip("/")
    br = (branch or "main").strip()
    if not slug or "/" not in slug:
        return UpdateResult(
            success=False,
            message="Formato de repositorio inválido (esperado 'usuario/repositorio').",
        )

    # Use GitHub API zipball endpoint (works seamlessly for both public and private repos with Bearer token)
    url = f"https://api.github.com/repos/{slug}/zipball/{br}"
    try:
        resp = requests.get(
            url,
            headers=_github_headers(github_token),
            timeout=timeout,
            allow_redirects=True,
        )
        if resp.status_code in (401, 403, 404):
            return UpdateResult(
                success=False,
                message=(
                    f"No se pudo descargar desde GitHub (HTTP {resp.status_code}). "
                    "Si el repositorio es privado, configura un token de solo lectura "
                    "o descarga el ZIP desde GitHub y súbelo en 'Actualizar desde archivo ZIP'."
                ),
            )
        resp.raise_for_status()
    except requests.RequestException as exc:
        return UpdateResult(success=False, message=f"Error de red al descargar actualización: {exc}")

    return apply_update_from_zip_bytes(resp.content, target_dir=target_dir)


def _cli_main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("Uso: python -m core.updater <ruta_al_archivo.zip>")
        return 1
    result = apply_update_from_zip_file(Path(argv[1]))
    print(result.message)
    return 0 if result.success else 1


if __name__ == "__main__":
    raise SystemExit(_cli_main(sys.argv))

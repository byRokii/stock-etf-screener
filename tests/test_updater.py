"""Unit tests for core/updater.py safe ZIP and GitHub self-updater."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

from core.updater import (
    apply_update_from_zip_bytes,
    check_github_latest_commit,
    download_and_apply_github_update,
    get_app_version,
)


def _make_zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content.encode("utf-8"))
    return buf.getvalue()


def test_apply_github_zip_updates_app_and_preserves_user_data(tmp_path: Path) -> None:
    """GitHub wrapper ZIP updates code cleanly without overwriting config/ or SQLite DB."""
    # Pre-existing installation with user secrets, custom catalog, and SQLite DB
    (tmp_path / "config").mkdir(parents=True)
    (tmp_path / "data").mkdir(parents=True)
    (tmp_path / "core").mkdir(parents=True)

    user_settings = tmp_path / "config" / "user_settings.json"
    user_settings.write_text('{"finnhub_api_key": "MY_SECRET_KEY"}', encoding="utf-8")
    custom_cat = tmp_path / "config" / "custom_catalog.json"
    custom_cat.write_text('[{"ticker": "CUSTOM"}]', encoding="utf-8")
    sqlite_db = tmp_path / "data" / "market_cache.db"
    sqlite_db.write_text("SQLITE_LIVE_DATA", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text('[project]\nname="x"\nversion="1.0.0"\n', encoding="utf-8")

    # Incoming GitHub Download ZIP (nested inside stock-etf-screener-main/)
    # Deliberately includes malicious/protected files to confirm allowlist blocks them
    archive = _make_zip(
        {
            "stock-etf-screener-main/pyproject.toml": '[project]\nname = "stock-etf-screener"\nversion = "1.2.0"\n',
            "stock-etf-screener-main/run_app.py": "# updated launcher\n",
            "stock-etf-screener-main/core/models.py": "# updated models\n",
            "stock-etf-screener-main/data/catalog_etfs.json": "[]",
            "stock-etf-screener-main/config/user_settings.json": '{"finnhub_api_key": "WIPED"}',
            "stock-etf-screener-main/data/market_cache.db": "OVERWRITTEN_DB",
            "stock-etf-screener-main/../../escape.txt": "EVIL",
        }
    )

    result = apply_update_from_zip_bytes(archive, target_dir=tmp_path)
    assert result.success is True
    assert result.new_version == "1.2.0"
    assert get_app_version(tmp_path) == "1.2.0"
    assert "core/models.py" in result.updated_files
    assert "run_app.py" in result.updated_files
    assert "data/catalog_etfs.json" in result.updated_files
    assert (tmp_path / "core" / "models.py").read_text(encoding="utf-8") == "# updated models\n"

    # User data MUST remain untouched
    assert user_settings.read_text(encoding="utf-8") == '{"finnhub_api_key": "MY_SECRET_KEY"}'
    assert custom_cat.read_text(encoding="utf-8") == '[{"ticker": "CUSTOM"}]'
    assert sqlite_db.read_text(encoding="utf-8") == "SQLITE_LIVE_DATA"
    assert not (tmp_path.parent / "escape.txt").exists()


def test_apply_update_rejects_corrupt_or_foreign_zip(tmp_path: Path) -> None:
    """Corrupt ZIP bytes or unrelated ZIPs fail cleanly without touching files."""
    bad = apply_update_from_zip_bytes(b"not a zip file", target_dir=tmp_path)
    assert bad.success is False
    assert "ZIP válido" in bad.message

    unrelated = _make_zip({"random_folder/hello.txt": "hi"})
    res = apply_update_from_zip_bytes(unrelated, target_dir=tmp_path)
    assert res.success is False
    assert "No se modificó ningún archivo" in res.message


def test_download_and_apply_github_update_success_and_private_auth_error(tmp_path: Path) -> None:
    """Direct GitHub zipball updater applies valid archive and reports clear message on 404."""
    archive = _make_zip(
        {
            "byRokii-stock-etf-screener-abc1234/pyproject.toml": '[project]\nversion = "1.3.0"\n',
            "byRokii-stock-etf-screener-abc1234/run_app.py": "# v1.3.0\n",
        }
    )
    ok_resp = MagicMock()
    ok_resp.status_code = 200
    ok_resp.content = archive
    ok_resp.raise_for_status.return_value = None

    with patch("core.updater.requests.get", return_value=ok_resp) as mock_get:
        res = download_and_apply_github_update(
            repo_slug="byRokii/stock-etf-screener",
            branch="main",
            github_token="test_pat_123",
            target_dir=tmp_path,
        )

    assert res.success is True
    assert res.new_version == "1.3.0"
    headers_sent = mock_get.call_args.kwargs["headers"]
    assert headers_sent["Authorization"] == "Bearer test_pat_123"

    # Private repo without token -> HTTP 404 friendly message
    resp_404 = MagicMock()
    resp_404.status_code = 404
    with patch("core.updater.requests.get", return_value=resp_404):
        res_fail = download_and_apply_github_update(
            repo_slug="byRokii/stock-etf-screener",
            branch="main",
            github_token="",
            target_dir=tmp_path,
        )
    assert res_fail.success is False
    assert "HTTP 404" in res_fail.message


def test_check_github_latest_commit() -> None:
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.raise_for_status.return_value = None
    mock_resp.json.return_value = {
        "sha": "abcdef1234567890",
        "commit": {
            "message": "Add safe ZIP updater\n\nDetails",
            "committer": {"date": "2026-12-21T04:00:00Z"},
        },
    }
    with patch("core.updater.requests.get", return_value=mock_resp):
        ok, msg = check_github_latest_commit("byRokii/stock-etf-screener", "main", "token")
    assert ok is True
    assert "abcdef1" in msg
    assert "Add safe ZIP updater" in msg

    with patch("core.updater.requests.get", side_effect=requests.ConnectionError("offline")):
        ok_err, msg_err = check_github_latest_commit("byRokii/stock-etf-screener", "main")
    assert ok_err is False
    assert "Error consultando GitHub" in msg_err

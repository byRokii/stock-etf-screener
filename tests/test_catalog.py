"""Unit tests for core/catalog.py remote GitHub sync, cached fallback, and corrupt JSON recovery."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from core.catalog import CatalogManager

GITHUB_RAW_URL = (
    "https://raw.githubusercontent.com/byRokii/screener-catalog/refs/heads/main/catalog_etfs.json"
)


def _base_catalog_payload() -> list[dict]:
    return [
        {
            "ticker": "NVDA",
            "name": "NVIDIA Corp (Local Base)",
            "sector": "Semiconductors",
            "sub_segment": "AI GPUs / Data Center",
            "tradable_on": ["NASDAQ", "Bitunix"],
            "etfs": [
                {
                    "symbol": "NVDL",
                    "type": "Single-Stock",
                    "leverage": "2x",
                    "direction": "Long",
                    "daily_reset": True,
                }
            ],
        }
    ]


def _remote_catalog_payload() -> list[dict]:
    return [
        {
            "ticker": "NVDA",
            "name": "NVIDIA Corp (GitHub Remote)",
            "sector": "Semiconductors",
            "sub_segment": "AI GPUs / Data Center / Networking",
            "tradable_on": ["NASDAQ", "Bitunix"],
            "etfs": [
                {
                    "symbol": "NVDL",
                    "type": "Single-Stock",
                    "leverage": "2x",
                    "direction": "Long",
                    "daily_reset": True,
                },
                {
                    "symbol": "NVD",
                    "type": "Single-Stock",
                    "leverage": "2x",
                    "direction": "Short",
                    "daily_reset": True,
                },
            ],
        },
        {
            "ticker": "GOOGL",
            "name": "Alphabet Inc",
            "sector": "Big Tech",
            "sub_segment": "Search / Cloud / AI",
            "tradable_on": ["NASDAQ", "Bitunix"],
            "etfs": [
                {
                    "symbol": "GGLL",
                    "type": "Single-Stock",
                    "leverage": "2x",
                    "direction": "Long",
                    "daily_reset": True,
                }
            ],
        },
    ]


def _cached_remote_payload() -> list[dict]:
    return [
        {
            "ticker": "AMD",
            "name": "Advanced Micro Devices (Cached Snapshot)",
            "sector": "Semiconductors",
            "sub_segment": "CPUs / AI Accelerators",
            "tradable_on": ["NASDAQ", "Bitunix"],
            "etfs": [
                {
                    "symbol": "AMDL",
                    "type": "Single-Stock",
                    "leverage": "2x",
                    "direction": "Long",
                    "daily_reset": True,
                }
            ],
        }
    ]


def _custom_catalog_payload() -> list[dict]:
    return [
        {
            "ticker": "PLTR",
            "name": "Palantir Technologies (Custom Local)",
            "sector": "AI & Software",
            "sub_segment": "Defense AI / Analytics",
            "tradable_on": ["NASDAQ"],
            "etfs": [
                {
                    "symbol": "PTIR",
                    "type": "Single-Stock",
                    "leverage": "2x",
                    "direction": "Long",
                    "daily_reset": True,
                }
            ],
        }
    ]


@pytest.fixture
def catalog_manager(tmp_path: Path) -> CatalogManager:
    """Create an isolated CatalogManager backed by temporary base, cache, and custom files."""
    base_path = tmp_path / "data" / "catalog_etfs.json"
    cache_path = tmp_path / "config" / "catalog_remote_cache.json"
    custom_path = tmp_path / "config" / "custom_catalog.json"

    base_path.parent.mkdir(parents=True, exist_ok=True)
    base_path.write_text(json.dumps(_base_catalog_payload(), indent=2), encoding="utf-8")

    return CatalogManager(
        base_catalog_path=base_path,
        remote_cache_path=cache_path,
        custom_catalog_path=custom_path,
    )


def test_github_download_success_updates_cache_and_merges_custom(
    catalog_manager: CatalogManager,
) -> None:
    """Successful GitHub download validates JSON, updates local cache, and preserves custom tickers."""
    catalog_manager.custom_catalog_path.parent.mkdir(parents=True, exist_ok=True)
    catalog_manager.custom_catalog_path.write_text(
        json.dumps(_custom_catalog_payload(), indent=2), encoding="utf-8"
    )

    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    mock_response.json.return_value = _remote_catalog_payload()

    with patch("core.catalog.requests.get", return_value=mock_response) as mock_get:
        entries, result = catalog_manager.sync_remote_catalog(GITHUB_RAW_URL, timeout=5.0)

    mock_get.assert_called_once_with(GITHUB_RAW_URL, timeout=5.0)
    assert result.source == "remote"
    assert result.remote_synced is True
    assert result.synced_at is not None
    assert result.custom_stocks_merged == 1
    assert [e.ticker for e in entries] == ["NVDA", "GOOGL", "PLTR"]
    assert entries[0].name == "NVIDIA Corp (GitHub Remote)"
    assert result.total_stocks == 3
    assert result.total_unique_etfs == 4  # NVDL, NVD, GGLL, PTIR

    # Verify remote cache file was persisted cleanly without overwriting local base
    assert catalog_manager.remote_cache_path.exists()
    cached_json = json.loads(catalog_manager.remote_cache_path.read_text(encoding="utf-8"))
    assert [item["ticker"] for item in cached_json] == ["NVDA", "GOOGL"]


def test_github_download_success_relational_v12_schema(catalog_manager: CatalogManager) -> None:
    """Successful GitHub download supports normalized relational schema v1.2.0."""
    v12_payload = {
        "metadata": {"schema_version": "1.2.0", "exchange": "Bitunix"},
        "stocks": [
            {
                "ticker_bitunix": "MUUSDT",
                "symbol": "MU",
                "company": "Micron Technology",
                "sub_segment": "Memoria (DRAM, HBM y NAND flash)",
                "category": "semiconductor_pure",
                "market": "US",
                "exchange_label": "NASDAQ",
                "underlying_id": "MU",
                "linked_etfs": ["MUUUSDT"],
                "basket_exposure_etfs": ["DRAMUSDT"],
            }
        ],
        "etfs": [
            {
                "ticker_bitunix": "MUUUSDT",
                "symbol": "MUU",
                "category": "single_stock_leveraged",
                "leverage": 2.0,
                "direction": "LONG",
                "daily_reset": True,
            },
            {
                "ticker_bitunix": "DRAMUSDT",
                "symbol": "DRAM",
                "category": "sector_1x",
                "leverage": 1.0,
                "direction": "LONG",
                "daily_reset": False,
            },
        ],
        "underlyings": {},
        "relations": [],
    }

    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    mock_response.json.return_value = v12_payload

    with patch("core.catalog.requests.get", return_value=mock_response):
        entries, result = catalog_manager.sync_remote_catalog(GITHUB_RAW_URL, timeout=5.0)

    assert result.source == "remote"
    assert result.remote_synced is True
    assert len(entries) == 1
    assert entries[0].ticker == "MU"
    assert entries[0].sub_segment_tags == ["Memoria"]
    assert {e.symbol for e in entries[0].etfs} == {"MUU", "DRAM"}
    assert catalog_manager.remote_cache_path.exists()


@pytest.mark.parametrize(
    "network_error",
    [
        requests.ConnectionError("DNS resolution failed"),
        requests.Timeout("Request timed out after 5s"),
        requests.HTTPError("503 Server Error"),
    ],
)
def test_network_error_falls_back_to_cached_remote(
    catalog_manager: CatalogManager,
    network_error: requests.RequestException,
) -> None:
    """When GitHub fails due to network/HTTP errors, fallback loads the last valid cached remote copy."""
    catalog_manager.remote_cache_path.parent.mkdir(parents=True, exist_ok=True)
    catalog_manager.remote_cache_path.write_text(
        json.dumps(_cached_remote_payload(), indent=2), encoding="utf-8"
    )
    catalog_manager.custom_catalog_path.write_text(
        json.dumps(_custom_catalog_payload(), indent=2), encoding="utf-8"
    )

    with patch("core.catalog.requests.get", side_effect=network_error):
        entries, result = catalog_manager.sync_remote_catalog(GITHUB_RAW_URL, timeout=5.0)

    assert result.source == "cached_remote"
    assert result.remote_synced is False
    assert result.synced_at is None
    assert "Respaldo offline activo" in result.message
    assert result.custom_stocks_merged == 1
    # Must contain AMD from cached remote + PLTR from custom, NOT NVDA from local base
    assert [e.ticker for e in entries] == ["AMD", "PLTR"]
    assert entries[0].name == "Advanced Micro Devices (Cached Snapshot)"


def test_corrupt_remote_json_falls_back_to_local_base(catalog_manager: CatalogManager) -> None:
    """When GitHub returns malformed/corrupt JSON and no cache exists, fallback loads local base."""
    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    mock_response.json.side_effect = json.JSONDecodeError("Expecting value", "{corrupt_json", 1)

    with patch("core.catalog.requests.get", return_value=mock_response):
        entries, result = catalog_manager.sync_remote_catalog(GITHUB_RAW_URL, timeout=5.0)

    assert result.source == "local_base"
    assert result.remote_synced is False
    assert "Respaldo offline activo" in result.message
    assert [e.ticker for e in entries] == ["NVDA"]
    assert entries[0].name == "NVIDIA Corp (Local Base)"
    assert not catalog_manager.remote_cache_path.exists()


def test_corrupt_remote_and_corrupt_cache_fall_back_to_local_base(
    catalog_manager: CatalogManager,
) -> None:
    """Even if both remote payload and local remote cache are corrupted, app falls back to local base."""
    catalog_manager.remote_cache_path.parent.mkdir(parents=True, exist_ok=True)
    catalog_manager.remote_cache_path.write_text("{not valid json at all!!!", encoding="utf-8")

    # Simulate remote returning valid JSON syntax but invalid catalog schema
    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    mock_response.json.return_value = [{"ticker": "BROKEN_ENTRY_WITHOUT_REQUIRED_FIELDS"}]

    with patch("core.catalog.requests.get", return_value=mock_response):
        entries, result = catalog_manager.sync_remote_catalog(GITHUB_RAW_URL, timeout=5.0)

    assert result.source == "local_base"
    assert result.remote_synced is False
    assert [e.ticker for e in entries] == ["NVDA"]
    assert entries[0].name == "NVIDIA Corp (Local Base)"

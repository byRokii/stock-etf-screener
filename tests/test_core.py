"""Unit tests for the headless core engine (catalog, cache, screener, volatility decay, exporter)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from core.cache import MarketCache
from core.catalog import CatalogManager, SettingsManager, merge_catalogs
from core.exporter import export_to_csv, export_to_markdown
from core.models import (
    EarningsInfo,
    ETFDefinition,
    MarketQuote,
    NewsItem,
    ScreenerFilters,
    StockCatalogEntry,
    UserSettings,
)
from core.screener import (
    compute_kpis,
    compute_volatility_decay,
    evaluate_etf_liquidity,
    screen_stocks,
)


def _sample_catalog() -> list[StockCatalogEntry]:
    return [
        StockCatalogEntry(
            ticker="NVDA",
            name="NVIDIA Corp",
            sector="Semiconductors",
            tradable_on=["NASDAQ", "Bitunix"],
            etfs=[
                ETFDefinition(symbol="NVDL", type="Single-Stock", leverage="2x", direction="Long", daily_reset=True),
                ETFDefinition(symbol="NVD", type="Single-Stock", leverage="2x", direction="Short", daily_reset=True),
                ETFDefinition(symbol="SOXL", type="Sector", leverage="3x", direction="Long", daily_reset=True),
            ],
        ),
        StockCatalogEntry(
            ticker="TSLA",
            name="Tesla Inc",
            sector="Automotive & EV",
            tradable_on=["NASDAQ"],
            etfs=[
                ETFDefinition(symbol="TSLL", type="Single-Stock", leverage="2x", direction="Long", daily_reset=True),
                ETFDefinition(symbol="QQQ", type="Index", leverage="1x", direction="Long", daily_reset=False),
            ],
        ),
        StockCatalogEntry(
            ticker="XYZ",
            name="Sector Only Co",
            sector="Industrial",
            tradable_on=["NYSE"],
            etfs=[
                ETFDefinition(symbol="QQQ", type="Index", leverage="1x", direction="Long", daily_reset=False),
            ],
        ),
    ]


def _sample_quotes() -> dict[str, MarketQuote]:
    return {
        "NVDA": MarketQuote(
            symbol="NVDA",
            asset_kind="stock",
            price=140.0,
            change_pct=3.5,
            premarket_change_pct=1.2,
            volume=90_000_000,
            avg_volume=50_000_000,
            dollar_volume=12_600_000_000,
            avg_dollar_volume=7_000_000_000,
            rvol=1.8,
            perf_1d=3.5,
            perf_1w=10.0,
            perf_1m=-10.0,
        ),
        "NVDL": MarketQuote(
            symbol="NVDL",
            asset_kind="etf",
            price=50.0,
            change_pct=6.9,
            premarket_change_pct=2.4,
            volume=20_000_000,
            avg_volume=15_000_000,
            dollar_volume=1_000_000_000,
            avg_dollar_volume=750_000_000,
            rvol=1.6,
            perf_1d=6.9,
            perf_1w=18.5,
            perf_1m=-25.0,
        ),
        "NVD": MarketQuote(
            symbol="NVD",
            asset_kind="etf",
            price=12.0,
            change_pct=-7.1,
            premarket_change_pct=-2.3,
            volume=50_000,
            avg_volume=40_000,
            dollar_volume=600_000,
            avg_dollar_volume=480_000,
            rvol=1.25,
            perf_1d=-7.1,
            perf_1w=-21.5,
            perf_1m=16.0,
        ),
        "SOXL": MarketQuote(
            symbol="SOXL",
            asset_kind="etf",
            price=35.0,
            change_pct=9.0,
            volume=40_000_000,
            avg_volume=35_000_000,
            dollar_volume=1_400_000_000,
            avg_dollar_volume=1_225_000_000,
            rvol=1.14,
            perf_1d=9.0,
            perf_1w=26.0,
            perf_1m=-34.0,
        ),
        "TSLA": MarketQuote(
            symbol="TSLA",
            asset_kind="stock",
            price=250.0,
            change_pct=-2.0,
            premarket_change_pct=-0.5,
            volume=60_000_000,
            avg_volume=55_000_000,
            dollar_volume=15_000_000_000,
            avg_dollar_volume=13_750_000_000,
            rvol=1.09,
            perf_1d=-2.0,
            perf_1w=-4.0,
            perf_1m=5.0,
        ),
        "TSLL": MarketQuote(
            symbol="TSLL",
            asset_kind="etf",
            price=15.0,
            change_pct=-4.1,
            volume=30_000_000,
            avg_volume=25_000_000,
            dollar_volume=450_000_000,
            avg_dollar_volume=375_000_000,
            rvol=1.2,
            perf_1d=-4.1,
            perf_1w=-8.5,
            perf_1m=8.0,
        ),
        "QQQ": MarketQuote(
            symbol="QQQ",
            asset_kind="etf",
            price=500.0,
            change_pct=0.8,
            volume=35_000_000,
            avg_volume=30_000_000,
            dollar_volume=17_500_000_000,
            avg_dollar_volume=15_000_000_000,
            rvol=1.16,
            perf_1d=0.8,
            perf_1w=2.1,
            perf_1m=4.5,
        ),
        "XYZ": MarketQuote(
            symbol="XYZ",
            asset_kind="stock",
            price=25.0,
            change_pct=0.5,
            premarket_change_pct=0.0,
            volume=500_000,
            avg_volume=400_000,
            dollar_volume=12_500_000,
            avg_dollar_volume=10_000_000,
            rvol=1.25,
            perf_1d=0.5,
            perf_1w=1.0,
            perf_1m=2.0,
        ),
    }


def test_core_has_no_ui_dependency() -> None:
    """Ensure core engine imports never pull in Streamlit."""
    assert "streamlit" not in sys.modules


def test_catalog_base_and_custom_merge(tmp_path: Path) -> None:
    base_file = tmp_path / "catalog_etfs.json"
    remote_cache = tmp_path / "catalog_remote_cache.json"
    custom_file = tmp_path / "custom_catalog.json"

    base_data = [entry.model_dump(mode="json") for entry in _sample_catalog()[:2]]
    base_file.write_text(json.dumps(base_data), encoding="utf-8")

    manager = CatalogManager(
        base_catalog_path=base_file,
        remote_cache_path=remote_cache,
        custom_catalog_path=custom_file,
    )

    # Import custom entry modifying NVDA (adding an ETF) and adding a new ticker AVGO
    custom_payload = json.dumps(
        [
            {
                "ticker": "NVDA",
                "name": "NVIDIA Corp",
                "sector": "Semiconductors",
                "tradable_on": ["NYSE_TEST"],
                "etfs": [
                    {"symbol": "NVDU", "type": "Single-Stock", "leverage": "2x", "direction": "Long", "daily_reset": True}
                ],
            },
            {
                "ticker": "AVGO",
                "name": "Broadcom Inc",
                "sector": "Semiconductors",
                "tradable_on": ["NASDAQ"],
                "etfs": [
                    {"symbol": "AVGX", "type": "Single-Stock", "leverage": "2x", "direction": "Long", "daily_reset": True}
                ],
            },
        ]
    )
    _, imported_count = manager.import_custom_json(custom_payload)
    assert imported_count == 2

    entries, status = manager.load_catalog()
    assert status.source == "local_base"
    assert status.custom_stocks_merged == 2
    assert [e.ticker for e in entries] == ["NVDA", "TSLA", "AVGO"]

    nvda = entries[0]
    assert "Bitunix" in nvda.tradable_on
    assert "NYSE_TEST" in nvda.tradable_on
    assert {e.symbol for e in nvda.etfs} == {"NVDL", "NVD", "SOXL", "NVDU"}


def test_catalog_remote_sync_and_offline_fallback(tmp_path: Path) -> None:
    base_file = tmp_path / "catalog_etfs.json"
    remote_cache = tmp_path / "catalog_remote_cache.json"
    custom_file = tmp_path / "custom_catalog.json"

    base_data = [entry.model_dump(mode="json") for entry in _sample_catalog()[:1]]
    base_file.write_text(json.dumps(base_data), encoding="utf-8")

    manager = CatalogManager(
        base_catalog_path=base_file,
        remote_cache_path=remote_cache,
        custom_catalog_path=custom_file,
    )

    # 1. Network error falls back cleanly to local base
    with patch("core.catalog.requests.get", side_effect=requests.ConnectionError("offline")):
        entries, res = manager.sync_remote_catalog("https://example.com/catalog.json")
    assert res.source == "local_base"
    assert res.remote_synced is False
    assert len(entries) == 1

    # 2. Valid remote JSON updates cache
    remote_data = [entry.model_dump(mode="json") for entry in _sample_catalog()[:2]]
    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None
    mock_resp.json.return_value = remote_data

    with patch("core.catalog.requests.get", return_value=mock_resp):
        entries, res = manager.sync_remote_catalog("https://example.com/catalog.json")
    assert res.source == "remote"
    assert res.remote_synced is True
    assert len(entries) == 2
    assert remote_cache.exists()

    # 3. Invalid remote schema falls back to cached remote copy
    bad_resp = MagicMock()
    bad_resp.raise_for_status.return_value = None
    bad_resp.json.return_value = [{"ticker": "BAD_NO_NAME"}]
    with patch("core.catalog.requests.get", return_value=bad_resp):
        entries, res = manager.sync_remote_catalog("https://example.com/catalog.json")
    assert res.source == "cached_remote"
    assert res.remote_synced is False
    assert len(entries) == 2


def test_sqlite_cache_persistence_and_history_pruning(tmp_path: Path) -> None:
    db_path = tmp_path / "test_cache.db"
    cache = MarketCache(db_path=db_path, max_history_per_symbol=3)

    quotes = list(_sample_quotes().values())
    for i in range(5):
        updated = [q.model_copy(update={"price": (q.price or 10.0) + i}) for q in quotes]
        cache.upsert_quotes(updated, source_label="live")

    stored = cache.get_all_quotes()
    assert "NVDA" in stored
    assert stored["NVDA"].price == pytest.approx(144.0)

    history = cache.get_quote_history("NVDA", limit=10)
    assert len(history) == 3
    assert [h["price"] for h in history] == [142.0, 143.0, 144.0]

    earnings = EarningsInfo(
        ticker="NVDA",
        next_earnings_date="2027-02-26",
        eps_estimate=0.89,
        news=[NewsItem(headline="NVIDIA announces next-gen GPU", source="Reuters")],
    )
    cache.upsert_earnings([earnings])
    stored_earnings = cache.get_all_earnings()
    assert stored_earnings["NVDA"].next_earnings_date == "2027-02-26"
    assert stored_earnings["NVDA"].eps_estimate == pytest.approx(0.89)
    assert len(stored_earnings["NVDA"].news) == 1


def test_volatility_decay_calculations() -> None:
    quotes = _sample_quotes()
    nvda_q = quotes["NVDA"]

    # Long 2x daily reset ETF
    nvdl_def = ETFDefinition(symbol="NVDL", type="Single-Stock", leverage="2x", direction="Long", daily_reset=True)
    rows = compute_volatility_decay(nvda_q, nvdl_def, quotes["NVDL"])
    by_horizon = {r.horizon: r for r in rows}

    assert by_horizon["1D"].theoretical_return_pct == pytest.approx(7.0)
    assert by_horizon["1D"].etf_actual_return_pct == pytest.approx(6.9)
    assert by_horizon["1D"].divergence_pct == pytest.approx(-0.1)

    assert by_horizon["1W"].theoretical_return_pct == pytest.approx(20.0)
    assert by_horizon["1W"].divergence_pct == pytest.approx(-1.5)

    assert by_horizon["1M"].theoretical_return_pct == pytest.approx(-20.0)
    assert by_horizon["1M"].etf_actual_return_pct == pytest.approx(-25.0)
    assert by_horizon["1M"].divergence_pct == pytest.approx(-5.0)

    # Short 2x daily reset ETF
    nvd_def = ETFDefinition(symbol="NVD", type="Single-Stock", leverage="2x", direction="Short", daily_reset=True)
    short_rows = compute_volatility_decay(nvda_q, nvd_def, quotes["NVD"])
    short_1m = {r.horizon: r for r in short_rows}["1M"]
    # Underlying -10% * (-2x) = +20% theoretical; actual +16% => -4.0% decay
    assert short_1m.theoretical_return_pct == pytest.approx(20.0)
    assert short_1m.divergence_pct == pytest.approx(-4.0)

    # Non-daily reset ETF (QQQ) -> no decay rows
    qqq_def = ETFDefinition(symbol="QQQ", type="Index", leverage="1x", direction="Long", daily_reset=False)
    assert compute_volatility_decay(nvda_q, qqq_def, quotes["QQQ"]) == []


def test_screener_filters_and_liquidity_controls() -> None:
    catalog = _sample_catalog()
    quotes = _sample_quotes()

    # Filter Bitunix + Single-Stock + liquidity warning (not hiding illiquid ETFs)
    filters = ScreenerFilters(
        tradable_on=["Bitunix"],
        only_with_single_stock_etf=True,
        min_rvol=1.5,
        min_etf_avg_volume=100_000,
        min_etf_dollar_volume=1_000_000,
        hide_illiquid_etfs=False,
    )
    results = screen_stocks(catalog, quotes, filters=filters)
    assert len(results) == 1
    assert results[0].entry.ticker == "NVDA"
    assert results[0].total_etfs_count == 3
    assert results[0].liquid_etfs_count == 2

    etf_by_sym = {e.definition.symbol: e for e in results[0].etfs}
    assert etf_by_sym["NVDL"].is_liquid is True
    assert etf_by_sym["NVD"].is_liquid is False
    assert len(etf_by_sym["NVD"].illiquidity_reasons) == 2

    # Now hide illiquid ETFs
    filters_hide = filters.model_copy(update={"hide_illiquid_etfs": True})
    results_hidden = screen_stocks(catalog, quotes, filters=filters_hide)
    assert [e.definition.symbol for e in results_hidden[0].etfs] == ["NVDL", "SOXL"]

    # Direction filter: only Short ETFs
    short_only = screen_stocks(catalog, quotes, filters=ScreenerFilters(etf_directions=["Short"]))
    assert [r.entry.ticker for r in short_only] == ["NVDA"]
    assert [e.definition.symbol for e in short_only[0].etfs] == ["NVD"]


def test_kpis_and_exporters() -> None:
    catalog = _sample_catalog()
    quotes = _sample_quotes()
    results = screen_stocks(catalog, quotes, filters=ScreenerFilters())

    kpis = compute_kpis(results)
    assert kpis["filtered_stocks"] == 3
    assert kpis["top_gainer"] == ("NVDA", 3.5)
    assert kpis["top_loser"] == ("TSLA", -2.0)
    assert kpis["high_rvol_stocks"] == 1
    assert kpis["high_rvol_etfs"] == 1
    assert kpis["high_rvol_total"] == 2

    csv_text = export_to_csv(results)
    assert "NVDA" in csv_text
    assert "NVDL(" in csv_text

    md_text = export_to_markdown(results, last_updated="2026-12-20T14:00:00Z")
    assert "## Stock & ETF Screener" in md_text
    assert "**NVDA**" in md_text
    assert "`NVDL`" in md_text


def test_settings_manager_persistence(tmp_path: Path) -> None:
    settings_path = tmp_path / "config" / "user_settings.json"
    mgr = SettingsManager(settings_path=settings_path)
    assert mgr.load().finnhub_api_key == ""

    mgr.save(
        UserSettings(
            finnhub_api_key="test_key_local_only",
            remote_catalog_url="https://raw.githubusercontent.com/user/repo/main/catalog.json",
            auto_refresh_minutes=15,
        )
    )
    loaded = mgr.load()
    assert loaded.finnhub_api_key == "test_key_local_only"
    assert loaded.auto_refresh_minutes == 15


def test_sub_segment_field_tags_and_filters() -> None:
    from core.screener import results_to_dataframe

    entries = [
        StockCatalogEntry(
            ticker="GOOGL",
            name="Alphabet Inc",
            sector="Big Tech",
            sub_segment="Search / Cloud / AI",
            tradable_on=["NASDAQ"],
        ),
        StockCatalogEntry(
            ticker="MSFT",
            name="Microsoft Corp",
            sector="Big Tech",
            sub_segment="Cloud / Enterprise Software / AI",
            tradable_on=["NASDAQ"],
        ),
        StockCatalogEntry(
            ticker="LEGACY",
            name="No Subsegment Inc",
            sector="Industrial",
            tradable_on=["NYSE"],
        ),
    ]

    assert entries[0].sub_segment_tags == ["Search", "Cloud", "AI"]
    assert entries[2].sub_segment is None
    assert entries[2].sub_segment_tags == []

    # Tag filter ("Cloud") matches GOOGL and MSFT
    by_tag = screen_stocks(entries, {}, filters=ScreenerFilters(sub_segment_tags=["Cloud"]))
    assert {r.entry.ticker for r in by_tag} == {"GOOGL", "MSFT"}

    # Free-text sub-segment filter ("search") matches only GOOGL
    by_text = screen_stocks(entries, {}, filters=ScreenerFilters(sub_segment_query="search"))
    assert [r.entry.ticker for r in by_text] == ["GOOGL"]

    # Visible Sub-segmento column in parent dataframe
    df = results_to_dataframe(screen_stocks(entries, {}, filters=ScreenerFilters()))
    assert "Sub-segmento" in df.columns
    sub_by_ticker = dict(zip(df["Ticker"], df["Sub-segmento"]))
    assert sub_by_ticker["GOOGL"] == "Search / Cloud / AI"
    assert sub_by_ticker["LEGACY"] == "—"

    # Custom catalog merge preserves and can override sub_segment
    custom = [
        StockCatalogEntry(
            ticker="LEGACY",
            name="No Subsegment Inc",
            sector="Industrial",
            sub_segment="Robotics / Automation",
        )
    ]
    merged, _ = merge_catalogs(entries, custom)
    merged_map = {e.ticker: e for e in merged}
    assert merged_map["GOOGL"].sub_segment == "Search / Cloud / AI"
    assert merged_map["LEGACY"].sub_segment == "Robotics / Automation"


def test_relational_v12_catalog_adapter() -> None:
    from core.catalog import validate_catalog_payload

    v12_payload = {
        "metadata": {
            "schema_version": "1.2.0",
            "exchange": "Bitunix",
        },
        "stocks": [
            {
                "ticker_bitunix": "AMDUSDT",
                "symbol": "AMD",
                "company": "Advanced Micro Devices (AMD)",
                "sub_segment": "Diseño fabless (CPUs, GPUs y aceleradores de IA)",
                "category": "semiconductor_pure",
                "market": "US",
                "exchange_label": "NASDAQ",
                "underlying_id": "AMD",
                "linked_etfs": ["AMDLUSDT", "DAMDUSDT"],
                "basket_exposure_etfs": ["ARTYUSDT"],
            }
        ],
        "etfs": [
            {
                "ticker_bitunix": "AMDLUSDT",
                "symbol": "AMDL",
                "category": "single_stock_leveraged",
                "leverage": 2.0,
                "direction": "LONG",
                "daily_reset": True,
            },
            {
                "ticker_bitunix": "DAMDUSDT",
                "symbol": "DAMD",
                "category": "single_stock_leveraged",
                "leverage": -2.0,
                "direction": "SHORT",
                "daily_reset": True,
            },
            {
                "ticker_bitunix": "ARTYUSDT",
                "symbol": "ARTY",
                "category": "thematic_1x",
                "leverage": 1.0,
                "direction": "LONG",
                "daily_reset": False,
            },
        ],
        "underlyings": {},
        "relations": [],
    }

    entries = validate_catalog_payload(v12_payload)
    assert len(entries) == 1
    amd = entries[0]
    assert amd.ticker == "AMD"
    assert amd.sector == "Semiconductors"
    assert amd.tradable_on == ["NASDAQ", "Bitunix"]
    assert amd.sub_segment_tags == ["Diseño fabless"]
    assert {e.symbol for e in amd.etfs} == {"AMDL", "DAMD", "ARTY"}
    damd = next(e for e in amd.etfs if e.symbol == "DAMD")
    assert damd.direction == "Short"
    assert damd.leverage == "2x"
    assert damd.type == "Single-Stock"


def test_user_settings_auto_refresh_seconds_and_legacy_fallback(tmp_path: Path) -> None:
    """Verify sub-minute auto_refresh_seconds, legacy minutes fallback, and JSON persistence."""
    assert UserSettings().effective_auto_refresh_seconds == 0

    # Legacy settings file containing only auto_refresh_minutes
    legacy = UserSettings(auto_refresh_minutes=15)
    assert legacy.effective_auto_refresh_seconds == 900

    # Sub-minute auto_refresh_seconds takes precedence
    fast = UserSettings(auto_refresh_seconds=30, auto_refresh_minutes=0)
    assert fast.effective_auto_refresh_seconds == 30

    # Round-trip save/load via SettingsManager
    settings_path = tmp_path / "user_settings.json"
    mgr = SettingsManager(settings_path=settings_path)
    mgr.save(fast)
    loaded = mgr.load()
    assert loaded.auto_refresh_seconds == 30
    assert loaded.effective_auto_refresh_seconds == 30


def test_yahoo_live_price_overlay_and_fast_refresh(tmp_path: Path) -> None:
    """Verify Yahoo real-time price overlay updates price/change/volume/RVOL while preserving TV technicals."""
    from core.fetcher import MarketDataService, YahooLivePriceFetcher, apply_live_price_overlay

    # Symbol mapping across US, Korea, China, Taiwan, and Hong Kong
    assert YahooLivePriceFetcher.to_yahoo_symbol("NVDA", "NASDAQ") == "NVDA"
    assert YahooLivePriceFetcher.to_yahoo_symbol("BRK.B", "NYSE") == "BRK-B"
    assert YahooLivePriceFetcher.to_yahoo_symbol("005930", "KRX") == "005930.KS"
    assert YahooLivePriceFetcher.to_yahoo_symbol("688981", "SSE") == "688981.SS"
    assert YahooLivePriceFetcher.to_yahoo_symbol("2330", "TWSE") == "2330.TW"
    assert YahooLivePriceFetcher.to_yahoo_symbol("07747", "HKEX") == "7747.HK"
    assert YahooLivePriceFetcher.to_yahoo_symbol("00700", "HKEX") == "0700.HK"

    # Overlay preserves RSI/EMA/earnings from TradingView while updating real-time price & derived metrics
    tv_quote = MarketQuote(
        symbol="ANT",
        asset_kind="stock",
        exchange="NASDAQ",
        currency="USD",
        price=155.07,
        change_pct=12.78,
        volume=10_000_000,
        avg_volume=20_000_000,
        rsi_1d=68.5,
        ema_20=140.0,
        ema_50=130.0,
        high_52w=155.99,
        next_earnings_date="2027-02-15",
    )
    merged, count = apply_live_price_overlay(
        [tv_quote],
        {"ANT": {"price": 141.50, "change_pct": -8.75, "volume": 50_000_000, "high_52w": 155.99, "low_52w": 73.85}},
    )
    assert count == 1
    q = merged[0]
    assert q.price == 141.50
    assert q.change_pct == -8.75
    assert q.perf_1d == -8.75
    assert q.volume == 50_000_000
    assert q.rvol == pytest.approx(2.5)
    assert q.dollar_volume == pytest.approx(141.50 * 50_000_000)
    # Technicals & earnings from TradingView preserved; EMA distance recalculated from new price
    assert q.rsi_1d == 68.5
    assert q.ema_20 == 140.0
    assert q.dist_ema20_pct == pytest.approx(1.07, abs=0.01)
    assert q.next_earnings_date == "2027-02-15"

    # MarketDataService.refresh_live_prices_only updates cached quotes without calling TradingView
    cache = MarketCache(db_path=tmp_path / "rt.db")
    catalog = _sample_catalog()[:1]  # NVDA + NVDL, NVD, SOXL
    initial_quotes = [q for sym, q in _sample_quotes().items() if sym in {"NVDA", "NVDL", "NVD", "SOXL"}]
    cache.upsert_quotes(initial_quotes, source_label="live")

    mock_tv = MagicMock()
    mock_yahoo = MagicMock()
    mock_yahoo.fetch_live_prices.return_value = {
        "NVDA": {"price": 145.25, "change_pct": 4.10, "volume": 100_000_000},
        "NVDL": {"price": 52.10, "change_pct": 8.20, "volume": 25_000_000},
    }
    svc = MarketDataService(cache=cache, tv_fetcher=mock_tv, live_price_fetcher=mock_yahoo)
    report = svc.refresh_live_prices_only(catalog)
    assert report.success is True
    assert report.realtime_overlaid == 2
    mock_tv.fetch_batch.assert_not_called()
    assert cache.get_all_quotes()["NVDA"].price == 145.25
    assert cache.get_metadata()["last_data_source"] == "live_rt"


def test_fetchers_retry_silently_on_connection_reset() -> None:
    """Verify TradingViewFetcher and YahooLivePriceFetcher close stale sockets and retry on WinError 10054."""
    from core.fetcher import TV_COLUMNS, TradingViewFetcher, YahooLivePriceFetcher

    # 1. TradingViewFetcher recovers transparently from ConnectionError on first attempt
    ok_tv_resp = MagicMock()
    ok_tv_resp.status_code = 200
    ok_tv_resp.raise_for_status.return_value = None
    row_values = [None] * len(TV_COLUMNS)
    row_values[TV_COLUMNS.index("name")] = "NVDA"
    row_values[TV_COLUMNS.index("exchange")] = "NASDAQ"
    row_values[TV_COLUMNS.index("currency")] = "USD"
    row_values[TV_COLUMNS.index("close")] = 142.50
    row_values[TV_COLUMNS.index("change")] = 1.25
    ok_tv_resp.json.return_value = {"data": [{"s": "NASDAQ:NVDA", "d": row_values}]}

    tv_session = MagicMock()
    tv_session.post.side_effect = [
        requests.ConnectionError(ConnectionResetError(10054, "Connection reset by peer")),
        ok_tv_resp,
    ]
    tv = TradingViewFetcher(
        markets=("america",),
        session=tv_session,
        max_retries=2,
        retry_backoff=0.0,
    )
    quotes, missing = tv.fetch_batch(["NVDA"], [])
    assert missing == []
    assert len(quotes) == 1
    assert quotes[0].price == 142.50
    assert tv_session.post.call_count == 2
    assert tv_session.close.call_count == 1

    # 2. YahooLivePriceFetcher recovers transparently from transient 503 + ConnectionError
    ok_yf_resp = MagicMock()
    ok_yf_resp.status_code = 200
    ok_yf_resp.raise_for_status.return_value = None
    ok_yf_resp.json.return_value = {
        "spark": {
            "result": [
                {
                    "response": [
                        {
                            "meta": {
                                "symbol": "NVDA",
                                "regularMarketPrice": 143.10,
                                "regularMarketChangePercent": 1.65,
                                "regularMarketVolume": 55_000_000,
                            }
                        }
                    ]
                }
            ]
        }
    }
    bad_503 = MagicMock()
    bad_503.status_code = 503

    yf_session = MagicMock()
    yf_session.get.side_effect = [
        requests.ConnectionError(ConnectionResetError(10054, "Connection reset by peer")),
        bad_503,
        ok_yf_resp,
    ]
    yf = YahooLivePriceFetcher(session=yf_session, max_retries=2, retry_backoff=0.0)
    live = yf.fetch_live_prices({"NVDA": "NASDAQ"})
    assert live["NVDA"]["price"] == 143.10
    assert yf_session.get.call_count == 3
    assert yf_session.close.call_count == 2


def test_run_app_find_available_port_skips_occupied_port() -> None:
    """Verify run_app.find_available_port automatically picks the next free port when preferred port is busy."""
    import socket
    from run_app import find_available_port

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker:
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        busy_port = int(blocker.getsockname()[1])

        chosen = find_available_port(preferred_port=busy_port, max_attempts=20)
        assert chosen != busy_port
        assert chosen > busy_port


def test_standalone_etf_catalog_bitunix_mapping_and_screener(tmp_path: Path) -> None:
    """Verify relational v1.2 catalog tags MSTR with Bitunix via MSTU and screens standalone ETFs (SOXL/SPY)."""
    from core.catalog import CatalogManager, extract_etf_catalog, validate_catalog_payload
    from core.exporter import export_etfs_to_csv, export_etfs_to_markdown
    from core.screener import compute_etf_kpis, etf_catalog_to_dataframe, screen_etfs

    v12_payload = {
        "metadata": {"schema_version": "1.2.0", "exchange": "Bitunix"},
        "stocks": [],
        "etfs": [
            {
                "ticker_bitunix": "MSTUUSDT",
                "symbol": "MSTU",
                "name": "T-REX 2X Long MSTR Daily Target ETF",
                "issuer": "REX Shares",
                "sub_segment": "2x Long MSTR",
                "category": "single_stock_leveraged",
                "leverage": 2.0,
                "direction": "LONG",
                "daily_reset": True,
                "exchange_label": "Cboe BZX",
                "underlying_id": "MSTR",
            },
            {
                "ticker_bitunix": "SOXXUSDT",
                "symbol": "SOXX",
                "name": "iShares Semiconductor ETF",
                "category": "sector_1x",
                "leverage": 1.0,
                "direction": "LONG",
                "daily_reset": False,
                "exchange_label": "NASDAQ",
                "underlying_id": "ICESEMIT",
            },
            {
                "ticker_bitunix": "SOXLUSDT",
                "symbol": "SOXL",
                "name": "Direxion Daily Semiconductor Bull 3X ETF",
                "category": "sector_leveraged",
                "leverage": 3.0,
                "direction": "LONG",
                "daily_reset": True,
                "exchange_label": "NYSE Arca",
                "underlying_id": "ICESEMIT",
                "underlying_bitunix_ticker": "SOXXUSDT",
            },
        ],
        "underlyings": {
            "MSTR": {
                "name": "MicroStrategy / Strategy Inc.",
                "type": "equity",
                "market": "US",
                "in_bitunix_catalog": False,
                "linked_etfs": ["MSTUUSDT"],
            },
            "ICESEMIT": {"name": "NYSE Semiconductor Index", "type": "sector_index"},
        },
        "relations": [
            {
                "underlying_id": "MSTR",
                "etf_ticker_bitunix": "MSTUUSDT",
                "leverage": 2.0,
                "direction": "LONG",
                "daily_reset": True,
            }
        ],
    }

    stock_entries = validate_catalog_payload(v12_payload)
    assert len(stock_entries) == 1
    mstr = stock_entries[0]
    assert mstr.ticker == "MSTR"
    # MSTR must include Bitunix because its linked ETF MSTUUSDT trades on Bitunix
    assert "Bitunix" in mstr.tradable_on
    assert "NASDAQ" in mstr.tradable_on

    etf_catalog = extract_etf_catalog(v12_payload, stock_entries)
    assert [e.symbol for e in etf_catalog] == ["MSTU", "SOXX", "SOXL"]
    mstu_entry = etf_catalog[0]
    soxl_entry = etf_catalog[2]
    assert mstu_entry.proxy_symbol == "MSTR"
    assert mstu_entry.bitunix_ticker == "MSTUUSDT"
    assert soxl_entry.proxy_symbol == "SOXX"
    assert soxl_entry.category == "Sectorial"

    # Extract symbols includes both stocks and ALL standalone ETFs
    stock_syms, etf_syms = CatalogManager.extract_symbols(stock_entries, etf_catalog=etf_catalog)
    assert stock_syms == ["MSTR"]
    assert set(etf_syms) == {"MSTU", "SOXX", "SOXL"}

    quotes = {
        "MSTR": MarketQuote(symbol="MSTR", price=300.0, change_pct=5.0, perf_1d=5.0, perf_1w=10.0, perf_1m=20.0),
        "MSTU": MarketQuote(
            symbol="MSTU",
            asset_kind="etf",
            price=12.0,
            change_pct=9.8,
            perf_1d=9.8,
            perf_1w=18.0,
            perf_1m=34.0,
            volume=5_000_000,
            avg_volume=4_000_000,
            dollar_volume=60_000_000,
            rvol=1.6,
            rsi_1d=62.5,
            ema_200=10.0,
        ),
        "SOXX": MarketQuote(symbol="SOXX", asset_kind="etf", price=220.0, change_pct=2.0, perf_1d=2.0, perf_1w=4.0, perf_1m=8.0),
        "SOXL": MarketQuote(
            symbol="SOXL",
            asset_kind="etf",
            price=35.0,
            change_pct=5.9,
            perf_1d=5.9,
            perf_1w=11.0,
            perf_1m=20.0,
            volume=40_000_000,
            avg_volume=35_000_000,
            dollar_volume=1_400_000_000,
            rvol=1.2,
        ),
    }

    screened = screen_etfs(etf_catalog, quotes, filters=ScreenerFilters(tradable_on=["Bitunix"]))
    assert [r.entry.symbol for r in screened] == ["MSTU", "SOXL", "SOXX"]
    # MSTU computes volatility decay against MSTR; SOXL against SOXX
    assert len(screened[0].volatility_decay) == 3
    assert len(screened[1].volatility_decay) == 3

    kpis = compute_etf_kpis(screened)
    assert kpis["filtered_etfs"] == 3
    assert kpis["leveraged_etfs"] == 2
    assert kpis["high_rvol"] == 1

    df = etf_catalog_to_dataframe(screened)
    assert "Contrato Bitunix" in df.columns
    assert "MSTUUSDT" in df["Contrato Bitunix"].tolist()

    csv_out = export_etfs_to_csv(screened)
    md_out = export_etfs_to_markdown(screened)
    assert "MSTUUSDT" in csv_out
    assert "**SOXL**" in md_out


def test_combined_stocks_and_etfs_screener_kpis_and_export() -> None:
    from core.exporter import export_combined_to_csv, export_combined_to_markdown
    from core.models import ETFCatalogEntry
    from core.screener import (
        combined_screener_to_dataframe,
        compute_combined_kpis,
        screen_etfs,
        screen_stocks,
    )

    stocks = [
        StockCatalogEntry(
            ticker="NVDA",
            name="NVIDIA Corp",
            sector="Semiconductors",
            sub_segment="GPUs IA",
            tradable_on=["NASDAQ", "Bitunix"],
            etfs=[ETFDefinition(symbol="NVDL", type="Single-Stock", leverage="2x", direction="Long", daily_reset=True)],
        )
    ]
    etfs = [
        ETFCatalogEntry(
            symbol="NVDL",
            name="GraniteShares 2x Long NVDA Daily ETF",
            category="Single-Stock",
            type="Single-Stock",
            direction="Long",
            leverage="2x",
            daily_reset=True,
            underlying="NVDA",
            proxy_symbol="NVDA",
            tradable_on=["NASDAQ", "Bitunix"],
            bitunix_ticker="NVDLUSDT",
            linked_stocks=["NVDA"],
        ),
        ETFCatalogEntry(
            symbol="QQQ",
            name="Invesco QQQ Trust",
            category="Índice",
            type="Index",
            direction="Long",
            leverage="1x",
            daily_reset=False,
            underlying="Nasdaq-100",
            tradable_on=["NASDAQ", "Bitunix"],
            bitunix_ticker="QQQUSDT",
        ),
    ]
    quotes = {
        "NVDA": MarketQuote(
            symbol="NVDA", asset_kind="stock", price=140.0, change_pct=3.5, rvol=1.8, currency="USD", rsi_1d=61.0
        ),
        "NVDL": MarketQuote(
            symbol="NVDL",
            asset_kind="etf",
            price=65.0,
            change_pct=7.0,
            rvol=2.1,
            avg_volume=5_000_000,
            dollar_volume=300_000_000,
            currency="USD",
            rsi_1d=64.0,
        ),
        "QQQ": MarketQuote(
            symbol="QQQ",
            asset_kind="etf",
            price=510.0,
            change_pct=-1.2,
            rvol=0.9,
            avg_volume=25_000_000,
            dollar_volume=12_000_000_000,
            currency="USD",
            rsi_1d=49.0,
        ),
    }

    flt = ScreenerFilters()
    s_res = screen_stocks(stocks, quotes, {}, flt)
    e_res = screen_etfs(etfs, quotes, flt)

    kpis = compute_combined_kpis(s_res, e_res)
    assert kpis["filtered_total"] == 3
    assert kpis["filtered_stocks"] == 1
    assert kpis["filtered_etfs"] == 2
    assert kpis["top_gainer"] == ("NVDL", 7.0)
    assert kpis["top_loser"] == ("QQQ", -1.2)
    assert kpis["high_rvol_total"] == 2

    df = combined_screener_to_dataframe(s_res, e_res)
    assert list(df["Ticker"]) == ["NVDL", "NVDA", "QQQ"]
    assert list(df["Tipo"]) == ["ETF", "Acción", "ETF"]

    # Unified sidebar filter: sectors/categories + single-stock + earnings
    assert [r.entry.symbol for r in screen_etfs(etfs, quotes, ScreenerFilters(sectors=["Índice"]))] == ["QQQ"]
    assert [r.entry.symbol for r in screen_etfs(etfs, quotes, ScreenerFilters(only_with_single_stock_etf=True))] == ["NVDL"]
    assert screen_etfs(etfs, quotes, ScreenerFilters(earnings_within_days=7)) == []

    csv_out = export_combined_to_csv(s_res, e_res)
    md_out = export_combined_to_markdown(s_res, e_res)
    assert "NVDL,ETF," in csv_out
    assert "NVDA,Acción," in csv_out
    assert "## Acciones y ETFs" in md_out
    assert "**NVDL**" in md_out and "**NVDA**" in md_out



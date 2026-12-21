"""Unit tests for Multi-Timeframe RSI(14) storage, SQLite migration, filtering, and matrix."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from core.cache import MarketCache
from core.exporter import export_to_csv, export_to_markdown
from core.models import ETFDefinition, MarketQuote, ScreenerFilters, StockCatalogEntry
from core.screener import (
    classify_rsi_zone,
    compute_rsi_summary,
    results_to_dataframe,
    rsi_matrix_to_dataframe,
    screen_stocks,
)


def _rsi_sample_catalog() -> list[StockCatalogEntry]:
    return [
        StockCatalogEntry(
            ticker="NVDA",
            name="NVIDIA Corp",
            sector="Semiconductors",
            tradable_on=["NASDAQ", "Bitunix"],
            etfs=[
                ETFDefinition(symbol="NVDL", type="Single-Stock", leverage="2x", direction="Long", daily_reset=True),
                ETFDefinition(symbol="NVD", type="Single-Stock", leverage="2x", direction="Short", daily_reset=True),
            ],
        ),
        StockCatalogEntry(
            ticker="MU",
            name="Micron Technology",
            sector="Semiconductors",
            tradable_on=["NASDAQ", "Bitunix"],
            etfs=[
                ETFDefinition(symbol="MUU", type="Single-Stock", leverage="2x", direction="Long", daily_reset=True),
            ],
        ),
        StockCatalogEntry(
            ticker="AMD",
            name="Advanced Micro Devices",
            sector="Semiconductors",
            tradable_on=["NASDAQ", "Bitunix"],
            etfs=[
                ETFDefinition(symbol="AMDL", type="Single-Stock", leverage="2x", direction="Long", daily_reset=True),
                ETFDefinition(symbol="DAMD", type="Single-Stock", leverage="2x", direction="Short", daily_reset=True),
            ],
        ),
    ]


def _rsi_sample_quotes() -> dict[str, MarketQuote]:
    return {
        "NVDA": MarketQuote(
            symbol="NVDA",
            price=140.0,
            change_pct=2.5,
            rsi_1h=76.2,
            rsi_4h=72.4,
            rsi_1d=71.0,
            rsi_1w=64.0,
        ),
        "MU": MarketQuote(
            symbol="MU",
            price=110.0,
            change_pct=-4.1,
            rsi_1h=24.5,
            rsi_4h=28.0,
            rsi_1d=29.2,
            rsi_1w=38.0,
        ),
        "AMD": MarketQuote(
            symbol="AMD",
            price=160.0,
            change_pct=0.8,
            rsi_1h=52.0,
            rsi_4h=55.0,
            rsi_1d=49.5,
            rsi_1w=27.5,  # Oversold only on weekly!
        ),
    }


def test_sqlite_auto_migrates_legacy_db_without_rsi_columns(tmp_path: Path) -> None:
    """Opening an existing pre-v1.2.0 SQLite DB migrates schema seamlessly without losing rows."""
    db_path = tmp_path / "legacy_market_cache.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE market_quotes (
            symbol TEXT PRIMARY KEY,
            asset_kind TEXT NOT NULL,
            name TEXT,
            exchange TEXT,
            price REAL,
            change_pct REAL,
            premarket_change_pct REAL,
            volume REAL,
            avg_volume REAL,
            dollar_volume REAL,
            avg_dollar_volume REAL,
            rvol REAL,
            beta REAL,
            volatility_d REAL,
            perf_1d REAL,
            perf_1w REAL,
            perf_1m REAL,
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        "INSERT INTO market_quotes(symbol, asset_kind, price, updated_at) VALUES ('NVDA', 'stock', 135.0, '2026-12-20T00:00:00Z')"
    )
    conn.commit()
    conn.close()

    cache = MarketCache(db_path=db_path)
    loaded_before = cache.get_all_quotes()
    assert loaded_before["NVDA"].price == pytest.approx(135.0)
    assert loaded_before["NVDA"].rsi_1d is None

    cache.upsert_quotes(
        [
            MarketQuote(
                symbol="NVDA",
                price=141.0,
                rsi_1h=74.9,
                rsi_4h=56.9,
                rsi_1d=46.1,
                rsi_1w=36.6,
            )
        ]
    )
    loaded_after = cache.get_all_quotes()["NVDA"]
    assert loaded_after.rsi_1h == pytest.approx(74.9)
    assert loaded_after.rsi_4h == pytest.approx(56.9)
    assert loaded_after.rsi_1d == pytest.approx(46.1)
    assert loaded_after.rsi_1w == pytest.approx(36.6)


def test_rsi_filtering_by_timeframe_zone_and_range() -> None:
    catalog = _rsi_sample_catalog()
    quotes = _rsi_sample_quotes()

    # 1D Oversold (<=30) -> MU only
    os_1d = screen_stocks(
        catalog, quotes, filters=ScreenerFilters(rsi_timeframe="1D", rsi_zone="Sobreventa (<=30)")
    )
    assert [r.entry.ticker for r in os_1d] == ["MU"]

    # 1W Oversold (<=30) -> AMD only
    os_1w = screen_stocks(
        catalog, quotes, filters=ScreenerFilters(rsi_timeframe="1W", rsi_zone="Sobreventa (<=30)")
    )
    assert [r.entry.ticker for r in os_1w] == ["AMD"]

    # 1D Overbought (>=70) -> NVDA only
    ob_1d = screen_stocks(
        catalog, quotes, filters=ScreenerFilters(rsi_timeframe="1D", rsi_zone="Sobrecompra (>=70)")
    )
    assert [r.entry.ticker for r in ob_1d] == ["NVDA"]

    # Custom numeric range on 4H (50..75) -> NVDA (72.4) and AMD (55.0)
    rng_4h = screen_stocks(
        catalog, quotes, filters=ScreenerFilters(rsi_timeframe="4H", min_rsi=50.0, max_rsi=75.0)
    )
    assert {r.entry.ticker for r in rng_4h} == {"NVDA", "AMD"}


def test_rsi_summary_matrix_and_exports() -> None:
    catalog = _rsi_sample_catalog()
    quotes = _rsi_sample_quotes()
    results = screen_stocks(catalog, quotes, filters=ScreenerFilters())

    assert classify_rsi_zone(25.0) == "Sobreventa"
    assert classify_rsi_zone(50.0) == "Neutral"
    assert classify_rsi_zone(72.0) == "Sobrecompra"
    assert classify_rsi_zone(None) == "N/D"

    summary = compute_rsi_summary(results, timeframe="1D")
    assert summary["oversold"] == 1
    assert summary["overbought"] == 1
    assert summary["neutral"] == 1
    assert summary["multi_tf_oversold"] == 1  # MU (1H, 4H, 1D <= 30)
    assert summary["multi_tf_overbought"] == 1  # NVDA (1H, 4H, 1D >= 70)

    df = results_to_dataframe(results, rsi_timeframe="1W")
    assert "RSI (1W)" in df.columns

    matrix = rsi_matrix_to_dataframe(results)
    assert list(matrix.columns[:11]) == [
        "Ticker",
        "Empresa",
        "Sector",
        "Precio",
        "Moneda",
        "Cambio 1D (%)",
        "RSI 1H",
        "RSI 4H",
        "RSI 1D",
        "RSI 1W",
        "Confluencia",
    ]
    conf_map = dict(zip(matrix["Ticker"], matrix["Confluencia"]))
    assert conf_map["NVDA"] == "Sobrecompra (1H/4H/1D)"
    assert conf_map["MU"] == "Sobreventa (1H/4H/1D)"
    assert conf_map["AMD"] == "Sobreventa 1W"

    csv_out = export_to_csv(results)
    assert "rsi_1h,rsi_4h,rsi_1d,rsi_1w" in csv_out
    assert "76.2,72.4,71.0,64.0" in csv_out

    md_out = export_to_markdown(results, rsi_timeframe="4H")
    assert "| RSI 4H |" in md_out


def test_multi_market_fetcher_and_hkex_alias() -> None:
    """TradingViewFetcher queries regional markets for missing symbols and maps HKEX 7747 -> 07747."""
    from unittest.mock import MagicMock

    from core.fetcher import TV_COLUMNS, TradingViewFetcher

    def _row(name: str, exch: str, ccy: str, kind: str, price: float) -> dict:
        values = [None] * len(TV_COLUMNS)
        idx = {col: i for i, col in enumerate(TV_COLUMNS)}
        values[idx["name"]] = name
        values[idx["description"]] = f"Desc {name}"
        values[idx["exchange"]] = exch
        values[idx["currency"]] = ccy
        values[idx["type"]] = kind
        values[idx["close"]] = price
        values[idx["change"]] = 2.5
        values[idx["RSI"]] = 50.0
        return {"s": f"{exch}:{name}", "d": values}

    session = MagicMock()

    def _fake_post(url: str, json: dict, timeout: float):
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        if "/america/scan" in url:
            resp.json.return_value = {"data": [_row("NVDA", "NASDAQ", "USD", "stock", 141.0)]}
        elif "/korea/scan" in url:
            resp.json.return_value = {"data": [_row("005930", "KRX", "KRW", "stock", 185600.0)]}
        elif "/china/scan" in url:
            resp.json.return_value = {"data": [_row("688825", "SSE", "CNY", "stock", 40.5)]}
        elif "/hongkong/scan" in url:
            # Verify leading-zero-stripped alias '7747' was sent in the HKEX query
            sent = json["filter"][0]["right"]
            assert "7747" in sent
            resp.json.return_value = {"data": [_row("7747", "HKEX", "HKD", "fund", 31.0)]}
        else:
            resp.json.return_value = {"data": []}
        return resp

    session.post.side_effect = _fake_post
    fetcher = TradingViewFetcher(session=session)
    quotes, missing = fetcher.fetch_batch(
        stock_symbols=["NVDA", "005930", "688825"],
        etf_symbols=["07747"],
    )
    assert missing == []
    by_sym = {q.symbol: q for q in quotes}
    assert by_sym["NVDA"].currency == "USD"
    assert by_sym["005930"].currency == "KRW"
    assert by_sym["005930"].price == pytest.approx(185600.0)
    assert by_sym["688825"].currency == "CNY"
    assert by_sym["07747"].currency == "HKD"
    assert by_sym["07747"].asset_kind == "etf"
    assert by_sym["07747"].price == pytest.approx(31.0)


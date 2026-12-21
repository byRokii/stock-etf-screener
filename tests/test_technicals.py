"""Unit tests for EMA distances, 52-week drawdown, TradingView earnings fallback, and migration."""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pytest

from core.cache import MarketCache
from core.exporter import export_to_csv, export_to_markdown
from core.models import EarningsInfo, MarketQuote, ScreenerFilters, StockCatalogEntry
from core.screener import resolve_earnings_info, results_to_dataframe, screen_stocks


def test_ema_distance_drawdown_and_trend_label() -> None:
    bull = MarketQuote(
        symbol="AMD",
        price=500.0,
        ema_20=480.0,
        ema_50=450.0,
        ema_200=400.0,
        high_52w=625.0,
        low_52w=200.0,
    )
    assert bull.dist_ema20_pct == pytest.approx(4.17)
    assert bull.dist_ema50_pct == pytest.approx(11.11)
    assert bull.dist_ema200_pct == pytest.approx(25.0)
    assert bull.drawdown_52w_pct == pytest.approx(-20.0)
    assert bull.ema_trend_label == "Alcista (P>20>50>200)"

    bear = MarketQuote(
        symbol="NVDA",
        price=140.0,
        ema_20=150.0,
        ema_50=165.0,
        ema_200=190.0,
        high_52w=280.0,
    )
    assert bear.dist_ema200_pct == pytest.approx(-26.32)
    assert bear.drawdown_52w_pct == pytest.approx(-50.0)
    assert bear.ema_trend_label == "Bajista (P<20<50<200)"

    at_high = MarketQuote(symbol="BREAK", price=105.0, high_52w=100.0)
    assert at_high.drawdown_52w_pct == pytest.approx(0.0)


def test_resolve_earnings_finnhub_precedence_and_tv_fallback() -> None:
    ref_day = date(2026, 12, 21)
    quote = MarketQuote(
        symbol="NVDA",
        price=141.0,
        next_earnings_date="2027-01-10",
        eps_estimate=2.85,
    )

    # Without Finnhub -> uses TradingView automatically
    d, eps, days, src = resolve_earnings_info(quote, None, today=ref_day)
    assert d == "2027-01-10"
    assert eps == pytest.approx(2.85)
    assert days == 20
    assert src == "TradingView"

    # With Finnhub -> Finnhub takes precedence
    fh = EarningsInfo(ticker="NVDA", next_earnings_date="2027-01-12", eps_estimate=2.91)
    d2, eps2, days2, src2 = resolve_earnings_info(quote, fh, today=ref_day)
    assert d2 == "2027-01-12"
    assert eps2 == pytest.approx(2.91)
    assert days2 == 22
    assert src2 == "Finnhub"


def test_ema_drawdown_and_earnings_filters() -> None:
    today = date.today()
    in_5d = (today + timedelta(days=5)).isoformat()
    in_45d = (today + timedelta(days=45)).isoformat()

    entries = [
        StockCatalogEntry(ticker="AMD", name="AMD", sector="Semiconductors"),
        StockCatalogEntry(ticker="NVDA", name="NVIDIA", sector="Semiconductors"),
    ]
    quotes = {
        "AMD": MarketQuote(
            symbol="AMD",
            price=500.0,
            ema_20=480.0,
            ema_50=450.0,
            ema_200=400.0,
            high_52w=550.0,  # -9.09% drawdown
            next_earnings_date=in_5d,
            eps_estimate=2.95,
        ),
        "NVDA": MarketQuote(
            symbol="NVDA",
            price=140.0,
            ema_20=150.0,
            ema_50=165.0,
            ema_200=190.0,
            high_52w=280.0,  # -50.0% drawdown
            next_earnings_date=in_45d,
            eps_estimate=2.85,
        ),
    }

    bull_only = screen_stocks(
        entries, quotes, filters=ScreenerFilters(ema_position="Alineación Alcista (20>50>200)")
    )
    assert [r.entry.ticker for r in bull_only] == ["AMD"]

    under_200 = screen_stocks(entries, quotes, filters=ScreenerFilters(ema_position="Bajo EMA200"))
    assert [r.entry.ticker for r in under_200] == ["NVDA"]

    deep_pullback = screen_stocks(
        entries, quotes, filters=ScreenerFilters(min_drawdown_52w_pct=-60.0, max_drawdown_52w_pct=-25.0)
    )
    assert [r.entry.ticker for r in deep_pullback] == ["NVDA"]

    soon_earnings = screen_stocks(entries, quotes, filters=ScreenerFilters(earnings_within_days=14))
    assert [r.entry.ticker for r in soon_earnings] == ["AMD"]

    all_res = screen_stocks(entries, quotes, filters=ScreenerFilters())
    df = results_to_dataframe(all_res, include_earnings=True)
    for col in ("Dist. EMA20 (%)", "Dist. EMA50 (%)", "Dist. EMA200 (%)", "Drawdown 52W (%)", "Próximo Earnings", "EPS Est."):
        assert col in df.columns

    csv_text = export_to_csv(all_res)
    assert "dist_ema20_pct,dist_ema50_pct,dist_ema200_pct,high_52w,drawdown_52w_pct" in csv_text
    assert in_5d in csv_text

    md_text = export_to_markdown(all_res)
    assert "| Dist. EMA200 | DD 52W |" in md_text


def test_sqlite_migrates_new_ema_52w_and_earnings_columns(tmp_path: Path) -> None:
    db_path = tmp_path / "v121_cache.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE market_quotes (
            symbol TEXT PRIMARY KEY,
            asset_kind TEXT NOT NULL,
            name TEXT,
            exchange TEXT,
            currency TEXT,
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
            rsi_1h REAL,
            rsi_4h REAL,
            rsi_1d REAL,
            rsi_1w REAL,
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        "INSERT INTO market_quotes(symbol, asset_kind, price, updated_at) VALUES ('AMD', 'stock', 500.0, '2026-12-21T00:00:00Z')"
    )
    conn.commit()
    conn.close()

    cache = MarketCache(db_path=db_path)
    cache.upsert_quotes(
        [
            MarketQuote(
                symbol="AMD",
                price=512.84,
                ema_20=458.05,
                ema_50=482.64,
                ema_200=445.19,
                high_52w=658.52,
                low_52w=188.22,
                next_earnings_date="2027-02-02",
                eps_estimate=2.94,
            )
        ]
    )
    q = cache.get_all_quotes()["AMD"]
    assert q.ema_200 == pytest.approx(445.19)
    assert q.high_52w == pytest.approx(658.52)
    assert q.next_earnings_date == "2027-02-02"
    assert q.eps_estimate == pytest.approx(2.94)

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


def test_ema_workspace_and_earnings_calendar_builders() -> None:
    from core.models import ETFDefinition
    from core.screener import (
        build_earnings_calendar_entries,
        compute_ema_summary,
        ema_matrix_to_dataframe,
    )

    entries = [
        StockCatalogEntry(
            ticker="NVDA",
            name="NVIDIA Corp",
            sector="Semiconductors",
            etfs=[
                ETFDefinition(symbol="NVDL", type="Single-Stock", leverage="2x", direction="Long", daily_reset=True)
            ],
        ),
        StockCatalogEntry(
            ticker="AMD",
            name="AMD",
            sector="Semiconductors",
            etfs=[
                ETFDefinition(symbol="AMDL", type="Single-Stock", leverage="2x", direction="Long", daily_reset=True),
                ETFDefinition(symbol="DAMD", type="Single-Stock", leverage="2x", direction="Short", daily_reset=True),
            ],
        ),
    ]
    quotes = {
        "NVDA": MarketQuote(
            symbol="NVDA",
            price=141.0,
            currency="USD",
            ema_20=145.0,
            ema_50=165.0,
            ema_200=190.0,
            high_52w=243.0,
            rsi_1d=46.1,
            next_earnings_date="2027-02-24",
            eps_estimate=2.86,
            revenue_estimate=130_000_000_000.0,
        ),
        "AMD": MarketQuote(
            symbol="AMD",
            price=512.0,
            currency="USD",
            ema_20=458.0,
            ema_50=482.0,
            ema_200=445.0,
            high_52w=550.0,
            rsi_1d=57.6,
            next_earnings_date="2027-02-02",
            eps_estimate=2.94,
            revenue_estimate=17_080_000_000.0,
        ),
    }

    res = screen_stocks(entries, quotes, filters=ScreenerFilters())

    ema_sum = compute_ema_summary(res)
    assert ema_sum["above_ema200"] == 1
    assert ema_sum["below_ema200"] == 1
    assert ema_sum["deep_drawdown"] == 1  # NVDA -41.98%
    assert ema_sum["near_highs"] == 1  # AMD -6.91%

    ema_df = ema_matrix_to_dataframe(res)
    for col in ("EMA20", "Δ EMA20 (%)", "EMA50", "Δ EMA50 (%)", "EMA200", "Δ EMA200 (%)", "Estructura", "Drawdown 52W (%)"):
        assert col in ema_df.columns

    cal = build_earnings_calendar_entries(res, today=date(2026, 12, 21))
    assert [ev["ticker"] for ev in cal] == ["AMD", "NVDA"]  # Sorted chronologically!
    assert cal[0]["weekday"] == "Mar"
    assert cal[0]["month_label"] == "Febrero 2027"
    assert cal[0]["revenue_estimate"] == pytest.approx(17_080_000_000.0)
    assert len(cal[0]["etfs"]) == 2
    assert cal[1]["days_left"] == 65


def test_multi_tf_emas_filtering_cache_and_matrix(tmp_path: Path) -> None:
    """Verify Multi-TF EMAs (1H/4H/1D/1W) round-trip in SQLite and evaluate independently per timeframe."""
    from core.screener import compute_ema_summary, ema_matrix_to_dataframe

    entry = StockCatalogEntry(ticker="NVDA", name="NVIDIA Corp", sector="Semiconductors", etfs=[])
    quote = MarketQuote(
        symbol="NVDA",
        price=145.0,
        # 1H: Bullish aligned (145 > 140 > 135 > 130)
        ema_20_1h=140.0,
        ema_50_1h=135.0,
        ema_200_1h=130.0,
        # 4H: Above EMA200 only
        ema_20_4h=150.0,
        ema_50_4h=148.0,
        ema_200_4h=140.0,
        # 1D: Bearish aligned (145 < 150 < 165 < 190)
        ema_20=150.0,
        ema_50=165.0,
        ema_200=190.0,
        # 1W: Above EMA200 (137), below EMA20/50
        ema_20_1w=175.0,
        ema_50_1w=185.0,
        ema_200_1w=137.0,
    )

    # SQLite round-trip
    cache = MarketCache(db_path=tmp_path / "multi_ema.db")
    cache.upsert_quotes([quote])
    loaded = cache.get_all_quotes()["NVDA"]
    assert loaded.get_emas("1H") == (140.0, 135.0, 130.0)
    assert loaded.get_emas("4H") == (150.0, 148.0, 140.0)
    assert loaded.get_emas("1D") == (150.0, 165.0, 190.0)
    assert loaded.get_emas("1W") == (175.0, 185.0, 137.0)
    assert loaded.get_ema_trend_label("1H") == "Alcista (P>20>50>200)"
    assert loaded.get_ema_trend_label("1D") == "Bajista (P<20<50<200)"
    assert loaded.get_ema_trend_label("1W") == "Sobre EMA200"

    # Screening by ema_timeframe evaluates the chosen timeframe
    res_1h_bull = screen_stocks(
        [entry],
        {"NVDA": loaded},
        filters=ScreenerFilters(ema_timeframe="1H", ema_position="Alineación Alcista (20>50>200)"),
    )
    assert [r.entry.ticker for r in res_1h_bull] == ["NVDA"]

    res_1d_bull = screen_stocks(
        [entry],
        {"NVDA": loaded},
        filters=ScreenerFilters(ema_timeframe="1D", ema_position="Alineación Alcista (20>50>200)"),
    )
    assert res_1d_bull == []

    # Summary & matrix reflect the chosen timeframe
    all_res = screen_stocks([entry], {"NVDA": loaded}, filters=ScreenerFilters())
    assert compute_ema_summary(all_res, timeframe="1H")["bullish_aligned"] == 1
    assert compute_ema_summary(all_res, timeframe="1D")["bearish_aligned"] == 1
    assert compute_ema_summary(all_res, timeframe="1W")["above_ema200"] == 1

    df_1h = ema_matrix_to_dataframe(all_res, timeframe="1H")
    df_1w = ema_matrix_to_dataframe(all_res, timeframe="1W")
    assert df_1h.iloc[0]["EMA200"] == 130.0
    assert df_1w.iloc[0]["EMA200"] == 137.0


def test_etf_and_combined_technical_matrices() -> None:
    """Verify Análisis Técnico RSI/EMA summaries and matrices work on ETFs and combined Stocks+ETFs."""
    from core.models import ETFCatalogEntry
    from core.screener import (
        combined_ema_matrix_to_dataframe,
        combined_rsi_matrix_to_dataframe,
        compute_ema_summary,
        compute_rsi_summary,
        etf_ema_matrix_to_dataframe,
        etf_rsi_matrix_to_dataframe,
        screen_etfs,
    )

    stock_entry = StockCatalogEntry(ticker="MSTR", name="Strategy", sector="Equities", etfs=[])
    etf_entry = ETFCatalogEntry(
        symbol="MSTU",
        name="T-REX 2X Long MSTR",
        category="Single-Stock",
        type="Single-Stock",
        leverage="2x",
        direction="Long",
        daily_reset=True,
        underlying="MSTR",
        bitunix_ticker="MSTUUSDT",
    )
    quotes = {
        "MSTR": MarketQuote(symbol="MSTR", price=300.0, rsi_1d=55.0, ema_20=290.0, ema_50=280.0, ema_200=250.0),
        "MSTU": MarketQuote(
            symbol="MSTU",
            asset_kind="etf",
            price=4.5,
            rsi_1h=25.0,
            rsi_1d=28.0,
            ema_20_4h=5.0,
            ema_50_4h=6.0,
            ema_200_4h=8.0,
            ema_20=5.2,
            ema_50=6.5,
            ema_200=9.0,
            high_52w=20.0,
        ),
    }

    stock_res = screen_stocks([stock_entry], quotes)
    etf_res = screen_etfs([etf_entry], quotes)

    rsi_sum_etf = compute_rsi_summary([], timeframe="1D", etf_results=etf_res)
    assert rsi_sum_etf["total"] == 1
    assert rsi_sum_etf["oversold"] == 1
    assert rsi_sum_etf["multi_tf_oversold"] == 1

    ema_sum_both = compute_ema_summary(stock_res, timeframe="1D", etf_results=etf_res)
    assert ema_sum_both["total"] == 2
    assert ema_sum_both["bullish_aligned"] == 1  # MSTR
    assert ema_sum_both["bearish_aligned"] == 1  # MSTU

    etf_rsi_df = etf_rsi_matrix_to_dataframe(etf_res)
    assert list(etf_rsi_df["Ticker"]) == ["MSTU"]
    assert list(etf_rsi_df["Contrato Bitunix"]) == ["MSTUUSDT"]

    etf_ema_df = etf_ema_matrix_to_dataframe(etf_res, timeframe="4H")
    assert etf_ema_df.iloc[0]["EMA200"] == 8.0

    comb_rsi_df = combined_rsi_matrix_to_dataframe(stock_res, etf_res)
    assert list(comb_rsi_df["Tipo"]) == ["Acción", "ETF"]

    comb_ema_df = combined_ema_matrix_to_dataframe(stock_res, etf_res, timeframe="1D")
    assert list(comb_ema_df["Ticker"]) == ["MSTR", "MSTU"]

"""Unit tests for the multi-pillar LONG/SHORT Trades confluence scanner."""

from __future__ import annotations

from core.models import MarketQuote, OHLCVCandle, ScreenerStockResult, StockCatalogEntry
from core.trades import compute_trades_summary, scan_trade_setups


def _bar(i: int, o: float, h: float, lo: float, c: float) -> OHLCVCandle:
    return OHLCVCandle(
        timestamp=1_760_000_000 + i * 86_400,
        open=o,
        high=h,
        low=lo,
        close=c,
        volume=2_000_000.0,
    )


def test_scan_trade_setups_ranks_long_and_short_multi_pillar_confluences() -> None:
    # Bullish stock: RSI oversold + multi-TF OS + EMAs bullish + EMA200 support + SSL sweep + RVOL >= 1.5
    long_candles = [
        _bar(i, o, h, lo, c)
        for i, (o, h, lo, c) in enumerate(
            [
                (105, 108, 104, 107),
                (107, 114, 106, 113),
                (113, 120.0, 112, 118),
                (118, 119, 111, 112),
                (112, 113, 105, 106),
                (106, 107, 100.0, 103),
                (103, 109, 102, 108),
                (108, 115, 107, 114),
                (114, 120.2, 113, 118),
                (118, 118, 110, 111),
                (111, 112, 104, 105),
                (105, 106, 99.0, 102.5),  # Sweep SSL + EQH above
            ]
        )
    ]

    long_quote = MarketQuote(
        symbol="NVDA",
        asset_kind="stock",
        price=102.5,
        change_pct=2.4,
        rvol=2.0,
        rsi_1h=26.0,
        rsi_4h=28.0,
        rsi_1d=29.0,
        ema_20=102.0,
        ema_50=101.0,
        ema_200=100.5,
        high_52w=220.0,  # Deep 52W drawdown must NOT leak into confluences
        currency="USD",
    )

    # Bearish stock: RSI overbought + multi-TF OB + EMAs bearish + EMA200 rejection + RVOL >= 1.5
    short_quote = MarketQuote(
        symbol="TSLA",
        asset_kind="stock",
        price=198.0,
        change_pct=-3.1,
        rvol=1.9,
        rsi_1h=74.0,
        rsi_4h=72.0,
        rsi_1d=75.0,
        ema_20=201.0,
        ema_50=204.0,
        ema_200=200.0,
        currency="USD",
    )

    stocks = [
        ScreenerStockResult(
            entry=StockCatalogEntry(ticker="NVDA", name="NVIDIA Corp", sector="Semiconductors", tradable_on=["NASDAQ"]),
            quote=long_quote,
        ),
        ScreenerStockResult(
            entry=StockCatalogEntry(ticker="TSLA", name="Tesla Inc", sector="EV & Mobility", tradable_on=["NASDAQ"]),
            quote=short_quote,
        ),
    ]

    all_setups = scan_trade_setups(
        stock_results=stocks,
        quotes={"NVDA": long_quote, "TSLA": short_quote},
        ohlcv_map={"NVDA": long_candles},
        timeframe="1D",
        swing_length=2,
        min_score=3,
        direction_filter="Todas",
    )
    assert len(all_setups) == 2
    assert all_setups[0].symbol == "NVDA"
    assert all_setups[0].direction == "LONG"
    assert all_setups[0].pillars_aligned == 3
    assert all_setups[0].strength_tier == "A+"
    assert all_setups[0].has_smc_data is True
    # Ensure 52W drawdown is excluded from all confluence signals
    joined_signals = " ".join(
        all_setups[0].rsi_signals + all_setups[0].ema_signals + all_setups[0].smc_signals + all_setups[0].vol_signals
    )
    assert "DD52W" not in joined_signals

    # Direction filtering
    only_long = scan_trade_setups(
        stock_results=stocks,
        quotes={"NVDA": long_quote, "TSLA": short_quote},
        ohlcv_map={"NVDA": long_candles},
        timeframe="1D",
        swing_length=2,
        min_score=3,
        direction_filter="LONG",
    )
    assert [s.symbol for s in only_long] == ["NVDA"]

    only_short = scan_trade_setups(
        stock_results=stocks,
        quotes={"NVDA": long_quote, "TSLA": short_quote},
        ohlcv_map={"NVDA": long_candles},
        timeframe="1D",
        swing_length=2,
        min_score=3,
        direction_filter="SHORT",
    )
    assert [s.symbol for s in only_short] == ["TSLA"]
    assert only_short[0].direction == "SHORT"
    assert only_short[0].pillars_aligned == 2  # RSI + EMAs (no OHLCV for TSLA)

    summary = compute_trades_summary(all_setups)
    assert summary["total"] == 2
    assert summary["longs"] == 1
    assert summary["shorts"] == 1
    assert summary["triple_pillar"] == 1
    assert summary["top_long"][0] == "NVDA"
    assert summary["top_short"][0] == "TSLA"

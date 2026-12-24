"""Unit tests for OHLCV storage, 4H aggregation, Smart Money Concepts engine, and confluences."""

from __future__ import annotations

from pathlib import Path

from core.cache import MarketCache
from core.fetcher import YahooOHLCVFetcher, aggregate_ohlcv_4h
from core.models import MarketQuote, OHLCVCandle
from core.smc import (
    analyze_smc,
    compute_smc_summary,
    detect_fvgs,
    detect_liquidity_and_sweeps,
    detect_structure_breaks,
    detect_swings,
    export_smc_to_csv,
    export_smc_to_markdown,
    smc_analyses_to_dataframe,
)


def _bar(i: int, o: float, h: float, lo: float, c: float, vol: float = 1_000_000.0) -> OHLCVCandle:
    return OHLCVCandle(
        timestamp=1_760_000_000 + i * 86_400,
        open=o,
        high=h,
        low=lo,
        close=c,
        volume=vol,
    )


def test_ohlcv_sqlite_cache_and_4h_aggregation(tmp_path: Path) -> None:
    cache = MarketCache(db_path=tmp_path / "smc_cache.db")
    # Build 6 hourly bars on day 1 + 4 hourly bars on day 2
    base_ts = 1_765_026_600  # 2025-12-06 14:30 UTC
    hourly: list[OHLCVCandle] = []
    for h_idx in range(6):
        hourly.append(
            OHLCVCandle(
                timestamp=base_ts + h_idx * 3600,
                open=100.0 + h_idx,
                high=102.0 + h_idx,
                low=99.0 + h_idx,
                close=101.0 + h_idx,
                volume=100.0,
            )
        )
    day2_ts = base_ts + 86_400
    for h_idx in range(4):
        hourly.append(
            OHLCVCandle(
                timestamp=day2_ts + h_idx * 3600,
                open=110.0 + h_idx,
                high=112.0 + h_idx,
                low=109.0 + h_idx,
                close=111.0 + h_idx,
                volume=200.0,
            )
        )

    bars_4h = aggregate_ohlcv_4h(hourly)
    # Day 1 (6 bars) -> 2 buckets (4 + 2); Day 2 (4 bars) -> 1 bucket (4)
    assert len(bars_4h) == 3
    assert bars_4h[0].open == 100.0
    assert bars_4h[0].high == 105.0
    assert bars_4h[0].low == 99.0
    assert bars_4h[0].close == 104.0
    assert bars_4h[0].volume == 400.0
    assert bars_4h[2].volume == 800.0

    stored = cache.upsert_ohlcv_batch({"NVDA": bars_4h, "NVDL": bars_4h[:2]}, timeframe="4H")
    assert stored == 2
    loaded = cache.get_ohlcv("NVDA", "4H")
    assert len(loaded) == 3
    assert loaded[0].open == 100.0

    batch = cache.get_ohlcv_batch(["NVDA", "NVDL", "MISSING"], timeframe="4H")
    assert set(batch.keys()) == {"NVDA", "NVDL"}
    stats = cache.get_ohlcv_stats("4H")
    assert stats["symbols_count"] == 2
    assert stats["last_refresh_at"] is not None


def test_smc_swings_bos_and_choch_detection() -> None:
    # Construct a clear uptrend (H -> L -> HH [BOS Bullish] -> HL) followed by bearish CHoCH
    prices = [
        # Initial climb to H=110 at idx 2
        (100, 102, 99, 101),
        (101, 106, 100, 105),
        (105, 110, 104, 108),  # Swing High (idx 2, 110)
        (108, 109, 103, 104),
        (104, 105, 100, 101),
        (101, 103, 98, 100),   # Swing Low (idx 5, 98)
        (100, 105, 99, 104),
        (104, 109, 103, 108),
        (108, 114, 107, 113),  # Closes > 110 -> Bullish BOS!
        (113, 118, 112, 117),  # Swing High HH (idx 9, 118)
        (117, 117, 111, 112),
        (112, 113, 108, 109),
        (109, 110, 105, 107),  # Swing Low HL (idx 12, 105)
        (107, 112, 106, 111),
        (111, 115, 110, 114),  # Swing High LH (idx 14, 115)
        (114, 114, 109, 110),
        (110, 111, 106, 107),
        (107, 108, 102, 103),  # Closes < 105 -> Bearish CHoCH!
        (103, 104, 100, 101),
    ]
    candles = [_bar(i, o, h, lo, c) for i, (o, h, lo, c) in enumerate(prices)]

    swings = detect_swings(candles, swing_length=2)
    labels = [s.label for s in swings]
    assert "HH" in labels
    assert "HL" in labels

    breaks, bias = detect_structure_breaks(candles, swings, swing_length=2)
    assert len(breaks) >= 2
    assert breaks[0].kind == "BOS" and breaks[0].direction == "Bullish"
    assert breaks[-1].kind == "CHoCH" and breaks[-1].direction == "Bearish"
    assert bias == "Bajista"


def test_smc_fvg_detection_and_mitigation() -> None:
    candles = [
        _bar(0, 100, 102, 99, 101),
        _bar(1, 101, 107, 101, 106),
        _bar(2, 106, 111, 105, 110),  # Bullish FVG: low(105) > high[0](102) -> [102, 105]
        _bar(3, 110, 112, 108, 111),  # stays above 105 (unmitigated)
        _bar(4, 111, 111, 104, 109),  # dips into [102, 105] -> partially mitigated, not filled
    ]
    fvgs = detect_fvgs(candles, min_gap_pct=0.001)
    assert len(fvgs) == 1
    assert fvgs[0].direction == "Bullish"
    assert fvgs[0].bottom == 102.0 and fvgs[0].top == 105.0
    assert fvgs[0].partially_mitigated is True
    assert fvgs[0].mitigated is False

    # Add a bar that fills completely below 102 -> mitigated & removed from active list
    candles.append(_bar(5, 109, 109, 101.5, 103))
    assert detect_fvgs(candles, min_gap_pct=0.001) == []


def test_smc_liquidity_eqh_and_ssl_sweep_with_confluences() -> None:
    # Build two Equal Highs near ~120.0 (EQH BSL) and a Swing Low at 100.0 swept by a wick on last bar
    prices = [
        (105, 108, 104, 107),
        (107, 114, 106, 113),
        (113, 120.0, 112, 118),  # Swing High #1 = 120.0
        (118, 119, 111, 112),
        (112, 113, 105, 106),
        (106, 107, 100.0, 103),  # Swing Low = 100.0
        (103, 109, 102, 108),
        (108, 115, 107, 114),
        (114, 120.2, 113, 118),  # Swing High #2 = 120.2 (EQH within 0.35%!)
        (118, 118, 110, 111),
        (111, 112, 104, 105),
        (105, 106, 99.0, 102.5),  # Wick sweeps 100.0 SSL and closes back at 102.5!
    ]
    candles = [_bar(i, o, h, lo, c) for i, (o, h, lo, c) in enumerate(prices)]

    quote = MarketQuote(
        symbol="NVDA",
        asset_kind="stock",
        price=102.5,
        change_pct=1.8,
        rvol=2.1,
        rsi_1d=29.0,
        ema_200=102.0,
        high_52w=200.0,
        currency="USD",
    )
    analysis = analyze_smc("NVDA", candles, timeframe="1D", swing_length=2, quote=quote)

    assert analysis.has_eqh is True
    assert analysis.nearest_bsl is not None and analysis.nearest_bsl.is_equal is True
    assert analysis.recent_sweep is not None
    assert analysis.recent_sweep.kind == "SSL"
    assert analysis.recent_sweep.bars_ago == 0
    assert analysis.confluence_score >= 4
    assert analysis.confluence_bias == "Alcista"
    assert not any("DD52W" in tag for tag in analysis.confluences)

    summary = compute_smc_summary([analysis])
    assert summary["total"] == 1
    assert summary["recent_sweeps"] == 1
    assert summary["high_confluence"] == 1

    df = smc_analyses_to_dataframe(
        [analysis],
        quotes={"NVDA": quote},
        asset_meta={"NVDA": {"type": "Acción", "name": "NVIDIA Corp", "sector": "Semiconductors"}},
        timeframe="1D",
    )
    assert len(df) == 1
    assert df.loc[0, "Ticker"] == "NVDA"
    assert "EQH" in df.loc[0, "BSL Cercano"]
    assert "Sweep SSL" in df.loc[0, "Sweep"]

    csv_out = export_smc_to_csv(df)
    md_out = export_smc_to_markdown(df, timeframe="1D")
    assert "NVDA" in csv_out
    assert "**NVDA**" in md_out


def test_yahoo_ohlcv_fetcher_parses_mock_chart_response() -> None:
    class _FakeResp:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {
                "chart": {
                    "result": [
                        {
                            "timestamp": [1_760_000_000, 1_760_086_400, 1_760_172_800],
                            "indicators": {
                                "quote": [
                                    {
                                        "open": [100.0, None, 102.0],
                                        "high": [105.0, None, 107.0],
                                        "low": [99.0, None, 101.0],
                                        "close": [104.0, None, 106.0],
                                        "volume": [1000, None, 2000],
                                    }
                                ]
                            },
                        }
                    ]
                }
            }

    class _FakeSession:
        def get(self, *args: object, **kwargs: object) -> _FakeResp:
            return _FakeResp()

        def close(self) -> None:
            return None

    fetcher = YahooOHLCVFetcher(session=_FakeSession())  # type: ignore[arg-type]
    bars = fetcher.fetch_symbol("NVDA", exchange="NASDAQ", timeframe="1D")
    assert len(bars) == 2
    assert bars[0].close == 104.0
    assert bars[1].volume == 2000.0

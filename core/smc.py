"""Smart Money Concepts (SMC) analysis engine built on OHLCV candlesticks.

Strictly decoupled from any UI/frontend library so it can power the Streamlit dashboard,
future alert bots (Telegram/Discord), or REST APIs directly.

Detects:
- Market Structure Swings: HH / HL / LH / LL
- BOS (Break of Structure) and CHoCH (Change of Character) confirmed on candle close
- FVG (Fair Value Gaps / 3-candle imbalances) with mitigation tracking
- BSL / SSL (Buy-Side & Sell-Side Liquidity), Equal Highs (EQH), Equal Lows (EQL),
  and Liquidity Sweeps
- Multi-factor Confluence Scoring combining SMC + RSI + EMAs + RVOL + 52W Drawdown
"""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from typing import Literal, Optional

import pandas as pd
from pydantic import BaseModel, Field

from core.models import MarketQuote, OHLCVCandle


class SwingPoint(BaseModel):
    """Detected swing high or swing low with structural label (HH/HL/LH/LL)."""

    index: int
    timestamp: int
    price: float
    kind: Literal["high", "low"]
    label: Literal["HH", "HL", "LH", "LL", "H", "L"]


class StructureBreak(BaseModel):
    """Confirmed Break of Structure (BOS) or Change of Character (CHoCH)."""

    kind: Literal["BOS", "CHoCH"]
    direction: Literal["Bullish", "Bearish"]
    level: float
    break_index: int
    break_timestamp: int
    swing_index: int
    bars_ago: int


class FairValueGap(BaseModel):
    """3-candle imbalance zone (Fair Value Gap) with mitigation status."""

    direction: Literal["Bullish", "Bearish"]
    top: float
    bottom: float
    created_index: int
    created_timestamp: int
    mitigated: bool = False
    partially_mitigated: bool = False
    bars_ago: int = 0

    @property
    def midpoint(self) -> float:
        return (self.top + self.bottom) / 2.0

    @property
    def size_pct(self) -> float:
        if self.bottom <= 0:
            return 0.0
        return ((self.top - self.bottom) / self.bottom) * 100.0


class LiquidityLevel(BaseModel):
    """Buy-Side (BSL) or Sell-Side (SSL) liquidity pool (including EQH / EQL clusters)."""

    kind: Literal["BSL", "SSL"]
    price: float
    first_index: int
    last_index: int
    timestamp: int
    touches: int = 1
    is_equal: bool = False
    swept: bool = False
    dist_pct: Optional[float] = None


class LiquiditySweep(BaseModel):
    """Recent liquidity sweep (wick through BSL/SSL closing back inside)."""

    kind: Literal["BSL", "SSL"]
    level: float
    sweep_index: int
    sweep_timestamp: int
    bars_ago: int
    direction_hint: Literal["Bullish", "Bearish"]


class SMCAnalysis(BaseModel):
    """Complete Smart Money Concepts analysis snapshot for one symbol & timeframe."""

    symbol: str
    timeframe: str
    candles_count: int
    last_price: Optional[float] = None
    last_timestamp: Optional[int] = None
    swing_length: int = 3

    # Market structure
    structure_bias: Literal["Alcista", "Bajista", "Rango"] = "Rango"
    swings: list[SwingPoint] = Field(default_factory=list)
    last_swing_label: str = "—"
    recent_swing_sequence: str = "—"

    # BOS / CHoCH
    breaks: list[StructureBreak] = Field(default_factory=list)
    last_break: Optional[StructureBreak] = None

    # FVG
    active_fvgs: list[FairValueGap] = Field(default_factory=list)
    price_in_fvg: Optional[Literal["Bullish", "Bearish"]] = None
    nearest_bull_fvg: Optional[FairValueGap] = None
    dist_to_bull_fvg_pct: Optional[float] = None
    nearest_bear_fvg: Optional[FairValueGap] = None
    dist_to_bear_fvg_pct: Optional[float] = None

    # Liquidity (BSL / SSL / EQH / EQL / Sweep)
    liquidity_levels: list[LiquidityLevel] = Field(default_factory=list)
    nearest_bsl: Optional[LiquidityLevel] = None
    nearest_ssl: Optional[LiquidityLevel] = None
    has_eqh: bool = False
    has_eql: bool = False
    recent_sweep: Optional[LiquiditySweep] = None

    # Combined Confluences (SMC + Technicals)
    confluence_score: int = 0
    confluence_bias: Literal["Alcista", "Bajista", "Mixta", "Neutral"] = "Neutral"
    confluences: list[str] = Field(default_factory=list)


def detect_swings(
    candles: list[OHLCVCandle],
    swing_length: int = 3,
) -> list[SwingPoint]:
    """Detect alternating swing highs/lows and assign HH / HL / LH / LL labels."""
    n = len(candles)
    k = max(1, int(swing_length))
    if n < (2 * k + 1):
        return []

    raw_swings: list[tuple[int, Literal["high", "low"], float]] = []
    for i in range(k, n - k):
        hi = candles[i].high
        lo = candles[i].low

        is_sh = all(hi >= candles[j].high for j in range(i - k, i)) and all(
            hi > candles[j].high for j in range(i + 1, i + k + 1)
        )
        is_sl = all(lo <= candles[j].low for j in range(i - k, i)) and all(
            lo < candles[j].low for j in range(i + 1, i + k + 1)
        )

        # If a wide bar qualifies as both, choose based on candle direction (close vs open)
        if is_sh and is_sl:
            if candles[i].close >= candles[i].open:
                raw_swings.append((i, "high", hi))
            else:
                raw_swings.append((i, "low", lo))
        elif is_sh:
            raw_swings.append((i, "high", hi))
        elif is_sl:
            raw_swings.append((i, "low", lo))

    # Enforce strict alternation by keeping the more extreme pivot when two same-side pivots repeat
    alternating: list[tuple[int, Literal["high", "low"], float]] = []
    for idx, kind, price in raw_swings:
        if not alternating:
            alternating.append((idx, kind, price))
            continue
        prev_idx, prev_kind, prev_price = alternating[-1]
        if kind == prev_kind:
            if (kind == "high" and price >= prev_price) or (kind == "low" and price <= prev_price):
                alternating[-1] = (idx, kind, price)
        else:
            alternating.append((idx, kind, price))

    # Label HH / HL / LH / LL
    swings: list[SwingPoint] = []
    prev_high: Optional[float] = None
    prev_low: Optional[float] = None

    for idx, kind, price in alternating:
        if kind == "high":
            if prev_high is None:
                label: Literal["HH", "HL", "LH", "LL", "H", "L"] = "H"
            elif price > prev_high:
                label = "HH"
            else:
                label = "LH"
            prev_high = price
        else:
            if prev_low is None:
                label = "L"
            elif price > prev_low:
                label = "HL"
            else:
                label = "LL"
            prev_low = price

        swings.append(
            SwingPoint(
                index=idx,
                timestamp=candles[idx].timestamp,
                price=price,
                kind=kind,
                label=label,
            )
        )

    return swings


def detect_structure_breaks(
    candles: list[OHLCVCandle],
    swings: list[SwingPoint],
    swing_length: int = 3,
) -> tuple[list[StructureBreak], Literal["Alcista", "Bajista", "Rango"]]:
    """Detect close-confirmed BOS and CHoCH events without look-ahead bias."""
    n = len(candles)
    if n == 0 or not swings:
        return [], "Rango"

    k = max(1, int(swing_length))
    # Map confirmation bar -> swings confirmed at that bar
    swings_by_confirm_bar: dict[int, list[SwingPoint]] = {}
    for sp in swings:
        confirm_bar = min(n - 1, sp.index + k)
        swings_by_confirm_bar.setdefault(confirm_bar, []).append(sp)

    last_sh: Optional[SwingPoint] = None
    last_sl: Optional[SwingPoint] = None
    broken_high_idx: Optional[int] = None
    broken_low_idx: Optional[int] = None
    trend: Optional[Literal["Bullish", "Bearish"]] = None
    breaks: list[StructureBreak] = []

    for i in range(n):
        for sp in swings_by_confirm_bar.get(i, []):
            if sp.kind == "high":
                last_sh = sp
            else:
                last_sl = sp

        close_px = candles[i].close

        # Bullish break above confirmed swing high
        if (
            last_sh is not None
            and last_sh.index != broken_high_idx
            and i > last_sh.index
            and close_px > last_sh.price
        ):
            ev_kind: Literal["BOS", "CHoCH"] = "CHoCH" if trend == "Bearish" else "BOS"
            breaks.append(
                StructureBreak(
                    kind=ev_kind,
                    direction="Bullish",
                    level=last_sh.price,
                    break_index=i,
                    break_timestamp=candles[i].timestamp,
                    swing_index=last_sh.index,
                    bars_ago=(n - 1) - i,
                )
            )
            trend = "Bullish"
            broken_high_idx = last_sh.index

        # Bearish break below confirmed swing low
        elif (
            last_sl is not None
            and last_sl.index != broken_low_idx
            and i > last_sl.index
            and close_px < last_sl.price
        ):
            ev_kind = "CHoCH" if trend == "Bullish" else "BOS"
            breaks.append(
                StructureBreak(
                    kind=ev_kind,
                    direction="Bearish",
                    level=last_sl.price,
                    break_index=i,
                    break_timestamp=candles[i].timestamp,
                    swing_index=last_sl.index,
                    bars_ago=(n - 1) - i,
                )
            )
            trend = "Bearish"
            broken_low_idx = last_sl.index

    if trend == "Bullish":
        bias: Literal["Alcista", "Bajista", "Rango"] = "Alcista"
    elif trend == "Bearish":
        bias = "Bajista"
    else:
        # Infer bias from latest HH/HL vs LH/LL sequence if no break occurred yet
        recent_labels = [s.label for s in swings[-4:]]
        bull_cnt = sum(1 for lb in recent_labels if lb in ("HH", "HL"))
        bear_cnt = sum(1 for lb in recent_labels if lb in ("LH", "LL"))
        if bull_cnt >= 2 and bull_cnt > bear_cnt:
            bias = "Alcista"
        elif bear_cnt >= 2 and bear_cnt > bull_cnt:
            bias = "Bajista"
        else:
            bias = "Rango"

    return breaks, bias


def detect_fvgs(
    candles: list[OHLCVCandle],
    min_gap_pct: float = 0.001,
    max_active: int = 8,
) -> list[FairValueGap]:
    """Detect 3-candle Fair Value Gaps (imbalances) and track mitigation across subsequent bars."""
    n = len(candles)
    if n < 3:
        return []

    active: list[FairValueGap] = []
    for i in range(2, n):
        c_prev2 = candles[i - 2]
        c_mid = candles[i - 1]
        c_curr = candles[i]
        ref_px = c_mid.close if c_mid.close > 0 else c_curr.close
        if ref_px <= 0:
            continue

        fvg: Optional[FairValueGap] = None
        if c_curr.low > c_prev2.high:
            gap = c_curr.low - c_prev2.high
            if (gap / ref_px) >= min_gap_pct:
                fvg = FairValueGap(
                    direction="Bullish",
                    top=c_curr.low,
                    bottom=c_prev2.high,
                    created_index=i,
                    created_timestamp=c_curr.timestamp,
                    bars_ago=(n - 1) - i,
                )
        elif c_curr.high < c_prev2.low:
            gap = c_prev2.low - c_curr.high
            if (gap / ref_px) >= min_gap_pct:
                fvg = FairValueGap(
                    direction="Bearish",
                    top=c_prev2.low,
                    bottom=c_curr.high,
                    created_index=i,
                    created_timestamp=c_curr.timestamp,
                    bars_ago=(n - 1) - i,
                )

        if fvg is None:
            continue

        # Check subsequent bars for partial or full mitigation
        for j in range(i + 1, n):
            bar = candles[j]
            if fvg.direction == "Bullish":
                if bar.low <= fvg.bottom:
                    fvg.mitigated = True
                    fvg.partially_mitigated = True
                    break
                if bar.low < fvg.top:
                    fvg.partially_mitigated = True
            else:
                if bar.high >= fvg.top:
                    fvg.mitigated = True
                    fvg.partially_mitigated = True
                    break
                if bar.high > fvg.bottom:
                    fvg.partially_mitigated = True

        if not fvg.mitigated:
            active.append(fvg)

    return active[-max_active:]


def detect_liquidity_and_sweeps(
    candles: list[OHLCVCandle],
    swings: list[SwingPoint],
    equal_tolerance_pct: float = 0.0035,
    sweep_lookback: int = 10,
) -> tuple[list[LiquidityLevel], Optional[LiquiditySweep]]:
    """Detect active BSL/SSL liquidity pools (with EQH/EQL clustering) and recent liquidity sweeps."""
    n = len(candles)
    if n == 0 or not swings:
        return [], None

    last_price = candles[-1].close

    # 1. Identify un-swept swing highs (BSL) and swing lows (SSL)
    raw_bsl: list[SwingPoint] = []
    raw_ssl: list[SwingPoint] = []

    for sp in swings:
        swept = False
        for j in range(sp.index + 1, n):
            if sp.kind == "high":
                if candles[j].high > sp.price * (1.0 + equal_tolerance_pct) or candles[j].close > sp.price:
                    swept = True
                    break
            else:
                if candles[j].low < sp.price * (1.0 - equal_tolerance_pct) or candles[j].close < sp.price:
                    swept = True
                    break
        if not swept:
            if sp.kind == "high" and sp.price >= last_price * 0.995:
                raw_bsl.append(sp)
            elif sp.kind == "low" and sp.price <= last_price * 1.005:
                raw_ssl.append(sp)

    def _cluster_levels(
        points: list[SwingPoint],
        kind: Literal["BSL", "SSL"],
    ) -> list[LiquidityLevel]:
        clusters: list[list[SwingPoint]] = []
        for pt in points:
            matched = False
            for grp in clusters:
                ref = grp[-1].price
                if ref > 0 and abs(pt.price - ref) / ref <= equal_tolerance_pct:
                    grp.append(pt)
                    matched = True
                    break
            if not matched:
                clusters.append([pt])

        levels: list[LiquidityLevel] = []
        for grp in clusters:
            px = max(p.price for p in grp) if kind == "BSL" else min(p.price for p in grp)
            dist = ((px - last_price) / last_price) * 100.0 if last_price > 0 else None
            levels.append(
                LiquidityLevel(
                    kind=kind,
                    price=px,
                    first_index=grp[0].index,
                    last_index=grp[-1].index,
                    timestamp=grp[-1].timestamp,
                    touches=len(grp),
                    is_equal=len(grp) >= 2,
                    swept=False,
                    dist_pct=round(dist, 2) if dist is not None else None,
                )
            )
        return levels

    bsl_levels = _cluster_levels(raw_bsl, "BSL")
    ssl_levels = _cluster_levels(raw_ssl, "SSL")

    # Sort nearest first
    bsl_levels.sort(key=lambda lv: abs(lv.dist_pct) if lv.dist_pct is not None else 9999.0)
    ssl_levels.sort(key=lambda lv: abs(lv.dist_pct) if lv.dist_pct is not None else 9999.0)

    # 2. Detect recent liquidity sweep (wick through a prior un-swept swing closing back inside)
    recent_sweep: Optional[LiquiditySweep] = None
    start_idx = max(1, n - max(1, sweep_lookback))
    for i in range(n - 1, start_idx - 1, -1):
        bar = candles[i]
        # Check prior swing lows for bullish SSL sweep
        prior_lows = [sp for sp in swings if sp.kind == "low" and sp.index < i - 1]
        for sp in reversed(prior_lows[-10:]):
            # Ensure sp wasn't already broken before bar i
            already_broken = any(candles[j].low < sp.price for j in range(sp.index + 1, i))
            if not already_broken and bar.low < sp.price and bar.close > sp.price:
                recent_sweep = LiquiditySweep(
                    kind="SSL",
                    level=sp.price,
                    sweep_index=i,
                    sweep_timestamp=bar.timestamp,
                    bars_ago=(n - 1) - i,
                    direction_hint="Bullish",
                )
                break
        if recent_sweep is not None:
            break

        # Check prior swing highs for bearish BSL sweep
        prior_highs = [sp for sp in swings if sp.kind == "high" and sp.index < i - 1]
        for sp in reversed(prior_highs[-10:]):
            already_broken = any(candles[j].high > sp.price for j in range(sp.index + 1, i))
            if not already_broken and bar.high > sp.price and bar.close < sp.price:
                recent_sweep = LiquiditySweep(
                    kind="BSL",
                    level=sp.price,
                    sweep_index=i,
                    sweep_timestamp=bar.timestamp,
                    bars_ago=(n - 1) - i,
                    direction_hint="Bearish",
                )
                break
        if recent_sweep is not None:
            break

    return bsl_levels[:4] + ssl_levels[:4], recent_sweep


def _score_confluences(
    analysis: SMCAnalysis,
    quote: Optional[MarketQuote],
    timeframe: str,
) -> None:
    """Populate confluence_score, confluence_bias, and human-readable confluences list."""
    bull_pts = 0
    bear_pts = 0
    tags: list[str] = []

    # 1. Structure break (BOS / CHoCH)
    lb = analysis.last_break
    if lb is not None and lb.bars_ago <= 8:
        pts = 3 if lb.kind == "CHoCH" else 2
        if lb.bars_ago <= 3:
            pts += 1
        dir_es = "Alcista" if lb.direction == "Bullish" else "Bajista"
        tags.append(f"{lb.kind} {dir_es} ({lb.bars_ago}v)")
        if lb.direction == "Bullish":
            bull_pts += pts
        else:
            bear_pts += pts
    elif analysis.structure_bias == "Alcista":
        bull_pts += 1
    elif analysis.structure_bias == "Bajista":
        bear_pts += 1

    # 2. Liquidity sweep
    sw = analysis.recent_sweep
    if sw is not None and sw.bars_ago <= 8:
        if sw.kind == "SSL":
            bull_pts += 2
            tags.append(f"Sweep SSL ({sw.bars_ago}v)")
        else:
            bear_pts += 2
            tags.append(f"Sweep BSL ({sw.bars_ago}v)")

    # 3. Fair Value Gap proximity / entry
    if analysis.price_in_fvg == "Bullish":
        bull_pts += 2
        tags.append("En FVG Alcista")
    elif analysis.price_in_fvg == "Bearish":
        bear_pts += 2
        tags.append("En FVG Bajista")
    else:
        if analysis.dist_to_bull_fvg_pct is not None and 0.0 <= analysis.dist_to_bull_fvg_pct <= 2.5:
            bull_pts += 1
            tags.append(f"Cerca FVG Alc. ({analysis.dist_to_bull_fvg_pct:.1f}%)")
        if analysis.dist_to_bear_fvg_pct is not None and 0.0 <= analysis.dist_to_bear_fvg_pct <= 2.5:
            bear_pts += 1
            tags.append(f"Cerca FVG Baj. ({analysis.dist_to_bear_fvg_pct:.1f}%)")

    # 4. Equal Highs / Equal Lows liquidity magnets
    if analysis.nearest_bsl and analysis.nearest_bsl.is_equal:
        tags.append(f"EQH {analysis.nearest_bsl.dist_pct:+.1f}%" if analysis.nearest_bsl.dist_pct is not None else "EQH")
        bull_pts += 1
    if analysis.nearest_ssl and analysis.nearest_ssl.is_equal:
        tags.append(f"EQL {analysis.nearest_ssl.dist_pct:+.1f}%" if analysis.nearest_ssl.dist_pct is not None else "EQL")
        bear_pts += 1

    # 5. Technical indicator confluences from MarketQuote (RSI, EMAs, RVOL, Drawdown 52W)
    if quote is not None:
        rsi = quote.get_rsi(timeframe)
        if rsi is not None:
            if rsi <= 32.0:
                bull_pts += 2
                tags.append(f"RSI {timeframe} {rsi:.0f} (OS)")
            elif rsi >= 68.0:
                bear_pts += 2
                tags.append(f"RSI {timeframe} {rsi:.0f} (OB)")

        ema_lbl = quote.get_ema_trend_label(timeframe)
        if ema_lbl.startswith("Alcista"):
            bull_pts += 1
            tags.append(f"EMAs {timeframe} Alc.")
        elif ema_lbl.startswith("Bajista"):
            bear_pts += 1
            tags.append(f"EMAs {timeframe} Baj.")

        d200 = quote.get_ema_distance_pct(200, timeframe)
        if d200 is not None and -2.5 <= d200 <= 2.5:
            tags.append(f"Test EMA200 ({d200:+.1f}%)")
            if bull_pts >= bear_pts:
                bull_pts += 1
            else:
                bear_pts += 1

        if quote.rvol is not None and quote.rvol >= 1.5:
            tags.append(f"RVOL {quote.rvol:.1f}x")
            if bull_pts > bear_pts:
                bull_pts += 1
            elif bear_pts > bull_pts:
                bear_pts += 1

        if quote.drawdown_52w_pct is not None and quote.drawdown_52w_pct <= -25.0:
            tags.append(f"DD52W {quote.drawdown_52w_pct:.0f}%")

    analysis.confluences = tags
    if bull_pts == 0 and bear_pts == 0:
        analysis.confluence_score = 0
        analysis.confluence_bias = "Neutral"
    elif bull_pts >= bear_pts + 2:
        analysis.confluence_score = bull_pts
        analysis.confluence_bias = "Alcista"
    elif bear_pts >= bull_pts + 2:
        analysis.confluence_score = bear_pts
        analysis.confluence_bias = "Bajista"
    elif bull_pts > 0 and bear_pts > 0:
        analysis.confluence_score = max(bull_pts, bear_pts)
        analysis.confluence_bias = "Mixta"
    elif bull_pts > 0:
        analysis.confluence_score = bull_pts
        analysis.confluence_bias = "Alcista"
    else:
        analysis.confluence_score = bear_pts
        analysis.confluence_bias = "Bajista"


def analyze_smc(
    symbol: str,
    candles: list[OHLCVCandle],
    timeframe: str = "1D",
    swing_length: int = 3,
    min_fvg_pct: float = 0.001,
    equal_tolerance_pct: float = 0.0035,
    sweep_lookback: int = 10,
    quote: Optional[MarketQuote] = None,
) -> SMCAnalysis:
    """Run full Smart Money Concepts analysis on a chronological OHLCV series."""
    tf = timeframe.strip().upper()
    sym = symbol.strip().upper()
    if not candles:
        return SMCAnalysis(symbol=sym, timeframe=tf, candles_count=0, swing_length=swing_length)

    ordered = sorted(candles, key=lambda c: c.timestamp)
    last_bar = ordered[-1]
    last_price = quote.price if (quote and quote.price is not None and quote.price > 0) else last_bar.close

    swings = detect_swings(ordered, swing_length=swing_length)
    breaks, bias = detect_structure_breaks(ordered, swings, swing_length=swing_length)
    active_fvgs = detect_fvgs(ordered, min_gap_pct=min_fvg_pct)
    liq_levels, recent_sweep = detect_liquidity_and_sweeps(
        ordered,
        swings,
        equal_tolerance_pct=equal_tolerance_pct,
        sweep_lookback=sweep_lookback,
    )

    # Nearest active FVGs & whether price is currently inside an active FVG
    price_in_fvg: Optional[Literal["Bullish", "Bearish"]] = None
    nearest_bull_fvg: Optional[FairValueGap] = None
    dist_bull: Optional[float] = None
    nearest_bear_fvg: Optional[FairValueGap] = None
    dist_bear: Optional[float] = None

    for fvg in active_fvgs:
        if fvg.bottom <= last_price <= fvg.top:
            price_in_fvg = fvg.direction
            if fvg.direction == "Bullish":
                nearest_bull_fvg = fvg
                dist_bull = 0.0
            else:
                nearest_bear_fvg = fvg
                dist_bear = 0.0
        elif fvg.direction == "Bullish" and fvg.top < last_price:
            d = ((last_price - fvg.top) / last_price) * 100.0
            if dist_bull is None or d < dist_bull:
                dist_bull = round(d, 2)
                nearest_bull_fvg = fvg
        elif fvg.direction == "Bearish" and fvg.bottom > last_price:
            d = ((fvg.bottom - last_price) / last_price) * 100.0
            if dist_bear is None or d < dist_bear:
                dist_bear = round(d, 2)
                nearest_bear_fvg = fvg

    bsl_list = [lv for lv in liq_levels if lv.kind == "BSL"]
    ssl_list = [lv for lv in liq_levels if lv.kind == "SSL"]

    seq_labels = [s.label for s in swings[-4:]]
    analysis = SMCAnalysis(
        symbol=sym,
        timeframe=tf,
        candles_count=len(ordered),
        last_price=last_price,
        last_timestamp=last_bar.timestamp,
        swing_length=swing_length,
        structure_bias=bias,
        swings=swings,
        last_swing_label=swings[-1].label if swings else "—",
        recent_swing_sequence=" → ".join(seq_labels) if seq_labels else "—",
        breaks=breaks,
        last_break=breaks[-1] if breaks else None,
        active_fvgs=active_fvgs,
        price_in_fvg=price_in_fvg,
        nearest_bull_fvg=nearest_bull_fvg,
        dist_to_bull_fvg_pct=dist_bull,
        nearest_bear_fvg=nearest_bear_fvg,
        dist_to_bear_fvg_pct=dist_bear,
        liquidity_levels=liq_levels,
        nearest_bsl=bsl_list[0] if bsl_list else None,
        nearest_ssl=ssl_list[0] if ssl_list else None,
        has_eqh=any(lv.is_equal for lv in bsl_list),
        has_eql=any(lv.is_equal for lv in ssl_list),
        recent_sweep=recent_sweep,
    )
    _score_confluences(analysis, quote=quote, timeframe=tf)
    return analysis


def compute_smc_summary(analyses: list[SMCAnalysis]) -> dict:
    """Compute top-level KPI metrics for the Smart Money Concepts workspace."""
    total = len(analyses)
    recent_choch = sum(1 for a in analyses if a.last_break and a.last_break.kind == "CHoCH" and a.last_break.bars_ago <= 5)
    recent_bos = sum(1 for a in analyses if a.last_break and a.last_break.kind == "BOS" and a.last_break.bars_ago <= 5)
    in_or_near_fvg = sum(
        1
        for a in analyses
        if a.price_in_fvg is not None
        or (a.dist_to_bull_fvg_pct is not None and a.dist_to_bull_fvg_pct <= 2.0)
        or (a.dist_to_bear_fvg_pct is not None and a.dist_to_bear_fvg_pct <= 2.0)
    )
    recent_sweeps = sum(1 for a in analyses if a.recent_sweep is not None and a.recent_sweep.bars_ago <= 5)
    high_confluence = sum(1 for a in analyses if a.confluence_score >= 4)
    bullish_struct = sum(1 for a in analyses if a.structure_bias == "Alcista")
    bearish_struct = sum(1 for a in analyses if a.structure_bias == "Bajista")

    return {
        "total": total,
        "recent_choch": recent_choch,
        "recent_bos": recent_bos,
        "in_or_near_fvg": in_or_near_fvg,
        "recent_sweeps": recent_sweeps,
        "high_confluence": high_confluence,
        "bullish_struct": bullish_struct,
        "bearish_struct": bearish_struct,
    }


def smc_analyses_to_dataframe(
    analyses: list[SMCAnalysis],
    quotes: dict[str, MarketQuote],
    asset_meta: dict[str, dict[str, str]],
    timeframe: str = "1D",
) -> pd.DataFrame:
    """Convert SMCAnalysis list into a scannable pandas DataFrame with technical confluences."""
    rows: list[dict] = []
    for a in analyses:
        q = quotes.get(a.symbol)
        meta = asset_meta.get(a.symbol, {})
        lb = a.last_break
        if lb is not None:
            dir_es = "Alcista" if lb.direction == "Bullish" else "Bajista"
            event_str = f"{lb.kind} {dir_es}"
            bars_ago = lb.bars_ago
        else:
            event_str = "—"
            bars_ago = None

        if a.price_in_fvg == "Bullish":
            fvg_str = "Dentro FVG Alc."
        elif a.price_in_fvg == "Bearish":
            fvg_str = "Dentro FVG Baj."
        elif a.dist_to_bull_fvg_pct is not None and (
            a.dist_to_bear_fvg_pct is None or a.dist_to_bull_fvg_pct <= a.dist_to_bear_fvg_pct
        ):
            fvg_str = f"FVG Alc. (-{a.dist_to_bull_fvg_pct:.1f}%)"
        elif a.dist_to_bear_fvg_pct is not None:
            fvg_str = f"FVG Baj. (+{a.dist_to_bear_fvg_pct:.1f}%)"
        else:
            fvg_str = "—"

        if a.nearest_bsl and a.nearest_bsl.dist_pct is not None:
            eq_tag = " [EQH]" if a.nearest_bsl.is_equal else ""
            bsl_str = f"{a.nearest_bsl.price:,.2f} ({a.nearest_bsl.dist_pct:+.1f}%){eq_tag}"
        else:
            bsl_str = "—"

        if a.nearest_ssl and a.nearest_ssl.dist_pct is not None:
            eq_tag = " [EQL]" if a.nearest_ssl.is_equal else ""
            ssl_str = f"{a.nearest_ssl.price:,.2f} ({a.nearest_ssl.dist_pct:+.1f}%){eq_tag}"
        else:
            ssl_str = "—"

        if a.recent_sweep is not None:
            sweep_str = f"Sweep {a.recent_sweep.kind} ({a.recent_sweep.bars_ago}v)"
        else:
            sweep_str = "—"

        rsi_val = q.get_rsi(timeframe) if q else None
        d200 = q.get_ema_distance_pct(200, timeframe) if q else None

        rows.append(
            {
                "Ticker": a.symbol,
                "Tipo": meta.get("type", "Acción"),
                "Nombre": meta.get("name", a.symbol),
                "Sector / Cat.": meta.get("sector", "—"),
                "Precio": a.last_price,
                "Moneda": q.currency if (q and q.currency) else "—",
                "1D %": q.change_pct if q else None,
                "Estructura": a.structure_bias,
                "Secuencia Swings": a.recent_swing_sequence,
                "Evento SMC": event_str,
                "Hace (v)": bars_ago,
                "FVG Activo": fvg_str,
                "BSL Cercano": bsl_str,
                "SSL Cercano": ssl_str,
                "Sweep": sweep_str,
                f"RSI ({timeframe})": round(rsi_val, 1) if rsi_val is not None else None,
                f"Δ EMA200 ({timeframe})": d200,
                "Sesgo Conf.": a.confluence_bias,
                "Score": a.confluence_score,
                "Confluencias": " · ".join(a.confluences) if a.confluences else "—",
            }
        )

    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.sort_values(
            by=["Score", "Hace (v)"],
            ascending=[False, True],
            na_position="last",
        ).reset_index(drop=True)
    return df


def export_smc_to_csv(df: pd.DataFrame) -> str:
    """Export the filtered SMC DataFrame to UTF-8 CSV."""
    if df.empty:
        return ""
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    return buf.getvalue()


def export_smc_to_markdown(
    df: pd.DataFrame,
    timeframe: str = "1D",
    last_updated: Optional[str] = None,
) -> str:
    """Export filtered SMC scan results as community-ready Markdown."""
    lines = [f"## Smart Money Concepts (SMC) — Temporalidad `{timeframe}`", ""]
    meta = [f"**Activos:** {len(df)}"]
    if last_updated:
        meta.append(f"**Velas actualizadas:** `{last_updated}`")
    lines.append(" | ".join(meta))
    lines.append("")
    if df.empty:
        lines.append("_Sin resultados SMC con los filtros actuales._")
        return "\n".join(lines) + "\n"

    cols = [
        "Ticker",
        "Tipo",
        "Estructura",
        "Evento SMC",
        "Hace (v)",
        "FVG Activo",
        "Sweep",
        "Score",
        "Confluencias",
    ]
    present = [c for c in cols if c in df.columns]
    lines.append("| " + " | ".join(present) + " |")
    lines.append("| " + " | ".join(["---"] * len(present)) + " |")
    for _, row in df.iterrows():
        cells = []
        for c in present:
            val = row[c]
            if pd.isna(val):
                cells.append("—")
            elif c == "Ticker":
                cells.append(f"**{val}**")
            elif c == "Hace (v)":
                cells.append(f"{int(val)}v")
            else:
                cells.append(str(val))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def format_candle_time(ts: int, timeframe: str) -> str:
    """Format a UTC epoch timestamp cleanly for candlestick x-axis labels."""
    dt = datetime.fromtimestamp(int(ts), tz=timezone.utc)
    if timeframe.upper() in ("1H", "4H"):
        return dt.strftime("%m-%d %H:%M")
    return dt.strftime("%Y-%m-%d")

"""Multi-pillar trade confluence scanner combining RSI, EMAs, Smart Money Concepts (SMC), and RVOL.

Strictly decoupled from UI libraries. Produces objective directional confluence summaries
(LONG / SHORT) ranked by confluence strength without generating price targets or TPs/SLs.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

from core.models import MarketQuote, OHLCVCandle, ScreenerETFResult, ScreenerStockResult
from core.smc import SMCAnalysis, analyze_smc


class TradeSetup(BaseModel):
    """Ranked directional confluence card combining RSI, EMAs, SMC, and volume signals."""

    symbol: str
    asset_type: Literal["Acción", "ETF"] = "Acción"
    name: str
    sector: str
    sub_segment: Optional[str] = None
    timeframe: str = "1D"

    price: Optional[float] = None
    currency: str = "USD"
    change_pct: Optional[float] = None
    rvol: Optional[float] = None

    # Key snapshot readings for quick card scanning
    rsi_active: Optional[float] = None
    rsi_1h: Optional[float] = None
    rsi_4h: Optional[float] = None
    rsi_1d: Optional[float] = None
    rsi_1w: Optional[float] = None
    dist_ema20_pct: Optional[float] = None
    dist_ema50_pct: Optional[float] = None
    dist_ema200_pct: Optional[float] = None
    ema_structure: str = "N/D"
    smc_structure: str = "Sin velas"
    smc_event: Optional[str] = None

    # Directional confluence scoring
    direction: Literal["LONG", "SHORT"]
    long_score: int = 0
    short_score: int = 0
    score: int = 0
    confluence_count: int = 0
    pillars_aligned: int = 0  # 0..3 across (RSI, EMAs, SMC)
    has_smc_data: bool = False
    strength_tier: Literal["A+", "A", "B"] = "B"

    # Grouped confluence badges for Bento Grid rendering
    smc_signals: list[str] = Field(default_factory=list)
    ema_signals: list[str] = Field(default_factory=list)
    rsi_signals: list[str] = Field(default_factory=list)
    vol_signals: list[str] = Field(default_factory=list)


def _evaluate_asset_confluences(
    symbol: str,
    asset_type: Literal["Acción", "ETF"],
    name: str,
    sector: str,
    sub_segment: Optional[str],
    quote: Optional[MarketQuote],
    smc: Optional[SMCAnalysis],
    timeframe: str,
    min_score: int = 2,
) -> Optional[TradeSetup]:
    """Evaluate all objective LONG and SHORT confluences across RSI, EMAs, SMC, and RVOL."""
    tf = timeframe.strip().upper()

    long_pts = 0
    short_pts = 0
    l_rsi: list[str] = []
    s_rsi: list[str] = []
    l_ema: list[str] = []
    s_ema: list[str] = []
    l_smc: list[str] = []
    s_smc: list[str] = []
    vol_tags: list[str] = []

    # ── Pilar 1: RSI (Multi-TF) ──────────────────────────────────────────────
    rsi_active = quote.get_rsi(tf) if quote else None
    if quote is not None:
        if rsi_active is not None:
            if rsi_active <= 30.0:
                long_pts += 2
                l_rsi.append(f"RSI {tf} {rsi_active:.1f} (Sobreventa)")
            elif rsi_active <= 38.0:
                long_pts += 1
                l_rsi.append(f"RSI {tf} {rsi_active:.1f} (Zona baja)")
            elif rsi_active >= 70.0:
                short_pts += 2
                s_rsi.append(f"RSI {tf} {rsi_active:.1f} (Sobrecompra)")
            elif rsi_active >= 62.0:
                short_pts += 1
                s_rsi.append(f"RSI {tf} {rsi_active:.1f} (Zona alta)")

        tf_rsis = [
            (lbl, val)
            for lbl, val in (
                ("1H", quote.rsi_1h),
                ("4H", quote.rsi_4h),
                ("1D", quote.rsi_1d),
                ("1W", quote.rsi_1w),
            )
            if val is not None
        ]
        os_tfs = [lbl for lbl, v in tf_rsis if v <= 30.0]
        ob_tfs = [lbl for lbl, v in tf_rsis if v >= 70.0]
        if len(os_tfs) >= 2:
            long_pts += 2
            l_rsi.append(f"Multi-TF OS ({'/'.join(os_tfs)})")
        if len(ob_tfs) >= 2:
            short_pts += 2
            s_rsi.append(f"Multi-TF OB ({'/'.join(ob_tfs)})")

    # ── Pilar 2: EMAs (20 / 50 / 200 en temporalidad activa) ─────────────────
    d20 = quote.get_ema_distance_pct(20, tf) if quote else None
    d50 = quote.get_ema_distance_pct(50, tf) if quote else None
    d200 = quote.get_ema_distance_pct(200, tf) if quote else None
    ema_struct = quote.get_ema_trend_label(tf) if quote else "N/D"

    if quote is not None:
        if ema_struct.startswith("Alcista"):
            long_pts += 2
            l_ema.append(f"EMAs {tf} 20>50>200")
        elif ema_struct.startswith("Bajista"):
            short_pts += 2
            s_ema.append(f"EMAs {tf} 20<50<200")

        if d200 is not None:
            if 0.0 <= d200 <= 2.5:
                long_pts += 2
                l_ema.append(f"Soporte EMA200 ({d200:+.1f}%)")
            elif -2.5 <= d200 < 0.0:
                short_pts += 2
                s_ema.append(f"Rechazo EMA200 ({d200:+.1f}%)")
            elif d200 > 2.5 and not ema_struct.startswith("Alcista"):
                long_pts += 1
                l_ema.append(f"Sobre EMA200 ({d200:+.1f}%)")
            elif d200 < -2.5 and not ema_struct.startswith("Bajista"):
                short_pts += 1
                s_ema.append(f"Bajo EMA200 ({d200:+.1f}%)")

        if d50 is not None:
            if 0.0 <= d50 <= 2.0:
                long_pts += 1
                l_ema.append(f"Pullback EMA50 ({d50:+.1f}%)")
            elif -2.0 <= d50 < 0.0:
                short_pts += 1
                s_ema.append(f"Test EMA50 ({d50:+.1f}%)")
        elif d20 is not None:
            if 0.0 <= d20 <= 1.5:
                long_pts += 1
                l_ema.append(f"Apoyo EMA20 ({d20:+.1f}%)")
            elif -1.5 <= d20 < 0.0:
                short_pts += 1
                s_ema.append(f"Techo EMA20 ({d20:+.1f}%)")

    # ── Pilar 3: Smart Money Concepts (SMC) ──────────────────────────────────
    has_smc = smc is not None and smc.candles_count > 0
    smc_event_str: Optional[str] = None
    if smc is not None and has_smc:
        lb = smc.last_break
        if lb is not None:
            dir_es = "Alcista" if lb.direction == "Bullish" else "Bajista"
            smc_event_str = f"{lb.kind} {dir_es} ({lb.bars_ago}v)"
            if lb.bars_ago <= 8:
                pts = 3 if lb.kind == "CHoCH" else 2
                if lb.bars_ago <= 3:
                    pts += 1
                if lb.direction == "Bullish":
                    long_pts += pts
                    l_smc.append(smc_event_str)
                else:
                    short_pts += pts
                    s_smc.append(smc_event_str)

        if smc.structure_bias == "Alcista":
            long_pts += 1
            l_smc.append(f"Estructura Alcista ({smc.last_swing_label})")
        elif smc.structure_bias == "Bajista":
            short_pts += 1
            s_smc.append(f"Estructura Bajista ({smc.last_swing_label})")

        sw = smc.recent_sweep
        if sw is not None and sw.bars_ago <= 8:
            if sw.kind == "SSL":
                long_pts += 2
                l_smc.append(f"Sweep SSL ({sw.bars_ago}v)")
            else:
                short_pts += 2
                s_smc.append(f"Sweep BSL ({sw.bars_ago}v)")

        if smc.price_in_fvg == "Bullish":
            long_pts += 2
            l_smc.append("En FVG Alcista")
        elif smc.dist_to_bull_fvg_pct is not None and 0.0 <= smc.dist_to_bull_fvg_pct <= 2.5:
            long_pts += 1
            l_smc.append(f"Cerca FVG Alc. ({smc.dist_to_bull_fvg_pct:.1f}%)")

        if smc.price_in_fvg == "Bearish":
            short_pts += 2
            s_smc.append("En FVG Bajista")
        elif smc.dist_to_bear_fvg_pct is not None and 0.0 <= smc.dist_to_bear_fvg_pct <= 2.5:
            short_pts += 1
            s_smc.append(f"Cerca FVG Baj. ({smc.dist_to_bear_fvg_pct:.1f}%)")

        if smc.nearest_bsl and smc.nearest_bsl.is_equal:
            long_pts += 1
            dist_s = f" {smc.nearest_bsl.dist_pct:+.1f}%" if smc.nearest_bsl.dist_pct is not None else ""
            l_smc.append(f"Imán EQH{dist_s}")
        if smc.nearest_ssl and smc.nearest_ssl.is_equal:
            short_pts += 1
            dist_s = f" {smc.nearest_ssl.dist_pct:+.1f}%" if smc.nearest_ssl.dist_pct is not None else ""
            s_smc.append(f"Imán EQL{dist_s}")

    # Decide dominant side (skip exact ties or weak setups below min_score)
    if long_pts == short_pts:
        # Tie-breaker: intraday momentum if non-zero, otherwise require clear directional edge
        chg = quote.change_pct if (quote and quote.change_pct is not None) else 0.0
        if long_pts < min_score or chg == 0.0:
            return None
        direction: Literal["LONG", "SHORT"] = "LONG" if chg > 0 else "SHORT"
    elif long_pts > short_pts:
        direction = "LONG"
    else:
        direction = "SHORT"

    dom_score = long_pts if direction == "LONG" else short_pts
    dom_rsi = l_rsi if direction == "LONG" else s_rsi
    dom_ema = l_ema if direction == "LONG" else s_ema
    dom_smc = l_smc if direction == "LONG" else s_smc

    # Volume confirmation (RVOL >= 1.5 adds +1 confirmation to the dominant setup)
    if quote is not None and quote.rvol is not None and quote.rvol >= 1.5:
        dom_score += 1
        vol_tags.append(f"RVOL {quote.rvol:.2f}x")
        if direction == "LONG":
            long_pts += 1
        else:
            short_pts += 1

    if dom_score < min_score:
        return None

    pillars = int(bool(dom_rsi)) + int(bool(dom_ema)) + int(bool(dom_smc))
    conf_count = len(dom_rsi) + len(dom_ema) + len(dom_smc) + len(vol_tags)

    if dom_score >= 7 or (pillars == 3 and dom_score >= 5):
        tier: Literal["A+", "A", "B"] = "A+"
    elif dom_score >= 4 or pillars >= 2:
        tier = "A"
    else:
        tier = "B"

    price = quote.price if (quote and quote.price is not None) else (smc.last_price if smc else None)
    currency = (quote.currency if (quote and quote.currency) else "USD").upper()

    return TradeSetup(
        symbol=symbol,
        asset_type=asset_type,
        name=name,
        sector=sector,
        sub_segment=sub_segment,
        timeframe=tf,
        price=price,
        currency=currency,
        change_pct=quote.change_pct if quote else None,
        rvol=quote.rvol if quote else None,
        rsi_active=round(rsi_active, 1) if rsi_active is not None else None,
        rsi_1h=round(quote.rsi_1h, 1) if (quote and quote.rsi_1h is not None) else None,
        rsi_4h=round(quote.rsi_4h, 1) if (quote and quote.rsi_4h is not None) else None,
        rsi_1d=round(quote.rsi_1d, 1) if (quote and quote.rsi_1d is not None) else None,
        rsi_1w=round(quote.rsi_1w, 1) if (quote and quote.rsi_1w is not None) else None,
        dist_ema20_pct=d20,
        dist_ema50_pct=d50,
        dist_ema200_pct=d200,
        ema_structure=ema_struct,
        smc_structure=smc.structure_bias if has_smc else "Sin velas",
        smc_event=smc_event_str,
        direction=direction,
        long_score=long_pts,
        short_score=short_pts,
        score=dom_score,
        confluence_count=conf_count,
        pillars_aligned=pillars,
        has_smc_data=has_smc,
        strength_tier=tier,
        smc_signals=dom_smc,
        ema_signals=dom_ema,
        rsi_signals=dom_rsi,
        vol_signals=vol_tags,
    )


def scan_trade_setups(
    stock_results: list[ScreenerStockResult],
    etf_results: Optional[list[ScreenerETFResult]] = None,
    quotes: Optional[dict[str, MarketQuote]] = None,
    ohlcv_map: Optional[dict[str, list[OHLCVCandle]]] = None,
    timeframe: str = "1D",
    swing_length: int = 3,
    min_score: int = 2,
    direction_filter: Literal["Todas", "LONG", "SHORT"] = "Todas",
    include_stocks: bool = True,
    include_etfs: bool = False,
) -> list[TradeSetup]:
    """Scan assets across RSI, EMAs, SMC, and RVOL and return setups ranked by confluence."""
    tf = timeframe.strip().upper()
    q_map = quotes or {}
    bars_map = ohlcv_map or {}
    setups: list[TradeSetup] = []
    seen: set[str] = set()

    def _run_one(
        sym: str,
        atype: Literal["Acción", "ETF"],
        name: str,
        sector: str,
        sub_seg: Optional[str],
        q: Optional[MarketQuote],
    ) -> None:
        if sym in seen:
            return
        seen.add(sym)
        bars = bars_map.get(sym)
        smc_res: Optional[SMCAnalysis] = None
        if bars and len(bars) >= (2 * swing_length + 3):
            smc_res = analyze_smc(
                symbol=sym,
                candles=bars,
                timeframe=tf,
                swing_length=swing_length,
                quote=q,
            )
        setup = _evaluate_asset_confluences(
            symbol=sym,
            asset_type=atype,
            name=name,
            sector=sector,
            sub_segment=sub_seg,
            quote=q,
            smc=smc_res,
            timeframe=tf,
            min_score=min_score,
        )
        if setup is None:
            return
        if direction_filter != "Todas" and setup.direction != direction_filter:
            return
        setups.append(setup)

    if include_stocks:
        for item in stock_results:
            sym = item.entry.ticker
            _run_one(
                sym=sym,
                atype="Acción",
                name=item.entry.name,
                sector=item.entry.sector,
                sub_seg=item.entry.sub_segment,
                q=item.quote or q_map.get(sym),
            )

    if include_etfs and etf_results:
        for item in etf_results:
            sym = item.entry.symbol
            ref = f"{item.entry.direction} {item.entry.leverage}"
            if item.entry.underlying:
                ref += f" · {item.entry.underlying}"
            _run_one(
                sym=sym,
                atype="ETF",
                name=item.entry.name or sym,
                sector=item.entry.category,
                sub_seg=ref,
                q=item.quote or q_map.get(sym),
            )

    # Rank highest confluence first: score -> pillars aligned -> confluence count -> RVOL
    setups.sort(
        key=lambda s: (
            s.score,
            s.pillars_aligned,
            s.confluence_count,
            s.rvol if s.rvol is not None else 0.0,
        ),
        reverse=True,
    )
    return setups


def compute_trades_summary(setups: list[TradeSetup]) -> dict:
    """Compute top-level KPI summary stats for the Trades Bento Grid view."""
    longs = [s for s in setups if s.direction == "LONG"]
    shorts = [s for s in setups if s.direction == "SHORT"]
    tier_aplus = sum(1 for s in setups if s.strength_tier == "A+")
    triple_pillar = sum(1 for s in setups if s.pillars_aligned == 3)
    with_smc = sum(1 for s in setups if s.has_smc_data)

    return {
        "total": len(setups),
        "longs": len(longs),
        "shorts": len(shorts),
        "tier_aplus": tier_aplus,
        "triple_pillar": triple_pillar,
        "with_smc": with_smc,
        "top_long": (longs[0].symbol, longs[0].score, longs[0].confluence_count) if longs else None,
        "top_short": (shorts[0].symbol, shorts[0].score, shorts[0].confluence_count) if shorts else None,
    }

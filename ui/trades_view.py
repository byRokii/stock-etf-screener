"""Bento Grid 'Trades' workspace highlighting top LONG & SHORT multi-indicator confluences.

Combines RSI, EMAs, Smart Money Concepts (SMC), and RVOL into scannable Bento cards
without price targets, TPs, or SLs.
"""

from __future__ import annotations

import html
from typing import Optional

import streamlit as st

from core.cache import MarketCache
from core.fetcher import MarketDataService
from core.models import MarketQuote, ScreenerETFResult, ScreenerStockResult
from core.trades import TradeSetup, compute_trades_summary, scan_trade_setups

_CURRENCY_SYMBOLS = {
    "USD": "$",
    "KRW": "₩",
    "CNY": "¥",
    "RMB": "¥",
    "TWD": "NT$",
    "HKD": "HK$",
    "EUR": "€",
    "GBP": "£",
    "JPY": "¥",
}

_BENTO_CSS = """<style>
.trades-bento-grid {
  display: grid;
  grid-template-columns: repeat(12, minmax(0, 1fr));
  gap: 14px;
  margin-top: 8px;
}
.bento-card {
  grid-column: span 4;
  background: linear-gradient(155deg, #131926 0%, #0D1320 100%);
  border: 1px solid #1E293B;
  border-radius: 14px;
  padding: 15px 16px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 11px;
  transition: transform 0.16s ease, border-color 0.16s ease, box-shadow 0.16s ease;
  position: relative;
  overflow: hidden;
}
.bento-card:hover {
  transform: translateY(-2px);
}
.bento-card.hero {
  grid-column: span 6;
  padding: 18px 20px;
}
.bento-card.long {
  border-top: 3px solid #00E676;
}
.bento-card.long:hover {
  border-color: rgba(0, 230, 118, 0.55);
  box-shadow: 0 8px 24px rgba(0, 230, 118, 0.08);
}
.bento-card.short {
  border-top: 3px solid #FF5252;
}
.bento-card.short:hover {
  border-color: rgba(255, 82, 82, 0.55);
  box-shadow: 0 8px 24px rgba(255, 82, 82, 0.08);
}
.bento-card.tier-aplus.long {
  box-shadow: inset 0 1px 0 rgba(0, 230, 118, 0.25), 0 0 0 1px rgba(0, 230, 118, 0.18);
}
.bento-card.tier-aplus.short {
  box-shadow: inset 0 1px 0 rgba(255, 82, 82, 0.25), 0 0 0 1px rgba(255, 82, 82, 0.18);
}
.bento-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 10px;
}
.bento-sym-wrap {
  min-width: 0;
}
.bento-sym-row {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}
.bento-sym {
  font-size: 1.25rem;
  font-weight: 800;
  color: #F8FAFC;
  letter-spacing: 0.01em;
  line-height: 1.1;
}
.bento-card.hero .bento-sym {
  font-size: 1.5rem;
}
.bento-name {
  font-size: 12px;
  color: #94A3B8;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  margin-top: 3px;
}
.bento-badges {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}
.dir-pill {
  font-size: 11px;
  font-weight: 800;
  padding: 3px 9px;
  border-radius: 999px;
  letter-spacing: 0.04em;
  white-space: nowrap;
}
.dir-pill.long {
  color: #00E676;
  background: rgba(0, 230, 118, 0.14);
  border: 1px solid rgba(0, 230, 118, 0.4);
}
.dir-pill.short {
  color: #FF5252;
  background: rgba(255, 82, 82, 0.15);
  border: 1px solid rgba(255, 82, 82, 0.4);
}
.tier-pill {
  font-size: 11px;
  font-weight: 800;
  padding: 3px 8px;
  border-radius: 7px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.tier-pill.aplus {
  color: #0B0F19;
  background: #FBBF24;
}
.tier-pill.a {
  color: #38BDF8;
  background: rgba(56, 189, 248, 0.14);
  border: 1px solid rgba(56, 189, 248, 0.35);
}
.tier-pill.b {
  color: #CBD5E1;
  background: #1E293B;
}
.type-chip {
  font-size: 10px;
  font-weight: 700;
  color: #94A3B8;
  background: #1E293B;
  padding: 2px 6px;
  border-radius: 5px;
}
.bento-price-strip {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 9px;
  background: rgba(15, 23, 42, 0.72);
  border: 1px solid rgba(30, 41, 59, 0.85);
}
.bento-px-main {
  display: flex;
  align-items: baseline;
  gap: 8px;
}
.bento-px {
  font-size: 1.08rem;
  font-weight: 700;
  color: #F8FAFC;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.bento-chg {
  font-size: 12px;
  font-weight: 700;
}
.bento-chg.up { color: #00E676; }
.bento-chg.dn { color: #FF5252; }
.bento-chg.flat { color: #94A3B8; }
.bento-mini-meta {
  font-size: 11px;
  color: #94A3B8;
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}
.bento-mini-meta strong {
  color: #E2E8F0;
}
.bento-hero-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}
.bento-subbox {
  background: rgba(15, 23, 42, 0.65);
  border: 1px solid #1E293B;
  border-radius: 8px;
  padding: 7px 9px;
}
.bento-subbox-lbl {
  font-size: 10px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: #64748B;
  margin-bottom: 3px;
}
.bento-subbox-val {
  font-size: 11.5px;
  font-weight: 600;
  color: #E2E8F0;
  line-height: 1.3;
}
.bento-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.conf-pill {
  font-size: 11px;
  font-weight: 600;
  padding: 3px 8px;
  border-radius: 999px;
  line-height: 1.25;
}
.conf-pill.smc {
  color: #D8B4FE;
  background: rgba(168, 85, 247, 0.14);
  border: 1px solid rgba(168, 85, 247, 0.35);
}
.conf-pill.ema {
  color: #7DD3FC;
  background: rgba(56, 189, 248, 0.13);
  border: 1px solid rgba(56, 189, 248, 0.35);
}
.conf-pill.rsi {
  color: #FDE68A;
  background: rgba(251, 191, 36, 0.13);
  border: 1px solid rgba(251, 191, 36, 0.35);
}
.conf-pill.vol {
  color: #CBD5E1;
  background: rgba(148, 163, 184, 0.14);
  border: 1px solid rgba(148, 163, 184, 0.3);
}
.bento-foot {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding-top: 4px;
  border-top: 1px solid rgba(30, 41, 59, 0.75);
}
.bento-foot-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 11px;
  color: #94A3B8;
}
.bento-foot-row strong {
  color: #F8FAFC;
}
.bento-bar-bg {
  width: 100%;
  height: 5px;
  border-radius: 999px;
  background: #1E293B;
  overflow: hidden;
}
.bento-bar-fill {
  height: 100%;
  border-radius: 999px;
}
.bento-bar-fill.long {
  background: linear-gradient(90deg, #00D4AA, #00E676);
}
.bento-bar-fill.short {
  background: linear-gradient(90deg, #FB7185, #FF5252);
}
@media (max-width: 1120px) {
  .bento-card { grid-column: span 6; }
  .bento-card.hero { grid-column: span 12; }
}
@media (max-width: 720px) {
  .bento-card, .bento-card.hero { grid-column: span 12; }
  .bento-hero-grid { grid-template-columns: 1fr; }
}
</style>"""


def _fmt_price(val: Optional[float], currency: str) -> str:
    if val is None:
        return "N/D"
    sym = _CURRENCY_SYMBOLS.get(currency.upper(), f"{currency.upper()} ")
    if currency.upper() in ("KRW", "JPY") and abs(val) >= 100:
        return f"{sym}{val:,.0f}"
    return f"{sym}{val:,.2f}"


def _fmt_pct(val: Optional[float], digits: int = 2) -> str:
    if val is None:
        return "N/D"
    return f"{val:+.{digits}f}%"


def _build_bento_card_html(setup: TradeSetup, is_hero: bool = False) -> str:
    """Build compact, escaped HTML for a single Bento Grid trade confluence card."""
    dir_cls = "long" if setup.direction == "LONG" else "short"
    dir_txt = "▲ LONG" if setup.direction == "LONG" else "▼ SHORT"
    tier_cls = "aplus" if setup.strength_tier == "A+" else ("a" if setup.strength_tier == "A" else "b")
    card_cls = f"bento-card {dir_cls}" + (" hero" if is_hero else "") + (" tier-aplus" if setup.strength_tier == "A+" else "")

    sym_e = html.escape(setup.symbol)
    name_e = html.escape(setup.name)
    sec_e = html.escape(setup.sector)
    px_str = html.escape(_fmt_price(setup.price, setup.currency))

    chg = setup.change_pct
    chg_cls = "up" if (chg is not None and chg > 0) else ("dn" if (chg is not None and chg < 0) else "flat")
    chg_str = html.escape(_fmt_pct(chg, 2))

    type_chip = f'<span class="type-chip">{html.escape(setup.asset_type)}</span>' if setup.asset_type == "ETF" else ""
    hero_tag = '<span class="type-chip" style="color:#FBBF24;background:rgba(251,191,36,0.12);">TOP</span>' if is_hero else ""

    # Quick indicator metrics strip
    rsi_txt = f"{setup.rsi_active:.1f}" if setup.rsi_active is not None else "N/D"
    ema200_txt = _fmt_pct(setup.dist_ema200_pct, 1)
    rvol_txt = f"{setup.rvol:.2f}x" if setup.rvol is not None else "N/D"

    hero_detail = ""
    if is_hero:
        rsi_multi = " · ".join(
            f"{lbl}:{val:.0f}"
            for lbl, val in (
                ("1H", setup.rsi_1h),
                ("4H", setup.rsi_4h),
                ("1D", setup.rsi_1d),
                ("1W", setup.rsi_1w),
            )
            if val is not None
        ) or "N/D"
        ema_multi = (
            f"20: {_fmt_pct(setup.dist_ema20_pct, 1)} · "
            f"50: {_fmt_pct(setup.dist_ema50_pct, 1)} · "
            f"200: {_fmt_pct(setup.dist_ema200_pct, 1)}"
        )
        smc_summary = (
            f"{setup.smc_structure}" + (f" · {setup.smc_event}" if setup.smc_event else "")
            if setup.has_smc_data
            else "Escanea velas SMC"
        )
        hero_detail = (
            f'<div class="bento-hero-grid">'
            f'<div class="bento-subbox"><div class="bento-subbox-lbl">RSI Multi-TF</div>'
            f'<div class="bento-subbox-val">{html.escape(rsi_multi)}</div></div>'
            f'<div class="bento-subbox"><div class="bento-subbox-lbl">EMAs ({html.escape(setup.timeframe)})</div>'
            f'<div class="bento-subbox-val">{html.escape(ema_multi)}</div></div>'
            f'<div class="bento-subbox"><div class="bento-subbox-lbl">SMC ({html.escape(setup.timeframe)})</div>'
            f'<div class="bento-subbox-val">{html.escape(smc_summary)}</div></div>'
            f"</div>"
        )

    # Pillar confluence pills
    pills: list[str] = []
    for sig in setup.smc_signals:
        pills.append(f'<span class="conf-pill smc">SMC · {html.escape(sig)}</span>')
    for sig in setup.ema_signals:
        pills.append(f'<span class="conf-pill ema">EMA · {html.escape(sig)}</span>')
    for sig in setup.rsi_signals:
        pills.append(f'<span class="conf-pill rsi">{html.escape(sig)}</span>')
    for sig in setup.vol_signals:
        pills.append(f'<span class="conf-pill vol">{html.escape(sig)}</span>')
    pills_html = "".join(pills)

    # Confluence progress bar (0..10 pts mapped to 20%..100%)
    bar_pct = min(100, max(18, int((setup.score / 10.0) * 100)))
    pillars_max = 3 if setup.has_smc_data else 2
    pillars_txt = f"{setup.pillars_aligned}/{pillars_max} pilares"

    return (
        f'<div class="{card_cls}">'
        f'<div class="bento-head">'
        f'<div class="bento-sym-wrap">'
        f'<div class="bento-sym-row"><span class="bento-sym">{sym_e}</span>{hero_tag}{type_chip}</div>'
        f'<div class="bento-name" title="{name_e} · {sec_e}">{name_e} · {sec_e}</div>'
        f"</div>"
        f'<div class="bento-badges">'
        f'<span class="dir-pill {dir_cls}">{dir_txt}</span>'
        f'<span class="tier-pill {tier_cls}">{setup.strength_tier}</span>'
        f"</div>"
        f"</div>"
        f'<div class="bento-price-strip">'
        f'<div class="bento-px-main"><span class="bento-px">{px_str}</span>'
        f'<span class="bento-chg {chg_cls}">{chg_str}</span></div>'
        f'<div class="bento-mini-meta">'
        f'<span>RSI: <strong>{rsi_txt}</strong></span>'
        f'<span>Δ200: <strong>{html.escape(ema200_txt)}</strong></span>'
        f'<span>RVOL: <strong>{rvol_txt}</strong></span>'
        f"</div>"
        f"</div>"
        f"{hero_detail}"
        f'<div class="bento-pills">{pills_html}</div>'
        f'<div class="bento-foot">'
        f'<div class="bento-foot-row">'
        f'<span><strong>{setup.confluence_count}</strong> confluencias · {pillars_txt}</span>'
        f'<span>Score <strong>{setup.score} pts</strong></span>'
        f"</div>"
        f'<div class="bento-bar-bg"><div class="bento-bar-fill {dir_cls}" style="width:{bar_pct}%;"></div></div>'
        f"</div>"
        f"</div>"
    )


def render_trades_view(
    results: list[ScreenerStockResult],
    etf_results: Optional[list[ScreenerETFResult]],
    quotes: dict[str, MarketQuote],
    cache: MarketCache,
    data_service: MarketDataService,
) -> None:
    """Render the dedicated 'Trades' tab in a responsive dark-mode Bento Grid."""
    st.markdown(_BENTO_CSS, unsafe_allow_html=True)

    if "trades_tf" not in st.session_state:
        st.session_state["trades_tf"] = "1D"
    if "trades_dir" not in st.session_state:
        st.session_state["trades_dir"] = "Todas"
    if "trades_universe" not in st.session_state:
        st.session_state["trades_universe"] = "Acciones"
    if "trades_min_strength" not in st.session_state:
        st.session_state["trades_min_strength"] = "Fuertes (≥4)"
    if "trades_limit" not in st.session_state:
        st.session_state["trades_limit"] = "Top 18"

    # Header & sub-menu controls
    hdr_l, hdr_dir, hdr_tf, hdr_btn = st.columns([2.1, 1.45, 1.35, 1.25], vertical_alignment="center")
    with hdr_l:
        tf_preview = st.session_state.get("trades_tf") or "1D"
        st.markdown(f"### Radar de Trades (`{tf_preview}`)")
        st.caption(
            "Barrido por sumatoria de confluencias (**SMC + EMAs + RSI + RVOL**) sin TPs ni objetivos: "
            "identifica de un vistazo las mejores zonas para evaluar entrada Long o Short."
        )
    with hdr_dir:
        dir_choice = (
            st.segmented_control(
                "Dirección",
                options=["Todas", "Long", "Short"],
                key="trades_dir",
            )
            or "Todas"
        )
    with hdr_tf:
        trades_tf = (
            st.segmented_control(
                "Temporalidad",
                options=["1H", "4H", "1D", "1W"],
                key="trades_tf",
            )
            or "1D"
        )

    # Secondary sub-menu row (Universe, Strength filter, Visible count)
    sub1, sub2, sub3, sub4 = st.columns([1.4, 1.8, 1.4, 1.5], vertical_alignment="center")
    with sub1:
        universe_choice = (
            st.segmented_control(
                "Universo",
                options=["Acciones", "ETFs", "Todos"],
                key="trades_universe",
                label_visibility="collapsed",
            )
            or "Acciones"
        )
    with sub2:
        strength_choice = (
            st.segmented_control(
                "Exigencia",
                options=["Todas (≥2)", "Fuertes (≥4)", "Top A+ (≥6)"],
                key="trades_min_strength",
                label_visibility="collapsed",
            )
            or "Fuertes (≥4)"
        )
    with sub3:
        limit_choice = (
            st.segmented_control(
                "Mostrar",
                options=["Top 12", "Top 18", "Todos"],
                key="trades_limit",
                label_visibility="collapsed",
            )
            or "Top 18"
        )
    with sub4:
        only_3_pillars = st.toggle(
            "Solo 3/3 pilares (RSI+EMA+SMC)",
            value=False,
            key="trades_only_3p",
        )

    include_stocks = universe_choice in ("Acciones", "Todos")
    include_etfs = universe_choice in ("ETFs", "Todos")
    etfs_list = etf_results or []

    # Build symbol -> exchange map for SMC scan button
    symbols_with_exchange: dict[str, Optional[str]] = {}
    if include_stocks:
        for item in results:
            q = item.quote or quotes.get(item.entry.ticker)
            symbols_with_exchange[item.entry.ticker] = q.exchange if q else None
    if include_etfs:
        for item in etfs_list:
            q = item.quote or quotes.get(item.entry.symbol)
            symbols_with_exchange.setdefault(item.entry.symbol, q.exchange if q else None)

    with hdr_btn:
        scan_smc_clicked = st.button(
            f"Escanear SMC ({trades_tf})",
            type="primary",
            width="stretch",
            key="btn_trades_scan_smc",
            disabled=not symbols_with_exchange,
            help="Descarga velas OHLCV en SQLite local para sumar BOS, CHoCH, FVG y Sweeps a cada tarjeta.",
        )

    if not symbols_with_exchange:
        st.info("No hay activos disponibles con los filtros laterales actuales.")
        return

    if scan_smc_clicked:
        prog = st.progress(0.0, text=f"Descargando velas OHLCV ({trades_tf}) para {len(symbols_with_exchange)} activos...")

        def _on_prog(done: int, total: int) -> None:
            prog.progress(min(1.0, done / max(1, total)), text=f"Escaneando SMC ({trades_tf}): {done}/{total} activos...")

        stored, failed = data_service.refresh_ohlcv(
            symbols_with_exchange=symbols_with_exchange,
            timeframe=trades_tf,
            max_workers=8,
            progress_callback=_on_prog,
        )
        prog.empty()
        if stored > 0:
            msg = f"Velas SMC ({trades_tf}) actualizadas para {stored} activos."
            if failed:
                msg += f" ({len(failed)} sin historial)"
            st.toast(msg)
        else:
            st.warning(f"No se pudieron descargar velas OHLCV para {trades_tf}.")

    ohlcv_map = cache.get_ohlcv_batch(symbols_with_exchange.keys(), timeframe=trades_tf)
    if not ohlcv_map:
        st.info(
            f"Mostrando confluencias de **RSI + EMAs + RVOL** (`{trades_tf}`). "
            f"Haz clic en **Escanear SMC ({trades_tf})** arriba a la derecha para sumar **BOS, CHoCH, FVG y Liquidity Sweeps** al Bento Grid."
        )
    elif len(ohlcv_map) < int(len(symbols_with_exchange) * 0.5):
        st.caption(
            f"Velas SMC en caché (`{trades_tf}`): **{len(ohlcv_map)}/{len(symbols_with_exchange)}** activos. "
            f"Pulsa **Escanear SMC ({trades_tf})** para cubrir el universo completo."
        )

    min_score_map = {"Todas (≥2)": 2, "Fuertes (≥4)": 4, "Top A+ (≥6)": 6}
    min_score = min_score_map.get(strength_choice, 4)
    dir_filter_api = "LONG" if dir_choice == "Long" else ("SHORT" if dir_choice == "Short" else "Todas")

    # Compute full summary before direction filter so KPIs show full Long vs Short balance
    all_dir_setups = scan_trade_setups(
        stock_results=results,
        etf_results=etfs_list,
        quotes=quotes,
        ohlcv_map=ohlcv_map,
        timeframe=trades_tf,
        swing_length=3,
        min_score=min_score,
        direction_filter="Todas",
        include_stocks=include_stocks,
        include_etfs=include_etfs,
    )
    if only_3_pillars:
        all_dir_setups = [s for s in all_dir_setups if s.pillars_aligned == 3]

    summary = compute_trades_summary(all_dir_setups)
    visible_setups = (
        all_dir_setups
        if dir_filter_api == "Todas"
        else [s for s in all_dir_setups if s.direction == dir_filter_api]
    )

    # Top KPI Strip
    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric(
        "Setups detectados",
        f"{summary['total']}",
        f"{summary['longs']} Long · {summary['shorts']} Short",
        delta_color="off",
    )
    k2.metric(
        "Grado A+",
        f"{summary['tier_aplus']}",
        "Máxima confluencia",
        delta_color="off",
    )
    k3.metric(
        "3/3 Pilares alineados",
        f"{summary['triple_pillar']}",
        "RSI + EMAs + SMC",
        delta_color="off",
    )
    if summary["top_long"]:
        tl_sym, tl_pts, tl_cnt = summary["top_long"]
        k4.metric("Top LONG", tl_sym, f"{tl_pts} pts · {tl_cnt} conf.")
    else:
        k4.metric("Top LONG", "—")

    if summary["top_short"]:
        ts_sym, ts_pts, ts_cnt = summary["top_short"]
        k5.metric("Top SHORT", ts_sym, f"{ts_pts} pts · {ts_cnt} conf.", delta_color="inverse")
    else:
        k5.metric("Top SHORT", "—")

    if not visible_setups:
        st.info(
            "Ningún activo alcanza este nivel de confluencia con los filtros actuales. "
            "Prueba bajar la exigencia a **Todas (≥2)** o pulsa **Escanear SMC** para incorporar señales de estructura."
        )
        return

    max_cards = 12 if limit_choice == "Top 12" else (18 if limit_choice == "Top 18" else len(visible_setups))
    shown = visible_setups[:max_cards]

    # Render asymmetric Bento Grid: top 2 setups span 6 cols each (Hero), remaining span 4 cols each
    hero_count = 2 if len(shown) >= 2 else len(shown)
    cards_html = "".join(
        _build_bento_card_html(setup, is_hero=(idx < hero_count))
        for idx, setup in enumerate(shown)
    )
    st.markdown(f'<div class="trades-bento-grid">{cards_html}</div>', unsafe_allow_html=True)

    if len(visible_setups) > len(shown):
        st.caption(
            f"Mostrando las **{len(shown)}** tarjetas con mayor sumatoria de confluencias de **{len(visible_setups)}** detectadas. "
            f"Cambia a **Todos** arriba para ver el grid completo."
        )

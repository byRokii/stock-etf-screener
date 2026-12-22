"""Dedicated Screener de ETFs tab listing all catalog ETFs (Single-Stock, Sector, Index, Bond, Vol)."""

from __future__ import annotations

from typing import Optional

import pandas as pd
import streamlit as st

from core.exporter import export_etfs_to_csv, export_etfs_to_markdown
from core.models import ETFCatalogEntry, MarketQuote, ScreenerETFResult, ScreenerFilters
from core.screener import compute_etf_kpis, etf_catalog_to_dataframe, screen_etfs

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


def _ccy_symbol(currency: Optional[str]) -> str:
    if not currency:
        return "$"
    return _CURRENCY_SYMBOLS.get(currency.upper(), f"{currency.upper()} ")


def _fmt_price(val: Optional[float], currency: Optional[str] = None) -> str:
    if val is None:
        return "N/D"
    sym = _ccy_symbol(currency)
    if (currency or "").upper() in ("KRW", "JPY") and abs(val) >= 100:
        return f"{sym}{val:,.0f}"
    return f"{sym}{val:,.2f}"


def _fmt_pct(val: Optional[float]) -> str:
    if val is None:
        return "N/D"
    sign = "+" if val > 0 else ""
    return f"{sign}{val:.2f}%"


def _fmt_compact_money(val: Optional[float], currency: Optional[str] = None) -> str:
    if val is None:
        return "N/D"
    sym = _ccy_symbol(currency)
    abs_v = abs(val)
    if abs_v >= 1_000_000_000_000:
        return f"{sym}{val / 1_000_000_000_000:.2f}T"
    if abs_v >= 1_000_000_000:
        return f"{sym}{val / 1_000_000_000:.2f}B"
    if abs_v >= 1_000_000:
        return f"{sym}{val / 1_000_000:.1f}M"
    if abs_v >= 1_000:
        return f"{sym}{val / 1_000:.0f}K"
    return f"{sym}{val:,.0f}"


def _rsi_pill_html(tf_label: str, value: Optional[float]) -> str:
    if value is None:
        return (
            f'<span style="display:inline-flex;align-items:center;gap:5px;background:#131926;'
            f'border:1px solid #1E293B;border-radius:8px;padding:5px 10px;font-size:12px;color:#64748B;">'
            f'<strong>{tf_label}</strong> <span>N/D</span></span>'
        )
    if value <= 30.0:
        color, bg, border, tag = "#00E676", "rgba(0, 230, 118, 0.14)", "rgba(0, 230, 118, 0.45)", "Sobreventa"
    elif value >= 70.0:
        color, bg, border, tag = "#FF5252", "rgba(255, 82, 82, 0.15)", "rgba(255, 82, 82, 0.45)", "Sobrecompra"
    else:
        color, bg, border, tag = "#CBD5E1", "#131926", "#1E293B", "Neutral"

    return (
        f'<span style="display:inline-flex;align-items:center;gap:6px;background:{bg};'
        f'border:1px solid {border};border-radius:8px;padding:5px 10px;font-size:12px;">'
        f'<span style="color:#94A3B8;font-weight:700;">{tf_label}</span>'
        f'<strong style="color:{color};font-size:13px;">{value:.1f}</strong>'
        f'<span style="color:{color};font-size:11px;opacity:0.9;">{tag}</span>'
        f"</span>"
    )


def _ema_pill_html(label: str, ema_val: Optional[float], dist_pct: Optional[float], ccy: Optional[str]) -> str:
    if ema_val is None or dist_pct is None:
        return (
            f'<span style="display:inline-flex;align-items:center;gap:6px;background:#131926;'
            f'border:1px solid #1E293B;border-radius:8px;padding:5px 10px;font-size:12px;color:#64748B;">'
            f'<strong>{label}</strong> <span>N/D</span></span>'
        )
    color = "#00E676" if dist_pct >= 0 else "#FF5252"
    return (
        f'<span style="display:inline-flex;align-items:center;gap:6px;background:#131926;'
        f'border:1px solid #1E293B;border-radius:8px;padding:5px 10px;font-size:12px;">'
        f'<span style="color:#94A3B8;font-weight:600;">{label}</span>'
        f'<span style="color:#CBD5E1;">{_fmt_price(ema_val, ccy)}</span>'
        f'<strong style="color:{color};">{dist_pct:+.1f}%</strong>'
        f"</span>"
    )


def _render_etf_detail(
    item: ScreenerETFResult,
    ema_timeframe: str = "1D",
) -> None:
    """Render a compact detail card for the selected ETF from the standalone ETF screener."""
    e = item.entry
    q = item.quote
    ccy = q.currency if q else "USD"

    dir_color = "#00D4AA" if e.direction == "Long" else "#FF5C77"
    dir_bg = "rgba(0, 212, 170, 0.14)" if e.direction == "Long" else "rgba(255, 92, 119, 0.16)"
    bt_badge = (
        f'<span style="background:rgba(251,191,36,0.14);color:#FBBF24;border:1px solid rgba(251,191,36,0.35);'
        f'font-size:11px;font-weight:700;padding:2px 9px;border-radius:999px;">Bitunix: {e.bitunix_ticker}</span>'
        if e.bitunix_ticker
        else ""
    )
    dr_badge = (
        '<span style="background:#1E293B;color:#94A3B8;font-size:11px;padding:2px 8px;'
        'border-radius:999px;">Daily Reset</span>'
        if e.daily_reset
        else ""
    )
    liq_badge = (
        '<span style="color:#00D4AA;font-size:12px;font-weight:600;">● Liquidez OK</span>'
        if item.is_liquid
        else f'<span style="color:#FBBF24;font-size:12px;font-weight:600;">⚠ Baja liquidez ({" · ".join(item.illiquidity_reasons)})</span>'
    )
    meta_parts = [p for p in [e.underlying and f"Subyacente: {e.underlying}", e.issuer and f"Emisor: {e.issuer}", e.sub_segment] if p]
    meta_line = " · ".join(meta_parts)

    st.markdown(
        f'<div style="background:linear-gradient(135deg,#131926 0%,#0F172A 100%);'
        f'border:1px solid #1E293B;border-left:4px solid {dir_color};border-radius:10px;'
        f'padding:14px 18px;margin-bottom:12px;">'
        f'<div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">'
        f'<div style="display:flex;align-items:center;flex-wrap:wrap;gap:8px;">'
        f'<span style="font-size:21px;font-weight:800;color:#F8FAFC;">{e.symbol}</span>'
        f'<span style="font-size:14px;color:#94A3B8;">{e.name}</span>'
        f'<span style="font-size:11px;font-weight:700;color:{dir_color};background:{dir_bg};'
        f'padding:2px 9px;border-radius:999px;">{e.direction} {e.leverage}</span>'
        f'<span style="font-size:11px;font-weight:600;color:#60A5FA;border:1px solid #60A5FA;'
        f'padding:1px 8px;border-radius:999px;">{e.category}</span>'
        f"{dr_badge}{bt_badge}"
        f"</div>"
        f"<div>{liq_badge}</div>"
        f"</div>"
        f'<div style="font-size:12px;color:#94A3B8;margin-top:8px;">{meta_line}</div>'
        f"</div>",
        unsafe_allow_html=True,
    )

    m1, m2, m3, m4, m5, m6 = st.columns(6)
    m1.metric(
        f"Precio ({ccy})" if ccy else "Precio",
        _fmt_price(q.price if q else None, ccy),
        _fmt_pct(q.change_pct if q else None),
    )
    m2.metric("Pre-Market", _fmt_pct(q.premarket_change_pct if q else None))
    m3.metric("RVOL", f"{q.rvol:.2f}x" if (q and q.rvol is not None) else "N/D")
    m4.metric("Vol. Monetario", _fmt_compact_money(q.effective_dollar_volume if q else None, ccy))
    m5.metric(
        "Rend. 1W / 1M",
        _fmt_pct(q.perf_1w if q else None),
        f"1M: {_fmt_pct(q.perf_1m if q else None)}",
        delta_color="off",
    )
    dd_val = q.drawdown_52w_pct if q else None
    m6.metric(
        "Drawdown 52W",
        f"{dd_val:.1f}%" if dd_val is not None else "N/D",
        f"Máx: {_fmt_price(q.high_52w if q else None, ccy)}" if (q and q.high_52w) else None,
        delta_color="off",
    )

    rsi_pills = "".join(
        [
            _rsi_pill_html("1H", q.rsi_1h if q else None),
            _rsi_pill_html("4H", q.rsi_4h if q else None),
            _rsi_pill_html("1D", q.rsi_1d if q else None),
            _rsi_pill_html("1W", q.rsi_1w if q else None),
        ]
    )
    st.markdown(
        f'<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:10px 0 8px 0;">'
        f'<span style="font-size:12px;color:#94A3B8;font-weight:700;margin-right:2px;">RSI(14) Multi-TF:</span>'
        f"{rsi_pills}</div>",
        unsafe_allow_html=True,
    )

    e20, e50, e200 = q.get_emas(ema_timeframe) if q else (None, None, None)
    ema_pills = "".join(
        [
            _ema_pill_html(f"EMA20 ({ema_timeframe})", e20, q.get_ema_distance_pct(20, ema_timeframe) if q else None, ccy),
            _ema_pill_html(f"EMA50 ({ema_timeframe})", e50, q.get_ema_distance_pct(50, ema_timeframe) if q else None, ccy),
            _ema_pill_html(f"EMA200 ({ema_timeframe})", e200, q.get_ema_distance_pct(200, ema_timeframe) if q else None, ccy),
        ]
    )
    st.markdown(
        f'<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:0 0 12px 0;">'
        f'<span style="font-size:12px;color:#94A3B8;font-weight:700;margin-right:2px;">EMAs ({ema_timeframe}):</span>'
        f"{ema_pills}</div>",
        unsafe_allow_html=True,
    )

    if item.volatility_decay:
        proxy_lbl = e.proxy_symbol or e.underlying
        st.markdown(f"##### Volatility Decay — `{e.symbol}` ({e.direction} {e.leverage}) vs `{proxy_lbl}`")
        decay_df = pd.DataFrame(
            [
                {
                    "Horizonte": row.horizon,
                    f"Proxy {proxy_lbl} (%)": row.underlying_return_pct,
                    f"Teórico ({e.leverage_factor:g}x) (%)": row.theoretical_return_pct,
                    f"Real {e.symbol} (%)": row.etf_actual_return_pct,
                    "Divergencia / Decay (%)": row.divergence_pct,
                }
                for row in item.volatility_decay
            ]
        )
        st.dataframe(
            decay_df,
            width="stretch",
            hide_index=True,
            column_config={
                f"Proxy {proxy_lbl} (%)": st.column_config.NumberColumn(format="%+.2f%%"),
                f"Teórico ({e.leverage_factor:g}x) (%)": st.column_config.NumberColumn(format="%+.2f%%"),
                f"Real {e.symbol} (%)": st.column_config.NumberColumn(format="%+.2f%%"),
                "Divergencia / Decay (%)": st.column_config.NumberColumn(format="%+.2f%%"),
            },
        )


def render_etf_screener_view(
    etf_catalog: list[ETFCatalogEntry],
    quotes: dict[str, MarketQuote],
    filters: ScreenerFilters,
    last_updated: Optional[str] = None,
) -> None:
    """Render the dedicated full ETF Screener tab (all Single-Stock, Sector, Index, Bond, Vol ETFs)."""
    st.markdown("### Screener de ETFs (Universo Completo)")
    st.caption(
        "Explora todos los ETFs del catálogo (**Single-Stock** como `MSTU`/`NVDL`/`TSLL`, sectoriales como "
        "`SOXL`/`SOXS`/`SOXX`/`SMH`, índices `SPY`/`QQQ`/`TQQQ`/`SQQQ`, bonos y volatilidad) con precios "
        "en tiempo real, RSI Multi-TF y EMAs Multi-TF."
    )

    if not etf_catalog:
        st.info("No hay ETFs cargados en el catálogo actual.")
        return

    # Workspace quick filters (segmented controls, zero combobox popups)
    all_categories = list(dict.fromkeys(e.category for e in etf_catalog))
    all_leverages = sorted(
        {e.leverage for e in etf_catalog},
        key=lambda s: float(s.lower().rstrip("x") or 0),
    )

    f1, f2, f3 = st.columns([2.5, 1.1, 1.4], vertical_alignment="center")
    with f1:
        cat_choice = (
            st.segmented_control(
                "Categoría",
                options=["Todos"] + all_categories,
                default="Todos",
                key="etf_tab_cat",
            )
            or "Todos"
        )
    with f2:
        dir_choice = (
            st.segmented_control(
                "Dirección",
                options=["Todas", "Long", "Short"],
                default="Todas",
                key="etf_tab_dir",
            )
            or "Todas"
        )
    with f3:
        lev_choice = (
            st.segmented_control(
                "Apalancamiento",
                options=["Todos"] + all_leverages,
                default="Todos",
                key="etf_tab_lev",
            )
            or "Todos"
        )

    cat_override = [cat_choice] if cat_choice != "Todos" else None
    dir_override = [dir_choice] if dir_choice != "Todas" else None
    lev_override = [lev_choice] if lev_choice != "Todos" else None

    results = screen_etfs(
        etf_entries=etf_catalog,
        quotes=quotes,
        filters=filters,
        categories=cat_override,
        directions=dir_override,
        leverages=lev_override,
    )

    rsi_tf = filters.rsi_timeframe
    ema_tf = filters.ema_timeframe
    rsi_col = f"RSI ({rsi_tf})"

    # Warn once if standalone ETFs aren't yet in SQLite cache (e.g. upgrading from v1.5.0)
    missing_quotes_count = sum(1 for item in results if item.quote is None)
    if results and missing_quotes_count > 0:
        st.info(
            f"Hay **{missing_quotes_count} ETFs nuevos** sin cotización aún en tu caché local "
            "(ej. `SOXL`, `SPY`, `QQQ`, `TQQQ`, `UVXY`). Haz clic en **Actualizar** arriba a la derecha para descargarlos."
        )

    kpis = compute_etf_kpis(results)
    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("ETFs filtrados", f"{kpis['filtered_etfs']}", f"de {len(etf_catalog)} en catálogo", delta_color="off")
    k2.metric(
        "Apalancados / Inversos",
        f"{kpis['leveraged_etfs']}",
        f"{kpis['unleveraged_etfs']} sin apalancar (1x)",
        delta_color="off",
    )
    if kpis["top_gainer"]:
        k3.metric("Mayor alza 1D", kpis["top_gainer"][0], f"{kpis['top_gainer'][1]:+.2f}%")
    else:
        k3.metric("Mayor alza 1D", "N/D")
    if kpis["top_loser"]:
        k4.metric("Mayor caída 1D", kpis["top_loser"][0], f"{kpis['top_loser'][1]:+.2f}%")
    else:
        k4.metric("Mayor caída 1D", "N/D")
    k5.metric(
        "ETFs RVOL ≥ 1.5",
        f"{kpis['high_rvol']}",
        f"{kpis['liquid_etfs']} líquidos · {kpis['illiquid_etfs']} baja liq.",
        delta_color="off",
    )

    st.markdown("")

    exp_l, exp_csv, exp_md = st.columns([3.0, 1.0, 1.0])
    with exp_l:
        st.markdown("#### Listado de ETFs (Selecciona una fila para ver su detalle y decay)")
    with exp_csv:
        csv_data = export_etfs_to_csv(results, rsi_timeframe=rsi_tf, ema_timeframe=ema_tf)
        st.download_button(
            "Descargar CSV",
            data=csv_data.encode("utf-8"),
            file_name="etfs_screener.csv",
            mime="text/csv",
            width="stretch",
            disabled=not results,
            key="btn_dl_etf_csv",
        )
    with exp_md:
        md_data = export_etfs_to_markdown(
            results, last_updated=last_updated, rsi_timeframe=rsi_tf, ema_timeframe=ema_tf
        )
        st.download_button(
            "Descargar Markdown",
            data=md_data.encode("utf-8"),
            file_name="etfs_screener.md",
            mime="text/markdown",
            width="stretch",
            disabled=not results,
            key="btn_dl_etf_md",
        )

    if not results:
        st.info("Ningún ETF coincide con los filtros actuales.")
        return

    df = etf_catalog_to_dataframe(results, rsi_timeframe=rsi_tf, ema_timeframe=ema_tf)
    event = st.dataframe(
        df,
        width="stretch",
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key="standalone_etfs_table",
        column_config={
            "ETF": st.column_config.TextColumn("ETF", width="small", pinned=True),
            "Nombre": st.column_config.TextColumn("Nombre", width="large"),
            "Categoría": st.column_config.TextColumn("Categoría", width="small"),
            "Subyacente": st.column_config.TextColumn("Subyacente", width="large"),
            "Dirección": st.column_config.TextColumn("Dir.", width="small"),
            "Apalanc.": st.column_config.TextColumn("Apal.", width="small"),
            "Daily Reset": st.column_config.TextColumn("Reset", width="small"),
            "Precio": st.column_config.NumberColumn("Precio", format="%,.2f"),
            "Moneda": st.column_config.TextColumn("Moneda", width="small"),
            "Cambio 1D (%)": st.column_config.NumberColumn("1D %", format="%+.2f%%"),
            "Pre-Market (%)": st.column_config.NumberColumn("Pre-Mkt %", format="%+.2f%%"),
            "RVOL": st.column_config.NumberColumn("RVOL", format="%.2fx"),
            rsi_col: st.column_config.NumberColumn(rsi_col, format="%.1f", width="small"),
            "Dist. EMA20 (%)": st.column_config.NumberColumn(f"Δ EMA20 ({ema_tf})", format="%+.1f%%", width="small"),
            "Dist. EMA50 (%)": st.column_config.NumberColumn(f"Δ EMA50 ({ema_tf})", format="%+.1f%%", width="small"),
            "Dist. EMA200 (%)": st.column_config.NumberColumn(f"Δ EMA200 ({ema_tf})", format="%+.1f%%", width="small"),
            "Drawdown 52W (%)": st.column_config.NumberColumn("DD 52W", format="%.1f%%", width="small"),
            "Vol. Monetario": st.column_config.NumberColumn("Vol. Monetario", format="%,.0f"),
            "1W (%)": st.column_config.NumberColumn("1W %", format="%+.2f%%"),
            "1M (%)": st.column_config.NumberColumn("1M %", format="%+.2f%%"),
            "Liquidez": st.column_config.TextColumn("Liquidez", width="small"),
            "Contrato Bitunix": st.column_config.TextColumn("Bitunix", width="small"),
        },
    )

    available_syms = [r.entry.symbol for r in results]
    selected_rows = []
    if event is not None and hasattr(event, "selection"):
        selected_rows = event.selection.get("rows", [])  # type: ignore[union-attr]

    if selected_rows:
        idx = selected_rows[0]
        if 0 <= idx < len(results):
            st.session_state["selected_standalone_etf"] = results[idx].entry.symbol

    if st.session_state.get("selected_standalone_etf") not in available_syms:
        st.session_state["selected_standalone_etf"] = available_syms[0]

    selected_sym = st.session_state["selected_standalone_etf"]
    selected_item = next(r for r in results if r.entry.symbol == selected_sym)
    st.divider()
    _render_etf_detail(selected_item, ema_timeframe=ema_tf)

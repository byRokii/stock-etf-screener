"""Linked ETFs detail panel and Volatility Decay comparison for a selected underlying stock."""

from __future__ import annotations

from typing import Optional

import altair as alt
import pandas as pd
import streamlit as st

from core.models import EnrichedETF, ScreenerStockResult
from core.screener import etfs_to_dataframe, resolve_earnings_info


def _fmt_pct(val: Optional[float]) -> str:
    if val is None:
        return "N/D"
    sign = "+" if val > 0 else ""
    return f"{sign}{val:.2f}%"


_CURRENCY_PREFIX = {
    "USD": "$",
    "KRW": "₩",
    "CNY": "¥",
    "TWD": "NT$",
    "HKD": "HK$",
    "EUR": "€",
    "JPY": "¥",
}


def _currency_prefix(currency: Optional[str]) -> str:
    if not currency:
        return "$"
    code = currency.strip().upper()
    return _CURRENCY_PREFIX.get(code, f"{code} ")


def _fmt_price(val: Optional[float], currency: Optional[str] = None) -> str:
    if val is None:
        return "N/D"
    prefix = _currency_prefix(currency)
    code = (currency or "USD").strip().upper()
    if code in ("KRW", "JPY") and abs(val) >= 100:
        return f"{prefix}{val:,.0f}"
    return f"{prefix}{val:,.2f}"


def _fmt_compact_money(val: Optional[float], currency: Optional[str] = None) -> str:
    if val is None:
        return "N/D"
    prefix = _currency_prefix(currency)
    abs_v = abs(val)
    if abs_v >= 1_000_000_000_000:
        return f"{prefix}{val / 1_000_000_000_000:.2f}T"
    if abs_v >= 1_000_000_000:
        return f"{prefix}{val / 1_000_000_000:.2f}B"
    if abs_v >= 1_000_000:
        return f"{prefix}{val / 1_000_000:.2f}M"
    if abs_v >= 1_000:
        return f"{prefix}{val / 1_000:.1f}K"
    return f"{prefix}{val:,.0f}"


def _fmt_compact_vol(val: Optional[float]) -> str:
    if val is None:
        return "N/D"
    abs_v = abs(val)
    if abs_v >= 1_000_000:
        return f"{val / 1_000_000:.2f}M"
    if abs_v >= 1_000:
        return f"{val / 1_000:.1f}K"
    return f"{val:,.0f}"


def _etf_badge_html(etf: EnrichedETF) -> str:
    d = etf.definition
    q = etf.quote
    dir_color = "#00D4AA" if d.direction == "Long" else "#FF5C77"
    dir_bg = "rgba(0, 212, 170, 0.14)" if d.direction == "Long" else "rgba(255, 92, 119, 0.16)"
    type_color = {
        "Single-Stock": "#60A5FA",
        "Sector": "#C084FC",
        "Index": "#94A3B8",
    }.get(d.type, "#94A3B8")

    chg = q.change_pct if q else None
    chg_color = "#00E676" if (chg is not None and chg >= 0) else "#FF5252"
    chg_str = _fmt_pct(chg)

    liq_html = (
        '<span style="color:#00D4AA;font-size:11px;font-weight:600;">● Liquidez OK</span>'
        if etf.is_liquid
        else f'<span style="color:#FBBF24;background:rgba(251,191,36,0.14);padding:2px 7px;border-radius:999px;font-size:11px;font-weight:600;">⚠ Baja liquidez</span>'
    )

    reason_html = ""
    if not etf.is_liquid and etf.illiquidity_reasons:
        reason_text = " · ".join(etf.illiquidity_reasons)
        reason_html = f'<div style="color:#FBBF24;font-size:11px;margin-top:6px;">{reason_text}</div>'

    daily_reset_badge = (
        '<span style="font-size:11px;color:#94A3B8;background:#1E293B;padding:2px 7px;'
        'border-radius:999px;">Daily Reset</span>'
        if d.daily_reset
        else ""
    )
    border_color = "#1F2937" if etf.is_liquid else "rgba(251,191,36,0.45)"
    rvol_str = f"{q.rvol:.2f}x" if (q and q.rvol is not None) else "N/D"

    return (
        f'<div style="background:#131926;border:1px solid {border_color};'
        f'border-radius:10px;padding:12px 14px;margin-bottom:8px;">'
        f'<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">'
        f'<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">'
        f'<span style="font-size:16px;font-weight:700;color:#F8FAFC;letter-spacing:0.3px;">{d.symbol}</span>'
        f'<span style="font-size:11px;font-weight:600;color:{type_color};border:1px solid {type_color};'
        f'padding:1px 7px;border-radius:999px;">{d.type}</span>'
        f'<span style="font-size:11px;font-weight:700;color:{dir_color};background:{dir_bg};'
        f'padding:2px 8px;border-radius:999px;">{d.direction} {d.leverage}</span>'
        f"{daily_reset_badge}"
        f"</div>"
        f"<div>{liq_html}</div>"
        f"</div>"
        f'<div style="display:flex;justify-content:space-between;align-items:baseline;margin-top:10px;gap:12px;flex-wrap:wrap;">'
        f"<div>"
        f'<span style="font-size:18px;font-weight:700;color:#F8FAFC;">{_fmt_price(q.price if q else None, q.currency if q else None)}</span>'
        f'<span style="font-size:14px;font-weight:700;color:{chg_color};margin-left:8px;">{chg_str}</span>'
        f"</div>"
        f'<div style="font-size:12px;color:#94A3B8;">'
        f'Vol Prom: <strong style="color:#E2E8F0;">{_fmt_compact_vol(q.avg_volume if q else None)}</strong>'
        f"&nbsp;|&nbsp;"
        f'Vol. Mon.: <strong style="color:#E2E8F0;">{_fmt_compact_money(q.effective_dollar_volume if q else None, q.currency if q else None)}</strong>'
        f"&nbsp;|&nbsp;"
        f'RVOL: <strong style="color:#E2E8F0;">{rvol_str}</strong>'
        f"</div>"
        f"</div>"
        f"{reason_html}"
        f"</div>"
    )


def _render_volatility_decay_section(stock_result: ScreenerStockResult) -> None:
    daily_reset_etfs = [e for e in stock_result.etfs if e.definition.daily_reset]
    if not daily_reset_etfs:
        st.info("Ninguno de los ETFs mostrados para esta acción tiene reinicio diario (`daily_reset: true`).")
        return

    st.markdown("#### Comparativa de Volatility Decay (ETFs con reinicio diario)")
    st.caption(
        "Compara el rendimiento real acumulado (**1D, 1W, 1M**) del ETF frente al rendimiento teórico "
        "(`factor × retorno subyacente`). Valores negativos en **Divergencia** reflejan arrastre/decaimiento por volatilidad."
    )

    decay_records: list[dict] = []
    chart_records: list[dict] = []

    for etf in daily_reset_etfs:
        d = etf.definition
        label = f"{d.symbol} ({d.direction} {d.leverage})"
        for row in etf.volatility_decay:
            decay_records.append(
                {
                    "ETF": d.symbol,
                    "Perfil": f"{d.direction} {d.leverage}",
                    "Tipo": d.type,
                    "Horizonte": row.horizon,
                    f"{stock_result.entry.ticker} (%)": row.underlying_return_pct,
                    "Teórico (%)": row.theoretical_return_pct,
                    "ETF Real (%)": row.etf_actual_return_pct,
                    "Divergencia / Decay (%)": row.divergence_pct,
                }
            )
            if row.theoretical_return_pct is not None and row.etf_actual_return_pct is not None:
                chart_records.append(
                    {
                        "ETF": label,
                        "Horizonte": row.horizon,
                        "Serie": "Teórico",
                        "Rendimiento (%)": row.theoretical_return_pct,
                    }
                )
                chart_records.append(
                    {
                        "ETF": label,
                        "Horizonte": row.horizon,
                        "Serie": "Real ETF",
                        "Rendimiento (%)": row.etf_actual_return_pct,
                    }
                )

    decay_df = pd.DataFrame(decay_records)

    def _style_divergence(val: object) -> str:
        if val is None or pd.isna(val):
            return "color: #94A3B8;"
        num = float(val)
        if num <= -1.0:
            return "color: #FF5252; font-weight: 700;"
        if num < 0:
            return "color: #FBBF24; font-weight: 600;"
        return "color: #00E676; font-weight: 600;"

    col_tbl, col_chart = st.columns([1.35, 1.0], gap="medium")
    with col_tbl:
        styled = decay_df.style.map(_style_divergence, subset=["Divergencia / Decay (%)"])
        st.dataframe(
            styled,
            width="stretch",
            hide_index=True,
            column_config={
                f"{stock_result.entry.ticker} (%)": st.column_config.NumberColumn(format="%+.2f%%"),
                "Teórico (%)": st.column_config.NumberColumn(format="%+.2f%%"),
                "ETF Real (%)": st.column_config.NumberColumn(format="%+.2f%%"),
                "Divergencia / Decay (%)": st.column_config.NumberColumn(format="%+.2f%%"),
            },
        )

    with col_chart:
        if chart_records:
            chart_df = pd.DataFrame(chart_records)
            chart_etfs = list(dict.fromkeys(chart_df["ETF"].tolist()))
            if len(chart_etfs) == 1:
                selected_chart_etf = chart_etfs[0]
                st.markdown(f"**Gráfico Teórico vs. Real — `{selected_chart_etf}`**")
            else:
                picked = st.segmented_control(
                    "Gráfico Teórico vs. Real por ETF",
                    options=chart_etfs,
                    default=chart_etfs[0],
                    key=f"decay_chart_etf_{stock_result.entry.ticker}",
                )
                selected_chart_etf = picked or chart_etfs[0]
            sub_df = chart_df[chart_df["ETF"] == selected_chart_etf]
            chart = (
                alt.Chart(sub_df)
                .mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4)
                .encode(
                    x=alt.X("Horizonte:N", sort=["1D", "1W", "1M"], title=None),
                    xOffset=alt.XOffset("Serie:N", sort=["Teórico", "Real ETF"]),
                    y=alt.Y("Rendimiento (%):Q", title="Retorno (%)"),
                    color=alt.Color(
                        "Serie:N",
                        scale=alt.Scale(domain=["Teórico", "Real ETF"], range=["#64748B", "#00D4AA"]),
                        legend=alt.Legend(orient="top", title=None),
                    ),
                    tooltip=[
                        alt.Tooltip("Horizonte:N"),
                        alt.Tooltip("Serie:N"),
                        alt.Tooltip("Rendimiento (%):Q", format="+.2f"),
                    ],
                )
                .properties(height=230)
                .configure_view(strokeWidth=0)
                .configure_axis(
                    labelColor="#CBD5E1",
                    titleColor="#94A3B8",
                    gridColor="#1E293B",
                )
                .configure_legend(labelColor="#E2E8F0")
            )
            st.altair_chart(chart, width="stretch")
        else:
            st.caption("Actualiza los datos de mercado para visualizar el gráfico de decay.")


def _rsi_pill_html(tf: str, value: Optional[float]) -> str:
    if value is None:
        return (
            f'<span style="display:inline-flex;align-items:center;gap:6px;background:#131926;'
            f'border:1px solid #1E293B;border-radius:8px;padding:5px 10px;font-size:12px;color:#64748B;">'
            f'<strong>RSI {tf}</strong> <span>N/D</span></span>'
        )
    if value <= 30.0:
        color, bg, border, tag = "#00E676", "rgba(0,230,118,0.12)", "rgba(0,230,118,0.35)", "Sobreventa"
    elif value >= 70.0:
        color, bg, border, tag = "#FF5252", "rgba(255,82,82,0.14)", "rgba(255,82,82,0.38)", "Sobrecompra"
    else:
        color, bg, border, tag = "#E2E8F0", "#131926", "#1E293B", "Neutral"
    return (
        f'<span style="display:inline-flex;align-items:center;gap:7px;background:{bg};'
        f'border:1px solid {border};border-radius:8px;padding:5px 11px;font-size:12px;">'
        f'<span style="color:#94A3B8;font-weight:600;">RSI {tf}</span>'
        f'<strong style="color:{color};font-size:13px;">{value:.1f}</strong>'
        f'<span style="color:{color};font-size:11px;opacity:0.9;">{tag}</span>'
        f"</span>"
    )


def render_detail_panel(
    stock_result: ScreenerStockResult,
    rsi_timeframe: str = "1D",
    ema_timeframe: str = "1D",
) -> None:
    """Render the child detail panel for the currently selected underlying stock."""
    entry = stock_result.entry
    q = stock_result.quote
    earnings = stock_result.earnings

    platforms_badges = " ".join(
        f'<span style="background:#1E293B;color:#CBD5E1;font-size:11px;padding:2px 8px;border-radius:999px;margin-right:4px;">{p}</span>'
        for p in entry.tradable_on
    )

    sub_segment_badge = (
        f'<span style="font-size:12px;color:#93C5FD;background:rgba(96,165,250,0.12);'
        f'padding:2px 9px;border-radius:999px;margin-left:6px;">{entry.sub_segment}</span>'
        if entry.sub_segment
        else ""
    )

    st.markdown(
        (
            '<div style="background:linear-gradient(135deg, #131926 0%, #0F172A 100%);'
            'border:1px solid #1E293B;border-left:4px solid #00D4AA;border-radius:10px;'
            'padding:16px 18px;margin-bottom:14px;">'
            '<div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">'
            '<div style="display:flex;align-items:center;flex-wrap:wrap;gap:6px;">'
            f'<span style="font-size:22px;font-weight:800;color:#F8FAFC;">{entry.ticker}</span>'
            f'<span style="font-size:15px;color:#94A3B8;margin-left:4px;">{entry.name}</span>'
            f'<span style="font-size:12px;color:#00D4AA;background:rgba(0,212,170,0.12);'
            f'padding:2px 9px;border-radius:999px;margin-left:4px;">{entry.sector}</span>'
            f"{sub_segment_badge}"
            "</div>"
            f"<div>{platforms_badges}</div>"
            "</div>"
            "</div>"
        ),
        unsafe_allow_html=True,
    )

    # Underlying stock quick stats
    stock_ccy = q.currency if q else None
    m1, m2, m3, m4, m5, m6 = st.columns(6)
    m1.metric(
        f"Precio ({stock_ccy})" if stock_ccy else "Precio",
        _fmt_price(q.price if q else None, stock_ccy),
        _fmt_pct(q.change_pct if q else None),
    )
    m2.metric("Pre-Market", _fmt_pct(q.premarket_change_pct if q else None))
    m3.metric("RVOL", f"{q.rvol:.2f}x" if (q and q.rvol is not None) else "N/D")
    m4.metric("Vol. Monetario", _fmt_compact_money(q.effective_dollar_volume if q else None, stock_ccy))
    m5.metric("Rend. 1W / 1M", _fmt_pct(q.perf_1w if q else None), f"1M: {_fmt_pct(q.perf_1m if q else None)}", delta_color="off")
    m6.metric(
        "Beta / Volat. D",
        f"{q.beta:.2f}" if (q and q.beta is not None) else "N/D",
        f"Vol: {q.volatility_d:.2f}%" if (q and q.volatility_d is not None) else None,
        delta_color="off",
    )

    # Compact Multi-TF RSI(14) strip for the underlying stock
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

    # Compact EMAs, 52W High Drawdown & Next Earnings strip
    def _ema_pill(label: str, ema_val: Optional[float], dist_pct: Optional[float]) -> str:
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
            f'<span style="color:#CBD5E1;">{_fmt_price(ema_val, stock_ccy)}</span>'
            f'<strong style="color:{color};">{dist_pct:+.1f}%</strong>'
            f"</span>"
        )

    dd_val = q.drawdown_52w_pct if q else None
    high_52 = q.high_52w if q else None
    if dd_val is not None and high_52 is not None:
        dd_color = "#FF5252" if dd_val <= -25.0 else ("#FBBF24" if dd_val <= -10.0 else "#00E676")
        dd_pill = (
            f'<span style="display:inline-flex;align-items:center;gap:6px;background:#131926;'
            f'border:1px solid #1E293B;border-radius:8px;padding:5px 10px;font-size:12px;">'
            f'<span style="color:#94A3B8;font-weight:600;">Máx 52W</span>'
            f'<span style="color:#CBD5E1;">{_fmt_price(high_52, stock_ccy)}</span>'
            f'<strong style="color:{dd_color};">{dd_val:.1f}%</strong>'
            f"</span>"
        )
    else:
        dd_pill = (
            '<span style="display:inline-flex;align-items:center;gap:6px;background:#131926;'
            'border:1px solid #1E293B;border-radius:8px;padding:5px 10px;font-size:12px;color:#64748B;">'
            "<strong>Máx 52W</strong> <span>N/D</span></span>"
        )

    earn_date, eps_est, days_left, earn_src = resolve_earnings_info(q, earnings)
    if earn_date:
        days_badge = f" ({days_left}d)" if (days_left is not None and days_left >= 0) else ""
        eps_txt = f" · EPS est. {_fmt_price(eps_est, stock_ccy)}" if eps_est is not None else ""
        urgent = days_left is not None and 0 <= days_left <= 14
        e_border = "rgba(251,191,36,0.45)" if urgent else "#1E293B"
        e_bg = "rgba(251,191,36,0.10)" if urgent else "#131926"
        e_color = "#FBBF24" if urgent else "#60A5FA"
        earn_pill = (
            f'<span style="display:inline-flex;align-items:center;gap:6px;background:{e_bg};'
            f'border:1px solid {e_border};border-radius:8px;padding:5px 10px;font-size:12px;">'
            f'<span style="color:#94A3B8;font-weight:600;">Earnings ({earn_src})</span>'
            f'<strong style="color:{e_color};">{earn_date}{days_badge}</strong>'
            f'<span style="color:#CBD5E1;">{eps_txt}</span>'
            f"</span>"
        )
    else:
        earn_pill = ""

    e20_val, e50_val, e200_val = q.get_emas(ema_timeframe) if q else (None, None, None)
    tech_pills = "".join(
        [
            _ema_pill(f"EMA20 ({ema_timeframe})", e20_val, q.get_ema_distance_pct(20, ema_timeframe) if q else None),
            _ema_pill(f"EMA50 ({ema_timeframe})", e50_val, q.get_ema_distance_pct(50, ema_timeframe) if q else None),
            _ema_pill(f"EMA200 ({ema_timeframe})", e200_val, q.get_ema_distance_pct(200, ema_timeframe) if q else None),
            dd_pill,
            earn_pill,
        ]
    )
    st.markdown(
        f'<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:0 0 14px 0;">'
        f'<span style="font-size:12px;color:#94A3B8;font-weight:700;margin-right:2px;">Tendencia ({ema_timeframe}) y Niveles:</span>'
        f"{tech_pills}</div>",
        unsafe_allow_html=True,
    )

    # Optional Finnhub earnings & news block
    if earnings is not None:
        with st.expander(
            f"Finnhub — Earnings ({earnings.next_earnings_date or 'Sin fecha próxima'}) y Noticias recientes",
            expanded=False,
        ):
            e1, e2, e3 = st.columns(3)
            e1.metric("Próximo Earnings", earnings.next_earnings_date or "N/D")
            e2.metric("EPS Estimado", f"${earnings.eps_estimate:.2f}" if earnings.eps_estimate is not None else "N/D")
            e3.metric(
                "Ingresos Est.",
                _fmt_compact_money(earnings.revenue_estimate) if earnings.revenue_estimate is not None else "N/D",
            )
            if earnings.news:
                st.markdown("**Últimas noticias:**")
                for article in earnings.news:
                    src = f" — *{article.source}*" if article.source else ""
                    pub = f" (`{article.published_at}`)" if article.published_at else ""
                    if article.url:
                        st.markdown(f"- [{article.headline}]({article.url}){src}{pub}")
                    else:
                        st.markdown(f"- {article.headline}{src}{pub}")
            else:
                st.caption("Sin noticias recientes en los últimos 7 días.")

    st.markdown(
        f"#### ETFs Vinculados a {entry.ticker} ({len(stock_result.etfs)} visibles · "
        f"{stock_result.liquid_etfs_count}/{stock_result.total_etfs_count} líquidos)"
    )

    if not stock_result.etfs:
        st.warning(
            "Todos los ETFs vinculados a esta acción quedaron ocultos por los filtros actuales de liquidez, dirección o apalancamiento."
        )
        return

    # Visual quick-scan cards (2 columns)
    cards_per_row = 2
    for idx in range(0, len(stock_result.etfs), cards_per_row):
        cols = st.columns(cards_per_row)
        for offset, col in enumerate(cols):
            if idx + offset < len(stock_result.etfs):
                with col:
                    st.markdown(_etf_badge_html(stock_result.etfs[idx + offset]), unsafe_allow_html=True)

    # Structured ETF table for sorting/scanning
    rsi_col = f"RSI ({rsi_timeframe})"
    etf_df = etfs_to_dataframe(stock_result, rsi_timeframe=rsi_timeframe, ema_timeframe=ema_timeframe)
    st.dataframe(
        etf_df,
        width="stretch",
        hide_index=True,
        column_config={
            "Precio": st.column_config.NumberColumn("Precio", format="%,.2f"),
            "Moneda": st.column_config.TextColumn("Moneda", width="small"),
            "Cambio 1D (%)": st.column_config.NumberColumn(format="%+.2f%%"),
            "Pre-Market (%)": st.column_config.NumberColumn(format="%+.2f%%"),
            "RVOL": st.column_config.NumberColumn(format="%.2fx"),
            rsi_col: st.column_config.NumberColumn(rsi_col, format="%.1f", width="small"),
            "Dist. EMA50 (%)": st.column_config.NumberColumn(f"Δ EMA50 ({ema_timeframe})", format="%+.1f%%", width="small"),
            "Dist. EMA200 (%)": st.column_config.NumberColumn(f"Δ EMA200 ({ema_timeframe})", format="%+.1f%%", width="small"),
            "Drawdown 52W (%)": st.column_config.NumberColumn("DD 52W", format="%.1f%%", width="small"),
            "Vol. Promedio": st.column_config.NumberColumn(format="%,.0f"),
            "Vol. Monetario": st.column_config.NumberColumn("Vol. Monetario", format="%,.0f"),
            "1W (%)": st.column_config.NumberColumn(format="%+.2f%%"),
            "1M (%)": st.column_config.NumberColumn(format="%+.2f%%"),
        },
    )

    st.divider()
    _render_volatility_decay_section(stock_result)

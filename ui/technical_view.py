"""Dedicated Análisis Técnico tab separating Multi-TF RSI(14) and EMA/52W Drawdown workspaces."""

from __future__ import annotations

from typing import Optional

import altair as alt
import pandas as pd
import streamlit as st

from core.cache import MarketCache
from core.fetcher import MarketDataService
from core.models import MarketQuote, ScreenerETFResult, ScreenerStockResult
from core.screener import (
    combined_ema_matrix_to_dataframe,
    compute_ema_summary,
    ema_matrix_to_dataframe,
    etf_ema_matrix_to_dataframe,
)
from ui.rsi_view import render_rsi_view
from ui.smc_view import render_smc_view


def _style_pct_distance(val: object) -> str:
    if val is None or pd.isna(val):
        return "color: #64748B;"
    num = float(val)
    if num >= 10.0:
        return "color: #00E676; background-color: rgba(0, 230, 118, 0.14); font-weight: 700;"
    if num > 0:
        return "color: #6EE7B7; font-weight: 600;"
    if num <= -15.0:
        return "color: #FF5252; background-color: rgba(255, 82, 82, 0.16); font-weight: 700;"
    if num < 0:
        return "color: #FCA5A5; font-weight: 600;"
    return "color: #E2E8F0;"


def _style_drawdown(val: object) -> str:
    if val is None or pd.isna(val):
        return "color: #64748B;"
    num = float(val)
    if num <= -35.0:
        return "color: #FF5252; background-color: rgba(255, 82, 82, 0.16); font-weight: 700;"
    if num <= -20.0:
        return "color: #FBBF24; background-color: rgba(251, 191, 36, 0.12); font-weight: 600;"
    if num >= -10.0:
        return "color: #00E676; font-weight: 600;"
    return "color: #CBD5E1;"


def _style_structure(val: object) -> str:
    text = str(val or "")
    if text.startswith("Alcista") or text.startswith("Sobre"):
        return "color: #00E676; font-weight: 700;"
    if text.startswith("Bajista") or text.startswith("Bajo"):
        return "color: #FF5252; font-weight: 700;"
    return "color: #94A3B8;"


def _sync_ema_tf_from_workspace() -> None:
    picked = st.session_state.get("tech_ema_tf") or "1D"
    st.session_state["tech_ema_tf"] = picked
    st.session_state["flt_ema_tf"] = picked


def _render_ema_workspace(
    results: list[ScreenerStockResult],
    active_ema_timeframe: str = "1D",
    etf_results: Optional[list[ScreenerETFResult]] = None,
    universe_mode: str = "Acciones",
) -> None:
    """Render dedicated Multi-TF EMA (20/50/200) structure and 52-week drawdown workspace."""
    if "tech_ema_tf" not in st.session_state:
        st.session_state["tech_ema_tf"] = active_ema_timeframe

    etfs_list = etf_results or []
    scope_stocks = results if universe_mode in ("Acciones", "Todos") else []
    scope_etfs = etfs_list if universe_mode in ("ETFs", "Todos") else []
    scope_items: list[ScreenerStockResult | ScreenerETFResult] = list(scope_stocks) + list(scope_etfs)
    unit_label = {"Acciones": "acciones", "ETFs": "ETFs", "Todos": "activos"}.get(universe_mode, "activos")

    hdr_l, hdr_tf = st.columns([2.6, 1.4], vertical_alignment="center")
    with hdr_l:
        ema_tf_preview = st.session_state.get("tech_ema_tf") or "1D"
        st.markdown(f"### Estructura de EMAs (`{ema_tf_preview}` · `20/50/200`) y Drawdown 52W · *{universe_mode}*")
        st.caption(
            "Cambia la temporalidad (`1H`, `4H`, `1D`, `1W`) para evaluar tendencia, distancia porcentual "
            "desde el precio en vivo y corrección desde máximos anuales."
        )
    with hdr_tf:
        st.segmented_control(
            "Temporalidad EMAs",
            options=["1H", "4H", "1D", "1W"],
            key="tech_ema_tf",
            on_change=_sync_ema_tf_from_workspace,
        )

    ema_tf = st.session_state.get("tech_ema_tf") or "1D"

    if not scope_items:
        st.info(f"No hay {unit_label} que coincidan con los filtros laterales actuales.")
        return

    has_any_ema = any(
        r.quote is not None
        and any(v is not None for v in r.quote.get_emas(ema_tf))
        for r in scope_items
    )
    if not has_any_ema:
        st.warning(
            f"Tu caché local aún no contiene datos de EMAs en temporalidad **{ema_tf}** para {unit_label}. "
            "Haz clic en **Actualizar** (arriba a la derecha) para descargarlos desde TradingView."
        )
        return

    summary = compute_ema_summary(scope_stocks, timeframe=ema_tf, etf_results=scope_etfs)

    k1, k2, k3, k4 = st.columns(4)
    k1.metric(
        f"Alineación Alcista ({ema_tf})",
        f"{summary['bullish_aligned']}",
        "P > EMA20 > EMA50 > EMA200",
        delta_color="off",
    )
    k2.metric(
        f"Sobre EMA200 ({ema_tf})",
        f"{summary['above_ema200']}",
        f"{summary['below_ema200']} bajo EMA200",
        delta_color="off",
    )
    k3.metric(
        "Drawdown profundo (≤ -25%)",
        f"{summary['deep_drawdown']}",
        "desde máx. 52 semanas",
        delta_color="off",
    )
    k4.metric(
        "Cerca de máx. 52W (≥ -10%)",
        f"{summary['near_highs']}",
        f"{summary['bearish_aligned']} alineación bajista ({ema_tf})",
        delta_color="off",
    )

    st.markdown("")

    c_left, c_mid, c_right = st.columns([2.3, 1.5, 1.2], vertical_alignment="center")
    with c_left:
        ema_mode = (
            st.segmented_control(
                "Filtro rápido de estructura",
                options=[
                    "Todos",
                    "Alcista (20>50>200)",
                    "Sobre EMA200",
                    "Bajo EMA200",
                    "Drawdown ≤ -20%",
                    "Cerca Máx 52W",
                ],
                default="Todos",
                key="tech_ema_quick_mode",
            )
            or "Todos"
        )
    with c_mid:
        metric_col = (
            st.segmented_control(
                "Métrica de orden y gráfico",
                options=["Δ EMA20 (%)", "Δ EMA50 (%)", "Δ EMA200 (%)", "Drawdown 52W (%)"],
                default="Δ EMA200 (%)",
                key="tech_ema_metric_col",
            )
            or "Δ EMA200 (%)"
        )
    with c_right:
        order_dir = (
            st.segmented_control(
                "Orden",
                options=["Mayor a menor", "Menor a mayor"],
                default="Mayor a menor",
                key="tech_ema_order_dir",
            )
            or "Mayor a menor"
        )

    if universe_mode == "ETFs":
        ema_df = etf_ema_matrix_to_dataframe(scope_etfs, timeframe=ema_tf)
    elif universe_mode == "Todos":
        ema_df = combined_ema_matrix_to_dataframe(scope_stocks, scope_etfs, timeframe=ema_tf)
    else:
        ema_df = ema_matrix_to_dataframe(scope_stocks, timeframe=ema_tf)

    if ema_mode == "Alcista (20>50>200)":
        ema_df = ema_df[ema_df["Estructura"].str.startswith("Alcista", na=False)]
    elif ema_mode == "Sobre EMA200":
        ema_df = ema_df[ema_df["Δ EMA200 (%)"].notna() & (ema_df["Δ EMA200 (%)"] >= 0.0)]
    elif ema_mode == "Bajo EMA200":
        ema_df = ema_df[ema_df["Δ EMA200 (%)"].notna() & (ema_df["Δ EMA200 (%)"] < 0.0)]
    elif ema_mode == "Drawdown ≤ -20%":
        ema_df = ema_df[ema_df["Drawdown 52W (%)"].notna() & (ema_df["Drawdown 52W (%)"] <= -20.0)]
    elif ema_mode == "Cerca Máx 52W":
        ema_df = ema_df[ema_df["Drawdown 52W (%)"].notna() & (ema_df["Drawdown 52W (%)"] >= -10.0)]

    if ema_df.empty:
        st.info(f"Ningún activo ({unit_label}) cumple **{ema_mode}** en `{ema_tf}`.")
        return

    ascending = order_dir == "Menor a mayor"
    ema_df = ema_df.sort_values(by=metric_col, ascending=ascending, na_position="last")

    styled = (
        ema_df.style.map(_style_pct_distance, subset=["Δ EMA20 (%)", "Δ EMA50 (%)", "Δ EMA200 (%)"])
        .map(_style_drawdown, subset=["Drawdown 52W (%)"])
        .map(_style_structure, subset=["Estructura"])
    )

    st.dataframe(
        styled,
        width="stretch",
        hide_index=True,
        column_config={
            "Ticker": st.column_config.TextColumn("Ticker", width="small", pinned=True),
            "Tipo": st.column_config.TextColumn("Tipo", width="small"),
            "Empresa": st.column_config.TextColumn("Empresa", width="medium"),
            "Nombre": st.column_config.TextColumn("Nombre", width="large"),
            "Sector": st.column_config.TextColumn("Sector", width="medium"),
            "Categoría": st.column_config.TextColumn("Categoría", width="small"),
            "Sector / Cat.": st.column_config.TextColumn("Sector / Cat.", width="medium"),
            "Dir/Apal.": st.column_config.TextColumn("Dir/Apal.", width="small"),
            "Subyacente": st.column_config.TextColumn("Subyacente", width="large"),
            "Precio": st.column_config.NumberColumn("Precio", format="%,.2f"),
            "Moneda": st.column_config.TextColumn("Moneda", width="small"),
            "EMA20": st.column_config.NumberColumn(f"EMA20 ({ema_tf})", format="%,.2f", width="small"),
            "Δ EMA20 (%)": st.column_config.NumberColumn(f"Δ EMA20 ({ema_tf})", format="%+.1f%%", width="small"),
            "EMA50": st.column_config.NumberColumn(f"EMA50 ({ema_tf})", format="%,.2f", width="small"),
            "Δ EMA50 (%)": st.column_config.NumberColumn(f"Δ EMA50 ({ema_tf})", format="%+.1f%%", width="small"),
            "EMA200": st.column_config.NumberColumn(f"EMA200 ({ema_tf})", format="%,.2f", width="small"),
            "Δ EMA200 (%)": st.column_config.NumberColumn(f"Δ EMA200 ({ema_tf})", format="%+.1f%%", width="small"),
            "Estructura": st.column_config.TextColumn(f"Estructura ({ema_tf})", width="medium"),
            "Máx 52W": st.column_config.NumberColumn("Máx 52W", format="%,.2f", width="small"),
            "Drawdown 52W (%)": st.column_config.NumberColumn("DD 52W", format="%.1f%%", width="small"),
            "ETFs Long": st.column_config.TextColumn("ETFs Long", width="medium"),
            "ETFs Short": st.column_config.TextColumn("ETFs Short", width="medium"),
            "Contrato Bitunix": st.column_config.TextColumn("Bitunix", width="small"),
            "Referencia": st.column_config.TextColumn("Referencia", width="large"),
        },
    )

    chart_df = ema_df[["Ticker", metric_col]].dropna().copy()
    if not chart_df.empty:
        chart_label = f"{metric_col} · {ema_tf}" if "EMA" in metric_col else metric_col
        st.markdown(f"#### Comparativa visual — `{chart_label}`")
        chart_df["Sentido"] = chart_df[metric_col].apply(
            lambda v: "Positivo (≥ 0%)" if v >= 0 else "Negativo (< 0%)"
        )
        bars = (
            alt.Chart(chart_df)
            .mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3)
            .encode(
                x=alt.X("Ticker:N", sort=chart_df["Ticker"].tolist(), title=None),
                y=alt.Y(f"{metric_col}:Q", title=chart_label),
                color=alt.Color(
                    "Sentido:N",
                    scale=alt.Scale(
                        domain=["Positivo (≥ 0%)", "Negativo (< 0%)"],
                        range=["#00D4AA", "#FF5252"],
                    ),
                    legend=alt.Legend(orient="top", title=None),
                ),
                tooltip=[
                    alt.Tooltip("Ticker:N"),
                    alt.Tooltip(f"{metric_col}:Q", format="+.2f"),
                ],
            )
        )
        zero_rule = (
            alt.Chart(pd.DataFrame({"y": [0]}))
            .mark_rule(color="#64748B", strokeDash=[4, 4], strokeWidth=1.4)
            .encode(y="y:Q")
        )
        layered = (
            (bars + zero_rule)
            .properties(height=250)
            .configure_view(strokeWidth=0)
            .configure_axis(labelColor="#CBD5E1", titleColor="#94A3B8", gridColor="#1E293B")
            .configure_legend(labelColor="#E2E8F0")
        )
        st.altair_chart(layered, width="stretch")


def render_technical_view(
    results: list[ScreenerStockResult],
    active_timeframe: str = "1D",
    active_ema_timeframe: str = "1D",
    etf_results: Optional[list[ScreenerETFResult]] = None,
    quotes: Optional[dict[str, MarketQuote]] = None,
    cache: Optional[MarketCache] = None,
    data_service: Optional[MarketDataService] = None,
) -> None:
    """Render the unified Análisis Técnico tab with Multi-TF RSI, EMAs, and Smart Money (SMC)."""
    top_left, top_right = st.columns([2.6, 1.2], vertical_alignment="center")
    with top_left:
        section = (
            st.segmented_control(
                "Sección de Análisis Técnico",
                options=[
                    "Monitor RSI (Multi-TF)",
                    "EMAs (Multi-TF) y Drawdown 52W",
                    "Smart Money (SMC)",
                ],
                default="Monitor RSI (Multi-TF)",
                key="tech_active_subview",
                label_visibility="collapsed",
            )
            or "Monitor RSI (Multi-TF)"
        )
    with top_right:
        universe_mode = (
            st.segmented_control(
                "Universo técnico",
                options=["Acciones", "ETFs", "Todos"],
                default="Todos",
                key="tech_universe_mode",
                label_visibility="collapsed",
            )
            or "Todos"
        )

    st.markdown("")
    if section == "Monitor RSI (Multi-TF)":
        render_rsi_view(
            results=results,
            active_timeframe=active_timeframe,
            etf_results=etf_results,
            universe_mode=universe_mode,
        )
    elif section == "EMAs (Multi-TF) y Drawdown 52W":
        _render_ema_workspace(
            results=results,
            active_ema_timeframe=active_ema_timeframe,
            etf_results=etf_results,
            universe_mode=universe_mode,
        )
    else:
        if cache is None or data_service is None:
            st.warning("Servicio de velas OHLCV no inicializado.")
            return
        render_smc_view(
            results=results,
            etf_results=etf_results,
            quotes=quotes or {},
            cache=cache,
            data_service=data_service,
            universe_mode=universe_mode,
        )

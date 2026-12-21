"""Dedicated Análisis Técnico tab separating Multi-TF RSI(14) and EMA/52W Drawdown workspaces."""

from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

from core.models import ScreenerStockResult
from core.screener import compute_ema_summary, ema_matrix_to_dataframe
from ui.rsi_view import render_rsi_view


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


def _render_ema_workspace(results: list[ScreenerStockResult]) -> None:
    """Render dedicated EMA (20/50/200) structure and 52-week drawdown workspace."""
    st.markdown("### Estructura de EMAs (`EMA20 · EMA50 · EMA200`) y Drawdown 52 Semanas")
    st.caption(
        "Evalúa la distancia porcentual del precio frente a sus medias móviles clave y la corrección "
        "desde máximos anuales, junto con los ETFs **Long / Short** disponibles."
    )

    if not results:
        st.info("No hay acciones que coincidan con los filtros laterales actuales.")
        return

    has_any_ema = any(
        r.quote is not None
        and any(v is not None for v in (r.quote.ema_20, r.quote.ema_50, r.quote.ema_200, r.quote.high_52w))
        for r in results
    )
    if not has_any_ema:
        st.warning(
            "Tu caché local aún no contiene datos de EMAs / 52W. Haz clic en **Actualizar** "
            "(arriba a la derecha) para descargarlos desde TradingView."
        )
        return

    summary = compute_ema_summary(results)

    k1, k2, k3, k4 = st.columns(4)
    k1.metric(
        "Alineación Alcista",
        f"{summary['bullish_aligned']}",
        "P > EMA20 > EMA50 > EMA200",
        delta_color="off",
    )
    k2.metric(
        "Sobre EMA200",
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
        f"{summary['bearish_aligned']} alineación bajista",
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

    ema_df = ema_matrix_to_dataframe(results)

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
        st.info(f"Ninguna acción del universo filtrado cumple **{ema_mode}**.")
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
            "Ticker": st.column_config.TextColumn("Ticker", width="small"),
            "Empresa": st.column_config.TextColumn("Empresa", width="medium"),
            "Sector": st.column_config.TextColumn("Sector", width="medium"),
            "Precio": st.column_config.NumberColumn("Precio", format="%,.2f"),
            "Moneda": st.column_config.TextColumn("Moneda", width="small"),
            "EMA20": st.column_config.NumberColumn("EMA20", format="%,.2f", width="small"),
            "Δ EMA20 (%)": st.column_config.NumberColumn("Δ EMA20", format="%+.1f%%", width="small"),
            "EMA50": st.column_config.NumberColumn("EMA50", format="%,.2f", width="small"),
            "Δ EMA50 (%)": st.column_config.NumberColumn("Δ EMA50", format="%+.1f%%", width="small"),
            "EMA200": st.column_config.NumberColumn("EMA200", format="%,.2f", width="small"),
            "Δ EMA200 (%)": st.column_config.NumberColumn("Δ EMA200", format="%+.1f%%", width="small"),
            "Estructura": st.column_config.TextColumn("Estructura", width="medium"),
            "Máx 52W": st.column_config.NumberColumn("Máx 52W", format="%,.2f", width="small"),
            "Drawdown 52W (%)": st.column_config.NumberColumn("DD 52W", format="%.1f%%", width="small"),
            "ETFs Long": st.column_config.TextColumn("ETFs Long", width="medium"),
            "ETFs Short": st.column_config.TextColumn("ETFs Short", width="medium"),
        },
    )

    chart_df = ema_df[["Ticker", metric_col]].dropna().copy()
    if not chart_df.empty:
        st.markdown(f"#### Comparativa visual — `{metric_col}`")
        chart_df["Sentido"] = chart_df[metric_col].apply(
            lambda v: "Positivo (≥ 0%)" if v >= 0 else "Negativo (< 0%)"
        )
        bars = (
            alt.Chart(chart_df)
            .mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3)
            .encode(
                x=alt.X("Ticker:N", sort=chart_df["Ticker"].tolist(), title=None),
                y=alt.Y(f"{metric_col}:Q", title=metric_col),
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
) -> None:
    """Render the unified Análisis Técnico tab with separate RSI and EMAs spaces."""
    section = (
        st.segmented_control(
            "Sección de Análisis Técnico",
            options=["Monitor RSI (Multi-TF)", "EMAs y Drawdown 52W"],
            default="Monitor RSI (Multi-TF)",
            key="tech_active_subview",
            label_visibility="collapsed",
        )
        or "Monitor RSI (Multi-TF)"
    )

    st.markdown("")
    if section == "Monitor RSI (Multi-TF)":
        render_rsi_view(results=results, active_timeframe=active_timeframe)
    else:
        _render_ema_workspace(results=results)

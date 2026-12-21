"""Dedicated Multi-Timeframe RSI(14) Monitor tab (1H, 4H, 1D, 1W)."""

from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

from core.models import ScreenerStockResult
from core.screener import compute_rsi_summary, rsi_matrix_to_dataframe


def _style_rsi_cell(val: object) -> str:
    if val is None or pd.isna(val):
        return "color: #64748B;"
    num = float(val)
    if num <= 30.0:
        return "color: #00E676; background-color: rgba(0, 230, 118, 0.14); font-weight: 700;"
    if num >= 70.0:
        return "color: #FF5252; background-color: rgba(255, 82, 82, 0.16); font-weight: 700;"
    if num <= 40.0:
        return "color: #6EE7B7;"
    if num >= 60.0:
        return "color: #FCA5A5;"
    return "color: #E2E8F0;"


def _style_confluence(val: object) -> str:
    text = str(val or "")
    if text.startswith("Sobreventa"):
        return "color: #00E676; font-weight: 700;"
    if text.startswith("Sobrecompra"):
        return "color: #FF5252; font-weight: 700;"
    return "color: #94A3B8;"


def render_rsi_view(
    results: list[ScreenerStockResult],
    active_timeframe: str = "1D",
) -> None:
    """Render the dedicated Multi-Timeframe RSI Monitor (1H, 4H, 1D, 1W)."""
    st.markdown("### Monitor RSI (14) — Multi-Temporalidad (`1H · 4H · 1D · 1W`)")
    st.caption(
        "Escaneo rápido de sobreventa (**≤ 30**, verde) y sobrecompra (**≥ 70**, rojo) "
        "en temporalidades altas, junto con los ETFs **Long / Short** vinculados a cada acción."
    )

    if not results:
        st.info("No hay acciones que coincidan con los filtros laterales actuales.")
        return

    has_any_rsi = any(
        r.quote is not None
        and any(v is not None for v in (r.quote.rsi_1h, r.quote.rsi_4h, r.quote.rsi_1d, r.quote.rsi_1w))
        for r in results
    )
    if not has_any_rsi:
        st.warning(
            "Tu caché local aún no contiene valores de RSI(14). Haz clic en el botón **Actualizar** "
            "(arriba a la derecha) para descargar 1H, 4H, 1D y 1W desde TradingView."
        )
        return

    summary = compute_rsi_summary(results, timeframe=active_timeframe)

    k1, k2, k3, k4 = st.columns(4)
    k1.metric(
        f"Sobreventa RSI {active_timeframe} (≤ 30)",
        f"{summary['oversold']}",
        f"de {len(results)} acciones",
        delta_color="off",
    )
    k2.metric(
        f"Sobrecompra RSI {active_timeframe} (≥ 70)",
        f"{summary['overbought']}",
        f"{summary['neutral']} en zona neutral",
        delta_color="off",
    )
    k3.metric(
        "Confluencia Sobreventa (≥2 TFs)",
        f"{summary['multi_tf_oversold']}",
        "1H / 4H / 1D / 1W",
        delta_color="off",
    )
    k4.metric(
        "Confluencia Sobrecompra (≥2 TFs)",
        f"{summary['multi_tf_overbought']}",
        "1H / 4H / 1D / 1W",
        delta_color="off",
    )

    st.markdown("")

    # Quick view & sorting controls (all button-based, zero editable inputs)
    ctrl_left, ctrl_mid, ctrl_right = st.columns([2.2, 1.5, 1.3], vertical_alignment="center")
    with ctrl_left:
        quick_mode = st.segmented_control(
            "Vista rápida",
            options=["Todos", "Sobreventa (≤30)", "Sobrecompra (≥70)", "Confluencias"],
            default="Todos",
            key="rsi_tab_quick_mode",
        ) or "Todos"
    with ctrl_mid:
        sort_tf = st.segmented_control(
            "Ordenar por temporalidad",
            options=["1H", "4H", "1D", "1W"],
            default=active_timeframe if active_timeframe in ("1H", "4H", "1D", "1W") else "1D",
            key="rsi_tab_sort_tf",
        ) or active_timeframe
    with ctrl_right:
        sort_dir = st.segmented_control(
            "Orden",
            options=["Menor a mayor", "Mayor a menor"],
            default="Menor a mayor",
            key="rsi_tab_sort_dir",
        ) or "Menor a mayor"

    matrix_df = rsi_matrix_to_dataframe(results)
    sort_col = f"RSI {sort_tf}"

    if quick_mode == "Sobreventa (≤30)":
        matrix_df = matrix_df[matrix_df[sort_col].notna() & (matrix_df[sort_col] <= 30.0)]
    elif quick_mode == "Sobrecompra (≥70)":
        matrix_df = matrix_df[matrix_df[sort_col].notna() & (matrix_df[sort_col] >= 70.0)]
    elif quick_mode == "Confluencias":
        matrix_df = matrix_df[matrix_df["Confluencia"].str.contains("/", na=False)]

    if matrix_df.empty:
        st.info(
            f"Ninguna acción del universo filtrado cumple el criterio **{quick_mode}** en `{sort_col}`."
        )
        return

    ascending = sort_dir == "Menor a mayor"
    matrix_df = matrix_df.sort_values(by=sort_col, ascending=ascending, na_position="last")

    rsi_cols = ["RSI 1H", "RSI 4H", "RSI 1D", "RSI 1W"]
    styled = (
        matrix_df.style.map(_style_rsi_cell, subset=rsi_cols)
        .map(_style_confluence, subset=["Confluencia"])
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
            "Cambio 1D (%)": st.column_config.NumberColumn("1D %", format="%+.2f%%"),
            "RSI 1H": st.column_config.NumberColumn("RSI 1H", format="%.1f", width="small"),
            "RSI 4H": st.column_config.NumberColumn("RSI 4H", format="%.1f", width="small"),
            "RSI 1D": st.column_config.NumberColumn("RSI 1D", format="%.1f", width="small"),
            "RSI 1W": st.column_config.NumberColumn("RSI 1W", format="%.1f", width="small"),
            "Confluencia": st.column_config.TextColumn("Confluencia", width="medium"),
            "ETFs Long": st.column_config.TextColumn("ETFs Long", width="medium"),
            "ETFs Short": st.column_config.TextColumn("ETFs Short", width="medium"),
        },
    )

    # Visual RSI distribution bar chart with 30 / 70 threshold lines
    chart_df = matrix_df[["Ticker", sort_col]].dropna().copy()
    if not chart_df.empty:
        st.markdown(f"#### Distribución visual de `{sort_col}` (líneas guía en 30 y 70)")
        chart_df["Zona"] = chart_df[sort_col].apply(
            lambda v: "Sobreventa (≤30)" if v <= 30.0 else ("Sobrecompra (≥70)" if v >= 70.0 else "Neutral")
        )
        bars = (
            alt.Chart(chart_df)
            .mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3)
            .encode(
                x=alt.X("Ticker:N", sort=chart_df["Ticker"].tolist(), title=None),
                y=alt.Y(f"{sort_col}:Q", scale=alt.Scale(domain=[0, 100]), title=sort_col),
                color=alt.Color(
                    "Zona:N",
                    scale=alt.Scale(
                        domain=["Sobreventa (≤30)", "Neutral", "Sobrecompra (≥70)"],
                        range=["#00E676", "#38BDF8", "#FF5252"],
                    ),
                    legend=alt.Legend(orient="top", title=None),
                ),
                tooltip=[
                    alt.Tooltip("Ticker:N"),
                    alt.Tooltip(f"{sort_col}:Q", format=".1f"),
                    alt.Tooltip("Zona:N"),
                ],
            )
        )
        ref_lines = (
            alt.Chart(pd.DataFrame({"y": [30, 70], "label": ["Sobreventa (30)", "Sobrecompra (70)"]}))
            .mark_rule(strokeDash=[5, 4], strokeWidth=1.5)
            .encode(
                y="y:Q",
                color=alt.Color(
                    "label:N",
                    scale=alt.Scale(
                        domain=["Sobreventa (30)", "Sobrecompra (70)"],
                        range=["#00E676", "#FF5252"],
                    ),
                    legend=None,
                ),
            )
        )
        layered = (
            (bars + ref_lines)
            .properties(height=250)
            .configure_view(strokeWidth=0)
            .configure_axis(labelColor="#CBD5E1", titleColor="#94A3B8", gridColor="#1E293B")
            .configure_legend(labelColor="#E2E8F0")
        )
        st.altair_chart(layered, width="stretch")

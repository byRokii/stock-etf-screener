"""Sidebar filter controls for the Stock & ETF Screener.

All controls operate purely on local cached data in milliseconds.
"""

from __future__ import annotations

from typing import Optional

import streamlit as st

from core.models import ETFCatalogEntry, ScreenerFilters, StockCatalogEntry, UserSettings


def _reset_filter_state(settings: UserSettings) -> None:
    st.session_state["flt_search"] = ""
    st.session_state["flt_sectors"] = []
    st.session_state["flt_sub_segment_tags"] = []
    st.session_state["flt_sub_segment_query"] = ""
    st.session_state["flt_platforms"] = []
    st.session_state["flt_single_stock"] = False
    st.session_state["flt_directions"] = []
    st.session_state["flt_leverages"] = []
    st.session_state["flt_use_price"] = False
    st.session_state["flt_min_price"] = 0.0
    st.session_state["flt_max_price"] = 2000.0
    st.session_state["flt_use_change"] = False
    st.session_state["flt_min_change"] = -50.0
    st.session_state["flt_max_change"] = 50.0
    st.session_state["flt_use_premarket"] = False
    st.session_state["flt_min_premarket"] = -25.0
    st.session_state["flt_max_premarket"] = 25.0
    st.session_state["flt_min_rvol"] = 0.0
    st.session_state["flt_rsi_tf"] = "1D"
    st.session_state["flt_rsi_zone"] = "Todas"
    st.session_state["flt_use_rsi_range"] = False
    st.session_state["flt_min_rsi"] = 0.0
    st.session_state["flt_max_rsi"] = 100.0
    st.session_state["flt_ema_tf"] = "1D"
    st.session_state["tech_ema_tf"] = "1D"
    st.session_state["flt_ema_pos"] = "Todas"
    st.session_state["flt_use_dd52"] = False
    st.session_state["flt_dd52_range"] = (-90.0, 0.0)
    st.session_state["flt_earnings_win"] = "Todos"
    st.session_state["flt_min_etf_avg_vol"] = int(settings.default_min_etf_avg_volume)
    st.session_state["flt_min_etf_dvol_m"] = round(
        settings.default_min_etf_dollar_volume / 1_000_000.0, 2
    )
    st.session_state["flt_hide_illiquid"] = False


def render_sidebar(
    catalog_entries: list[StockCatalogEntry],
    settings: UserSettings,
    etf_catalog: Optional[list[ETFCatalogEntry]] = None,
) -> ScreenerFilters:
    """Render sidebar filter controls and return a validated ScreenerFilters object."""
    etfs_list = etf_catalog or []
    all_sectors = sorted(
        {e.sector for e in catalog_entries} | {e.category for e in etfs_list if e.category}
    )
    all_sub_segment_tags = sorted(
        {tag for e in catalog_entries for tag in e.sub_segment_tags},
        key=str.lower,
    )
    all_platforms = sorted(
        {p for e in catalog_entries for p in e.tradable_on}
        | {p for e in etfs_list for p in e.tradable_on}
    )
    all_leverages = sorted(
        {etf.leverage for e in catalog_entries for etf in e.etfs}
        | {e.leverage for e in etfs_list if e.leverage},
        key=lambda s: float(s.rstrip("xX") or 0),
    )

    if "flt_min_etf_avg_vol" not in st.session_state:
        _reset_filter_state(settings)

    with st.sidebar:
        st.markdown("### Filtros del Screener")
        st.caption("Ejecución instantánea sobre caché SQLite local.")

        search_query = st.text_input(
            "Buscar ticker, empresa o ETF",
            key="flt_search",
            placeholder="Ej. NVDA, NVDL, QQQ, Semiconductors...",
        )

        sectors = st.multiselect(
            "Sector / Categoría",
            options=all_sectors,
            key="flt_sectors",
            placeholder="Todos los sectores y categorías",
        )

        sub_segment_tags = st.multiselect(
            "Sub-segmento (etiquetas)",
            options=all_sub_segment_tags,
            key="flt_sub_segment_tags",
            placeholder="Ej. AI, Cloud, Search, Data Center...",
        )

        sub_segment_query = st.text_input(
            "Sub-segmento (filtro de texto)",
            key="flt_sub_segment_query",
            placeholder="Ej. Cloud, HBM, Bitcoin...",
        )

        tradable_on = st.multiselect(
            "Plataforma / Disponibilidad",
            options=all_platforms,
            key="flt_platforms",
            placeholder="Ej. Bitunix, NASDAQ",
        )

        st.divider()
        st.markdown("#### Filtros de ETFs Vinculados")

        only_single_stock = st.checkbox(
            "Solo acciones con ETF Single-Stock",
            key="flt_single_stock",
        )

        col_d, col_l = st.columns(2)
        with col_d:
            etf_directions = st.multiselect(
                "Dirección",
                options=["Long", "Short"],
                key="flt_directions",
                placeholder="Todas",
            )
        with col_l:
            etf_leverages = st.multiselect(
                "Apalanc.",
                options=all_leverages,
                key="flt_leverages",
                placeholder="Todos",
            )

        st.divider()
        st.markdown("#### Liquidez de ETFs (Obligatorio)")

        min_etf_avg_vol = st.number_input(
            "Volumen promedio mín. (acciones/día)",
            min_value=0,
            step=25_000,
            key="flt_min_etf_avg_vol",
            help="ETFs por debajo de este umbral se marcan o se ocultan.",
        )

        min_etf_dvol_m = st.number_input(
            "Dollar Volume mín. (USD Millones)",
            min_value=0.0,
            step=0.5,
            format="%.2f",
            key="flt_min_etf_dvol_m",
            help="Ej. 1.00 = $1,000,000 negociados.",
        )

        hide_illiquid = st.toggle(
            "Ocultar ETFs ilíquidos",
            key="flt_hide_illiquid",
            help="Si está desactivado, los ETFs ilíquidos se muestran con una insignia de advertencia.",
        )

        st.divider()
        st.markdown("#### Filtros Cuantitativos (Acción)")

        min_rvol_val = st.number_input(
            "RVOL mínimo",
            min_value=0.0,
            max_value=20.0,
            step=0.1,
            format="%.2f",
            key="flt_min_rvol",
            help="0.00 = sin filtro. 1.50 = volumen relativo alto.",
        )

        use_price = st.checkbox("Filtrar rango de precio ($)", key="flt_use_price")
        min_price = None
        max_price = None
        if use_price:
            p1, p2 = st.columns(2)
            with p1:
                min_price = st.number_input("Mín $", min_value=0.0, step=10.0, key="flt_min_price")
            with p2:
                max_price = st.number_input("Máx $", min_value=0.0, step=10.0, key="flt_max_price")

        use_change = st.checkbox("Filtrar cambio intradía (%)", key="flt_use_change")
        min_change = None
        max_change = None
        if use_change:
            c1, c2 = st.columns(2)
            with c1:
                min_change = st.number_input("Mín %", step=0.5, format="%.1f", key="flt_min_change")
            with c2:
                max_change = st.number_input("Máx %", step=0.5, format="%.1f", key="flt_max_change")

        use_premarket = st.checkbox("Filtrar cambio Pre-Market (%)", key="flt_use_premarket")
        min_premarket = None
        max_premarket = None
        if use_premarket:
            pm1, pm2 = st.columns(2)
            with pm1:
                min_premarket = st.number_input(
                    "PM Mín %", step=0.5, format="%.1f", key="flt_min_premarket"
                )
            with pm2:
                max_premarket = st.number_input(
                    "PM Máx %", step=0.5, format="%.1f", key="flt_max_premarket"
                )

        st.divider()
        st.markdown("#### Filtros de RSI (14)")
        rsi_tf_picked = st.segmented_control(
            "Temporalidad RSI",
            options=["1H", "4H", "1D", "1W"],
            key="flt_rsi_tf",
        )
        rsi_timeframe = rsi_tf_picked or "1D"

        rsi_zone = st.radio(
            "Zona RSI",
            options=["Todas", "Sobreventa (<=30)", "Neutral (30-70)", "Sobrecompra (>=70)"],
            key="flt_rsi_zone",
        )

        use_rsi_range = st.checkbox("Rango RSI personalizado (0–100)", key="flt_use_rsi_range")
        min_rsi = None
        max_rsi = None
        if use_rsi_range:
            r1, r2 = st.columns(2)
            with r1:
                min_rsi = st.number_input(
                    "RSI Mín", min_value=0.0, max_value=100.0, step=1.0, format="%.1f", key="flt_min_rsi"
                )
            with r2:
                max_rsi = st.number_input(
                    "RSI Máx", min_value=0.0, max_value=100.0, step=1.0, format="%.1f", key="flt_max_rsi"
                )

        st.divider()
        st.markdown("#### EMAs (Multi-TF), Drawdown 52W y Earnings")

        if "flt_ema_tf" not in st.session_state:
            st.session_state["flt_ema_tf"] = "1D"

        def _sync_ema_tf_from_sidebar() -> None:
            picked = st.session_state.get("flt_ema_tf") or "1D"
            st.session_state["flt_ema_tf"] = picked
            st.session_state["tech_ema_tf"] = picked

        ema_tf_picked = st.segmented_control(
            "Temporalidad EMAs",
            options=["1H", "4H", "1D", "1W"],
            key="flt_ema_tf",
            on_change=_sync_ema_tf_from_sidebar,
        )
        ema_timeframe = ema_tf_picked or "1D"

        ema_position = st.radio(
            f"Posición respecto a EMAs ({ema_timeframe})",
            options=[
                "Todas",
                "Sobre EMA20",
                "Sobre EMA50",
                "Sobre EMA200",
                "Bajo EMA200",
                "Alineación Alcista (20>50>200)",
                "Alineación Bajista (20<50<200)",
            ],
            key="flt_ema_pos",
        )

        use_dd52 = st.checkbox(
            "Filtrar Drawdown desde máx. 52W (%)",
            key="flt_use_dd52",
            help="Ej. -50% a -15% muestra acciones que han corregido entre 15% y 50% desde su máximo anual.",
        )
        min_dd52 = None
        max_dd52 = None
        if use_dd52:
            dd_low, dd_high = st.slider(
                "Rango Drawdown 52W (%)",
                min_value=-95.0,
                max_value=0.0,
                step=1.0,
                key="flt_dd52_range",
            )
            min_dd52, max_dd52 = float(dd_low), float(dd_high)

        earnings_win_picked = st.segmented_control(
            "Próximo Earnings",
            options=["Todos", "≤ 7d", "≤ 14d", "≤ 30d"],
            key="flt_earnings_win",
        )
        earnings_days_map = {"≤ 7d": 7, "≤ 14d": 14, "≤ 30d": 30}
        earnings_within_days = earnings_days_map.get(earnings_win_picked or "Todos")

        st.divider()
        st.button(
            "Restablecer filtros",
            width="stretch",
            key="btn_reset_filters",
            on_click=_reset_filter_state,
            args=(settings,),
        )

    return ScreenerFilters(
        search_query=search_query,
        sectors=sectors,
        sub_segment_query=sub_segment_query,
        sub_segment_tags=sub_segment_tags,
        tradable_on=tradable_on,
        only_with_single_stock_etf=only_single_stock,
        etf_directions=etf_directions,  # type: ignore[arg-type]
        etf_leverages=etf_leverages,
        min_price=min_price,
        max_price=max_price,
        min_change_pct=min_change,
        max_change_pct=max_change,
        min_premarket_pct=min_premarket,
        max_premarket_pct=max_premarket,
        min_rvol=min_rvol_val if min_rvol_val > 0 else None,
        rsi_timeframe=rsi_timeframe,  # type: ignore[arg-type]
        rsi_zone=rsi_zone,  # type: ignore[arg-type]
        min_rsi=min_rsi,
        max_rsi=max_rsi,
        ema_timeframe=ema_timeframe,  # type: ignore[arg-type]
        ema_position=ema_position,  # type: ignore[arg-type]
        min_drawdown_52w_pct=min_dd52,
        max_drawdown_52w_pct=max_dd52,
        earnings_within_days=earnings_within_days,
        min_etf_avg_volume=float(min_etf_avg_vol),
        min_etf_dollar_volume=float(min_etf_dvol_m) * 1_000_000.0,
        hide_illiquid_etfs=hide_illiquid,
    )

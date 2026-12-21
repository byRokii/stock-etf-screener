"""Sidebar filter controls for the Stock & ETF Screener.

All controls operate purely on local cached data in milliseconds.
"""

from __future__ import annotations

import streamlit as st

from core.models import ScreenerFilters, StockCatalogEntry, UserSettings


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
    st.session_state["flt_min_etf_avg_vol"] = int(settings.default_min_etf_avg_volume)
    st.session_state["flt_min_etf_dvol_m"] = round(
        settings.default_min_etf_dollar_volume / 1_000_000.0, 2
    )
    st.session_state["flt_hide_illiquid"] = False


def render_sidebar(
    catalog_entries: list[StockCatalogEntry],
    settings: UserSettings,
) -> ScreenerFilters:
    """Render sidebar filter controls and return a validated ScreenerFilters object."""
    all_sectors = sorted({e.sector for e in catalog_entries})
    all_sub_segment_tags = sorted(
        {tag for e in catalog_entries for tag in e.sub_segment_tags},
        key=str.lower,
    )
    all_platforms = sorted({p for e in catalog_entries for p in e.tradable_on})
    all_leverages = sorted(
        {etf.leverage for e in catalog_entries for etf in e.etfs},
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
            placeholder="Ej. NVDA, NVDL, Semiconductors...",
        )

        sectors = st.multiselect(
            "Sector",
            options=all_sectors,
            key="flt_sectors",
            placeholder="Todos los sectores",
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
        if st.button("Restablecer filtros", width="stretch"):
            _reset_filter_state(settings)
            st.rerun()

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
        min_etf_avg_volume=float(min_etf_avg_vol),
        min_etf_dollar_volume=float(min_etf_dvol_m) * 1_000_000.0,
        hide_illiquid_etfs=hide_illiquid,
    )

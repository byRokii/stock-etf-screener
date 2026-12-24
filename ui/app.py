"""Main Streamlit entrypoint for Stock & ETF Screener (dark-mode desktop dashboard)."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Ensure project root is importable when run directly via `streamlit run ui/app.py`
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import streamlit as st

from core.cache import MarketCache
from core.catalog import CatalogManager, SettingsManager
from core.exporter import export_combined_to_csv, export_combined_to_markdown
from core.fetcher import MarketDataService
from core.screener import (
    combined_screener_to_dataframe,
    compute_combined_kpis,
    screen_etfs,
    screen_stocks,
)
from core.updater import get_app_version
from ui.earnings_view import render_earnings_view
from ui.settings_view import render_settings_view
from ui.sidebar import render_sidebar
from ui.technical_view import render_technical_view
from ui.trades_view import render_trades_view

st.set_page_config(
    page_title="Stock & ETF Screener",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

_CUSTOM_CSS = """
<style>
  [data-testid="stAppDeployButton"] {
    display: none;
  }
  .block-container {
    padding-top: 3.4rem;
    padding-bottom: 2rem;
    max-width: 1520px;
  }
  [data-testid="stMetric"] {
    background-color: #131926;
    border: 1px solid #1E293B;
    border-radius: 10px;
    padding: 12px 14px;
  }
  [data-testid="stMetricLabel"] {
    color: #94A3B8;
    font-size: 0.78rem;
    font-weight: 600;
    letter-spacing: 0.02em;
  }
  [data-testid="stMetricValue"] {
    color: #F8FAFC;
    font-size: 1.4rem;
    font-weight: 700;
  }
  .status-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 6px 12px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 600;
    border: 1px solid #1E293B;
    background: #131926;
    color: #CBD5E1;
    white-space: nowrap;
  }
  .version-badge {
    display: inline-flex;
    align-items: center;
    padding: 3px 9px;
    border-radius: 6px;
    font-size: 12px;
    font-weight: 700;
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    letter-spacing: 0.03em;
    border: 1px solid rgba(0, 212, 170, 0.35);
    background: rgba(0, 212, 170, 0.10);
    color: #00D4AA;
    white-space: nowrap;
    line-height: 1.2;
  }
  .status-dot-live {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: #00D4AA;
    display: inline-block;
    flex-shrink: 0;
  }
  .status-dot-pulse {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: #00E676;
    display: inline-block;
    flex-shrink: 0;
    box-shadow: 0 0 0 0 rgba(0, 230, 118, 0.7);
    animation: screener-pulse 2s infinite;
  }
  @keyframes screener-pulse {
    0% { box-shadow: 0 0 0 0 rgba(0, 230, 118, 0.7); }
    70% { box-shadow: 0 0 0 7px rgba(0, 230, 118, 0); }
    100% { box-shadow: 0 0 0 0 rgba(0, 230, 118, 0); }
  }
  .status-dot-cache {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: #FBBF24;
    display: inline-block;
    flex-shrink: 0;
  }
</style>
"""


_REFRESH_LABEL_TO_SECONDS = {
    "Manual": 0,
    "15s": 15,
    "30s": 30,
    "1m": 60,
    "5m": 300,
    "15m": 900,
}
_REFRESH_SECONDS_TO_LABEL = {v: k for k, v in _REFRESH_LABEL_TO_SECONDS.items()}

_CFG_LABEL_TO_SECONDS = {
    "Manual": 0,
    "15s": 15,
    "30s": 30,
    "1 min": 60,
    "5 min": 300,
    "15 min": 900,
}
_CFG_SECONDS_TO_LABEL = {v: k for k, v in _CFG_LABEL_TO_SECONDS.items()}
_TV_TECHNICALS_REFRESH_SECONDS = 300


def _seconds_to_hdr_label(seconds: int) -> str:
    if seconds in _REFRESH_SECONDS_TO_LABEL:
        return _REFRESH_SECONDS_TO_LABEL[seconds]
    return "15m" if seconds > 0 else "Manual"


def _seconds_to_cfg_label(seconds: int) -> str:
    if seconds in _CFG_SECONDS_TO_LABEL:
        return _CFG_SECONDS_TO_LABEL[seconds]
    return "15 min" if seconds > 0 else "Manual"


def _apply_auto_refresh_seconds(new_sec: int) -> None:
    """Persist new auto-refresh interval and keep both header and Settings widgets synced."""
    settings_mgr, _, _, _ = _get_services()
    settings = st.session_state["user_settings"]
    hdr_lbl = _seconds_to_hdr_label(new_sec)
    cfg_lbl = _seconds_to_cfg_label(new_sec)

    # Always synchronize both widget keys before the next render pass
    st.session_state["hdr_auto_refresh_ctrl"] = hdr_lbl
    st.session_state["cfg_auto_refresh_sec"] = cfg_lbl

    if new_sec != settings.effective_auto_refresh_seconds:
        updated = settings.model_copy(
            update={
                "auto_refresh_seconds": int(new_sec),
                "auto_refresh_minutes": int(new_sec // 60) if new_sec >= 60 else 0,
            }
        )
        settings_mgr.save(updated)
        st.session_state["user_settings"] = updated
        st.toast(
            f"Auto-refresco en tiempo real activado cada {hdr_lbl}."
            if new_sec > 0
            else "Auto-refresco desactivado (modo manual)."
        )


def _on_header_refresh_change() -> None:
    picked = st.session_state.get("hdr_auto_refresh_ctrl") or "Manual"
    _apply_auto_refresh_seconds(_REFRESH_LABEL_TO_SECONDS.get(picked, 0))


def _on_settings_refresh_change() -> None:
    picked = st.session_state.get("cfg_auto_refresh_sec") or "Manual"
    _apply_auto_refresh_seconds(_CFG_LABEL_TO_SECONDS.get(picked, 0))


def _format_timestamp(iso_ts: str | None) -> str:
    if not iso_ts:
        return "Sin actualizar"
    try:
        dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        local_dt = dt.astimezone()
        offset = local_dt.utcoffset()
        if offset is not None:
            total_mins = int(offset.total_seconds() // 60)
            sign = "+" if total_mins >= 0 else "-"
            hrs, mins = divmod(abs(total_mins), 60)
            tz_label = f"UTC{sign}{hrs}" if mins == 0 else f"UTC{sign}{hrs}:{mins:02d}"
        else:
            tz_label = "UTC"
        return f"{local_dt.strftime('%Y-%m-%d %H:%M:%S')} ({tz_label})"
    except ValueError:
        return iso_ts


def _seconds_since(iso_ts: str | None) -> float | None:
    if not iso_ts:
        return None
    try:
        dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        delta = datetime.now(timezone.utc) - dt.astimezone(timezone.utc)
        return delta.total_seconds()
    except ValueError:
        return None


def _get_services() -> tuple[SettingsManager, CatalogManager, MarketCache, MarketDataService]:
    if "svc_bundle" not in st.session_state:
        settings_mgr = SettingsManager()
        catalog_mgr = CatalogManager()
        cache = MarketCache()
        data_service = MarketDataService(cache=cache)
        st.session_state["svc_bundle"] = (settings_mgr, catalog_mgr, cache, data_service)
    return st.session_state["svc_bundle"]


def _bootstrap_state() -> None:
    """Initialize settings, catalog (with non-blocking remote sync), and local cache snapshot."""
    settings_mgr, catalog_mgr, cache, data_service = _get_services()

    if "user_settings" not in st.session_state:
        st.session_state["user_settings"] = settings_mgr.load()
    settings = st.session_state["user_settings"]

    if "catalog_entries" not in st.session_state or "etf_catalog" not in st.session_state:
        entries, sync_res = catalog_mgr.load_catalog(
            remote_url=settings.remote_catalog_url,
            attempt_remote_sync=bool(settings.remote_catalog_url.strip()),
            timeout=5.0,
        )
        st.session_state["catalog_entries"] = entries
        st.session_state["etf_catalog"] = list(catalog_mgr.last_etf_catalog)
        st.session_state["catalog_sync_result"] = sync_res

    # Load from SQLite cache; only hit network automatically on cold empty cache
    if "quotes_cache" not in st.session_state:
        if not cache.has_cached_quotes():
            with st.spinner("Cargando cotizaciones iniciales en tiempo real..."):
                report = data_service.refresh(
                    catalog_entries=st.session_state["catalog_entries"],
                    finnhub_api_key=settings.finnhub_api_key,
                    include_finnhub=bool(settings.finnhub_api_key.strip()),
                    etf_catalog=st.session_state.get("etf_catalog"),
                )
                st.session_state["last_refresh_source"] = "live" if report.success else "cache"
                st.session_state["last_refresh_errors"] = report.errors
                if report.success:
                    st.session_state["last_full_tv_refresh_at"] = report.refreshed_at
        else:
            st.session_state["last_refresh_source"] = "cache"
            st.session_state["last_refresh_errors"] = []

        st.session_state["quotes_cache"] = cache.get_all_quotes()
        st.session_state["earnings_cache"] = cache.get_all_earnings()
        st.session_state["cache_metadata"] = cache.get_metadata()


def _refresh_market_data(
    include_finnhub: bool = True,
    quiet: bool = False,
    fast_live_only: bool = False,
) -> None:
    _, _, cache, data_service = _get_services()
    settings = st.session_state["user_settings"]
    entries = st.session_state["catalog_entries"]
    etf_catalog = st.session_state.get("etf_catalog")

    if fast_live_only:
        report = data_service.refresh_live_prices_only(
            catalog_entries=entries,
            etf_catalog=etf_catalog,
        )
    elif quiet:
        report = data_service.refresh(
            catalog_entries=entries,
            finnhub_api_key=settings.finnhub_api_key,
            include_finnhub=False,
            etf_catalog=etf_catalog,
        )
        if report.success:
            st.session_state["last_full_tv_refresh_at"] = report.refreshed_at
    else:
        with st.spinner("Actualizando precios en tiempo real e indicadores..."):
            report = data_service.refresh(
                catalog_entries=entries,
                finnhub_api_key=settings.finnhub_api_key,
                include_finnhub=include_finnhub and bool(settings.finnhub_api_key.strip()),
                etf_catalog=etf_catalog,
            )
            if report.success:
                st.session_state["last_full_tv_refresh_at"] = report.refreshed_at

    st.session_state["quotes_cache"] = cache.get_all_quotes()
    st.session_state["earnings_cache"] = cache.get_all_earnings()
    st.session_state["cache_metadata"] = cache.get_metadata()
    st.session_state["last_refresh_source"] = "live" if report.success else "cache"
    st.session_state["last_refresh_errors"] = report.errors

    if report.success and not quiet:
        if report.realtime_overlaid > 0:
            msg = f"Actualizados {report.quotes_fetched} activos ({report.realtime_overlaid} en tiempo real)."
        else:
            msg = f"Actualizados {report.quotes_fetched} activos desde TradingView."
        if report.finnhub_enriched > 0:
            msg += f" Finnhub: {report.finnhub_enriched} acciones."
        st.toast(msg)
    elif report.errors and not quiet:
        st.error(" | ".join(report.errors))


def _sync_remote_catalog(remote_url: str) -> None:
    _, catalog_mgr, _, _ = _get_services()
    with st.spinner("Sincronizando catálogo remoto..."):
        entries, res = catalog_mgr.sync_remote_catalog(remote_url=remote_url, timeout=5.0)
    st.session_state["catalog_entries"] = entries
    st.session_state["etf_catalog"] = list(catalog_mgr.last_etf_catalog)
    st.session_state["catalog_sync_result"] = res
    if res.remote_synced:
        st.success(res.message)
    else:
        st.warning(res.message)


def _mount_auto_refresh_timer(interval_seconds: int) -> None:
    """Run a live background timer fragment that refreshes real-time prices on screen."""
    if interval_seconds <= 0:
        return

    @st.fragment(run_every=timedelta(seconds=interval_seconds))
    def _live_refresh_tick() -> None:
        current_seq = st.session_state.get("_app_run_seq", 0)
        is_scheduled_tick = st.session_state.get("_last_tick_seen_run") == current_seq
        st.session_state["_last_tick_seen_run"] = current_seq

        meta = st.session_state.get("cache_metadata", {})
        elapsed = _seconds_since(meta.get("last_market_refresh_at"))

        # Scheduled timer ticks always refresh; inline full-app runs only refresh if cache is stale
        should_refresh = is_scheduled_tick or elapsed is None or elapsed >= interval_seconds
        if should_refresh:
            tv_elapsed = _seconds_since(st.session_state.get("last_full_tv_refresh_at"))
            use_fast_live = tv_elapsed is not None and tv_elapsed < _TV_TECHNICALS_REFRESH_SECONDS
            _refresh_market_data(
                include_finnhub=False,
                quiet=True,
                fast_live_only=use_fast_live,
            )
            st.rerun(scope="app")

    _live_refresh_tick()


def main() -> None:
    st.session_state["_app_run_seq"] = st.session_state.get("_app_run_seq", 0) + 1
    st.markdown(_CUSTOM_CSS, unsafe_allow_html=True)
    _bootstrap_state()

    settings_mgr, catalog_mgr, _, _ = _get_services()
    settings = st.session_state["user_settings"]
    catalog_entries = st.session_state["catalog_entries"]
    etf_catalog = st.session_state.get("etf_catalog", [])
    quotes = st.session_state["quotes_cache"]
    earnings_map = st.session_state["earnings_cache"]
    meta = st.session_state["cache_metadata"]

    # Sidebar filters (always instant against local cache)
    filters = render_sidebar(
        catalog_entries=catalog_entries,
        settings=settings,
        etf_catalog=etf_catalog,
    )

    # Top header bar with live auto-refresh toggle, freshness badge & manual refresh button
    active_refresh_sec = settings.effective_auto_refresh_seconds
    if "hdr_auto_refresh_ctrl" not in st.session_state:
        st.session_state["hdr_auto_refresh_ctrl"] = _seconds_to_hdr_label(active_refresh_sec)
    if "cfg_auto_refresh_sec" not in st.session_state:
        st.session_state["cfg_auto_refresh_sec"] = _seconds_to_cfg_label(active_refresh_sec)

    app_version = get_app_version()
    hdr_left, hdr_auto, hdr_status, hdr_btn = st.columns(
        [2.05, 1.85, 1.70, 0.70],
        vertical_alignment="center",
    )
    with hdr_left:
        st.markdown(
            '<div style="display:flex;align-items:center;gap:10px;flex-wrap:nowrap;">'
            '<h2 style="margin:0;padding:0;font-size:1.65rem;font-weight:800;color:#F8FAFC;white-space:nowrap;">'
            "Stock &amp; ETF Screener</h2>"
            f'<span class="version-badge" title="Versión instalada actual">v{app_version}</span>'
            "</div>",
            unsafe_allow_html=True,
        )
    with hdr_auto:
        st.segmented_control(
            "Auto-refresco",
            options=list(_REFRESH_LABEL_TO_SECONDS.keys()),
            key="hdr_auto_refresh_ctrl",
            on_change=_on_header_refresh_change,
            label_visibility="collapsed",
            help="Actualización automática en tiempo real (~1-3s de latencia, sin API key).",
        )

    source_mode = st.session_state.get("last_refresh_source", "cache")
    is_rt = meta.get("last_data_source") == "live_rt"
    if active_refresh_sec > 0:
        dot_cls = "status-dot-pulse"
        lbl = _REFRESH_SECONDS_TO_LABEL.get(active_refresh_sec, f"{active_refresh_sec}s")
        source_text = f"Auto {lbl} · RT" if is_rt else f"Auto {lbl}"
    else:
        dot_cls = "status-dot-live" if source_mode == "live" else "status-dot-cache"
        if source_mode == "live":
            source_text = "Tiempo real" if is_rt else "En vivo"
        else:
            source_text = "Caché local"
    ts_text = _format_timestamp(meta.get("last_market_refresh_at"))

    with hdr_status:
        st.markdown(
            f'<div style="display:flex;justify-content:flex-end;align-items:center;">'
            f'<span class="status-pill"><span class="{dot_cls}"></span>{source_text} · {ts_text}</span>'
            f"</div>",
            unsafe_allow_html=True,
        )
    with hdr_btn:
        if st.button("Actualizar", type="primary", width="stretch", key="btn_hdr_refresh"):
            _refresh_market_data(include_finnhub=bool(settings.finnhub_api_key.strip()))
            st.rerun()

    # Mount live background auto-refresh timer when enabled
    _mount_auto_refresh_timer(active_refresh_sec)

    if st.session_state.get("last_refresh_errors"):
        st.warning("Aviso de última actualización: " + " | ".join(st.session_state["last_refresh_errors"]))

    results = screen_stocks(
        catalog_entries=catalog_entries,
        quotes=quotes,
        earnings_map=earnings_map,
        filters=filters,
    )
    etf_results = screen_etfs(
        etf_entries=etf_catalog,
        quotes=quotes,
        filters=filters,
    )
    rsi_tf = filters.rsi_timeframe
    ema_tf = filters.ema_timeframe
    rsi_col = f"RSI ({rsi_tf})"

    # Helpful one-time hint when upgrading from an older SQLite cache
    if quotes and (
        not any(q.rsi_1d is not None for q in quotes.values())
        or not any(q.ema_50 is not None for q in quotes.values())
        or not any(q.ema_50_1h is not None for q in quotes.values())
    ):
        st.info(
            "Nuevos datos disponibles (**RSI Multi-TF**, **EMAs Multi-TF 1H/4H/1D/1W**, **Drawdown 52W** y **Earnings**). "
            "Haz clic en **Actualizar** (arriba a la derecha) para poblar tu caché local."
        )

    tab_screener, tab_trades, tab_tech, tab_earnings, tab_settings = st.tabs(
        [
            "Acciones y ETFs",
            "Trades",
            "Análisis Técnico",
            "Calendario Earnings",
            "Configuración y Catálogo",
        ]
    )

    with tab_screener:
        if "main_asset_scope" not in st.session_state:
            st.session_state["main_asset_scope"] = "Todos"
        asset_scope = st.session_state.get("main_asset_scope") or "Todos"

        visible_stocks = results if asset_scope in ("Todos", "Acciones") else []
        visible_etfs = etf_results if asset_scope in ("Todos", "ETFs") else []
        kpis = compute_combined_kpis(visible_stocks, visible_etfs)

        # KPI Cards Row
        k1, k2, k3, k4, k5 = st.columns(5)
        k1.metric(
            "Activos filtrados",
            f"{kpis['filtered_total']}",
            f"{kpis['filtered_stocks']} acc. · {kpis['filtered_etfs']} ETFs (cat. {len(catalog_entries) + len(etf_catalog)})",
            delta_color="off",
        )
        k2.metric(
            "ETFs activos",
            f"{kpis['filtered_etfs']}",
            f"{kpis['liquid_etfs']} líquidos · {kpis['illiquid_etfs']} baja liq.",
            delta_color="off",
        )
        if kpis["top_gainer"]:
            tg_sym, tg_val = kpis["top_gainer"]
            k3.metric("Mayor alza 1D", tg_sym, f"{tg_val:+.2f}%")
        else:
            k3.metric("Mayor alza 1D", "N/D")

        if kpis["top_loser"]:
            tl_sym, tl_val = kpis["top_loser"]
            k4.metric("Mayor caída 1D", tl_sym, f"{tl_val:+.2f}%")
        else:
            k4.metric("Mayor caída 1D", "N/D")

        k5.metric(
            "Activos RVOL ≥ 1.5",
            f"{kpis['high_rvol_total']}",
            f"{kpis['high_rvol_stocks']} acc. · {kpis['high_rvol_etfs']} ETFs",
            delta_color="off",
        )

        st.markdown("")

        # Toolbar: asset scope selector + export buttons
        has_rows = bool(visible_stocks or visible_etfs)
        csv_data = export_combined_to_csv(
            visible_stocks,
            visible_etfs,
            include_earnings=True,
            rsi_timeframe=rsi_tf,
            ema_timeframe=ema_tf,
        )
        md_data = export_combined_to_markdown(
            visible_stocks,
            visible_etfs,
            last_updated=meta.get("last_market_refresh_at"),
            include_earnings=True,
            rsi_timeframe=rsi_tf,
            ema_timeframe=ema_tf,
        )

        scope_col, exp_c1, exp_c2, exp_c3 = st.columns(
            [2.4, 0.9, 1.0, 1.0],
            vertical_alignment="center",
        )
        with scope_col:
            st.segmented_control(
                "Mostrar activos",
                options=["Todos", "Acciones", "ETFs"],
                key="main_asset_scope",
                label_visibility="collapsed",
            )
        with exp_c1:
            st.download_button(
                "Descargar CSV",
                data=csv_data.encode("utf-8"),
                file_name="acciones_y_etfs.csv",
                mime="text/csv",
                width="stretch",
                disabled=not has_rows,
            )
        with exp_c2:
            st.download_button(
                "Descargar Markdown",
                data=md_data.encode("utf-8"),
                file_name="acciones_y_etfs.md",
                mime="text/markdown",
                width="stretch",
                disabled=not has_rows,
            )
        with exp_c3:
            with st.popover("Copiar Markdown", width="stretch"):
                st.caption("Usa el ícono de copiar en la esquina superior derecha del bloque:")
                st.code(md_data, language="markdown")

        if not has_rows:
            st.info(
                "Ningún activo coincide con los filtros actuales. Ajusta los controles en el panel lateral."
            )
        else:
            df = combined_screener_to_dataframe(
                visible_stocks,
                visible_etfs,
                include_earnings=True,
                rsi_timeframe=rsi_tf,
                ema_timeframe=ema_tf,
            )

            col_config = {
                "Ticker": st.column_config.TextColumn("Ticker", width="small", pinned=True),
                "Tipo": st.column_config.TextColumn("Tipo", width="small"),
                "Nombre": st.column_config.TextColumn("Nombre", width="large"),
                "Sector / Cat.": st.column_config.TextColumn("Sector / Cat.", width="medium"),
                "Sub-segmento / Ref.": st.column_config.TextColumn("Sub-segmento / Ref.", width="large"),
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
                "ETFs / Liquidez": st.column_config.TextColumn("ETFs / Liq.", width="small"),
                "Plataformas": st.column_config.TextColumn("Plataformas", width="medium"),
                "Próximo Earnings": st.column_config.TextColumn("Earnings", width="medium"),
                "EPS Est.": st.column_config.NumberColumn("EPS Est.", format="%.2f", width="small"),
            }

            st.dataframe(
                df,
                width="stretch",
                hide_index=True,
                height=620,
                column_config=col_config,
                key="unified_assets_table",
            )

    _, _, cache_svc, data_svc = _get_services()

    with tab_trades:
        render_trades_view(
            results=results,
            etf_results=etf_results,
            quotes=quotes,
            cache=cache_svc,
            data_service=data_svc,
        )

    with tab_tech:
        render_technical_view(
            results=results,
            active_timeframe=rsi_tf,
            active_ema_timeframe=ema_tf,
            etf_results=etf_results,
            quotes=quotes,
            cache=cache_svc,
            data_service=data_svc,
        )

    with tab_earnings:
        render_earnings_view(results=results)

    with tab_settings:
        render_settings_view(
            settings_manager=settings_mgr,
            catalog_manager=catalog_mgr,
            settings=settings,
            on_refresh_market=_refresh_market_data,
            on_sync_catalog=_sync_remote_catalog,
            on_auto_refresh_change=_on_settings_refresh_change,
        )


if __name__ == "__main__":
    main()

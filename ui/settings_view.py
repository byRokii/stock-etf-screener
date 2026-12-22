"""Settings tab: Finnhub API key, remote catalog sync, auto-refresh interval, and custom catalog editor."""

from __future__ import annotations

import json
from typing import Callable

import streamlit as st
from pydantic import ValidationError

from core.catalog import CatalogManager, SettingsManager
from core.fetcher import FinnhubClient
from core.models import ETFDefinition, StockCatalogEntry, UserSettings
from core.updater import (
    apply_update_from_zip_bytes,
    check_github_latest_commit,
    download_and_apply_github_update,
    get_app_version,
)


def render_settings_view(
    settings_manager: SettingsManager,
    catalog_manager: CatalogManager,
    settings: UserSettings,
    on_refresh_market: Callable[[bool], None],
    on_sync_catalog: Callable[[str], None],
    on_auto_refresh_change: Callable[[], None] | None = None,
) -> None:
    """Render the configuration and catalog management view."""
    st.markdown("### Configuración Local y Catálogo")
    st.caption(
        "Tus credenciales y personalizaciones se guardan exclusivamente en tu equipo "
        "(`config/user_settings.json` y `config/custom_catalog.json`, excluidos de Git)."
    )

    col_left, col_right = st.columns(2, gap="large")

    # 1. Finnhub API key (optional)
    with col_left:
        st.markdown("#### 1. Enriquecimiento opcional con Finnhub")
        st.caption(
            "Añade próxima fecha de *earnings*, EPS estimado y noticias recientes por acción. "
            "Puedes obtener una clave gratuita en [finnhub.io](https://finnhub.io/)."
        )
        finnhub_key = st.text_input(
            "API Key personal de Finnhub",
            value=settings.finnhub_api_key,
            type="password",
            placeholder="Pega aquí tu token gratuito de Finnhub (opcional)",
            key="cfg_finnhub_key",
        )
        btn_save_fh, btn_test_fh = st.columns(2)
        with btn_save_fh:
            if st.button("Guardar API Key", width="stretch", key="btn_save_fh"):
                updated = settings.model_copy(update={"finnhub_api_key": finnhub_key.strip()})
                settings_manager.save(updated)
                st.session_state["user_settings"] = updated
                st.success("API Key guardada localmente en config/user_settings.json.")
        with btn_test_fh:
            if st.button("Probar conexión Finnhub", width="stretch", key="btn_test_fh"):
                client = FinnhubClient()
                ok, msg = client.test_api_key(finnhub_key.strip())
                if ok:
                    st.success(msg)
                else:
                    st.error(msg)

        st.divider()

        # 2. Refresh controls
        st.markdown("#### 2. Actualización de Datos de Mercado")
        st.caption(
            "Activa el refresco automático en vivo (también disponible arriba en la barra principal). "
            "Los clics en filtros siempre operan contra caché SQLite sin consumir peticiones."
        )
        refresh_options = {
            "Manual": 0,
            "15s": 15,
            "30s": 30,
            "1 min": 60,
            "5 min": 300,
            "15 min": 900,
        }
        sec_to_opt = {v: k for k, v in refresh_options.items()}
        current_sec = settings.effective_auto_refresh_seconds
        if current_sec in sec_to_opt:
            current_opt = sec_to_opt[current_sec]
        elif current_sec > 0:
            current_opt = "15 min"
        else:
            current_opt = "Manual"

        if "cfg_auto_refresh_sec" not in st.session_state:
            st.session_state["cfg_auto_refresh_sec"] = current_opt

        def _fallback_refresh_change() -> None:
            picked = st.session_state.get("cfg_auto_refresh_sec") or "Manual"
            new_sec = refresh_options.get(picked, 0)
            st.session_state["cfg_auto_refresh_sec"] = picked
            updated = settings.model_copy(
                update={
                    "auto_refresh_seconds": int(new_sec),
                    "auto_refresh_minutes": int(new_sec // 60) if new_sec >= 60 else 0,
                }
            )
            settings_manager.save(updated)
            st.session_state["user_settings"] = updated

        st.segmented_control(
            "Intervalo de auto-refresco en vivo",
            options=list(refresh_options.keys()),
            key="cfg_auto_refresh_sec",
            on_change=on_auto_refresh_change or _fallback_refresh_change,
        )

        r1, r2 = st.columns(2)
        with r1:
            if st.button("Actualizar datos de mercado", type="primary", width="stretch"):
                on_refresh_market(bool(finnhub_key.strip()))
        with r2:
            if st.button("Actualizar solo TradingView", width="stretch"):
                on_refresh_market(False)

    # 3. Remote catalog synchronization
    with col_right:
        st.markdown("#### 3. Sincronización Remota del Catálogo")
        st.caption(
            "Configura una URL pública (por ejemplo, un archivo *raw* en GitHub con `catalog_etfs.json`). "
            "Si falla la red o el JSON es inválido, el sistema usa automáticamente el respaldo offline."
        )
        remote_url = st.text_input(
            "URL del catálogo JSON remoto",
            value=settings.remote_catalog_url,
            placeholder="https://raw.githubusercontent.com/usuario/repo/main/data/catalog_etfs.json",
            key="cfg_remote_url",
        )
        s1, s2 = st.columns(2)
        with s1:
            if st.button("Guardar URL remota", width="stretch"):
                updated = settings.model_copy(update={"remote_catalog_url": remote_url.strip()})
                settings_manager.save(updated)
                st.session_state["user_settings"] = updated
                st.success("URL remota guardada localmente.")
        with s2:
            if st.button("Sincronizar catálogo ahora", type="primary", width="stretch"):
                updated = settings.model_copy(update={"remote_catalog_url": remote_url.strip()})
                settings_manager.save(updated)
                st.session_state["user_settings"] = updated
                on_sync_catalog(remote_url.strip())

        sync_status = st.session_state.get("catalog_sync_result")
        if sync_status is not None:
            badge = "Remoto en vivo" if sync_status.remote_synced else (
                "Caché remoto" if sync_status.source == "cached_remote" else "Catálogo base local"
            )
            st.info(
                f"**Origen activo:** {badge} · **Acciones:** {sync_status.total_stocks} · "
                f"**ETFs únicos:** {sync_status.total_unique_etfs} · "
                f"**Personalizados fusionados:** {sync_status.custom_stocks_merged}\n\n"
                f"{sync_status.message}"
            )

    st.divider()

    # 4. Custom local catalog editor (config/custom_catalog.json)
    st.markdown("#### 4. Catálogo Personalizado Local (`config/custom_catalog.json`)")
    st.caption(
        "Las acciones y ETFs que agregues aquí se fusionan sobre el catálogo base y **nunca se sobrescriben** al sincronizar."
    )

    tab_form, tab_json = st.tabs(["Agregar ticker rápido", "Editor / Importador JSON"])

    with tab_form:
        with st.form("quick_add_ticker_form", clear_on_submit=True):
            c1, c2, c3, c4 = st.columns(4)
            with c1:
                ticker = st.text_input("Ticker acción *", placeholder="Ej. AVGO")
            with c2:
                name = st.text_input("Nombre de empresa *", placeholder="Ej. Broadcom Inc")
            with c3:
                sector = st.text_input("Sector *", placeholder="Ej. Semiconductors")
            with c4:
                sub_segment = st.text_input(
                    "Sub-segmento (opcional)",
                    placeholder="Ej. Custom AI ASICs / Networking",
                )

            platforms_str = st.text_input(
                "Plataformas (separadas por coma)",
                value="NASDAQ, Bitunix",
            )
            st.markdown("**ETF principal asociado (opcional):**")
            e1, e2, e3, e4, e5 = st.columns(5)
            with e1:
                etf_sym = st.text_input("Símbolo ETF", placeholder="Ej. AVGX")
            with e2:
                etf_type = st.selectbox("Tipo", ["Single-Stock", "Sector", "Index"])
            with e3:
                etf_dir = st.selectbox("Dirección", ["Long", "Short"])
            with e4:
                etf_lev = st.text_input("Apalancamiento", value="2x")
            with e5:
                etf_reset = st.checkbox("Daily Reset", value=True)

            submitted = st.form_submit_button("Guardar en catálogo personalizado", type="primary")
            if submitted:
                try:
                    etfs = []
                    if etf_sym.strip():
                        etfs.append(
                            ETFDefinition(
                                symbol=etf_sym.strip(),
                                type=etf_type,  # type: ignore[arg-type]
                                leverage=etf_lev.strip(),
                                direction=etf_dir,  # type: ignore[arg-type]
                                daily_reset=etf_reset,
                            )
                        )
                    new_entry = StockCatalogEntry(
                        ticker=ticker,
                        name=name,
                        sector=sector,
                        sub_segment=sub_segment.strip() or None,
                        tradable_on=[p.strip() for p in platforms_str.split(",") if p.strip()],
                        etfs=etfs,
                    )
                    catalog_manager.upsert_custom_entry(new_entry)
                    entries, res = catalog_manager.load_catalog(
                        remote_url=settings.remote_catalog_url,
                        attempt_remote_sync=False,
                    )
                    st.session_state["catalog_entries"] = entries
                    st.session_state["etf_catalog"] = list(catalog_manager.last_etf_catalog)
                    st.session_state["catalog_sync_result"] = res
                    st.success(f"Ticker {new_entry.ticker} guardado y fusionado en el catálogo.")
                    st.rerun()
                except (ValueError, ValidationError) as exc:
                    st.error(f"Error de validación: {exc}")

        existing_custom = catalog_manager.load_custom_entries()
        if existing_custom:
            st.markdown("**Tickers personalizados actuales:**")
            for custom_item in existing_custom:
                row_c1, row_c2 = st.columns([5, 1])
                etf_list = ", ".join(e.symbol for e in custom_item.etfs) or "Sin ETFs"
                row_c1.markdown(
                    f"- **{custom_item.ticker}** ({custom_item.name}) — *{custom_item.sector}* · ETFs: `{etf_list}`"
                )
                if row_c2.button("Eliminar", key=f"del_custom_{custom_item.ticker}"):
                    catalog_manager.delete_custom_entry(custom_item.ticker)
                    entries, res = catalog_manager.load_catalog(
                        remote_url=settings.remote_catalog_url,
                        attempt_remote_sync=False,
                    )
                    st.session_state["catalog_entries"] = entries
                    st.session_state["etf_catalog"] = list(catalog_manager.last_etf_catalog)
                    st.session_state["catalog_sync_result"] = res
                    st.rerun()

    with tab_json:
        current_custom = catalog_manager.load_custom_entries()
        default_json = json.dumps(
            [e.model_dump(mode="json") for e in current_custom],
            indent=2,
            ensure_ascii=False,
        )
        uploaded_file = st.file_uploader("Importar archivo JSON", type=["json"])
        if uploaded_file is not None:
            raw_uploaded = uploaded_file.read().decode("utf-8")
            default_json = raw_uploaded

        json_text = st.text_area(
            "Contenido JSON de tickers personalizados (lista u objeto)",
            value=default_json,
            height=260,
            key="cfg_custom_json_editor",
        )
        replace_mode = st.checkbox(
            "Reemplazar todo el catálogo personalizado con este JSON",
            value=True,
            help="Si se desmarca, se fusionará con tus tickers personalizados previos.",
        )
        if st.button("Validar y aplicar JSON personalizado", type="primary"):
            try:
                _, count = catalog_manager.import_custom_json(json_text, replace=replace_mode)
                entries, res = catalog_manager.load_catalog(
                    remote_url=settings.remote_catalog_url,
                    attempt_remote_sync=False,
                )
                st.session_state["catalog_entries"] = entries
                st.session_state["etf_catalog"] = list(catalog_manager.last_etf_catalog)
                st.session_state["catalog_sync_result"] = res
                st.success(f"JSON validado y aplicado ({count} registros procesados).")
                st.rerun()
            except (json.JSONDecodeError, ValueError, ValidationError) as exc:
                st.error(f"JSON inválido según el esquema del catálogo: {exc}")

    st.divider()

    # 5. Safe application updater (for ZIP installs and GitHub)
    current_ver = get_app_version()
    st.markdown(f"#### 5. Actualización de la Aplicación *(versión instalada: `v{current_ver}`)*")
    st.caption(
        "Actualiza el código del dashboard sin perder tu `config/` (API keys, tickers propios) "
        "ni tu caché SQLite (`market_cache.db`)."
    )

    upd_zip_tab, upd_gh_tab = st.tabs(
        ["Actualizar desde archivo ZIP (sin tokens)", "Actualización directa desde GitHub (1 clic)"]
    )

    with upd_zip_tab:
        st.caption(
            "Ideal para repositorios privados: descarga el nuevo archivo en GitHub "
            "(**Code → Download ZIP**), súbelo aquí y aplica la actualización con un clic."
        )
        uploaded_zip = st.file_uploader(
            "Selecciona el archivo .zip descargado de GitHub",
            type=["zip"],
            key="cfg_app_update_zip",
        )
        if st.button(
            "Aplicar actualización desde ZIP",
            type="primary",
            disabled=(uploaded_zip is None),
            key="btn_apply_zip_update",
        ):
            assert uploaded_zip is not None
            with st.spinner("Aplicando actualización de forma segura..."):
                upd_res = apply_update_from_zip_bytes(uploaded_zip.getvalue())
            st.session_state["last_app_update_result"] = upd_res

        last_upd = st.session_state.get("last_app_update_result")
        if last_upd is not None:
            if last_upd.success:
                st.success(last_upd.message)
                with st.expander(f"Ver archivos actualizados ({len(last_upd.updated_files)})"):
                    st.code("\n".join(last_upd.updated_files), language="text")
            else:
                st.error(last_upd.message)

    with upd_gh_tab:
        st.caption(
            "Descarga la última versión directamente desde GitHub. Si el repositorio es **privado**, "
            "necesitas guardar un *Personal Access Token* (solo lectura `Contents: Read-only`) localmente."
        )
        u1, u2 = st.columns([2, 1])
        with u1:
            upd_repo = st.text_input(
                "Repositorio GitHub (usuario/repo)",
                value=settings.app_update_repo,
                key="cfg_upd_repo",
            )
        with u2:
            upd_branch = st.text_input(
                "Rama",
                value=settings.app_update_branch,
                key="cfg_upd_branch",
            )

        upd_token = st.text_input(
            "GitHub Token de solo lectura (opcional; requerido solo para repos privados)",
            value=settings.github_update_token,
            type="password",
            placeholder="github_pat_... (se guarda solo en config/user_settings.json)",
            key="cfg_upd_token",
        )

        ub1, ub2, ub3 = st.columns(3)
        with ub1:
            if st.button("Guardar config. de actualización", width="stretch", key="btn_save_upd_cfg"):
                updated = settings.model_copy(
                    update={
                        "app_update_repo": upd_repo.strip(),
                        "app_update_branch": upd_branch.strip() or "main",
                        "github_update_token": upd_token.strip(),
                    }
                )
                settings_manager.save(updated)
                st.session_state["user_settings"] = updated
                st.success("Configuración de actualización guardada localmente.")
        with ub2:
            if st.button("Comprobar última versión", width="stretch", key="btn_check_gh_upd"):
                ok, msg = check_github_latest_commit(
                    repo_slug=upd_repo.strip(),
                    branch=upd_branch.strip() or "main",
                    github_token=upd_token.strip(),
                )
                if ok:
                    st.info(msg)
                else:
                    st.warning(msg)
        with ub3:
            if st.button(
                "Descargar y actualizar ahora",
                type="primary",
                width="stretch",
                key="btn_run_gh_upd",
            ):
                with st.spinner("Descargando y aplicando última versión desde GitHub..."):
                    upd_res = download_and_apply_github_update(
                        repo_slug=upd_repo.strip(),
                        branch=upd_branch.strip() or "main",
                        github_token=upd_token.strip(),
                    )
                st.session_state["last_app_update_result"] = upd_res
                if upd_res.success:
                    st.success(upd_res.message)
                else:
                    st.error(upd_res.message)


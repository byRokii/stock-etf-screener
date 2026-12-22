"""Relational Stock <-> ETF catalog manager with remote sync, offline fallback, and custom merge.

Also manages local user settings persistence in config/user_settings.json (excluded from git).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import requests
from pydantic import TypeAdapter, ValidationError

from core.models import (
    CatalogSyncResult,
    ETFCatalogEntry,
    ETFDefinition,
    StockCatalogEntry,
    UserSettings,
    get_bundle_dir,
    get_runtime_dir,
    utc_now_iso,
)

_CATALOG_ADAPTER = TypeAdapter(list[StockCatalogEntry])

_STOCK_CATEGORY_TO_SECTOR = {
    "semiconductor_pure": "Semiconductors",
    "semiconductor_adjacent": "Semiconductors Adjacent",
}

_ETF_CATEGORY_LABELS = {
    "single_stock_leveraged": "Single-Stock",
    "sector_1x": "Sectorial",
    "sector_leveraged": "Sectorial",
    "index_1x": "Índice",
    "index_leveraged": "Índice",
    "thematic_1x": "Temático",
    "country_leveraged": "País",
    "fixed_income_leveraged": "Bonos",
    "volatility_leveraged": "Volatilidad",
}


def _map_etf_type(category: str) -> str:
    cat = (category or "").strip().lower()
    if cat.startswith("single_stock"):
        return "Single-Stock"
    if any(cat.startswith(prefix) for prefix in ("index", "country", "fixed_income", "volatility")):
        return "Index"
    return "Sector"


def _map_etf_category_label(category: str, etf_type: str = "Sector") -> str:
    cat = (category or "").strip().lower()
    if cat in _ETF_CATEGORY_LABELS:
        return _ETF_CATEGORY_LABELS[cat]
    if etf_type == "Single-Stock":
        return "Single-Stock"
    if etf_type == "Index":
        return "Índice"
    return "Sectorial"


def _map_etf_definition(raw_etf: dict) -> ETFDefinition:
    raw_dir = str(raw_etf.get("direction") or "Long").strip().upper()
    direction = "Short" if raw_dir == "SHORT" else "Long"
    raw_lev = raw_etf.get("leverage", 1.0)
    lev_str = f"{abs(float(raw_lev)):g}x" if isinstance(raw_lev, (int, float)) else str(raw_lev)
    return ETFDefinition(
        symbol=str(raw_etf.get("symbol") or "").strip(),
        type=_map_etf_type(str(raw_etf.get("category") or "")),  # type: ignore[arg-type]
        leverage=lev_str,
        direction=direction,  # type: ignore[arg-type]
        daily_reset=bool(raw_etf.get("daily_reset", False)),
    )


def _parse_relational_catalog_v12(payload: dict) -> list[StockCatalogEntry]:
    """Convert normalized relational catalog ({metadata, stocks, etfs, underlyings, relations})."""
    raw_stocks = payload.get("stocks")
    raw_etfs = payload.get("etfs")
    if not isinstance(raw_stocks, list) or not isinstance(raw_etfs, list):
        raise ValueError("Relational catalog requires 'stocks' and 'etfs' lists")

    metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    default_exchange = str(metadata.get("exchange") or "").strip()
    raw_relations = payload.get("relations") if isinstance(payload.get("relations"), list) else []
    raw_underlyings = (
        payload.get("underlyings") if isinstance(payload.get("underlyings"), dict) else {}
    )

    etfs_by_key: dict[str, dict] = {}
    for etf in raw_etfs:
        if not isinstance(etf, dict):
            continue
        for key_field in ("ticker_bitunix", "symbol", "internal_alias_bitunix"):
            k = str(etf.get(key_field) or "").strip().upper()
            if k:
                etfs_by_key[k] = etf

    relations_by_bitunix: dict[str, list[str]] = {}
    relations_by_uid: dict[str, list[str]] = {}
    for rel in raw_relations:
        if not isinstance(rel, dict):
            continue
        etf_key = str(rel.get("etf_ticker_bitunix") or "").strip().upper()
        if not etf_key:
            continue
        u_bt = str(rel.get("underlying_bitunix_ticker") or "").strip().upper()
        u_id = str(rel.get("underlying_id") or "").strip().upper()
        if u_bt:
            relations_by_bitunix.setdefault(u_bt, []).append(etf_key)
        if u_id:
            relations_by_uid.setdefault(u_id, []).append(etf_key)

    entries: list[StockCatalogEntry] = []
    seen_tickers: set[str] = set()

    for stock in raw_stocks:
        if not isinstance(stock, dict):
            continue
        symbol = str(stock.get("symbol") or stock.get("ticker") or "").strip().upper()
        name = str(stock.get("company") or stock.get("name") or "").strip()
        if not symbol or not name:
            continue

        raw_cat = str(stock.get("category") or stock.get("sector") or "").strip()
        sector = _STOCK_CATEGORY_TO_SECTOR.get(raw_cat.lower(), raw_cat or "Equities")
        sub_segment = stock.get("sub_segment")

        platforms: list[str] = []
        exch_label = str(stock.get("exchange_label") or "").strip()
        if exch_label:
            platforms.append(exch_label)
        if default_exchange:
            platforms.append(default_exchange)

        etf_keys: list[str] = []
        for list_field in ("linked_etfs", "basket_exposure_etfs"):
            vals = stock.get(list_field) or []
            if isinstance(vals, list):
                etf_keys.extend(str(v).strip().upper() for v in vals if v)

        bt_ticker = str(stock.get("ticker_bitunix") or "").strip().upper()
        uid = str(stock.get("underlying_id") or "").strip().upper()
        if bt_ticker in relations_by_bitunix:
            etf_keys.extend(relations_by_bitunix[bt_ticker])
        if uid in relations_by_uid:
            etf_keys.extend(relations_by_uid[uid])

        etf_defs: list[ETFDefinition] = []
        seen_etf_syms: set[str] = set()
        for key in etf_keys:
            raw_etf = etfs_by_key.get(key)
            if not raw_etf:
                continue
            etf_def = _map_etf_definition(raw_etf)
            if etf_def.symbol not in seen_etf_syms:
                seen_etf_syms.add(etf_def.symbol)
                etf_defs.append(etf_def)

        entries.append(
            StockCatalogEntry(
                ticker=symbol,
                name=name,
                sector=sector,
                sub_segment=str(sub_segment) if sub_segment else None,
                tradable_on=platforms,
                etfs=etf_defs,
            )
        )
        seen_tickers.add(symbol)

    # Also include public equity underlyings that have single-stock ETFs (e.g. TSLA->TSLL, MSTR->MSTU, ANT->ANUU)
    for uid, u_data in raw_underlyings.items():
        if not isinstance(u_data, dict):
            continue
        if str(u_data.get("type") or "").lower() != "equity":
            continue
        ticker = str(uid).strip().upper()
        if not ticker or ticker in seen_tickers or "." in ticker:
            continue
        etf_keys = [str(k).strip().upper() for k in (u_data.get("linked_etfs") or []) if k]
        etf_keys.extend(relations_by_uid.get(ticker, []))
        etf_defs = []
        seen_etf_syms = set()
        has_exchange_etf = False
        for key in etf_keys:
            raw_etf = etfs_by_key.get(key)
            if not raw_etf:
                continue
            if raw_etf.get("ticker_bitunix"):
                has_exchange_etf = True
            etf_def = _map_etf_definition(raw_etf)
            if etf_def.symbol not in seen_etf_syms:
                seen_etf_syms.add(etf_def.symbol)
                etf_defs.append(etf_def)
        if not etf_defs:
            continue
        platforms = ["NASDAQ"] if str(u_data.get("market") or "").upper() == "US" else []
        # Include default exchange (e.g. Bitunix) when the underlying OR any linked ETF trades there
        if default_exchange and (u_data.get("in_bitunix_catalog") or has_exchange_etf):
            if default_exchange not in platforms:
                platforms.append(default_exchange)
        entries.append(
            StockCatalogEntry(
                ticker=ticker,
                name=str(u_data.get("name") or ticker),
                sector="Equities (Linked ETFs)",
                sub_segment=None,
                tradable_on=platforms,
                etfs=etf_defs,
            )
        )
        seen_tickers.add(ticker)

    if not entries:
        raise ValueError("Relational catalog produced no valid stock entries")
    return entries


def extract_etf_catalog(
    payload: object,
    stock_entries: list[StockCatalogEntry],
) -> list[ETFCatalogEntry]:
    """Extract the full deduplicated ETF catalog (both linked Single-Stock and standalone Index/Sector/Macro ETFs)."""
    etf_map: dict[str, ETFCatalogEntry] = {}
    ordered_syms: list[str] = []

    # Map ETF symbol -> linked stock tickers from the merged stock catalog
    linked_stocks_by_etf: dict[str, list[str]] = {}
    for stock in stock_entries:
        for etf_def in stock.etfs:
            linked_stocks_by_etf.setdefault(etf_def.symbol, [])
            if stock.ticker not in linked_stocks_by_etf[etf_def.symbol]:
                linked_stocks_by_etf[etf_def.symbol].append(stock.ticker)

    # 1. Relational v1.2+ catalog: extract all ETFs directly from payload['etfs']
    if isinstance(payload, dict) and isinstance(payload.get("etfs"), list):
        metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
        default_exchange = str(metadata.get("exchange") or "").strip()
        raw_underlyings = (
            payload.get("underlyings") if isinstance(payload.get("underlyings"), dict) else {}
        )
        bitunix_to_symbol: dict[str, str] = {}
        for s_item in payload.get("stocks") or []:
            if isinstance(s_item, dict):
                bt = str(s_item.get("ticker_bitunix") or "").strip().upper()
                sym = str(s_item.get("symbol") or "").strip().upper()
                if bt and sym:
                    bitunix_to_symbol[bt] = sym
        for e_item in payload.get("etfs") or []:
            if isinstance(e_item, dict):
                bt = str(e_item.get("ticker_bitunix") or "").strip().upper()
                sym = str(e_item.get("symbol") or "").strip().upper()
                if bt and sym:
                    bitunix_to_symbol[bt] = sym

        for raw_etf in payload["etfs"]:
            if not isinstance(raw_etf, dict):
                continue
            sym = str(raw_etf.get("symbol") or "").strip().upper()
            if not sym:
                continue
            etf_def = _map_etf_definition(raw_etf)
            raw_cat = str(raw_etf.get("category") or "")
            cat_label = _map_etf_category_label(raw_cat, etf_def.type)

            uid = str(raw_etf.get("underlying_id") or "").strip()
            u_info = raw_underlyings.get(uid) if isinstance(raw_underlyings.get(uid), dict) else {}
            u_name = str(u_info.get("name") or "").strip()
            if u_name and (not uid or "_" in uid or len(uid) > 10 or uid == u_name):
                underlying_label = u_name
            elif uid and u_name:
                underlying_label = f"{uid} — {u_name}"
            else:
                underlying_label = u_name or uid

            # Determine proxy ticker in our market universe for volatility decay (e.g. MSTR, NVDA, SOXX, QQQ)
            u_bt = str(raw_etf.get("underlying_bitunix_ticker") or "").strip().upper()
            proxy_sym: Optional[str] = None
            if u_bt and u_bt in bitunix_to_symbol:
                proxy_sym = bitunix_to_symbol[u_bt]
            elif linked_stocks_by_etf.get(sym) and len(linked_stocks_by_etf[sym]) == 1:
                proxy_sym = linked_stocks_by_etf[sym][0]
            elif uid.upper() in ("NDX",):
                proxy_sym = "QQQ"
            elif uid.upper() in ("SPX",):
                proxy_sym = "SPY"
            elif uid.upper() in ("RUT",):
                proxy_sym = "IWM"
            elif uid.upper() in ("ICESEMIT",):
                proxy_sym = "SOXX"

            platforms: list[str] = []
            exch_label = str(raw_etf.get("exchange_label") or "").strip()
            if exch_label:
                platforms.append(exch_label)
            if default_exchange and raw_etf.get("ticker_bitunix"):
                if default_exchange not in platforms:
                    platforms.append(default_exchange)

            entry = ETFCatalogEntry(
                symbol=sym,
                name=str(raw_etf.get("name") or sym).strip(),
                issuer=str(raw_etf.get("issuer") or "").strip() or None,
                category=cat_label,
                type=etf_def.type,
                sub_segment=str(raw_etf.get("sub_segment") or "").strip() or None,
                leverage=etf_def.leverage,
                direction=etf_def.direction,
                daily_reset=etf_def.daily_reset,
                underlying=underlying_label,
                proxy_symbol=proxy_sym,
                linked_stocks=linked_stocks_by_etf.get(sym, []),
                tradable_on=platforms,
                bitunix_ticker=str(raw_etf.get("ticker_bitunix") or "").strip().upper() or None,
            )
            if sym not in etf_map:
                ordered_syms.append(sym)
            etf_map[sym] = entry

    # 2. Ensure any ETFs from flat v1.0 catalog or user custom entries are also included
    for stock in stock_entries:
        for etf_def in stock.etfs:
            sym = etf_def.symbol
            if sym in etf_map:
                existing = etf_map[sym]
                if stock.ticker not in existing.linked_stocks:
                    existing.linked_stocks.append(stock.ticker)
                continue
            linked = linked_stocks_by_etf.get(sym, [stock.ticker])
            underlying_label = (
                f"{stock.ticker} — {stock.name}" if len(linked) == 1 else ", ".join(linked[:5])
            )
            entry = ETFCatalogEntry(
                symbol=sym,
                name=f"{sym} ({etf_def.direction} {etf_def.leverage})",
                category=_map_etf_category_label("", etf_def.type),
                type=etf_def.type,
                leverage=etf_def.leverage,
                direction=etf_def.direction,
                daily_reset=etf_def.daily_reset,
                underlying=underlying_label,
                proxy_symbol=linked[0] if len(linked) == 1 else None,
                linked_stocks=list(linked),
                tradable_on=list(stock.tradable_on),
            )
            ordered_syms.append(sym)
            etf_map[sym] = entry

    return [etf_map[sym] for sym in ordered_syms]


def validate_catalog_payload(payload: object) -> list[StockCatalogEntry]:
    """Validate raw parsed JSON into a non-empty list of StockCatalogEntry.

    Supports both:
    - Flat schema: list[StockCatalogEntry]
    - Relational schema v1.2+: {metadata, stocks, etfs, underlyings, relations}
    """
    if isinstance(payload, dict) and "stocks" in payload and "etfs" in payload:
        return _parse_relational_catalog_v12(payload)

    entries = _CATALOG_ADAPTER.validate_python(payload)
    if not entries:
        raise ValueError("Catalog cannot be empty")
    return entries


def merge_catalogs(
    base_entries: list[StockCatalogEntry],
    custom_entries: list[StockCatalogEntry],
) -> tuple[list[StockCatalogEntry], int]:
    """Merge custom user entries on top of the base catalog without losing base data.

    - Matching tickers merge `tradable_on` and `etfs` (by ETF symbol, custom overrides on collision)
      and update name/sector if provided.
    - New tickers are appended at the end.
    """
    merged_by_ticker: dict[str, StockCatalogEntry] = {
        entry.ticker: entry.model_copy(deep=True) for entry in base_entries
    }
    ordered_tickers: list[str] = [entry.ticker for entry in base_entries]
    custom_count = 0

    for custom in custom_entries:
        custom_count += 1
        ticker = custom.ticker
        if ticker not in merged_by_ticker:
            merged_by_ticker[ticker] = custom.model_copy(deep=True)
            ordered_tickers.append(ticker)
            continue

        existing = merged_by_ticker[ticker]
        combined_platforms = list(existing.tradable_on)
        for platform in custom.tradable_on:
            if platform not in combined_platforms:
                combined_platforms.append(platform)

        etfs_by_symbol: dict[str, ETFDefinition] = {
            etf.symbol: etf.model_copy(deep=True) for etf in existing.etfs
        }
        etf_order: list[str] = [etf.symbol for etf in existing.etfs]
        for custom_etf in custom.etfs:
            if custom_etf.symbol not in etfs_by_symbol:
                etf_order.append(custom_etf.symbol)
            etfs_by_symbol[custom_etf.symbol] = custom_etf.model_copy(deep=True)

        merged_by_ticker[ticker] = StockCatalogEntry(
            ticker=ticker,
            name=custom.name or existing.name,
            sector=custom.sector or existing.sector,
            sub_segment=custom.sub_segment or existing.sub_segment,
            tradable_on=combined_platforms,
            etfs=[etfs_by_symbol[sym] for sym in etf_order],
        )

    return [merged_by_ticker[t] for t in ordered_tickers], custom_count


class SettingsManager:
    """Reads and writes local user settings (Finnhub key, remote catalog URL, etc.)."""

    def __init__(self, settings_path: Optional[Path] = None) -> None:
        self.settings_path = settings_path or (get_runtime_dir() / "config" / "user_settings.json")

    def load(self) -> UserSettings:
        """Load user settings from disk, returning defaults if missing or invalid."""
        if not self.settings_path.exists():
            return UserSettings()
        try:
            raw = json.loads(self.settings_path.read_text(encoding="utf-8"))
            return UserSettings.model_validate(raw)
        except (OSError, json.JSONDecodeError, ValidationError):
            return UserSettings()

    def save(self, settings: UserSettings) -> None:
        """Persist user settings locally in config/user_settings.json."""
        self.settings_path.parent.mkdir(parents=True, exist_ok=True)
        self.settings_path.write_text(
            json.dumps(settings.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )


class CatalogManager:
    """Manages base catalog loading, remote JSON sync with offline fallback, and custom overrides."""

    def __init__(
        self,
        base_catalog_path: Optional[Path] = None,
        remote_cache_path: Optional[Path] = None,
        custom_catalog_path: Optional[Path] = None,
    ) -> None:
        bundle_dir = get_bundle_dir()
        runtime_dir = get_runtime_dir()

        self.base_catalog_path = base_catalog_path or (bundle_dir / "data" / "catalog_etfs.json")
        self.remote_cache_path = remote_cache_path or (
            runtime_dir / "config" / "catalog_remote_cache.json"
        )
        self.custom_catalog_path = custom_catalog_path or (
            runtime_dir / "config" / "custom_catalog.json"
        )
        self.last_etf_catalog: list[ETFCatalogEntry] = []

    def _read_catalog_file_with_raw(self, path: Path) -> tuple[list[StockCatalogEntry], object]:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return validate_catalog_payload(raw), raw

    def _read_catalog_file(self, path: Path) -> list[StockCatalogEntry]:
        entries, _ = self._read_catalog_file_with_raw(path)
        return entries

    def load_base_local(self) -> list[StockCatalogEntry]:
        """Load the bundled local catalog_etfs.json."""
        return self._read_catalog_file(self.base_catalog_path)

    def load_custom_entries(self) -> list[StockCatalogEntry]:
        """Load user's custom catalog entries if present and valid."""
        if not self.custom_catalog_path.exists():
            return []
        try:
            raw = json.loads(self.custom_catalog_path.read_text(encoding="utf-8"))
            if isinstance(raw, list) and len(raw) == 0:
                return []
            return _CATALOG_ADAPTER.validate_python(raw)
        except (OSError, json.JSONDecodeError, ValidationError):
            return []

    def save_custom_entries(self, entries: list[StockCatalogEntry]) -> None:
        """Persist custom catalog entries to config/custom_catalog.json."""
        self.custom_catalog_path.parent.mkdir(parents=True, exist_ok=True)
        payload = [entry.model_dump(mode="json") for entry in entries]
        self.custom_catalog_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    def upsert_custom_entry(self, entry: StockCatalogEntry) -> list[StockCatalogEntry]:
        """Add or update a single stock entry in the custom catalog."""
        entries = self.load_custom_entries()
        updated = False
        for idx, existing in enumerate(entries):
            if existing.ticker == entry.ticker:
                entries[idx] = entry
                updated = True
                break
        if not updated:
            entries.append(entry)
        self.save_custom_entries(entries)
        return entries

    def delete_custom_entry(self, ticker: str) -> list[StockCatalogEntry]:
        """Remove a ticker from the custom catalog."""
        target = ticker.strip().upper()
        entries = [e for e in self.load_custom_entries() if e.ticker != target]
        self.save_custom_entries(entries)
        return entries

    def import_custom_json(
        self,
        raw_json: str,
        replace: bool = False,
    ) -> tuple[list[StockCatalogEntry], int]:
        """Validate and import custom entries from a JSON string (object or array)."""
        parsed = json.loads(raw_json)
        if isinstance(parsed, dict):
            parsed = [parsed]
        incoming = _CATALOG_ADAPTER.validate_python(parsed)

        if replace:
            final_entries = incoming
        else:
            existing = self.load_custom_entries()
            final_entries, _ = merge_catalogs(existing, incoming)

        self.save_custom_entries(final_entries)
        return final_entries, len(incoming)

    def sync_remote_catalog(
        self,
        remote_url: str,
        timeout: float = 5.0,
    ) -> tuple[list[StockCatalogEntry], CatalogSyncResult]:
        """Attempt to download and validate remote catalog JSON, falling back offline on failure."""
        url = (remote_url or "").strip()
        custom_entries = self.load_custom_entries()

        if not url:
            return self._load_offline_with_custom(
                custom_entries=custom_entries,
                fallback_reason="No hay URL remota configurada; usando catálogo local.",
            )

        try:
            response = requests.get(url, timeout=timeout)
            response.raise_for_status()
            payload = response.json()
            remote_entries = validate_catalog_payload(payload)

            self.remote_cache_path.parent.mkdir(parents=True, exist_ok=True)
            # Preserve relational v1.2 dict intact (keeps standalone index/sector ETFs offline)
            cache_payload = (
                payload
                if (isinstance(payload, dict) and "stocks" in payload and "etfs" in payload)
                else [entry.model_dump(mode="json") for entry in remote_entries]
            )
            self.remote_cache_path.write_text(
                json.dumps(cache_payload, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

            merged, custom_count = merge_catalogs(remote_entries, custom_entries)
            etf_catalog = extract_etf_catalog(payload, merged)
            self.last_etf_catalog = etf_catalog
            _, unique_etfs = self.extract_symbols(merged, etf_catalog=etf_catalog)
            return merged, CatalogSyncResult(
                source="remote",
                remote_synced=True,
                message="Catálogo sincronizado correctamente desde la URL remota.",
                total_stocks=len(merged),
                total_unique_etfs=len(unique_etfs),
                custom_stocks_merged=custom_count,
                synced_at=utc_now_iso(),
            )
        except (requests.RequestException, ValueError, ValidationError) as exc:
            return self._load_offline_with_custom(
                custom_entries=custom_entries,
                fallback_reason=f"Respaldo offline activo (error remoto: {exc}).",
            )

    def _load_offline_with_custom(
        self,
        custom_entries: list[StockCatalogEntry],
        fallback_reason: str,
    ) -> tuple[list[StockCatalogEntry], CatalogSyncResult]:
        """Load cached remote catalog if valid, otherwise fall back to bundled local catalog."""
        if self.remote_cache_path.exists():
            try:
                cached_entries, raw_cached = self._read_catalog_file_with_raw(self.remote_cache_path)
                merged, custom_count = merge_catalogs(cached_entries, custom_entries)
                etf_catalog = extract_etf_catalog(raw_cached, merged)
                self.last_etf_catalog = etf_catalog
                _, unique_etfs = self.extract_symbols(merged, etf_catalog=etf_catalog)
                return merged, CatalogSyncResult(
                    source="cached_remote",
                    remote_synced=False,
                    message=f"{fallback_reason} Cargada última copia remota en caché.",
                    total_stocks=len(merged),
                    total_unique_etfs=len(unique_etfs),
                    custom_stocks_merged=custom_count,
                    synced_at=None,
                )
            except (OSError, json.JSONDecodeError, ValueError, ValidationError):
                pass

        base_entries, raw_base = self._read_catalog_file_with_raw(self.base_catalog_path)
        merged, custom_count = merge_catalogs(base_entries, custom_entries)
        etf_catalog = extract_etf_catalog(raw_base, merged)
        self.last_etf_catalog = etf_catalog
        _, unique_etfs = self.extract_symbols(merged, etf_catalog=etf_catalog)
        return merged, CatalogSyncResult(
            source="local_base",
            remote_synced=False,
            message=fallback_reason,
            total_stocks=len(merged),
            total_unique_etfs=len(unique_etfs),
            custom_stocks_merged=custom_count,
            synced_at=None,
        )

    def load_catalog(
        self,
        remote_url: str = "",
        attempt_remote_sync: bool = False,
        timeout: float = 5.0,
    ) -> tuple[list[StockCatalogEntry], CatalogSyncResult]:
        """Load the merged catalog (remote if requested & available, else cached/local + custom)."""
        if attempt_remote_sync and remote_url.strip():
            return self.sync_remote_catalog(remote_url=remote_url, timeout=timeout)

        custom_entries = self.load_custom_entries()
        return self._load_offline_with_custom(
            custom_entries=custom_entries,
            fallback_reason="Catálogo local cargado.",
        )

    @staticmethod
    def extract_symbols(
        entries: list[StockCatalogEntry],
        etf_catalog: Optional[list[ETFCatalogEntry]] = None,
    ) -> tuple[list[str], list[str]]:
        """Return deduplicated ordered lists of (stock_tickers, etf_symbols)."""
        stocks: list[str] = []
        seen_stocks: set[str] = set()
        etfs: list[str] = []
        seen_etfs: set[str] = set()

        for entry in entries:
            if entry.ticker not in seen_stocks:
                seen_stocks.add(entry.ticker)
                stocks.append(entry.ticker)
            for etf in entry.etfs:
                if etf.symbol not in seen_etfs:
                    seen_etfs.add(etf.symbol)
                    etfs.append(etf.symbol)

        if etf_catalog:
            for etf_entry in etf_catalog:
                if etf_entry.symbol not in seen_etfs:
                    seen_etfs.add(etf_entry.symbol)
                    etfs.append(etf_entry.symbol)

        return stocks, etfs

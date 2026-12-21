"""Core headless engine for Stock & ETF Screener (zero UI dependencies)."""

from core.cache import MarketCache
from core.catalog import CatalogManager, SettingsManager, merge_catalogs, validate_catalog_payload
from core.exporter import export_to_csv, export_to_markdown
from core.fetcher import FinnhubClient, MarketDataService, RefreshReport, TradingViewFetcher
from core.models import (
    CatalogSyncResult,
    EarningsInfo,
    EnrichedETF,
    ETFDefinition,
    MarketQuote,
    NewsItem,
    ScreenerFilters,
    ScreenerStockResult,
    StockCatalogEntry,
    UserSettings,
    VolatilityDecayRow,
    get_bundle_dir,
    get_runtime_dir,
)
from core.screener import (
    compute_kpis,
    compute_volatility_decay,
    etfs_to_dataframe,
    evaluate_etf_liquidity,
    results_to_dataframe,
    screen_stocks,
)
from core.updater import (
    UpdateResult,
    apply_update_from_zip_bytes,
    apply_update_from_zip_file,
    check_github_latest_commit,
    download_and_apply_github_update,
    get_app_version,
)

__all__ = [
    "CatalogManager",
    "CatalogSyncResult",
    "EarningsInfo",
    "EnrichedETF",
    "ETFDefinition",
    "FinnhubClient",
    "MarketCache",
    "MarketDataService",
    "MarketQuote",
    "NewsItem",
    "RefreshReport",
    "ScreenerFilters",
    "ScreenerStockResult",
    "SettingsManager",
    "StockCatalogEntry",
    "TradingViewFetcher",
    "UpdateResult",
    "UserSettings",
    "VolatilityDecayRow",
    "apply_update_from_zip_bytes",
    "apply_update_from_zip_file",
    "check_github_latest_commit",
    "compute_kpis",
    "compute_volatility_decay",
    "download_and_apply_github_update",
    "etfs_to_dataframe",
    "evaluate_etf_liquidity",
    "export_to_csv",
    "export_to_markdown",
    "get_app_version",
    "get_bundle_dir",
    "get_runtime_dir",
    "merge_catalogs",
    "results_to_dataframe",
    "screen_stocks",
    "validate_catalog_payload",
]

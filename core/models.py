"""Data models, validation schemas, and runtime path resolution for Stock & ETF Screener.

Strictly decoupled from any UI/frontend framework.
"""

from __future__ import annotations

import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


def get_bundle_dir() -> Path:
    """Return directory containing bundled read-only assets (data/, .streamlit/)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


def get_runtime_dir() -> Path:
    """Return writable directory for local config, custom catalog, and SQLite cache."""
    override = os.environ.get("SCREENER_DATA_DIR")
    if override:
        path = Path(override).expanduser().resolve()
        path.mkdir(parents=True, exist_ok=True)
        return path

    if getattr(sys, "frozen", False):
        if sys.platform == "win32":
            base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
        else:
            base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
        path = base / "StockETFScreener"
        path.mkdir(parents=True, exist_ok=True)
        return path

    return Path(__file__).resolve().parent.parent


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_LEVERAGE_RE = re.compile(r"^\s*([+-]?\d+(?:\.\d+)?)\s*[xX]?\s*$")


def parse_leverage_factor(leverage: str) -> float:
    """Parse leverage string like '2x', '3x', '1.5x' into positive float magnitude."""
    match = _LEVERAGE_RE.match(str(leverage))
    if not match:
        return 1.0
    value = abs(float(match.group(1)))
    return value if value > 0 else 1.0


class ETFDefinition(BaseModel):
    """Schema for an ETF linked to an underlying stock."""

    model_config = ConfigDict(str_strip_whitespace=True)

    symbol: str = Field(..., min_length=1, max_length=16)
    type: Literal["Single-Stock", "Sector", "Index"]
    leverage: str = Field(..., min_length=1, max_length=12)
    direction: Literal["Long", "Short"]
    daily_reset: bool = True

    @field_validator("symbol")
    @classmethod
    def normalize_symbol(cls, v: str) -> str:
        cleaned = v.strip().upper()
        if not cleaned:
            raise ValueError("ETF symbol cannot be empty")
        return cleaned

    @field_validator("leverage")
    @classmethod
    def validate_leverage(cls, v: str) -> str:
        match = _LEVERAGE_RE.match(v)
        if not match:
            raise ValueError(f"Invalid leverage format: {v!r} (expected e.g. '2x', '3x', '1x')")
        num = abs(float(match.group(1)))
        if num <= 0:
            raise ValueError("Leverage factor must be positive")
        formatted = f"{int(num)}x" if num.is_integer() else f"{num:g}x"
        return formatted

    @property
    def leverage_factor(self) -> float:
        """Absolute leverage multiplier (e.g., 2.0 for '2x')."""
        return parse_leverage_factor(self.leverage)

    @property
    def signed_leverage_factor(self) -> float:
        """Signed leverage multiplier (+2.0 for Long 2x, -2.0 for Short 2x)."""
        sign = 1.0 if self.direction == "Long" else -1.0
        return sign * self.leverage_factor


class StockCatalogEntry(BaseModel):
    """Schema for an underlying stock and its associated ETFs."""

    model_config = ConfigDict(str_strip_whitespace=True)

    ticker: str = Field(..., min_length=1, max_length=24)
    name: str = Field(..., min_length=1, max_length=160)
    sector: str = Field(..., min_length=1, max_length=100)
    sub_segment: Optional[str] = Field(default=None, max_length=240)
    tradable_on: list[str] = Field(default_factory=list)
    etfs: list[ETFDefinition] = Field(default_factory=list)

    @field_validator("ticker")
    @classmethod
    def normalize_ticker(cls, v: str) -> str:
        cleaned = v.strip().upper()
        if not cleaned:
            raise ValueError("Stock ticker cannot be empty")
        return cleaned

    @field_validator("sub_segment")
    @classmethod
    def clean_sub_segment(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = v.strip()
        return cleaned or None

    @field_validator("tradable_on")
    @classmethod
    def clean_tradable_on(cls, v: list[str]) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for item in v:
            stripped = item.strip()
            if stripped and stripped not in seen:
                seen.add(stripped)
                result.append(stripped)
        return result

    @property
    def sub_segment_tags(self) -> list[str]:
        """Extract clean tags from sub_segment (supports 'A / B / C' and descriptive strings)."""
        if not self.sub_segment:
            return []
        # Strip trailing regional note after em-dash and parenthetical detail for clean tag grouping
        base = re.split(r"\s+[—–]\s+", self.sub_segment)[0]
        base = re.sub(r"\([^)]*\)", "", base)
        raw_parts = re.split(r"[/,|]+", base)
        seen: set[str] = set()
        tags: list[str] = []
        for part in raw_parts:
            tag = re.sub(r"\s{2,}", " ", part).strip(" -:")
            key = tag.lower()
            if tag and key not in seen:
                seen.add(key)
                tags.append(tag)
        return tags


class MarketQuote(BaseModel):
    """Normalized market snapshot for either an underlying stock or an ETF."""

    symbol: str
    asset_kind: Literal["stock", "etf"] = "stock"
    name: Optional[str] = None
    exchange: Optional[str] = None
    currency: Optional[str] = None
    price: Optional[float] = None
    change_pct: Optional[float] = None
    premarket_change_pct: Optional[float] = None
    volume: Optional[float] = None
    avg_volume: Optional[float] = None
    dollar_volume: Optional[float] = None
    avg_dollar_volume: Optional[float] = None
    rvol: Optional[float] = None
    beta: Optional[float] = None
    volatility_d: Optional[float] = None
    perf_1d: Optional[float] = None
    perf_1w: Optional[float] = None
    perf_1m: Optional[float] = None
    rsi_1h: Optional[float] = None
    rsi_4h: Optional[float] = None
    rsi_1d: Optional[float] = None
    rsi_1w: Optional[float] = None
    ema_20_1h: Optional[float] = None
    ema_50_1h: Optional[float] = None
    ema_200_1h: Optional[float] = None
    ema_20_4h: Optional[float] = None
    ema_50_4h: Optional[float] = None
    ema_200_4h: Optional[float] = None
    ema_20: Optional[float] = None
    ema_50: Optional[float] = None
    ema_200: Optional[float] = None
    ema_20_1w: Optional[float] = None
    ema_50_1w: Optional[float] = None
    ema_200_1w: Optional[float] = None
    high_52w: Optional[float] = None
    low_52w: Optional[float] = None
    next_earnings_date: Optional[str] = None
    eps_estimate: Optional[float] = None
    revenue_estimate: Optional[float] = None
    updated_at: Optional[str] = None

    @field_validator("symbol")
    @classmethod
    def normalize_symbol(cls, v: str) -> str:
        return v.strip().upper()

    def get_rsi(self, timeframe: str = "1D") -> Optional[float]:
        """Return RSI(14) for the requested timeframe ('1H', '4H', '1D', or '1W')."""
        tf = timeframe.strip().upper()
        mapping = {
            "1H": self.rsi_1h,
            "4H": self.rsi_4h,
            "1D": self.rsi_1d,
            "1W": self.rsi_1w,
        }
        return mapping.get(tf, self.rsi_1d)

    def get_emas(self, timeframe: str = "1D") -> tuple[Optional[float], Optional[float], Optional[float]]:
        """Return (EMA20, EMA50, EMA200) for the requested timeframe ('1H', '4H', '1D', or '1W')."""
        tf = timeframe.strip().upper()
        mapping = {
            "1H": (self.ema_20_1h, self.ema_50_1h, self.ema_200_1h),
            "4H": (self.ema_20_4h, self.ema_50_4h, self.ema_200_4h),
            "1D": (self.ema_20, self.ema_50, self.ema_200),
            "1W": (self.ema_20_1w, self.ema_50_1w, self.ema_200_1w),
        }
        return mapping.get(tf, (self.ema_20, self.ema_50, self.ema_200))

    def get_ema(self, period: int, timeframe: str = "1D") -> Optional[float]:
        """Return EMA(20/50/200) for the requested timeframe."""
        e20, e50, e200 = self.get_emas(timeframe)
        return {20: e20, 50: e50, 200: e200}.get(period)

    def _pct_distance(self, reference: Optional[float]) -> Optional[float]:
        if self.price is None or reference is None or reference <= 0:
            return None
        return round(((self.price - reference) / reference) * 100.0, 2)

    def get_ema_distance_pct(self, period: int, timeframe: str = "1D") -> Optional[float]:
        """Return percentage distance of current price from EMA(period) on the given timeframe."""
        return self._pct_distance(self.get_ema(period, timeframe))

    @property
    def dist_ema20_pct(self) -> Optional[float]:
        """Percentage distance of current price from daily EMA20."""
        return self._pct_distance(self.ema_20)

    @property
    def dist_ema50_pct(self) -> Optional[float]:
        """Percentage distance of current price from daily EMA50."""
        return self._pct_distance(self.ema_50)

    @property
    def dist_ema200_pct(self) -> Optional[float]:
        """Percentage distance of current price from daily EMA200."""
        return self._pct_distance(self.ema_200)

    @property
    def drawdown_52w_pct(self) -> Optional[float]:
        """Percentage drawdown from 52-week high (<= 0.0 when below peak)."""
        dist = self._pct_distance(self.high_52w)
        if dist is None:
            return None
        return min(dist, 0.0)

    def get_ema_trend_label(self, timeframe: str = "1D") -> str:
        """Compact summary of price position relative to EMA20/50/200 on the given timeframe."""
        if self.price is None:
            return "N/D"
        e20, e50, e200 = self.get_emas(timeframe)
        if e20 and e50 and e200:
            if self.price > e20 > e50 > e200:
                return "Alcista (P>20>50>200)"
            if self.price < e20 < e50 < e200:
                return "Bajista (P<20<50<200)"
        if e200:
            return "Sobre EMA200" if self.price >= e200 else "Bajo EMA200"
        if e50:
            return "Sobre EMA50" if self.price >= e50 else "Bajo EMA50"
        if e20:
            return "Sobre EMA20" if self.price >= e20 else "Bajo EMA20"
        return "N/D"

    @property
    def ema_trend_label(self) -> str:
        """Compact summary of price position relative to daily EMA20/50/200."""
        return self.get_ema_trend_label("1D")

    @property
    def effective_dollar_volume(self) -> Optional[float]:
        """Return dollar volume, falling back to price * volume or avg_dollar_volume."""
        if self.dollar_volume is not None and self.dollar_volume > 0:
            return self.dollar_volume
        if self.price is not None and self.volume is not None and self.volume > 0:
            return self.price * self.volume
        if self.avg_dollar_volume is not None:
            return self.avg_dollar_volume
        if self.price is not None and self.avg_volume is not None:
            return self.price * self.avg_volume
        return self.dollar_volume


class NewsItem(BaseModel):
    """Recent headline item from Finnhub."""

    headline: str
    source: Optional[str] = None
    url: Optional[str] = None
    published_at: Optional[str] = None


class EarningsInfo(BaseModel):
    """Optional Finnhub enrichment for an underlying stock."""

    ticker: str
    next_earnings_date: Optional[str] = None
    eps_estimate: Optional[float] = None
    revenue_estimate: Optional[float] = None
    news: list[NewsItem] = Field(default_factory=list)
    updated_at: Optional[str] = None

    @field_validator("ticker")
    @classmethod
    def normalize_ticker(cls, v: str) -> str:
        return v.strip().upper()


DEFAULT_REMOTE_CATALOG_URL = (
    "https://raw.githubusercontent.com/byRokii/screener-catalog/refs/heads/main/catalog_etfs.json"
)


DEFAULT_APP_UPDATE_REPO = "byRokii/stock-etf-screener"
DEFAULT_APP_UPDATE_BRANCH = "main"


class UserSettings(BaseModel):
    """Local user settings stored outside version control in config/user_settings.json."""

    finnhub_api_key: str = ""
    remote_catalog_url: str = DEFAULT_REMOTE_CATALOG_URL
    auto_refresh_minutes: int = Field(default=0, ge=0, le=120)
    auto_refresh_seconds: int = Field(default=0, ge=0, le=3600)
    default_min_etf_avg_volume: float = Field(default=100_000.0, ge=0.0)
    default_min_etf_dollar_volume: float = Field(default=1_000_000.0, ge=0.0)
    app_update_repo: str = DEFAULT_APP_UPDATE_REPO
    app_update_branch: str = DEFAULT_APP_UPDATE_BRANCH
    github_update_token: str = ""

    @property
    def effective_auto_refresh_seconds(self) -> int:
        """Return active auto-refresh interval in seconds (supports legacy minutes setting)."""
        if self.auto_refresh_seconds > 0:
            return self.auto_refresh_seconds
        if self.auto_refresh_minutes > 0:
            return self.auto_refresh_minutes * 60
        return 0


class ScreenerFilters(BaseModel):
    """Filter criteria executed against the local cache."""

    search_query: str = ""
    sectors: list[str] = Field(default_factory=list)
    sub_segment_query: str = ""
    sub_segment_tags: list[str] = Field(default_factory=list)
    tradable_on: list[str] = Field(default_factory=list)
    only_with_single_stock_etf: bool = False
    etf_directions: list[Literal["Long", "Short"]] = Field(default_factory=list)
    etf_leverages: list[str] = Field(default_factory=list)
    min_price: Optional[float] = None
    max_price: Optional[float] = None
    min_change_pct: Optional[float] = None
    max_change_pct: Optional[float] = None
    min_premarket_pct: Optional[float] = None
    max_premarket_pct: Optional[float] = None
    min_rvol: Optional[float] = None
    rsi_timeframe: Literal["1H", "4H", "1D", "1W"] = "1D"
    rsi_zone: Literal["Todas", "Sobreventa (<=30)", "Neutral (30-70)", "Sobrecompra (>=70)"] = "Todas"
    min_rsi: Optional[float] = None
    max_rsi: Optional[float] = None
    ema_timeframe: Literal["1H", "4H", "1D", "1W"] = "1D"
    ema_position: Literal[
        "Todas",
        "Sobre EMA20",
        "Sobre EMA50",
        "Sobre EMA200",
        "Bajo EMA200",
        "Alineación Alcista (20>50>200)",
        "Alineación Bajista (20<50<200)",
    ] = "Todas"
    min_drawdown_52w_pct: Optional[float] = None
    max_drawdown_52w_pct: Optional[float] = None
    earnings_within_days: Optional[int] = None
    min_etf_avg_volume: float = Field(default=0.0, ge=0.0)
    min_etf_dollar_volume: float = Field(default=0.0, ge=0.0)
    hide_illiquid_etfs: bool = False


class VolatilityDecayRow(BaseModel):
    """Comparison of actual vs. theoretical leveraged ETF return for a horizon."""

    horizon: Literal["1D", "1W", "1M"]
    underlying_return_pct: Optional[float] = None
    theoretical_return_pct: Optional[float] = None
    etf_actual_return_pct: Optional[float] = None
    divergence_pct: Optional[float] = None


class EnrichedETF(BaseModel):
    """ETF definition combined with quote, liquidity status, and decay analysis."""

    definition: ETFDefinition
    quote: Optional[MarketQuote] = None
    is_liquid: bool = True
    illiquidity_reasons: list[str] = Field(default_factory=list)
    volatility_decay: list[VolatilityDecayRow] = Field(default_factory=list)


class ScreenerStockResult(BaseModel):
    """Hierarchical stock row with its enriched linked ETFs."""

    entry: StockCatalogEntry
    quote: Optional[MarketQuote] = None
    earnings: Optional[EarningsInfo] = None
    etfs: list[EnrichedETF] = Field(default_factory=list)
    total_etfs_count: int = 0
    liquid_etfs_count: int = 0
    has_single_stock_etf: bool = False


class ETFCatalogEntry(BaseModel):
    """Full catalog representation of any ETF (Single-Stock, Sector, Index, Bond, Volatility)."""

    symbol: str
    name: str = ""
    issuer: Optional[str] = None
    category: str = "Sectorial"
    type: Literal["Single-Stock", "Sector", "Index"] = "Sector"
    sub_segment: Optional[str] = None
    leverage: str = "1x"
    direction: Literal["Long", "Short"] = "Long"
    daily_reset: bool = False
    underlying: str = ""
    proxy_symbol: Optional[str] = None
    linked_stocks: list[str] = Field(default_factory=list)
    tradable_on: list[str] = Field(default_factory=list)
    bitunix_ticker: Optional[str] = None

    @field_validator("symbol")
    @classmethod
    def normalize_symbol(cls, v: str) -> str:
        return v.strip().upper()

    @property
    def leverage_factor(self) -> float:
        cleaned = self.leverage.lower().replace("x", "").strip()
        try:
            mag = abs(float(cleaned))
        except ValueError:
            mag = 1.0
        return -mag if self.direction == "Short" else mag


class ScreenerETFResult(BaseModel):
    """Screened ETF row combining catalog metadata, live quote, liquidity, and optional decay."""

    entry: ETFCatalogEntry
    quote: Optional[MarketQuote] = None
    is_liquid: bool = True
    illiquidity_reasons: list[str] = Field(default_factory=list)
    volatility_decay: list[VolatilityDecayRow] = Field(default_factory=list)


class CatalogSyncResult(BaseModel):
    """Status report for catalog loading and remote synchronization."""

    source: Literal["remote", "cached_remote", "local_base"]
    remote_synced: bool
    message: str
    total_stocks: int
    total_unique_etfs: int
    custom_stocks_merged: int = 0
    synced_at: Optional[str] = None


class OHLCVCandle(BaseModel):
    """Single OHLCV candlestick bar (UTC epoch seconds)."""

    timestamp: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


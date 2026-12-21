"""Batch market data fetcher (TradingView Scanner API) and optional Finnhub enrichment client.

No API keys are hardcoded. TradingView Scanner works without an API key and queries
both underlying stocks and associated ETFs in a single batch HTTP request.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Iterable, Optional

import requests

from core.cache import MarketCache
from core.catalog import CatalogManager
from core.models import EarningsInfo, MarketQuote, NewsItem, StockCatalogEntry, utc_now_iso

TRADINGVIEW_SCANNER_BASE = "https://scanner.tradingview.com"
TRADINGVIEW_SCANNER_URL = f"{TRADINGVIEW_SCANNER_BASE}/america/scan"
DEFAULT_TV_MARKETS = ("america", "korea", "china", "taiwan", "hongkong")
FINNHUB_BASE_URL = "https://finnhub.io/api/v1"

TV_COLUMNS = [
    "name",
    "description",
    "exchange",
    "currency",
    "type",
    "close",
    "change",
    "premarket_change",
    "volume",
    "average_volume_10d_calc",
    "average_volume_30d_calc",
    "relative_volume_10d_calc",
    "Value.Traded",
    "beta_1_year",
    "Volatility.D",
    "Perf.W",
    "Perf.1M",
    "RSI|60",
    "RSI|240",
    "RSI",
    "RSI|1W",
    "EMA20",
    "EMA50",
    "EMA200",
    "price_52_week_high",
    "price_52_week_low",
    "earnings_release_next_date",
    "earnings_per_share_forecast_next_fq",
    "revenue_forecast_next_fq",
]

_PRIMARY_EXCHANGES = {
    "NASDAQ": 0,
    "NYSE": 1,
    "AMEX": 2,
    "ARCA": 3,
    "CBOE": 4,
    "BATS": 5,
    "KRX": 6,
    "SSE": 7,
    "SZSE": 8,
    "TWSE": 9,
    "TPEX": 10,
    "HKEX": 11,
}


def _to_float(value: object) -> Optional[float]:
    if value is None:
        return None
    try:
        num = float(value)
        if math.isnan(num) or math.isinf(num):
            return None
        return num
    except (TypeError, ValueError):
        return None


def _epoch_to_iso_date(value: object) -> Optional[str]:
    """Convert TradingView epoch timestamp (seconds) into YYYY-MM-DD."""
    ts = _to_float(value)
    if ts is None or ts <= 0:
        return None
    try:
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return None


@dataclass
class RefreshReport:
    """Summary returned after a market data refresh."""

    success: bool
    source: str  # "live" or "cache"
    quotes_fetched: int = 0
    missing_symbols: list[str] = field(default_factory=list)
    finnhub_enriched: int = 0
    errors: list[str] = field(default_factory=list)
    refreshed_at: str = field(default_factory=utc_now_iso)


class TradingViewFetcher:
    """Batch client for TradingView's public multi-market scanner endpoints (US + KR/CN/TW/HK)."""

    def __init__(
        self,
        endpoint: str = TRADINGVIEW_SCANNER_URL,
        markets: tuple[str, ...] = DEFAULT_TV_MARKETS,
        timeout: float = 15.0,
        session: Optional[requests.Session] = None,
    ) -> None:
        self.endpoint = endpoint
        self.markets = markets
        self.timeout = timeout
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "Content-Type": "application/json",
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
                ),
            }
        )

    def _market_endpoint(self, market: str) -> str:
        if market == "america" and self.endpoint:
            return self.endpoint
        return f"{TRADINGVIEW_SCANNER_BASE}/{market}/scan"

    def _query_market_batch(
        self,
        market: str,
        pending_symbols: list[str],
        stock_set: set[str],
        etf_set: set[str],
        now: str,
        chunk_size: int,
    ) -> dict[str, tuple[tuple[int, float], MarketQuote]]:
        """Query a single TradingView regional market scanner for pending symbols."""
        # Map query aliases -> canonical catalog symbol (e.g., HKEX uses '7747' for catalog '07747')
        alias_to_canonical: dict[str, str] = {}
        query_symbols: list[str] = []
        for sym in pending_symbols:
            alias_to_canonical[sym] = sym
            query_symbols.append(sym)
            if market == "hongkong" and sym.isdigit() and sym.startswith("0"):
                stripped = sym.lstrip("0")
                if stripped and stripped not in alias_to_canonical:
                    alias_to_canonical[stripped] = sym
                    query_symbols.append(stripped)

        best_rows: dict[str, tuple[tuple[int, float], MarketQuote]] = {}
        url = self._market_endpoint(market)

        for start in range(0, len(query_symbols), chunk_size):
            batch = query_symbols[start : start + chunk_size]
            payload = {
                "filter": [
                    {
                        "left": "name",
                        "operation": "in_range",
                        "right": batch,
                    }
                ],
                "options": {"lang": "en"},
                "markets": [market],
                "columns": TV_COLUMNS,
                "range": [0, max(len(batch) * 4, 200)],
            }
            response = self.session.post(url, json=payload, timeout=self.timeout)
            response.raise_for_status()
            body = response.json()

            for item in body.get("data", []):
                values = item.get("d", [])
                if len(values) < len(TV_COLUMNS):
                    continue
                row = dict(zip(TV_COLUMNS, values))
                raw_symbol = str(row.get("name") or "").strip().upper()
                canonical_symbol = alias_to_canonical.get(raw_symbol)
                if not canonical_symbol:
                    continue

                exchange = str(row.get("exchange") or "").strip().upper()
                currency = str(row.get("currency") or "").strip().upper() or None
                raw_type = str(row.get("type") or "").strip().lower()
                price = _to_float(row.get("close"))
                change_pct = _to_float(row.get("change"))
                premarket_pct = _to_float(row.get("premarket_change"))
                volume = _to_float(row.get("volume"))
                avg_vol_10d = _to_float(row.get("average_volume_10d_calc"))
                avg_vol_30d = _to_float(row.get("average_volume_30d_calc"))
                avg_volume = avg_vol_30d if avg_vol_30d is not None else avg_vol_10d
                rvol = _to_float(row.get("relative_volume_10d_calc"))
                if rvol is None and volume is not None and avg_volume and avg_volume > 0:
                    rvol = volume / avg_volume

                value_traded = _to_float(row.get("Value.Traded"))
                dollar_volume = value_traded
                if (dollar_volume is None or dollar_volume == 0) and price is not None and volume is not None:
                    dollar_volume = price * volume

                avg_dollar_volume = (
                    price * avg_volume if (price is not None and avg_volume is not None) else None
                )

                asset_kind = (
                    "etf"
                    if (canonical_symbol in etf_set and canonical_symbol not in stock_set)
                    else "stock"
                )
                if raw_type == "fund" and canonical_symbol in etf_set:
                    asset_kind = "etf"

                quote = MarketQuote(
                    symbol=canonical_symbol,
                    asset_kind=asset_kind,
                    name=str(row.get("description") or "").strip() or None,
                    exchange=exchange or None,
                    currency=currency,
                    price=price,
                    change_pct=change_pct,
                    premarket_change_pct=premarket_pct,
                    volume=volume,
                    avg_volume=avg_volume,
                    dollar_volume=dollar_volume,
                    avg_dollar_volume=avg_dollar_volume,
                    rvol=rvol,
                    beta=_to_float(row.get("beta_1_year")),
                    volatility_d=_to_float(row.get("Volatility.D")),
                    perf_1d=change_pct,
                    perf_1w=_to_float(row.get("Perf.W")),
                    perf_1m=_to_float(row.get("Perf.1M")),
                    rsi_1h=_to_float(row.get("RSI|60")),
                    rsi_4h=_to_float(row.get("RSI|240")),
                    rsi_1d=_to_float(row.get("RSI")),
                    rsi_1w=_to_float(row.get("RSI|1W")),
                    ema_20=_to_float(row.get("EMA20")),
                    ema_50=_to_float(row.get("EMA50")),
                    ema_200=_to_float(row.get("EMA200")),
                    high_52w=_to_float(row.get("price_52_week_high")),
                    low_52w=_to_float(row.get("price_52_week_low")),
                    next_earnings_date=_epoch_to_iso_date(row.get("earnings_release_next_date")),
                    eps_estimate=_to_float(row.get("earnings_per_share_forecast_next_fq")),
                    revenue_estimate=_to_float(row.get("revenue_forecast_next_fq")),
                    updated_at=now,
                )

                exchange_rank = _PRIMARY_EXCHANGES.get(exchange, 99)
                vol_score = -(volume or avg_volume or 0.0)
                rank = (exchange_rank, vol_score)

                prev = best_rows.get(canonical_symbol)
                if prev is None or rank < prev[0]:
                    best_rows[canonical_symbol] = (rank, quote)

        return best_rows

    def fetch_batch(
        self,
        stock_symbols: Iterable[str],
        etf_symbols: Iterable[str],
        chunk_size: int = 200,
    ) -> tuple[list[MarketQuote], list[str]]:
        """Query TradingView Scanner across US and regional markets (KR/CN/TW/HK) for missing symbols.

        Returns:
            (quotes, missing_symbols)
        """
        stock_set = {s.strip().upper() for s in stock_symbols if s and s.strip()}
        etf_set = {s.strip().upper() for s in etf_symbols if s and s.strip()}
        all_symbols = sorted(stock_set | etf_set)
        if not all_symbols:
            return [], []

        now = utc_now_iso()
        found_quotes: dict[str, MarketQuote] = {}
        pending = list(all_symbols)

        for idx, market in enumerate(self.markets):
            if not pending:
                break
            try:
                market_hits = self._query_market_batch(
                    market=market,
                    pending_symbols=pending,
                    stock_set=stock_set,
                    etf_set=etf_set,
                    now=now,
                    chunk_size=chunk_size,
                )
            except requests.RequestException:
                # Re-raise only if the primary market fails completely; regional fallbacks fail soft
                if idx == 0:
                    raise
                continue

            for sym, (_, quote) in market_hits.items():
                if sym not in found_quotes:
                    found_quotes[sym] = quote

            pending = [sym for sym in pending if sym not in found_quotes]

        quotes = [found_quotes[sym] for sym in sorted(found_quotes.keys())]
        return quotes, pending


class FinnhubClient:
    """Optional Finnhub client using each user's personal API key."""

    def __init__(
        self,
        base_url: str = FINNHUB_BASE_URL,
        timeout: float = 10.0,
        session: Optional[requests.Session] = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = session or requests.Session()

    def test_api_key(self, api_key: str) -> tuple[bool, str]:
        """Validate a user-provided Finnhub API key against a lightweight endpoint."""
        key = (api_key or "").strip()
        if not key:
            return False, "Ingresa una API key de Finnhub antes de probar."

        try:
            resp = self.session.get(
                f"{self.base_url}/quote",
                params={"symbol": "AAPL", "token": key},
                timeout=self.timeout,
            )
            if resp.status_code == 401:
                return False, "API key inválida o no autorizada (HTTP 401)."
            if resp.status_code == 429:
                return True, "API key válida, pero actualmente con límite de peticiones (HTTP 429)."
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, dict) and data.get("c") is not None:
                return True, f"Conexión exitosa con Finnhub (AAPL: ${data['c']:.2f})."
            return False, "Respuesta inesperada de Finnhub."
        except requests.RequestException as exc:
            return False, f"Error de conexión con Finnhub: {exc}"

    def fetch_enrichment(self, ticker: str, api_key: str) -> EarningsInfo:
        """Fetch next earnings date, EPS estimate, and recent headlines for one ticker."""
        sym = ticker.strip().upper()
        key = api_key.strip()
        today = date.today()
        future_horizon = today + timedelta(days=120)
        news_start = today - timedelta(days=7)

        next_earnings_date: Optional[str] = None
        eps_estimate: Optional[float] = None
        revenue_estimate: Optional[float] = None
        news_items: list[NewsItem] = []

        # 1. Upcoming earnings calendar
        cal_resp = self.session.get(
            f"{self.base_url}/calendar/earnings",
            params={
                "symbol": sym,
                "from": today.isoformat(),
                "to": future_horizon.isoformat(),
                "token": key,
            },
            timeout=self.timeout,
        )
        cal_resp.raise_for_status()
        cal_data = cal_resp.json()
        events = cal_data.get("earningsCalendar") or []
        upcoming = [e for e in events if e.get("date") and str(e["date"]) >= today.isoformat()]
        upcoming.sort(key=lambda e: str(e["date"]))
        if upcoming:
            first = upcoming[0]
            next_earnings_date = str(first.get("date"))
            eps_estimate = _to_float(first.get("epsEstimate"))
            revenue_estimate = _to_float(first.get("revenueEstimate"))

        # 2. Recent company news (top 5)
        news_resp = self.session.get(
            f"{self.base_url}/company-news",
            params={
                "symbol": sym,
                "from": news_start.isoformat(),
                "to": today.isoformat(),
                "token": key,
            },
            timeout=self.timeout,
        )
        news_resp.raise_for_status()
        raw_news = news_resp.json()
        if isinstance(raw_news, list):
            for article in raw_news[:5]:
                headline = str(article.get("headline") or "").strip()
                if not headline:
                    continue
                ts = article.get("datetime")
                published_iso: Optional[str] = None
                if isinstance(ts, (int, float)) and ts > 0:
                    published_iso = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
                news_items.append(
                    NewsItem(
                        headline=headline,
                        source=str(article.get("source") or "").strip() or None,
                        url=str(article.get("url") or "").strip() or None,
                        published_at=published_iso,
                    )
                )

        return EarningsInfo(
            ticker=sym,
            next_earnings_date=next_earnings_date,
            eps_estimate=eps_estimate,
            revenue_estimate=revenue_estimate,
            news=news_items,
            updated_at=utc_now_iso(),
        )

    def fetch_batch(
        self,
        tickers: Iterable[str],
        api_key: str,
        delay_seconds: float = 0.15,
    ) -> tuple[list[EarningsInfo], list[str]]:
        """Enrich multiple underlying tickers while respecting free-tier rate limits."""
        key = (api_key or "").strip()
        if not key:
            return [], []

        results: list[EarningsInfo] = []
        errors: list[str] = []
        unique_tickers = list(dict.fromkeys(t.strip().upper() for t in tickers if t and t.strip()))

        for idx, ticker in enumerate(unique_tickers):
            try:
                results.append(self.fetch_enrichment(ticker=ticker, api_key=key))
            except requests.HTTPError as exc:
                status = exc.response.status_code if exc.response is not None else None
                if status == 401:
                    errors.append("Finnhub rechazó la API key (HTTP 401).")
                    break
                if status == 429:
                    errors.append(f"Límite de tasa de Finnhub alcanzado al consultar {ticker}.")
                    break
                errors.append(f"Finnhub error en {ticker}: HTTP {status}")
            except requests.RequestException as exc:
                errors.append(f"Error de red Finnhub en {ticker}: {exc}")

            if delay_seconds > 0 and idx < len(unique_tickers) - 1:
                time.sleep(delay_seconds)

        return results, errors


class MarketDataService:
    """High-level coordinator that fetches live snapshots and writes them to SQLite cache."""

    def __init__(
        self,
        cache: MarketCache,
        tv_fetcher: Optional[TradingViewFetcher] = None,
        finnhub_client: Optional[FinnhubClient] = None,
    ) -> None:
        self.cache = cache
        self.tv_fetcher = tv_fetcher or TradingViewFetcher()
        self.finnhub_client = finnhub_client or FinnhubClient()

    def refresh(
        self,
        catalog_entries: list[StockCatalogEntry],
        finnhub_api_key: str = "",
        include_finnhub: bool = True,
    ) -> RefreshReport:
        """Fetch latest quotes (and optional Finnhub data) and update SQLite cache."""
        stock_symbols, etf_symbols = CatalogManager.extract_symbols(catalog_entries)
        errors: list[str] = []
        quotes_fetched = 0
        missing_symbols: list[str] = []
        source = "cache"

        try:
            quotes, missing_symbols = self.tv_fetcher.fetch_batch(
                stock_symbols=stock_symbols,
                etf_symbols=etf_symbols,
            )
            if quotes:
                quotes_fetched = self.cache.upsert_quotes(quotes, source_label="live")
                source = "live"
            else:
                errors.append("TradingView no devolvió cotizaciones para los símbolos solicitados.")
        except requests.RequestException as exc:
            errors.append(f"Error consultando TradingView Scanner: {exc}")

        finnhub_enriched = 0
        if include_finnhub and finnhub_api_key.strip():
            earnings_items, fh_errors = self.finnhub_client.fetch_batch(
                tickers=stock_symbols,
                api_key=finnhub_api_key.strip(),
            )
            if earnings_items:
                finnhub_enriched = self.cache.upsert_earnings(earnings_items)
            errors.extend(fh_errors)

        return RefreshReport(
            success=(quotes_fetched > 0),
            source=source,
            quotes_fetched=quotes_fetched,
            missing_symbols=missing_symbols,
            finnhub_enriched=finnhub_enriched,
            errors=errors,
            refreshed_at=utc_now_iso(),
        )

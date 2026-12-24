"""Batch market data fetcher (TradingView Scanner API) and optional Finnhub enrichment client.

No API keys are hardcoded. TradingView Scanner works without an API key and queries
both underlying stocks and associated ETFs in a single batch HTTP request.
"""

from __future__ import annotations

import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Iterable, Optional

import requests

from core.cache import MarketCache
from core.catalog import CatalogManager
from core.models import (
    EarningsInfo,
    ETFCatalogEntry,
    MarketQuote,
    NewsItem,
    OHLCVCandle,
    StockCatalogEntry,
    utc_now_iso,
)

TRADINGVIEW_SCANNER_BASE = "https://scanner.tradingview.com"
TRADINGVIEW_SCANNER_URL = f"{TRADINGVIEW_SCANNER_BASE}/america/scan"
YAHOO_SPARK_URL = "https://query1.finance.yahoo.com/v7/finance/spark"
YAHOO_CHART_BASE_URL = "https://query1.finance.yahoo.com/v8/finance/chart"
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
    "EMA20|60",
    "EMA50|60",
    "EMA200|60",
    "EMA20|240",
    "EMA50|240",
    "EMA200|240",
    "EMA20",
    "EMA50",
    "EMA200",
    "EMA20|1W",
    "EMA50|1W",
    "EMA200|1W",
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


def _request_with_retry(
    session: requests.Session,
    method: str,
    url: str,
    *,
    max_retries: int = 2,
    backoff_seconds: float = 0.4,
    **kwargs: object,
) -> requests.Response:
    """Execute an HTTP request, dropping stale keep-alive sockets and retrying on transient drops.

    Prevents Windows WinError 10054 / RemoteDisconnected errors when remote hosts close
    idle pooled sockets between periodic refreshes.
    """
    last_exc: Optional[requests.RequestException] = None
    for attempt in range(max_retries + 1):
        try:
            fn = session.post if method.upper() == "POST" else session.get
            resp = fn(url, **kwargs)
            if resp.status_code in (502, 503, 504) and attempt < max_retries:
                try:
                    session.close()
                except Exception:
                    pass
                if backoff_seconds > 0:
                    time.sleep(backoff_seconds * (attempt + 1))
                continue
            return resp
        except (
            requests.ConnectionError,
            requests.Timeout,
            requests.exceptions.ChunkedEncodingError,
        ) as exc:
            last_exc = exc
            try:
                session.close()
            except Exception:
                pass
            if attempt >= max_retries:
                raise
            if backoff_seconds > 0:
                time.sleep(backoff_seconds * (attempt + 1))

    assert last_exc is not None
    raise last_exc


@dataclass
class RefreshReport:
    """Summary returned after a market data refresh."""

    success: bool
    source: str  # "live" or "cache"
    quotes_fetched: int = 0
    realtime_overlaid: int = 0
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
        max_retries: int = 2,
        retry_backoff: float = 0.4,
    ) -> None:
        self.endpoint = endpoint
        self.markets = markets
        self.timeout = timeout
        self.max_retries = max_retries
        self.retry_backoff = retry_backoff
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
            response = _request_with_retry(
                self.session,
                "POST",
                url,
                max_retries=self.max_retries,
                backoff_seconds=self.retry_backoff,
                json=payload,
                timeout=self.timeout,
            )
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
                    ema_20_1h=_to_float(row.get("EMA20|60")),
                    ema_50_1h=_to_float(row.get("EMA50|60")),
                    ema_200_1h=_to_float(row.get("EMA200|60")),
                    ema_20_4h=_to_float(row.get("EMA20|240")),
                    ema_50_4h=_to_float(row.get("EMA50|240")),
                    ema_200_4h=_to_float(row.get("EMA200|240")),
                    ema_20=_to_float(row.get("EMA20")),
                    ema_50=_to_float(row.get("EMA50")),
                    ema_200=_to_float(row.get("EMA200")),
                    ema_20_1w=_to_float(row.get("EMA20|1W")),
                    ema_50_1w=_to_float(row.get("EMA50|1W")),
                    ema_200_1w=_to_float(row.get("EMA200|1W")),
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


_YAHOO_EXCHANGE_SUFFIX = {
    "KRX": ".KS",
    "SSE": ".SS",
    "SZSE": ".SZ",
    "TWSE": ".TW",
    "TPEX": ".TWO",
    "HKEX": ".HK",
}


class YahooLivePriceFetcher:
    """Zero-API-key real-time batch price overlay via Yahoo Finance v7 spark endpoint.

    TradingView's unauthenticated public scanner serves 15-minute delayed quotes
    (``delayed_streaming_900``) for US exchanges. Overlaying Yahoo Finance spark quotes
    provides ~1-3 second real-time prices, intraday % change, and volume across US,
    Korea, China, Taiwan, and Hong Kong in ~0.3s per batch while preserving all
    TradingView technical indicators (RSI Multi-TF, EMAs, RVOL, earnings, etc.).
    """

    def __init__(
        self,
        endpoint: str = YAHOO_SPARK_URL,
        timeout: float = 8.0,
        session: Optional[requests.Session] = None,
        max_retries: int = 2,
        retry_backoff: float = 0.3,
    ) -> None:
        self.endpoint = endpoint
        self.timeout = timeout
        self.max_retries = max_retries
        self.retry_backoff = retry_backoff
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
                ),
                "Accept": "application/json",
            }
        )

    @staticmethod
    def to_yahoo_symbol(symbol: str, exchange: Optional[str] = None) -> str:
        """Map a canonical catalog symbol + exchange into its Yahoo Finance ticker."""
        sym = symbol.strip().upper()
        ex = (exchange or "").strip().upper()
        if ex == "HKEX":
            stripped = sym.lstrip("0")
            if len(stripped) < 4:
                stripped = stripped.zfill(4)
            return f"{stripped}.HK"
        if ex in _YAHOO_EXCHANGE_SUFFIX:
            return f"{sym}{_YAHOO_EXCHANGE_SUFFIX[ex]}"
        return sym.replace(".", "-")

    def fetch_live_prices(
        self,
        symbols_with_exchange: dict[str, Optional[str]],
        chunk_size: int = 20,
    ) -> dict[str, dict[str, Optional[float]]]:
        """Fetch real-time price snapshots in batch; returns {canonical_symbol: fields}."""
        if not symbols_with_exchange:
            return {}

        yf_to_canonical: dict[str, str] = {}
        yf_symbols: list[str] = []
        for canonical, exchange in symbols_with_exchange.items():
            yf_sym = self.to_yahoo_symbol(canonical, exchange)
            if yf_sym not in yf_to_canonical:
                yf_to_canonical[yf_sym] = canonical
                yf_symbols.append(yf_sym)

        now_epoch = int(time.time())
        results: dict[str, dict[str, Optional[float]]] = {}

        for start in range(0, len(yf_symbols), chunk_size):
            batch = yf_symbols[start : start + chunk_size]
            resp = _request_with_retry(
                self.session,
                "GET",
                self.endpoint,
                max_retries=self.max_retries,
                backoff_seconds=self.retry_backoff,
                params={
                    "symbols": ",".join(batch),
                    "range": "1d",
                    "interval": "1m",
                    "includePrePost": "true",
                    "_": str(now_epoch),
                },
                timeout=self.timeout,
            )
            resp.raise_for_status()
            payload = resp.json()

            for item in payload.get("spark", {}).get("result", []):
                responses = item.get("response") or []
                if not responses:
                    continue
                meta = responses[0].get("meta") or {}
                yf_sym = str(meta.get("symbol") or "").strip().upper()
                canonical = yf_to_canonical.get(yf_sym)
                if not canonical:
                    continue

                price = _to_float(meta.get("regularMarketPrice"))
                if price is None:
                    price = _to_float(meta.get("fulldayPrice"))
                if price is None or price <= 0:
                    continue

                prev_close = _to_float(meta.get("previousClose"))
                if prev_close is None or prev_close <= 0:
                    prev_close = _to_float(meta.get("chartPreviousClose"))

                change_pct = _to_float(meta.get("regularMarketChangePercent"))
                if change_pct is None and prev_close and prev_close > 0:
                    change_pct = ((price - prev_close) / prev_close) * 100.0

                # Compute live pre-market % if currently inside the pre-market window
                premarket_pct: Optional[float] = None
                periods = meta.get("currentTradingPeriod") or {}
                pre_p = periods.get("pre") or {}
                reg_p = periods.get("regular") or {}
                pre_start = _to_float(pre_p.get("start"))
                reg_start = _to_float(reg_p.get("start"))
                fullday_price = _to_float(meta.get("fulldayPrice"))
                if (
                    pre_start is not None
                    and reg_start is not None
                    and pre_start <= now_epoch < reg_start
                    and fullday_price is not None
                    and prev_close
                    and prev_close > 0
                ):
                    premarket_pct = ((fullday_price - prev_close) / prev_close) * 100.0

                volume = _to_float(meta.get("regularMarketVolume"))
                if volume is not None and volume <= 0:
                    volume = None

                high_52w = _to_float(meta.get("fiftyTwoWeekHigh"))
                low_52w = _to_float(meta.get("fiftyTwoWeekLow"))

                results[canonical] = {
                    "price": price,
                    "change_pct": change_pct,
                    "premarket_change_pct": premarket_pct,
                    "volume": volume,
                    "high_52w": high_52w if (high_52w and high_52w > 0) else None,
                    "low_52w": low_52w if (low_52w and low_52w > 0) else None,
                }

        return results


def apply_live_price_overlay(
    quotes: list[MarketQuote],
    live_map: dict[str, dict[str, Optional[float]]],
    updated_at: Optional[str] = None,
) -> tuple[list[MarketQuote], int]:
    """Overlay real-time Yahoo price/change/volume onto TradingView quotes without losing technicals."""
    if not live_map:
        return quotes, 0

    ts = updated_at or utc_now_iso()
    merged: list[MarketQuote] = []
    overlaid = 0

    for q in quotes:
        live = live_map.get(q.symbol)
        if not live or live.get("price") is None:
            merged.append(q)
            continue

        new_price = live["price"]
        new_change = live.get("change_pct") if live.get("change_pct") is not None else q.change_pct
        new_vol = live.get("volume") if live.get("volume") is not None else q.volume
        new_pre = (
            live.get("premarket_change_pct")
            if live.get("premarket_change_pct") is not None
            else q.premarket_change_pct
        )

        new_dollar_vol = q.dollar_volume
        if new_price is not None and new_vol is not None:
            new_dollar_vol = new_price * new_vol

        new_avg_dollar_vol = q.avg_dollar_volume
        if new_price is not None and q.avg_volume is not None:
            new_avg_dollar_vol = new_price * q.avg_volume

        new_rvol = q.rvol
        if new_vol is not None and q.avg_volume and q.avg_volume > 0:
            new_rvol = new_vol / q.avg_volume

        new_high_52w = q.high_52w
        if live.get("high_52w") is not None:
            new_high_52w = max(live["high_52w"], new_price) if new_price else live["high_52w"]
        elif new_high_52w is not None and new_price is not None and new_price > new_high_52w:
            new_high_52w = new_price

        new_low_52w = q.low_52w
        if live.get("low_52w") is not None:
            new_low_52w = min(live["low_52w"], new_price) if new_price else live["low_52w"]
        elif new_low_52w is not None and new_price is not None and new_price < new_low_52w:
            new_low_52w = new_price

        merged.append(
            q.model_copy(
                update={
                    "price": new_price,
                    "change_pct": new_change,
                    "perf_1d": new_change,
                    "premarket_change_pct": new_pre,
                    "volume": new_vol,
                    "dollar_volume": new_dollar_vol,
                    "avg_dollar_volume": new_avg_dollar_vol,
                    "rvol": new_rvol,
                    "high_52w": new_high_52w,
                    "low_52w": new_low_52w,
                    "updated_at": ts,
                }
            )
        )
        overlaid += 1

    return merged, overlaid


_OHLCV_TF_PARAMS: dict[str, tuple[str, str]] = {
    "1H": ("60m", "60d"),
    "4H": ("60m", "60d"),
    "1D": ("1d", "1y"),
    "1W": ("1wk", "3y"),
}


def aggregate_ohlcv_4h(hourly_candles: list[OHLCVCandle]) -> list[OHLCVCandle]:
    """Aggregate 1H OHLCV bars into session-aligned 4H candles (blocks of up to 4 bars per day)."""
    if not hourly_candles:
        return []
    ordered = sorted(hourly_candles, key=lambda c: c.timestamp)
    buckets: list[list[OHLCVCandle]] = []
    current_bucket: list[OHLCVCandle] = []
    current_day: Optional[date] = None

    for bar in ordered:
        bar_day = datetime.fromtimestamp(bar.timestamp, tz=timezone.utc).date()
        if current_day is not None and (bar_day != current_day or len(current_bucket) >= 4):
            buckets.append(current_bucket)
            current_bucket = []
        current_bucket.append(bar)
        current_day = bar_day

    if current_bucket:
        buckets.append(current_bucket)

    result: list[OHLCVCandle] = []
    for grp in buckets:
        result.append(
            OHLCVCandle(
                timestamp=grp[0].timestamp,
                open=grp[0].open,
                high=max(c.high for c in grp),
                low=min(c.low for c in grp),
                close=grp[-1].close,
                volume=sum(c.volume for c in grp),
            )
        )
    return result


class YahooOHLCVFetcher:
    """Zero-API-key multi-market OHLCV candlestick fetcher via Yahoo Finance v8 chart API.

    Supports ``1H``, ``4H`` (aggregated from 60m bars), ``1D``, and ``1W`` across US,
    Hong Kong, Korea, China, Taiwan, and ETFs with controlled thread-pool concurrency.
    """

    def __init__(
        self,
        base_url: str = YAHOO_CHART_BASE_URL,
        timeout: float = 10.0,
        max_retries: int = 2,
        retry_backoff: float = 0.35,
        session: Optional[requests.Session] = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries
        self.retry_backoff = retry_backoff
        self._fixed_session = session
        self._thread_local = threading.local()

    def _get_session(self) -> requests.Session:
        if self._fixed_session is not None:
            return self._fixed_session
        sess = getattr(self._thread_local, "session", None)
        if sess is None:
            sess = requests.Session()
            sess.headers.update(
                {
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
                    ),
                    "Accept": "application/json",
                }
            )
            self._thread_local.session = sess
        return sess

    def fetch_symbol(
        self,
        symbol: str,
        exchange: Optional[str] = None,
        timeframe: str = "1D",
    ) -> list[OHLCVCandle]:
        """Fetch chronological OHLCV bars for a single canonical symbol and timeframe."""
        tf = timeframe.strip().upper()
        interval, rng = _OHLCV_TF_PARAMS.get(tf, ("1d", "1y"))
        yf_sym = YahooLivePriceFetcher.to_yahoo_symbol(symbol, exchange)
        url = f"{self.base_url}/{yf_sym}"

        resp = _request_with_retry(
            self._get_session(),
            "GET",
            url,
            max_retries=self.max_retries,
            backoff_seconds=self.retry_backoff,
            params={"interval": interval, "range": rng},
            timeout=self.timeout,
        )
        if resp.status_code == 404:
            return []
        resp.raise_for_status()
        payload = resp.json()
        results = (payload.get("chart") or {}).get("result") or []
        if not results:
            return []

        entry = results[0]
        timestamps = entry.get("timestamp") or []
        quotes_list = (entry.get("indicators") or {}).get("quote") or []
        if not timestamps or not quotes_list:
            return []

        q = quotes_list[0]
        opens = q.get("open") or []
        highs = q.get("high") or []
        lows = q.get("low") or []
        closes = q.get("close") or []
        volumes = q.get("volume") or []

        candles: list[OHLCVCandle] = []
        n = min(len(timestamps), len(opens), len(highs), len(lows), len(closes))
        for i in range(n):
            ts = timestamps[i]
            o = _to_float(opens[i])
            h = _to_float(highs[i])
            lo = _to_float(lows[i])
            c = _to_float(closes[i])
            v = _to_float(volumes[i]) if i < len(volumes) else 0.0
            if ts is None or o is None or h is None or lo is None or c is None:
                continue
            if h < lo or o <= 0 or c <= 0:
                continue
            candles.append(
                OHLCVCandle(
                    timestamp=int(ts),
                    open=o,
                    high=h,
                    low=lo,
                    close=c,
                    volume=v if (v is not None and v >= 0) else 0.0,
                )
            )

        if tf == "4H":
            return aggregate_ohlcv_4h(candles)
        return candles

    def fetch_batch(
        self,
        symbols_with_exchange: dict[str, Optional[str]],
        timeframe: str = "1D",
        max_workers: int = 8,
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> tuple[dict[str, list[OHLCVCandle]], list[str]]:
        """Fetch OHLCV candles concurrently for multiple symbols."""
        if not symbols_with_exchange:
            return {}, []

        items = list(symbols_with_exchange.items())
        total = len(items)
        fetched: dict[str, list[OHLCVCandle]] = {}
        failed: list[str] = []
        completed = 0

        workers = 1 if self._fixed_session is not None else max(1, min(max_workers, total))

        def _worker(sym: str, exch: Optional[str]) -> tuple[str, list[OHLCVCandle], bool]:
            try:
                bars = self.fetch_symbol(sym, exchange=exch, timeframe=timeframe)
                return sym, bars, bool(bars)
            except requests.RequestException:
                return sym, [], False

        if workers == 1:
            for sym, exch in items:
                s, bars, ok = _worker(sym, exch)
                if ok:
                    fetched[s] = bars
                else:
                    failed.append(s)
                completed += 1
                if progress_callback:
                    progress_callback(completed, total)
        else:
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = {executor.submit(_worker, sym, exch): sym for sym, exch in items}
                for fut in as_completed(futures):
                    s, bars, ok = fut.result()
                    if ok:
                        fetched[s] = bars
                    else:
                        failed.append(s)
                    completed += 1
                    if progress_callback:
                        progress_callback(completed, total)

        return fetched, sorted(failed)


class MarketDataService:
    """High-level coordinator that fetches live snapshots and writes them to SQLite cache."""

    def __init__(
        self,
        cache: MarketCache,
        tv_fetcher: Optional[TradingViewFetcher] = None,
        finnhub_client: Optional[FinnhubClient] = None,
        live_price_fetcher: Optional[YahooLivePriceFetcher] = None,
        ohlcv_fetcher: Optional[YahooOHLCVFetcher] = None,
    ) -> None:
        self.cache = cache
        self.tv_fetcher = tv_fetcher or TradingViewFetcher()
        self.finnhub_client = finnhub_client or FinnhubClient()
        self.live_price_fetcher = live_price_fetcher or YahooLivePriceFetcher()
        self.ohlcv_fetcher = ohlcv_fetcher or YahooOHLCVFetcher()

    def refresh(
        self,
        catalog_entries: list[StockCatalogEntry],
        finnhub_api_key: str = "",
        include_finnhub: bool = True,
        etf_catalog: Optional[list[ETFCatalogEntry]] = None,
    ) -> RefreshReport:
        """Fetch latest TradingView technicals + real-time Yahoo prices (and optional Finnhub)."""
        stock_symbols, etf_symbols = CatalogManager.extract_symbols(
            catalog_entries, etf_catalog=etf_catalog
        )
        errors: list[str] = []
        quotes_fetched = 0
        realtime_overlaid = 0
        missing_symbols: list[str] = []
        source = "cache"

        try:
            quotes, missing_symbols = self.tv_fetcher.fetch_batch(
                stock_symbols=stock_symbols,
                etf_symbols=etf_symbols,
            )
            if quotes:
                # Overlay ~1-3s real-time prices from Yahoo Finance (fail-soft)
                try:
                    sym_exch = {q.symbol: q.exchange for q in quotes}
                    live_map = self.live_price_fetcher.fetch_live_prices(sym_exch)
                    quotes, realtime_overlaid = apply_live_price_overlay(quotes, live_map)
                except requests.RequestException:
                    realtime_overlaid = 0

                source_label = "live_rt" if realtime_overlaid > 0 else "live"
                quotes_fetched = self.cache.upsert_quotes(quotes, source_label=source_label)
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
            realtime_overlaid=realtime_overlaid,
            missing_symbols=missing_symbols,
            finnhub_enriched=finnhub_enriched,
            errors=errors,
            refreshed_at=utc_now_iso(),
        )

    def refresh_live_prices_only(
        self,
        catalog_entries: list[StockCatalogEntry],
        etf_catalog: Optional[list[ETFCatalogEntry]] = None,
    ) -> RefreshReport:
        """Ultra-fast (~0.3s) real-time price/volume refresh over cached TradingView technicals.

        Falls back automatically to a full TradingView + Yahoo refresh if the local cache
        does not yet contain quotes for the catalog.
        """
        stock_symbols, etf_symbols = CatalogManager.extract_symbols(
            catalog_entries, etf_catalog=etf_catalog
        )
        expected_symbols = set(stock_symbols) | set(etf_symbols)
        cached_map = self.cache.get_all_quotes()
        cached_quotes = [q for sym, q in cached_map.items() if sym in expected_symbols]

        if not cached_quotes or len(cached_quotes) < max(1, int(len(expected_symbols) * 0.7)):
            return self.refresh(
                catalog_entries=catalog_entries,
                finnhub_api_key="",
                include_finnhub=False,
                etf_catalog=etf_catalog,
            )

        errors: list[str] = []
        try:
            sym_exch = {q.symbol: q.exchange for q in cached_quotes}
            live_map = self.live_price_fetcher.fetch_live_prices(sym_exch)
            now = utc_now_iso()
            updated_quotes, overlaid = apply_live_price_overlay(cached_quotes, live_map, updated_at=now)
            if overlaid > 0:
                quotes_fetched = self.cache.upsert_quotes(updated_quotes, source_label="live_rt")
                return RefreshReport(
                    success=True,
                    source="live",
                    quotes_fetched=quotes_fetched,
                    realtime_overlaid=overlaid,
                    refreshed_at=now,
                )
        except requests.RequestException as exc:
            errors.append(f"Error consultando cotizaciones en tiempo real: {exc}")

        # Fallback to full TradingView refresh if Yahoo live overlay failed
        report = self.refresh(
            catalog_entries=catalog_entries,
            finnhub_api_key="",
            include_finnhub=False,
            etf_catalog=etf_catalog,
        )
        if errors and not report.success:
            report.errors = errors + report.errors
        return report

    def refresh_ohlcv(
        self,
        symbols_with_exchange: dict[str, Optional[str]],
        timeframe: str = "1D",
        max_workers: int = 8,
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> tuple[int, list[str]]:
        """Fetch OHLCV candles in parallel for all requested symbols and persist into SQLite."""
        tf = timeframe.strip().upper()
        fetched, failed = self.ohlcv_fetcher.fetch_batch(
            symbols_with_exchange=symbols_with_exchange,
            timeframe=tf,
            max_workers=max_workers,
            progress_callback=progress_callback,
        )
        stored = self.cache.upsert_ohlcv_batch(fetched, timeframe=tf)
        return stored, failed

    def refresh_ohlcv_single(
        self,
        symbol: str,
        exchange: Optional[str] = None,
        timeframe: str = "1D",
    ) -> list[OHLCVCandle]:
        """Fetch and persist OHLCV candles for one symbol on demand."""
        tf = timeframe.strip().upper()
        bars = self.ohlcv_fetcher.fetch_symbol(symbol, exchange=exchange, timeframe=tf)
        if bars:
            self.cache.upsert_ohlcv(symbol, timeframe=tf, candles=bars)
        return bars


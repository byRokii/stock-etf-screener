"""SQLite local cache for market quotes, short snapshot history, earnings, and metadata.

All UI filtering runs against this local cache in milliseconds without triggering API calls.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Iterable, Optional

from core.models import EarningsInfo, MarketQuote, NewsItem, OHLCVCandle, get_runtime_dir, utc_now_iso


class MarketCache:
    """Thread-safe SQLite persistence layer for snapshots and enrichment data."""

    def __init__(self, db_path: Optional[Path] = None, max_history_per_symbol: int = 90) -> None:
        self.db_path = db_path or (get_runtime_dir() / "data" / "market_cache.db")
        self.max_history_per_symbol = max_history_per_symbol
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS market_quotes (
                    symbol TEXT PRIMARY KEY,
                    asset_kind TEXT NOT NULL,
                    name TEXT,
                    exchange TEXT,
                    currency TEXT,
                    price REAL,
                    change_pct REAL,
                    premarket_change_pct REAL,
                    volume REAL,
                    avg_volume REAL,
                    dollar_volume REAL,
                    avg_dollar_volume REAL,
                    rvol REAL,
                    beta REAL,
                    volatility_d REAL,
                    perf_1d REAL,
                    perf_1w REAL,
                    perf_1m REAL,
                    rsi_1h REAL,
                    rsi_4h REAL,
                    rsi_1d REAL,
                    rsi_1w REAL,
                    ema_20_1h REAL,
                    ema_50_1h REAL,
                    ema_200_1h REAL,
                    ema_20_4h REAL,
                    ema_50_4h REAL,
                    ema_200_4h REAL,
                    ema_20 REAL,
                    ema_50 REAL,
                    ema_200 REAL,
                    ema_20_1w REAL,
                    ema_50_1w REAL,
                    ema_200_1w REAL,
                    high_52w REAL,
                    low_52w REAL,
                    next_earnings_date TEXT,
                    eps_estimate REAL,
                    revenue_estimate REAL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS quote_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    price REAL,
                    change_pct REAL,
                    volume REAL,
                    rvol REAL,
                    perf_1w REAL,
                    perf_1m REAL,
                    captured_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_quote_history_symbol_time
                    ON quote_history(symbol, captured_at DESC);

                CREATE TABLE IF NOT EXISTS earnings_cache (
                    ticker TEXT PRIMARY KEY,
                    next_earnings_date TEXT,
                    eps_estimate REAL,
                    revenue_estimate REAL,
                    news_json TEXT NOT NULL DEFAULT '[]',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ohlcv_candles (
                    symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    timestamp INTEGER NOT NULL,
                    open REAL NOT NULL,
                    high REAL NOT NULL,
                    low REAL NOT NULL,
                    close REAL NOT NULL,
                    volume REAL NOT NULL DEFAULT 0,
                    PRIMARY KEY (symbol, timeframe, timestamp)
                );

                CREATE INDEX IF NOT EXISTS idx_ohlcv_symbol_tf
                    ON ohlcv_candles(symbol, timeframe, timestamp ASC);

                CREATE TABLE IF NOT EXISTS cache_metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            self._migrate_schema(conn)

    def _migrate_schema(self, conn: sqlite3.Connection) -> None:
        """Safely add newly introduced columns to existing local SQLite databases."""
        existing_cols = {
            row["name"] for row in conn.execute("PRAGMA table_info(market_quotes)").fetchall()
        }
        migrations = {
            "currency": "TEXT",
            "rsi_1h": "REAL",
            "rsi_4h": "REAL",
            "rsi_1d": "REAL",
            "rsi_1w": "REAL",
            "ema_20_1h": "REAL",
            "ema_50_1h": "REAL",
            "ema_200_1h": "REAL",
            "ema_20_4h": "REAL",
            "ema_50_4h": "REAL",
            "ema_200_4h": "REAL",
            "ema_20": "REAL",
            "ema_50": "REAL",
            "ema_200": "REAL",
            "ema_20_1w": "REAL",
            "ema_50_1w": "REAL",
            "ema_200_1w": "REAL",
            "high_52w": "REAL",
            "low_52w": "REAL",
            "next_earnings_date": "TEXT",
            "eps_estimate": "REAL",
            "revenue_estimate": "REAL",
        }
        for col, col_type in migrations.items():
            if col not in existing_cols:
                conn.execute(f"ALTER TABLE market_quotes ADD COLUMN {col} {col_type};")

    def upsert_quotes(self, quotes: list[MarketQuote], source_label: str = "live") -> int:
        """Store latest quote snapshots and append to short rolling history."""
        if not quotes:
            return 0
        now = utc_now_iso()
        with self._connect() as conn:
            for q in quotes:
                ts = q.updated_at or now
                conn.execute(
                    """
                    INSERT INTO market_quotes (
                        symbol, asset_kind, name, exchange, currency, price, change_pct,
                        premarket_change_pct, volume, avg_volume, dollar_volume,
                        avg_dollar_volume, rvol, beta, volatility_d,
                        perf_1d, perf_1w, perf_1m,
                        rsi_1h, rsi_4h, rsi_1d, rsi_1w,
                        ema_20_1h, ema_50_1h, ema_200_1h,
                        ema_20_4h, ema_50_4h, ema_200_4h,
                        ema_20, ema_50, ema_200,
                        ema_20_1w, ema_50_1w, ema_200_1w,
                        high_52w, low_52w,
                        next_earnings_date, eps_estimate, revenue_estimate, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(symbol) DO UPDATE SET
                        asset_kind = excluded.asset_kind,
                        name = excluded.name,
                        exchange = excluded.exchange,
                        currency = excluded.currency,
                        price = excluded.price,
                        change_pct = excluded.change_pct,
                        premarket_change_pct = excluded.premarket_change_pct,
                        volume = excluded.volume,
                        avg_volume = excluded.avg_volume,
                        dollar_volume = excluded.dollar_volume,
                        avg_dollar_volume = excluded.avg_dollar_volume,
                        rvol = excluded.rvol,
                        beta = excluded.beta,
                        volatility_d = excluded.volatility_d,
                        perf_1d = excluded.perf_1d,
                        perf_1w = excluded.perf_1w,
                        perf_1m = excluded.perf_1m,
                        rsi_1h = excluded.rsi_1h,
                        rsi_4h = excluded.rsi_4h,
                        rsi_1d = excluded.rsi_1d,
                        rsi_1w = excluded.rsi_1w,
                        ema_20_1h = excluded.ema_20_1h,
                        ema_50_1h = excluded.ema_50_1h,
                        ema_200_1h = excluded.ema_200_1h,
                        ema_20_4h = excluded.ema_20_4h,
                        ema_50_4h = excluded.ema_50_4h,
                        ema_200_4h = excluded.ema_200_4h,
                        ema_20 = excluded.ema_20,
                        ema_50 = excluded.ema_50,
                        ema_200 = excluded.ema_200,
                        ema_20_1w = excluded.ema_20_1w,
                        ema_50_1w = excluded.ema_50_1w,
                        ema_200_1w = excluded.ema_200_1w,
                        high_52w = excluded.high_52w,
                        low_52w = excluded.low_52w,
                        next_earnings_date = excluded.next_earnings_date,
                        eps_estimate = excluded.eps_estimate,
                        revenue_estimate = excluded.revenue_estimate,
                        updated_at = excluded.updated_at
                    """,
                    (
                        q.symbol,
                        q.asset_kind,
                        q.name,
                        q.exchange,
                        q.currency,
                        q.price,
                        q.change_pct,
                        q.premarket_change_pct,
                        q.volume,
                        q.avg_volume,
                        q.dollar_volume,
                        q.avg_dollar_volume,
                        q.rvol,
                        q.beta,
                        q.volatility_d,
                        q.perf_1d,
                        q.perf_1w,
                        q.perf_1m,
                        q.rsi_1h,
                        q.rsi_4h,
                        q.rsi_1d,
                        q.rsi_1w,
                        q.ema_20_1h,
                        q.ema_50_1h,
                        q.ema_200_1h,
                        q.ema_20_4h,
                        q.ema_50_4h,
                        q.ema_200_4h,
                        q.ema_20,
                        q.ema_50,
                        q.ema_200,
                        q.ema_20_1w,
                        q.ema_50_1w,
                        q.ema_200_1w,
                        q.high_52w,
                        q.low_52w,
                        q.next_earnings_date,
                        q.eps_estimate,
                        q.revenue_estimate,
                        ts,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO quote_history (
                        symbol, price, change_pct, volume, rvol, perf_1w, perf_1m, captured_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        q.symbol,
                        q.price,
                        q.change_pct,
                        q.volume,
                        q.rvol,
                        q.perf_1w,
                        q.perf_1m,
                        ts,
                    ),
                )
                conn.execute(
                    """
                    DELETE FROM quote_history
                    WHERE symbol = ? AND id NOT IN (
                        SELECT id FROM quote_history
                        WHERE symbol = ?
                        ORDER BY id DESC
                        LIMIT ?
                    )
                    """,
                    (q.symbol, q.symbol, self.max_history_per_symbol),
                )

            conn.execute(
                "INSERT OR REPLACE INTO cache_metadata(key, value) VALUES ('last_market_refresh_at', ?)",
                (now,),
            )
            conn.execute(
                "INSERT OR REPLACE INTO cache_metadata(key, value) VALUES ('last_data_source', ?)",
                (source_label,),
            )
        return len(quotes)

    def get_all_quotes(self) -> dict[str, MarketQuote]:
        """Load all cached market quotes keyed by uppercase symbol."""
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM market_quotes").fetchall()
        result: dict[str, MarketQuote] = {}
        for row in rows:
            quote = MarketQuote(
                symbol=row["symbol"],
                asset_kind=row["asset_kind"],
                name=row["name"],
                exchange=row["exchange"],
                currency=row["currency"],
                price=row["price"],
                change_pct=row["change_pct"],
                premarket_change_pct=row["premarket_change_pct"],
                volume=row["volume"],
                avg_volume=row["avg_volume"],
                dollar_volume=row["dollar_volume"],
                avg_dollar_volume=row["avg_dollar_volume"],
                rvol=row["rvol"],
                beta=row["beta"],
                volatility_d=row["volatility_d"],
                perf_1d=row["perf_1d"],
                perf_1w=row["perf_1w"],
                perf_1m=row["perf_1m"],
                rsi_1h=row["rsi_1h"],
                rsi_4h=row["rsi_4h"],
                rsi_1d=row["rsi_1d"],
                rsi_1w=row["rsi_1w"],
                ema_20_1h=row["ema_20_1h"],
                ema_50_1h=row["ema_50_1h"],
                ema_200_1h=row["ema_200_1h"],
                ema_20_4h=row["ema_20_4h"],
                ema_50_4h=row["ema_50_4h"],
                ema_200_4h=row["ema_200_4h"],
                ema_20=row["ema_20"],
                ema_50=row["ema_50"],
                ema_200=row["ema_200"],
                ema_20_1w=row["ema_20_1w"],
                ema_50_1w=row["ema_50_1w"],
                ema_200_1w=row["ema_200_1w"],
                high_52w=row["high_52w"],
                low_52w=row["low_52w"],
                next_earnings_date=row["next_earnings_date"],
                eps_estimate=row["eps_estimate"],
                revenue_estimate=row["revenue_estimate"],
                updated_at=row["updated_at"],
            )
            result[quote.symbol] = quote
        return result

    def get_quote_history(self, symbol: str, limit: int = 30) -> list[dict]:
        """Return recent historical snapshots for a symbol ordered oldest-to-newest."""
        sym = symbol.strip().upper()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT price, change_pct, volume, rvol, perf_1w, perf_1m, captured_at
                FROM quote_history
                WHERE symbol = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (sym, limit),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def upsert_earnings(self, items: list[EarningsInfo]) -> int:
        """Persist optional Finnhub earnings and news enrichment."""
        if not items:
            return 0
        now = utc_now_iso()
        with self._connect() as conn:
            for item in items:
                ts = item.updated_at or now
                news_json = json.dumps(
                    [n.model_dump(mode="json") for n in item.news],
                    ensure_ascii=False,
                )
                conn.execute(
                    """
                    INSERT INTO earnings_cache (
                        ticker, next_earnings_date, eps_estimate, revenue_estimate, news_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(ticker) DO UPDATE SET
                        next_earnings_date = excluded.next_earnings_date,
                        eps_estimate = excluded.eps_estimate,
                        revenue_estimate = excluded.revenue_estimate,
                        news_json = excluded.news_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        item.ticker,
                        item.next_earnings_date,
                        item.eps_estimate,
                        item.revenue_estimate,
                        news_json,
                        ts,
                    ),
                )
            conn.execute(
                "INSERT OR REPLACE INTO cache_metadata(key, value) VALUES ('last_finnhub_refresh_at', ?)",
                (now,),
            )
        return len(items)

    def get_all_earnings(self) -> dict[str, EarningsInfo]:
        """Load all cached Finnhub earnings/news records keyed by ticker."""
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM earnings_cache").fetchall()
        result: dict[str, EarningsInfo] = {}
        for row in rows:
            try:
                raw_news = json.loads(row["news_json"] or "[]")
                news = [NewsItem.model_validate(item) for item in raw_news]
            except (json.JSONDecodeError, ValueError):
                news = []
            info = EarningsInfo(
                ticker=row["ticker"],
                next_earnings_date=row["next_earnings_date"],
                eps_estimate=row["eps_estimate"],
                revenue_estimate=row["revenue_estimate"],
                news=news,
                updated_at=row["updated_at"],
            )
            result[info.ticker] = info
        return result

    def set_metadata(self, key: str, value: str) -> None:
        """Store a cache metadata key-value entry."""
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO cache_metadata(key, value) VALUES (?, ?)",
                (key, value),
            )

    def get_metadata(self) -> dict[str, str]:
        """Return all cache metadata entries."""
        with self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM cache_metadata").fetchall()
        return {row["key"]: row["value"] for row in rows}

    def has_cached_quotes(self) -> bool:
        """Check whether at least one quote snapshot is cached."""
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(1) AS cnt FROM market_quotes").fetchone()
        return bool(row and row["cnt"] > 0)

    def upsert_ohlcv_batch(
        self,
        candles_by_symbol: dict[str, list[OHLCVCandle]],
        timeframe: str,
        max_bars: int = 450,
    ) -> int:
        """Replace/store OHLCV candlestick series for multiple symbols in a single fast transaction."""
        tf = timeframe.strip().upper()
        if not candles_by_symbol:
            return 0
        now = utc_now_iso()
        stored_symbols = 0
        with self._connect() as conn:
            for raw_sym, bars in candles_by_symbol.items():
                if not bars:
                    continue
                sym = raw_sym.strip().upper()
                trimmed = bars[-max_bars:] if len(bars) > max_bars else bars
                conn.execute(
                    "DELETE FROM ohlcv_candles WHERE symbol = ? AND timeframe = ?",
                    (sym, tf),
                )
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO ohlcv_candles (
                        symbol, timeframe, timestamp, open, high, low, close, volume
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (sym, tf, int(c.timestamp), float(c.open), float(c.high), float(c.low), float(c.close), float(c.volume))
                        for c in trimmed
                    ],
                )
                stored_symbols += 1
            if stored_symbols > 0:
                conn.execute(
                    "INSERT OR REPLACE INTO cache_metadata(key, value) VALUES (?, ?)",
                    (f"last_ohlcv_refresh_{tf}", now),
                )
        return stored_symbols

    def upsert_ohlcv(
        self,
        symbol: str,
        timeframe: str,
        candles: list[OHLCVCandle],
        max_bars: int = 450,
    ) -> int:
        """Store OHLCV candlestick series for a single symbol and timeframe."""
        if not candles:
            return 0
        self.upsert_ohlcv_batch({symbol: candles}, timeframe=timeframe, max_bars=max_bars)
        return len(candles)

    def get_ohlcv(self, symbol: str, timeframe: str) -> list[OHLCVCandle]:
        """Load cached OHLCV bars for one symbol and timeframe ordered chronologically."""
        sym = symbol.strip().upper()
        tf = timeframe.strip().upper()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT timestamp, open, high, low, close, volume
                FROM ohlcv_candles
                WHERE symbol = ? AND timeframe = ?
                ORDER BY timestamp ASC
                """,
                (sym, tf),
            ).fetchall()
        return [
            OHLCVCandle(
                timestamp=int(r["timestamp"]),
                open=float(r["open"]),
                high=float(r["high"]),
                low=float(r["low"]),
                close=float(r["close"]),
                volume=float(r["volume"]),
            )
            for r in rows
        ]

    def get_ohlcv_batch(
        self,
        symbols: Iterable[str],
        timeframe: str,
    ) -> dict[str, list[OHLCVCandle]]:
        """Load cached OHLCV bars for a set of symbols in one query."""
        tf = timeframe.strip().upper()
        clean_syms = sorted({s.strip().upper() for s in symbols if s and s.strip()})
        if not clean_syms:
            return {}
        result: dict[str, list[OHLCVCandle]] = {}
        # Chunk IN clauses to stay comfortably below SQLite parameter limits
        with self._connect() as conn:
            for start in range(0, len(clean_syms), 400):
                batch = clean_syms[start : start + 400]
                placeholders = ",".join("?" for _ in batch)
                rows = conn.execute(
                    f"""
                    SELECT symbol, timestamp, open, high, low, close, volume
                    FROM ohlcv_candles
                    WHERE timeframe = ? AND symbol IN ({placeholders})
                    ORDER BY symbol ASC, timestamp ASC
                    """,
                    [tf, *batch],
                ).fetchall()
                for r in rows:
                    sym = str(r["symbol"])
                    result.setdefault(sym, []).append(
                        OHLCVCandle(
                            timestamp=int(r["timestamp"]),
                            open=float(r["open"]),
                            high=float(r["high"]),
                            low=float(r["low"]),
                            close=float(r["close"]),
                            volume=float(r["volume"]),
                        )
                    )
        return result

    def get_ohlcv_stats(self, timeframe: str) -> dict:
        """Return count of cached symbols and last refresh timestamp for a timeframe."""
        tf = timeframe.strip().upper()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(DISTINCT symbol) AS cnt FROM ohlcv_candles WHERE timeframe = ?",
                (tf,),
            ).fetchone()
            meta = conn.execute(
                "SELECT value FROM cache_metadata WHERE key = ?",
                (f"last_ohlcv_refresh_{tf}",),
            ).fetchone()
        return {
            "timeframe": tf,
            "symbols_count": int(row["cnt"]) if row else 0,
            "last_refresh_at": str(meta["value"]) if meta else None,
        }


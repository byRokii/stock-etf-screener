"""Pure quantitative screening engine, ETF liquidity evaluation, and volatility decay calculator.

Operates exclusively against in-memory / SQLite cached snapshots with zero UI dependencies.
"""

from __future__ import annotations

from typing import Optional

import pandas as pd

from core.models import (
    EarningsInfo,
    EnrichedETF,
    ETFDefinition,
    MarketQuote,
    ScreenerFilters,
    ScreenerStockResult,
    StockCatalogEntry,
    VolatilityDecayRow,
)


def compute_volatility_decay(
    stock_quote: Optional[MarketQuote],
    etf_def: ETFDefinition,
    etf_quote: Optional[MarketQuote],
) -> list[VolatilityDecayRow]:
    """Compare actual ETF return vs. theoretical (signed_leverage * underlying_return) over 1D, 1W, 1M.

    Only computed for ETFs with `daily_reset=True`.
    Negative divergence indicates volatility drag/decay; positive indicates compounding tailwind.
    """
    if not etf_def.daily_reset:
        return []

    factor = etf_def.signed_leverage_factor
    horizons: list[tuple[str, Optional[float], Optional[float]]] = [
        (
            "1D",
            stock_quote.perf_1d if stock_quote else None,
            etf_quote.perf_1d if etf_quote else None,
        ),
        (
            "1W",
            stock_quote.perf_1w if stock_quote else None,
            etf_quote.perf_1w if etf_quote else None,
        ),
        (
            "1M",
            stock_quote.perf_1m if stock_quote else None,
            etf_quote.perf_1m if etf_quote else None,
        ),
    ]

    rows: list[VolatilityDecayRow] = []
    for horizon, underlying, actual in horizons:
        theoretical = round(factor * underlying, 2) if underlying is not None else None
        divergence = (
            round(actual - theoretical, 2)
            if (actual is not None and theoretical is not None)
            else None
        )
        rows.append(
            VolatilityDecayRow(
                horizon=horizon,  # type: ignore[arg-type]
                underlying_return_pct=round(underlying, 2) if underlying is not None else None,
                theoretical_return_pct=theoretical,
                etf_actual_return_pct=round(actual, 2) if actual is not None else None,
                divergence_pct=divergence,
            )
        )
    return rows


def evaluate_etf_liquidity(
    etf_quote: Optional[MarketQuote],
    min_avg_volume: float = 0.0,
    min_dollar_volume: float = 0.0,
) -> tuple[bool, list[str]]:
    """Determine whether an ETF meets liquidity thresholds and return human-readable warnings."""
    if min_avg_volume <= 0 and min_dollar_volume <= 0:
        return True, []

    if etf_quote is None:
        return False, ["Sin cotización en caché"]

    reasons: list[str] = []
    if min_avg_volume > 0:
        avg_vol = etf_quote.avg_volume
        if avg_vol is None or avg_vol < min_avg_volume:
            actual_str = f"{avg_vol:,.0f}" if avg_vol is not None else "N/D"
            reasons.append(f"Vol. prom. ({actual_str}) < {min_avg_volume:,.0f}")

    if min_dollar_volume > 0:
        dvol = etf_quote.effective_dollar_volume
        if dvol is None or dvol < min_dollar_volume:
            actual_str = f"${dvol:,.0f}" if dvol is not None else "N/D"
            reasons.append(f"Dollar Vol. ({actual_str}) < ${min_dollar_volume:,.0f}")

    return len(reasons) == 0, reasons


def _matches_numeric_bounds(
    value: Optional[float],
    min_val: Optional[float] = None,
    max_val: Optional[float] = None,
) -> bool:
    if min_val is None and max_val is None:
        return True
    if value is None:
        return False
    if min_val is not None and value < min_val:
        return False
    if max_val is not None and value > max_val:
        return False
    return True


def screen_stocks(
    catalog_entries: list[StockCatalogEntry],
    quotes: dict[str, MarketQuote],
    earnings_map: Optional[dict[str, EarningsInfo]] = None,
    filters: Optional[ScreenerFilters] = None,
) -> list[ScreenerStockResult]:
    """Filter underlying stocks and enrich their linked ETFs against local cached quotes."""
    active_filters = filters or ScreenerFilters()
    earnings_lookup = earnings_map or {}

    query = active_filters.search_query.strip().lower()
    selected_sectors = set(active_filters.sectors)
    sub_seg_query = active_filters.sub_segment_query.strip().lower()
    selected_sub_tags = {t.strip().lower() for t in active_filters.sub_segment_tags if t and t.strip()}
    selected_platforms = set(active_filters.tradable_on)
    selected_directions = set(active_filters.etf_directions)
    selected_leverages = set(active_filters.etf_leverages)
    etf_attribute_filter_active = bool(selected_directions or selected_leverages)

    results: list[ScreenerStockResult] = []

    for entry in catalog_entries:
        # 1. Search filter (matches ticker, company name, sector, sub_segment, or linked ETF symbols)
        if query:
            etf_symbols_lower = " ".join(e.symbol.lower() for e in entry.etfs)
            sub_seg_lower = (entry.sub_segment or "").lower()
            haystack = (
                f"{entry.ticker.lower()} {entry.name.lower()} {entry.sector.lower()} "
                f"{sub_seg_lower} {etf_symbols_lower}"
            )
            if query not in haystack:
                continue

        # 2. Sector filter
        if selected_sectors and entry.sector not in selected_sectors:
            continue

        # 2b. Sub-segment filter (tags and/or free text)
        if sub_seg_query:
            if sub_seg_query not in (entry.sub_segment or "").lower():
                continue
        if selected_sub_tags:
            entry_tags_lower = {t.lower() for t in entry.sub_segment_tags}
            if not (entry_tags_lower & selected_sub_tags):
                continue

        # 3. Platform availability filter (tradable_on)
        if selected_platforms and not any(p in selected_platforms for p in entry.tradable_on):
            continue

        # 4. Single-Stock ETF requirement
        has_single_stock = any(e.type == "Single-Stock" for e in entry.etfs)
        if active_filters.only_with_single_stock_etf and not has_single_stock:
            continue

        # 5. Quantitative filters on underlying stock
        stock_quote = quotes.get(entry.ticker)
        if not _matches_numeric_bounds(
            stock_quote.price if stock_quote else None,
            active_filters.min_price,
            active_filters.max_price,
        ):
            continue
        if not _matches_numeric_bounds(
            stock_quote.change_pct if stock_quote else None,
            active_filters.min_change_pct,
            active_filters.max_change_pct,
        ):
            continue
        if not _matches_numeric_bounds(
            stock_quote.premarket_change_pct if stock_quote else None,
            active_filters.min_premarket_pct,
            active_filters.max_premarket_pct,
        ):
            continue
        if not _matches_numeric_bounds(
            stock_quote.rvol if stock_quote else None,
            active_filters.min_rvol,
            None,
        ):
            continue

        # 5b. Multi-timeframe RSI(14) filters on underlying stock
        rsi_val = stock_quote.get_rsi(active_filters.rsi_timeframe) if stock_quote else None
        if active_filters.rsi_zone != "Todas":
            if rsi_val is None:
                continue
            if active_filters.rsi_zone == "Sobreventa (<=30)" and rsi_val > 30.0:
                continue
            if active_filters.rsi_zone == "Neutral (30-70)" and not (30.0 < rsi_val < 70.0):
                continue
            if active_filters.rsi_zone == "Sobrecompra (>=70)" and rsi_val < 70.0:
                continue
        if not _matches_numeric_bounds(rsi_val, active_filters.min_rsi, active_filters.max_rsi):
            continue

        # 6. Enrich & filter linked ETFs
        enriched_etfs: list[EnrichedETF] = []
        matching_before_liquidity = 0
        liquid_count = 0

        for etf_def in entry.etfs:
            if selected_directions and etf_def.direction not in selected_directions:
                continue
            if selected_leverages and etf_def.leverage not in selected_leverages:
                continue

            matching_before_liquidity += 1
            etf_quote = quotes.get(etf_def.symbol)
            is_liquid, reasons = evaluate_etf_liquidity(
                etf_quote=etf_quote,
                min_avg_volume=active_filters.min_etf_avg_volume,
                min_dollar_volume=active_filters.min_etf_dollar_volume,
            )
            if is_liquid:
                liquid_count += 1

            if active_filters.hide_illiquid_etfs and not is_liquid:
                continue

            decay_rows = compute_volatility_decay(
                stock_quote=stock_quote,
                etf_def=etf_def,
                etf_quote=etf_quote,
            )
            enriched_etfs.append(
                EnrichedETF(
                    definition=etf_def,
                    quote=etf_quote,
                    is_liquid=is_liquid,
                    illiquidity_reasons=reasons,
                    volatility_decay=decay_rows,
                )
            )

        if etf_attribute_filter_active and matching_before_liquidity == 0:
            continue

        results.append(
            ScreenerStockResult(
                entry=entry,
                quote=stock_quote,
                earnings=earnings_lookup.get(entry.ticker),
                etfs=enriched_etfs,
                total_etfs_count=matching_before_liquidity,
                liquid_etfs_count=liquid_count,
                has_single_stock_etf=has_single_stock,
            )
        )

    # Sort by intraday absolute/signed move or dollar volume (default: highest intraday % change)
    results.sort(
        key=lambda r: (
            r.quote.change_pct is not None if r.quote else False,
            r.quote.change_pct if (r.quote and r.quote.change_pct is not None) else -9999.0,
        ),
        reverse=True,
    )
    return results


def compute_kpis(results: list[ScreenerStockResult]) -> dict:
    """Calculate top-level dashboard KPI summary metrics from filtered results."""
    filtered_stocks = len(results)
    unique_etfs: dict[str, EnrichedETF] = {}
    high_rvol_stocks = 0
    high_rvol_etfs: set[str] = set()

    gainer: Optional[tuple[str, float]] = None
    loser: Optional[tuple[str, float]] = None

    for row in results:
        q = row.quote
        if q is not None:
            if q.change_pct is not None:
                if gainer is None or q.change_pct > gainer[1]:
                    gainer = (row.entry.ticker, q.change_pct)
                if loser is None or q.change_pct < loser[1]:
                    loser = (row.entry.ticker, q.change_pct)
            if q.rvol is not None and q.rvol >= 1.5:
                high_rvol_stocks += 1

        for etf in row.etfs:
            sym = etf.definition.symbol
            unique_etfs[sym] = etf
            if etf.quote and etf.quote.rvol is not None and etf.quote.rvol >= 1.5:
                high_rvol_etfs.add(sym)

    liquid_unique_etfs = sum(1 for e in unique_etfs.values() if e.is_liquid)
    illiquid_unique_etfs = len(unique_etfs) - liquid_unique_etfs

    return {
        "filtered_stocks": filtered_stocks,
        "unique_etfs_count": len(unique_etfs),
        "liquid_etfs_count": liquid_unique_etfs,
        "illiquid_etfs_count": illiquid_unique_etfs,
        "top_gainer": gainer,
        "top_loser": loser,
        "high_rvol_total": high_rvol_stocks + len(high_rvol_etfs),
        "high_rvol_stocks": high_rvol_stocks,
        "high_rvol_etfs": len(high_rvol_etfs),
    }


def classify_rsi_zone(rsi: Optional[float]) -> str:
    """Classify RSI(14) value into human-readable zone."""
    if rsi is None:
        return "N/D"
    if rsi <= 30.0:
        return "Sobreventa"
    if rsi >= 70.0:
        return "Sobrecompra"
    return "Neutral"


def compute_rsi_summary(
    results: list[ScreenerStockResult],
    timeframe: str = "1D",
) -> dict:
    """Compute oversold/overbought counts for the active timeframe and multi-TF confluences."""
    oversold = 0
    neutral = 0
    overbought = 0
    missing = 0
    multi_tf_oversold = 0
    multi_tf_overbought = 0

    for item in results:
        q = item.quote
        val = q.get_rsi(timeframe) if q else None
        if val is None:
            missing += 1
        elif val <= 30.0:
            oversold += 1
        elif val >= 70.0:
            overbought += 1
        else:
            neutral += 1

        if q is not None:
            vals = [v for v in (q.rsi_1h, q.rsi_4h, q.rsi_1d, q.rsi_1w) if v is not None]
            if sum(1 for v in vals if v <= 30.0) >= 2:
                multi_tf_oversold += 1
            if sum(1 for v in vals if v >= 70.0) >= 2:
                multi_tf_overbought += 1

    return {
        "timeframe": timeframe,
        "oversold": oversold,
        "neutral": neutral,
        "overbought": overbought,
        "missing": missing,
        "multi_tf_oversold": multi_tf_oversold,
        "multi_tf_overbought": multi_tf_overbought,
    }


def _describe_rsi_confluence(q: Optional[MarketQuote]) -> str:
    if q is None:
        return "Sin datos"
    tf_pairs = [("1H", q.rsi_1h), ("4H", q.rsi_4h), ("1D", q.rsi_1d), ("1W", q.rsi_1w)]
    valid = [(tf, v) for tf, v in tf_pairs if v is not None]
    if not valid:
        return "Sin datos"

    os_tfs = [tf for tf, v in valid if v <= 30.0]
    ob_tfs = [tf for tf, v in valid if v >= 70.0]
    if len(os_tfs) >= 2:
        return f"Sobreventa ({'/'.join(os_tfs)})"
    if len(ob_tfs) >= 2:
        return f"Sobrecompra ({'/'.join(ob_tfs)})"
    if len(os_tfs) == 1:
        return f"Sobreventa {os_tfs[0]}"
    if len(ob_tfs) == 1:
        return f"Sobrecompra {ob_tfs[0]}"
    return "Neutral"


def results_to_dataframe(
    results: list[ScreenerStockResult],
    include_earnings: bool = False,
    rsi_timeframe: str = "1D",
) -> pd.DataFrame:
    """Convert filtered stock results into a tabular pandas DataFrame for display or export."""
    rsi_col = f"RSI ({rsi_timeframe})"
    rows: list[dict] = []
    for item in results:
        q = item.quote
        e = item.earnings
        row = {
            "Ticker": item.entry.ticker,
            "Empresa": item.entry.name,
            "Sector": item.entry.sector,
            "Sub-segmento": item.entry.sub_segment or "—",
            "Precio": q.price if q else None,
            "Moneda": q.currency if (q and q.currency) else "—",
            "Cambio 1D (%)": q.change_pct if q else None,
            "Pre-Market (%)": q.premarket_change_pct if q else None,
            "RVOL": q.rvol if q else None,
            rsi_col: round(q.get_rsi(rsi_timeframe), 1) if (q and q.get_rsi(rsi_timeframe) is not None) else None,
            "Vol. Monetario": q.effective_dollar_volume if q else None,
            "1W (%)": q.perf_1w if q else None,
            "1M (%)": q.perf_1m if q else None,
            "ETFs": len(item.etfs),
            "ETFs Líquidos": f"{item.liquid_etfs_count}/{item.total_etfs_count}",
            "Plataformas": ", ".join(item.entry.tradable_on),
        }
        if include_earnings:
            row["Próximo Earnings"] = e.next_earnings_date if (e and e.next_earnings_date) else "—"
            row["EPS Est."] = e.eps_estimate if (e and e.eps_estimate is not None) else None
        rows.append(row)

    return pd.DataFrame(rows)


def rsi_matrix_to_dataframe(results: list[ScreenerStockResult]) -> pd.DataFrame:
    """Build multi-timeframe RSI(14) matrix (1H, 4H, 1D, 1W) with linked Long/Short ETFs."""
    rows: list[dict] = []
    for item in results:
        q = item.quote
        long_etfs = [
            f"{e.definition.symbol} ({e.definition.leverage})"
            for e in item.etfs
            if e.definition.direction == "Long"
        ]
        short_etfs = [
            f"{e.definition.symbol} ({e.definition.leverage})"
            for e in item.etfs
            if e.definition.direction == "Short"
        ]
        rows.append(
            {
                "Ticker": item.entry.ticker,
                "Empresa": item.entry.name,
                "Sector": item.entry.sector,
                "Precio": q.price if q else None,
                "Moneda": q.currency if (q and q.currency) else "—",
                "Cambio 1D (%)": q.change_pct if q else None,
                "RSI 1H": round(q.rsi_1h, 1) if (q and q.rsi_1h is not None) else None,
                "RSI 4H": round(q.rsi_4h, 1) if (q and q.rsi_4h is not None) else None,
                "RSI 1D": round(q.rsi_1d, 1) if (q and q.rsi_1d is not None) else None,
                "RSI 1W": round(q.rsi_1w, 1) if (q and q.rsi_1w is not None) else None,
                "Confluencia": _describe_rsi_confluence(q),
                "ETFs Long": ", ".join(long_etfs) if long_etfs else "—",
                "ETFs Short": ", ".join(short_etfs) if short_etfs else "—",
            }
        )
    return pd.DataFrame(rows)


def etfs_to_dataframe(stock_result: ScreenerStockResult, rsi_timeframe: str = "1D") -> pd.DataFrame:
    """Convert a selected stock's linked ETFs into a clean pandas DataFrame."""
    rsi_col = f"RSI ({rsi_timeframe})"
    rows: list[dict] = []
    for etf in stock_result.etfs:
        d = etf.definition
        q = etf.quote
        liq_badge = "OK" if etf.is_liquid else f"⚠ Baja liquidez ({'; '.join(etf.illiquidity_reasons)})"
        rsi_val = q.get_rsi(rsi_timeframe) if q else None
        rows.append(
            {
                "ETF": d.symbol,
                "Tipo": d.type,
                "Dirección": d.direction,
                "Apalanc.": d.leverage,
                "Daily Reset": "Sí" if d.daily_reset else "No",
                "Precio": q.price if q else None,
                "Moneda": q.currency if (q and q.currency) else "—",
                "Cambio 1D (%)": q.change_pct if q else None,
                "Pre-Market (%)": q.premarket_change_pct if q else None,
                "RVOL": q.rvol if q else None,
                rsi_col: round(rsi_val, 1) if rsi_val is not None else None,
                "Vol. Promedio": q.avg_volume if q else None,
                "Vol. Monetario": q.effective_dollar_volume if q else None,
                "1W (%)": q.perf_1w if q else None,
                "1M (%)": q.perf_1m if q else None,
                "Liquidez": liq_badge,
            }
        )
    return pd.DataFrame(rows)

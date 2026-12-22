"""Export filtered screening results to CSV and community-ready Markdown summaries."""

from __future__ import annotations

import csv
import io
from typing import Optional

from core.models import ScreenerETFResult, ScreenerStockResult
from core.screener import compute_etf_kpis, compute_kpis, resolve_earnings_info


def _fmt_price(val: Optional[float]) -> str:
    return f"${val:,.2f}" if val is not None else "N/D"


def _fmt_pct(val: Optional[float]) -> str:
    if val is None:
        return "N/D"
    sign = "+" if val > 0 else ""
    return f"{sign}{val:.2f}%"


def _fmt_compact_dollars(val: Optional[float]) -> str:
    if val is None:
        return "N/D"
    abs_v = abs(val)
    if abs_v >= 1_000_000_000:
        return f"${val / 1_000_000_000:.2f}B"
    if abs_v >= 1_000_000:
        return f"${val / 1_000_000:.1f}M"
    if abs_v >= 1_000:
        return f"${val / 1_000:.0f}K"
    return f"${val:,.0f}"


def _fmt_rvol(val: Optional[float]) -> str:
    return f"{val:.2f}x" if val is not None else "N/D"


def export_to_csv(results: list[ScreenerStockResult], include_earnings: bool = True) -> str:
    """Export filtered underlying stocks and linked ETF summaries to UTF-8 CSV string."""
    output = io.StringIO()
    fieldnames = [
        "ticker",
        "name",
        "sector",
        "sub_segment",
        "tradable_on",
        "price",
        "currency",
        "change_pct",
        "premarket_change_pct",
        "rvol",
        "rsi_1h",
        "rsi_4h",
        "rsi_1d",
        "rsi_1w",
        "dist_ema20_pct",
        "dist_ema50_pct",
        "dist_ema200_pct",
        "high_52w",
        "drawdown_52w_pct",
        "dollar_volume",
        "perf_1w",
        "perf_1m",
        "linked_etfs_count",
        "liquid_etfs_count",
        "linked_etfs_summary",
    ]
    if include_earnings:
        fieldnames.extend(["next_earnings_date", "eps_estimate"])

    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()

    for item in results:
        q = item.quote
        e = item.earnings
        earn_date, eps_est, _, _ = resolve_earnings_info(q, e)
        etf_parts = []
        for etf in item.etfs:
            d = etf.definition
            eq = etf.quote
            chg = _fmt_pct(eq.change_pct) if eq else "N/D"
            flag = "" if etf.is_liquid else " [ILLIQUID]"
            etf_parts.append(f"{d.symbol}({d.type}/{d.direction} {d.leverage} {chg}{flag})")

        row = {
            "ticker": item.entry.ticker,
            "name": item.entry.name,
            "sector": item.entry.sector,
            "sub_segment": item.entry.sub_segment or "",
            "tradable_on": "|".join(item.entry.tradable_on),
            "price": round(q.price, 4) if (q and q.price is not None) else "",
            "currency": q.currency if (q and q.currency) else "",
            "change_pct": round(q.change_pct, 2) if (q and q.change_pct is not None) else "",
            "premarket_change_pct": (
                round(q.premarket_change_pct, 2) if (q and q.premarket_change_pct is not None) else ""
            ),
            "rvol": round(q.rvol, 2) if (q and q.rvol is not None) else "",
            "rsi_1h": round(q.rsi_1h, 1) if (q and q.rsi_1h is not None) else "",
            "rsi_4h": round(q.rsi_4h, 1) if (q and q.rsi_4h is not None) else "",
            "rsi_1d": round(q.rsi_1d, 1) if (q and q.rsi_1d is not None) else "",
            "rsi_1w": round(q.rsi_1w, 1) if (q and q.rsi_1w is not None) else "",
            "dist_ema20_pct": q.dist_ema20_pct if (q and q.dist_ema20_pct is not None) else "",
            "dist_ema50_pct": q.dist_ema50_pct if (q and q.dist_ema50_pct is not None) else "",
            "dist_ema200_pct": q.dist_ema200_pct if (q and q.dist_ema200_pct is not None) else "",
            "high_52w": round(q.high_52w, 4) if (q and q.high_52w is not None) else "",
            "drawdown_52w_pct": q.drawdown_52w_pct if (q and q.drawdown_52w_pct is not None) else "",
            "dollar_volume": (
                round(q.effective_dollar_volume, 2)
                if (q and q.effective_dollar_volume is not None)
                else ""
            ),
            "perf_1w": round(q.perf_1w, 2) if (q and q.perf_1w is not None) else "",
            "perf_1m": round(q.perf_1m, 2) if (q and q.perf_1m is not None) else "",
            "linked_etfs_count": len(item.etfs),
            "liquid_etfs_count": item.liquid_etfs_count,
            "linked_etfs_summary": "; ".join(etf_parts),
        }
        if include_earnings:
            row["next_earnings_date"] = earn_date or ""
            row["eps_estimate"] = round(eps_est, 4) if eps_est is not None else ""

        writer.writerow(row)

    return output.getvalue()


def export_to_markdown(
    results: list[ScreenerStockResult],
    last_updated: Optional[str] = None,
    include_earnings: bool = True,
    rsi_timeframe: str = "1D",
) -> str:
    """Export filtered results as a clean Markdown summary ready for trading communities."""
    kpis = compute_kpis(results)
    lines: list[str] = ["## Stock & ETF Screener — Resumen Filtrado", ""]

    meta_parts = [
        f"**Acciones:** {kpis['filtered_stocks']}",
        f"**ETFs vinculados:** {kpis['unique_etfs_count']} ({kpis['liquid_etfs_count']} líquidos)",
        f"**RVOL >= 1.5:** {kpis['high_rvol_total']}",
    ]
    if last_updated:
        meta_parts.append(f"**Actualizado:** `{last_updated}`")
    lines.append(" | ".join(meta_parts))
    lines.append("")

    if not results:
        lines.append("_No hay activos que coincidan con los filtros actuales._")
        return "\n".join(lines)

    headers = [
        "Ticker",
        "Sector",
        "Sub-segmento",
        "Precio",
        "1D %",
        "RVOL",
        f"RSI {rsi_timeframe}",
        "Dist. EMA200",
        "DD 52W",
        "ETFs Vinculados",
    ]
    if include_earnings:
        headers.append("Earnings")
    lines.append("| " + " | ".join(headers) + " |")
    lines.append("| " + " | ".join(["---"] * len(headers)) + " |")

    for item in results:
        q = item.quote
        e = item.earnings
        earn_date, eps_est, _, _ = resolve_earnings_info(q, e)
        etf_badges: list[str] = []
        for etf in item.etfs:
            d = etf.definition
            eq = etf.quote
            chg = _fmt_pct(eq.change_pct) if eq else "N/D"
            warn = " ⚠" if not etf.is_liquid else ""
            etf_badges.append(f"`{d.symbol}` {d.direction} {d.leverage} ({chg}){warn}")

        rsi_val = q.get_rsi(rsi_timeframe) if q else None
        rsi_str = f"{rsi_val:.1f}" if rsi_val is not None else "N/D"

        row_cells = [
            f"**{item.entry.ticker}**",
            item.entry.sector,
            item.entry.sub_segment or "—",
            _fmt_price(q.price if q else None),
            _fmt_pct(q.change_pct if q else None),
            _fmt_rvol(q.rvol if q else None),
            rsi_str,
            _fmt_pct(q.dist_ema200_pct if q else None),
            _fmt_pct(q.drawdown_52w_pct if q else None),
            "<br>".join(etf_badges) if etf_badges else "—",
        ]
        if include_earnings:
            earn_str = earn_date or "—"
            if eps_est is not None:
                earn_str += f" (EPS {eps_est:.2f})"
            row_cells.append(earn_str)

        lines.append("| " + " | ".join(row_cells) + " |")

    return "\n".join(lines) + "\n"


def export_etfs_to_csv(
    results: list[ScreenerETFResult],
    rsi_timeframe: str = "1D",
    ema_timeframe: str = "1D",
) -> str:
    """Export filtered ETF screener results to UTF-8 CSV string."""
    output = io.StringIO()
    fieldnames = [
        "symbol",
        "name",
        "category",
        "underlying",
        "direction",
        "leverage",
        "daily_reset",
        "price",
        "currency",
        "change_pct",
        "premarket_change_pct",
        "rvol",
        f"rsi_{rsi_timeframe.lower()}",
        f"dist_ema20_{ema_timeframe.lower()}_pct",
        f"dist_ema50_{ema_timeframe.lower()}_pct",
        f"dist_ema200_{ema_timeframe.lower()}_pct",
        "drawdown_52w_pct",
        "dollar_volume",
        "perf_1w",
        "perf_1m",
        "is_liquid",
        "bitunix_ticker",
    ]
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    for item in results:
        e = item.entry
        q = item.quote
        rsi_val = q.get_rsi(rsi_timeframe) if q else None
        writer.writerow(
            {
                "symbol": e.symbol,
                "name": e.name,
                "category": e.category,
                "underlying": e.underlying,
                "direction": e.direction,
                "leverage": e.leverage,
                "daily_reset": e.daily_reset,
                "price": round(q.price, 4) if (q and q.price is not None) else "",
                "currency": q.currency if (q and q.currency) else "",
                "change_pct": round(q.change_pct, 2) if (q and q.change_pct is not None) else "",
                "premarket_change_pct": (
                    round(q.premarket_change_pct, 2)
                    if (q and q.premarket_change_pct is not None)
                    else ""
                ),
                "rvol": round(q.rvol, 2) if (q and q.rvol is not None) else "",
                f"rsi_{rsi_timeframe.lower()}": round(rsi_val, 1) if rsi_val is not None else "",
                f"dist_ema20_{ema_timeframe.lower()}_pct": (
                    q.get_ema_distance_pct(20, ema_timeframe) if q else ""
                )
                or "",
                f"dist_ema50_{ema_timeframe.lower()}_pct": (
                    q.get_ema_distance_pct(50, ema_timeframe) if q else ""
                )
                or "",
                f"dist_ema200_{ema_timeframe.lower()}_pct": (
                    q.get_ema_distance_pct(200, ema_timeframe) if q else ""
                )
                or "",
                "drawdown_52w_pct": q.drawdown_52w_pct if (q and q.drawdown_52w_pct is not None) else "",
                "dollar_volume": (
                    round(q.effective_dollar_volume, 2)
                    if (q and q.effective_dollar_volume is not None)
                    else ""
                ),
                "perf_1w": round(q.perf_1w, 2) if (q and q.perf_1w is not None) else "",
                "perf_1m": round(q.perf_1m, 2) if (q and q.perf_1m is not None) else "",
                "is_liquid": item.is_liquid,
                "bitunix_ticker": e.bitunix_ticker or "",
            }
        )
    return output.getvalue()


def export_etfs_to_markdown(
    results: list[ScreenerETFResult],
    last_updated: Optional[str] = None,
    rsi_timeframe: str = "1D",
    ema_timeframe: str = "1D",
) -> str:
    """Export filtered ETF screener results as clean Markdown."""
    kpis = compute_etf_kpis(results)
    lines: list[str] = ["## Screener de ETFs — Resumen Filtrado", ""]
    meta_parts = [
        f"**ETFs:** {kpis['filtered_etfs']} ({kpis['leveraged_etfs']} apalancados/inversos)",
        f"**Líquidos:** {kpis['liquid_etfs']}",
        f"**RVOL >= 1.5:** {kpis['high_rvol']}",
    ]
    if last_updated:
        meta_parts.append(f"**Actualizado:** `{last_updated}`")
    lines.append(" | ".join(meta_parts))
    lines.append("")

    if not results:
        lines.append("_No hay ETFs que coincidan con los filtros actuales._")
        return "\n".join(lines) + "\n"

    headers = [
        "ETF",
        "Categoría",
        "Subyacente",
        "Dir/Apal.",
        "Precio",
        "1D %",
        "RVOL",
        f"RSI ({rsi_timeframe})",
        f"Δ EMA200 ({ema_timeframe})",
        "DD 52W",
        "Bitunix",
    ]
    lines.append("| " + " | ".join(headers) + " |")
    lines.append("| " + " | ".join(["---"] * len(headers)) + " |")

    for item in results:
        e = item.entry
        q = item.quote
        rsi_val = q.get_rsi(rsi_timeframe) if q else None
        lines.append(
            "| "
            + " | ".join(
                [
                    f"**{e.symbol}**",
                    e.category,
                    e.underlying or "—",
                    f"{e.direction} {e.leverage}",
                    _fmt_price(q.price if q else None),
                    _fmt_pct(q.change_pct if q else None),
                    _fmt_rvol(q.rvol if q else None),
                    f"{rsi_val:.1f}" if rsi_val is not None else "N/D",
                    _fmt_pct(q.get_ema_distance_pct(200, ema_timeframe) if q else None),
                    _fmt_pct(q.drawdown_52w_pct if q else None),
                    e.bitunix_ticker or "—",
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"

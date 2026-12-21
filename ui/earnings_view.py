"""Earnings Whispers-style dark-mode Earnings Calendar view (Weekly Board, Monthly Grid, List)."""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Optional

import pandas as pd
import streamlit as st

from core.models import ScreenerStockResult
from core.screener import build_earnings_calendar_entries

_CURRENCY_PREFIX = {
    "USD": "$",
    "KRW": "₩",
    "CNY": "¥",
    "TWD": "NT$",
    "HKD": "HK$",
    "EUR": "€",
    "JPY": "¥",
}

_ES_MONTHS_SHORT = {
    1: "ENE",
    2: "FEB",
    3: "MAR",
    4: "ABR",
    5: "MAY",
    6: "JUN",
    7: "JUL",
    8: "AGO",
    9: "SEP",
    10: "OCT",
    11: "NOV",
    12: "DIC",
}

_DAY_HEADERS = [
    (0, "LUNES"),
    (1, "MARTES"),
    (2, "MIÉRCOLES"),
    (3, "JUEVES"),
    (4, "VIERNES"),
]


def _ccy_prefix(ccy: Optional[str]) -> str:
    if not ccy:
        return "$"
    code = ccy.strip().upper()
    return _CURRENCY_PREFIX.get(code, f"{code} ")


def _fmt_price(val: Optional[float], ccy: Optional[str]) -> str:
    if val is None:
        return "N/D"
    prefix = _ccy_prefix(ccy)
    if (ccy or "USD").upper() in ("KRW", "JPY") and abs(val) >= 100:
        return f"{prefix}{val:,.0f}"
    return f"{prefix}{val:,.2f}"


def _fmt_compact_rev(val: Optional[float], ccy: Optional[str]) -> str:
    if val is None:
        return "N/D"
    prefix = _ccy_prefix(ccy)
    abs_v = abs(val)
    if abs_v >= 1_000_000_000_000:
        return f"{prefix}{val / 1_000_000_000_000:.2f}T"
    if abs_v >= 1_000_000_000:
        return f"{prefix}{val / 1_000_000_000:.2f}B"
    if abs_v >= 1_000_000:
        return f"{prefix}{val / 1_000_000:.1f}M"
    return f"{prefix}{val:,.0f}"


def _ew_card_html(ev: dict) -> str:
    """Render a compact Earnings Whispers-inspired card (single-line HTML, zero indentation)."""
    ticker = ev["ticker"]
    name = ev["name"]
    if len(name) > 28:
        name = name[:27].rstrip() + "…"
    sector = ev["sector"]
    ccy = ev["currency"]
    price_str = _fmt_price(ev["price"], ccy)
    days = ev["days_left"]

    if days is not None and days == 0:
        day_txt, day_bg, day_color = "HOY", "rgba(255,82,82,0.22)", "#FF5252"
        accent = "#FF5252"
    elif days is not None and 0 < days <= 7:
        day_txt, day_bg, day_color = f"en {days}d", "rgba(251,191,36,0.20)", "#FBBF24"
        accent = "#FBBF24"
    elif days is not None and 7 < days <= 14:
        day_txt, day_bg, day_color = f"en {days}d", "rgba(251,191,36,0.12)", "#FCD34D"
        accent = "#F59E0B"
    elif days is not None and days > 14:
        day_txt, day_bg, day_color = f"en {days}d", "rgba(0,212,170,0.14)", "#00D4AA"
        accent = "#00D4AA"
    else:
        day_txt, day_bg, day_color = ev["date"], "#1E293B", "#94A3B8"
        accent = "#334155"

    eps_val = ev["eps_estimate"]
    eps_str = _fmt_price(eps_val, ccy) if eps_val is not None else "N/D"
    rev_str = _fmt_compact_rev(ev["revenue_estimate"], ccy)

    rsi_val = ev["rsi_1d"]
    if rsi_val is not None:
        rsi_color = "#00E676" if rsi_val <= 30 else ("#FF5252" if rsi_val >= 70 else "#CBD5E1")
        rsi_html = f'RSI 1D: <strong style="color:{rsi_color};">{rsi_val:.0f}</strong>'
    else:
        rsi_html = 'RSI 1D: <span style="color:#64748B;">N/D</span>'

    dd_val = ev["drawdown_52w_pct"]
    if dd_val is not None:
        dd_color = "#FF5252" if dd_val <= -25 else ("#FBBF24" if dd_val <= -10 else "#00E676")
        dd_html = f'DD 52W: <strong style="color:{dd_color};">{dd_val:.0f}%</strong>'
    else:
        dd_html = 'DD 52W: <span style="color:#64748B;">N/D</span>'

    etf_pills_parts: list[str] = []
    for etf in ev["etfs"][:4]:
        is_long = etf["direction"] == "Long"
        ec = "#00D4AA" if is_long else "#FF5C77"
        ebg = "rgba(0,212,170,0.12)" if is_long else "rgba(255,92,119,0.14)"
        dir_short = "L" if is_long else "S"
        etf_pills_parts.append(
            f'<span style="font-size:10px;font-weight:700;color:{ec};background:{ebg};'
            f'padding:1px 6px;border-radius:999px;">{etf["symbol"]} {etf["leverage"]}{dir_short}</span>'
        )
    etf_row = (
        f'<div style="display:flex;gap:4px;flex-wrap:wrap;margin-top:8px;">{"".join(etf_pills_parts)}</div>'
        if etf_pills_parts
        else ""
    )

    return (
        f'<div style="background:linear-gradient(160deg,#151C2C 0%,#0F1523 100%);'
        f'border:1px solid #1E293B;border-top:3px solid {accent};border-radius:10px;'
        f'padding:11px 12px;margin-bottom:9px;">'
        f'<div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">'
        f'<span style="font-size:16px;font-weight:800;color:#F8FAFC;letter-spacing:0.4px;">{ticker}</span>'
        f'<span style="font-size:10px;font-weight:700;color:{day_color};background:{day_bg};'
        f'padding:2px 7px;border-radius:999px;white-space:nowrap;">{day_txt}</span>'
        f"</div>"
        f'<div style="font-size:11px;color:#94A3B8;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">{name}</div>'
        f'<div style="display:flex;justify-content:space-between;align-items:center;margin-top:7px;font-size:11px;">'
        f'<span style="color:#CBD5E1;font-weight:700;">{price_str}</span>'
        f'<span style="color:#64748B;font-size:10px;">{sector}</span>'
        f"</div>"
        f'<div style="margin-top:7px;padding-top:7px;border-top:1px solid #1E293B;'
        f'display:flex;justify-content:space-between;font-size:11px;color:#94A3B8;gap:6px;">'
        f'<span>EPS: <strong style="color:#E2E8F0;">{eps_str}</strong></span>'
        f'<span>Rev: <strong style="color:#E2E8F0;">{rev_str}</strong></span>'
        f"</div>"
        f'<div style="display:flex;justify-content:space-between;font-size:10px;color:#94A3B8;margin-top:5px;">'
        f"<span>{rsi_html}</span><span>{dd_html}</span>"
        f"</div>"
        f"{etf_row}"
        f"</div>"
    )


def _render_weekly_board(events: list[dict]) -> None:
    """Render an Earnings Whispers-style 5-column Mon-Fri board grouped by week."""
    weeks_map: dict[str, dict] = {}
    for ev in events:
        wk = ev["week_key"]
        if wk not in weeks_map:
            weeks_map[wk] = {
                "week_key": wk,
                "week_start": ev["week_start"],
                "week_label": ev["week_label"],
                "events": [],
            }
        weeks_map[wk]["events"].append(ev)

    ordered_weeks = sorted(weeks_map.values(), key=lambda w: w["week_start"])
    week_options = ["Todas"] + [
        f"{w['week_start'].day} {_ES_MONTHS_SHORT[w['week_start'].month].title()} ({len(w['events'])})"
        for w in ordered_weeks
    ]
    selected_label = (
        st.pills(
            "Filtrar por semana",
            options=week_options,
            default="Todas",
            key="ew_week_filter",
        )
        or "Todas"
    )

    if selected_label == "Todas":
        weeks_to_show = ordered_weeks
    else:
        idx = week_options.index(selected_label) - 1
        weeks_to_show = [ordered_weeks[idx]]

    for week in weeks_to_show:
        w_start: date = week["week_start"]
        w_events: list[dict] = week["events"]
        st.markdown(
            f'<div style="background:#131926;border:1px solid #1E293B;border-left:4px solid #00D4AA;'
            f'border-radius:8px;padding:9px 14px;margin:14px 0 10px 0;'
            f'display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">'
            f'<span style="font-size:15px;font-weight:800;color:#F8FAFC;">{week["week_label"]}</span>'
            f'<span style="font-size:12px;font-weight:700;color:#00D4AA;background:rgba(0,212,170,0.12);'
            f'padding:2px 10px;border-radius:999px;">{len(w_events)} reporte(s)</span>'
            f"</div>",
            unsafe_allow_html=True,
        )

        # Group Mon(0)..Fri(4), placing Sat/Sun on Fri if any regional exchange lands on weekend
        by_day: dict[int, list[dict]] = {d: [] for d in range(5)}
        for ev in w_events:
            slot = min(ev["weekday_idx"], 4)
            by_day[slot].append(ev)

        cols = st.columns(5, gap="small")
        for day_idx, day_name in _DAY_HEADERS:
            day_date = w_start + timedelta(days=day_idx)
            day_items = by_day[day_idx]
            has_items = len(day_items) > 0
            hdr_border = "#00D4AA" if has_items else "#1E293B"
            hdr_color = "#F8FAFC" if has_items else "#64748B"
            date_tag = f"{day_date.day:02d} {_ES_MONTHS_SHORT[day_date.month]}"
            count_badge = (
                f'<span style="font-size:10px;color:#00D4AA;font-weight:700;">{len(day_items)}</span>'
                if has_items
                else '<span style="font-size:10px;color:#475569;">—</span>'
            )

            with cols[day_idx]:
                st.markdown(
                    f'<div style="background:#0F1522;border:1px solid #1E293B;border-bottom:2px solid {hdr_border};'
                    f'border-radius:8px;padding:7px 10px;margin-bottom:8px;'
                    f'display:flex;justify-content:space-between;align-items:center;">'
                    f'<div><span style="font-size:11px;font-weight:800;color:{hdr_color};letter-spacing:0.6px;">{day_name}</span>'
                    f'<span style="font-size:11px;color:#64748B;margin-left:6px;">{date_tag}</span></div>'
                    f"{count_badge}</div>",
                    unsafe_allow_html=True,
                )
                if not day_items:
                    st.markdown(
                        '<div style="border:1px dashed #1E293B;border-radius:8px;padding:18px 8px;'
                        'text-align:center;color:#475569;font-size:11px;margin-bottom:8px;">Sin reportes</div>',
                        unsafe_allow_html=True,
                    )
                else:
                    for ev in day_items:
                        st.markdown(_ew_card_html(ev), unsafe_allow_html=True)


def _render_monthly_calendar(events: list[dict]) -> None:
    """Render a classic Mon-Fri monthly calendar grid with ticker chips on reporting dates."""
    months_map: dict[str, tuple[int, int, str]] = {}
    events_by_date: dict[date, list[dict]] = {}
    for ev in events:
        d: date = ev["date_obj"]
        events_by_date.setdefault(d, []).append(ev)
        months_map[ev["month_key"]] = (d.year, d.month, ev["month_label"])

    ordered_months = sorted(months_map.items(), key=lambda kv: kv[0])
    labels = [info[2] for _, info in ordered_months]
    selected_month_label = (
        st.segmented_control(
            "Mes del calendario",
            options=labels,
            default=labels[0],
            key="ew_month_selector",
        )
        or labels[0]
    )
    year, month, _ = next(info for _, info in ordered_months if info[2] == selected_month_label)

    cal = calendar.Calendar(firstweekday=0)
    weeks = cal.monthdatescalendar(year, month)

    # Header row Mon-Fri
    hdr_cols = st.columns(5, gap="small")
    for idx, day_name in _DAY_HEADERS:
        hdr_cols[idx].markdown(
            f'<div style="text-align:center;font-size:11px;font-weight:800;color:#94A3B8;'
            f'background:#131926;border:1px solid #1E293B;border-radius:6px;padding:6px 4px;'
            f'margin-bottom:6px;letter-spacing:0.6px;">{day_name}</div>',
            unsafe_allow_html=True,
        )

    today = date.today()
    for week_dates in weeks:
        workdays = week_dates[:5]  # Mon..Fri
        if not any(d.month == month for d in workdays):
            continue
        row_cols = st.columns(5, gap="small")
        for idx, d in enumerate(workdays):
            in_month = d.month == month
            day_events = events_by_date.get(d, []) if in_month else []
            is_today = d == today

            bg = "#131926" if in_month else "#0B0F17"
            border = (
                "#00D4AA"
                if is_today
                else ("rgba(96,165,250,0.45)" if day_events else "#1E293B")
            )
            num_color = "#00D4AA" if is_today else ("#E2E8F0" if in_month else "#334155")

            chips = []
            for ev in day_events:
                eps_val = ev["eps_estimate"]
                eps_mini = f" · {_fmt_price(eps_val, ev['currency'])}" if eps_val is not None else ""
                chips.append(
                    f'<div style="background:rgba(0,212,170,0.12);border:1px solid rgba(0,212,170,0.32);'
                    f'border-radius:6px;padding:3px 6px;margin-top:4px;font-size:11px;">'
                    f'<strong style="color:#F8FAFC;">{ev["ticker"]}</strong>'
                    f'<span style="color:#94A3B8;font-size:10px;">{eps_mini}</span></div>'
                )
            chips_html = "".join(chips)
            today_tag = (
                '<span style="font-size:9px;color:#00D4AA;font-weight:700;">HOY</span>'
                if is_today
                else ""
            )

            row_cols[idx].markdown(
                f'<div style="background:{bg};border:1px solid {border};border-radius:8px;'
                f'padding:7px 8px;min-height:92px;margin-bottom:6px;">'
                f'<div style="display:flex;justify-content:space-between;align-items:center;">'
                f'<span style="font-size:12px;font-weight:700;color:{num_color};">{d.day}</span>'
                f"{today_tag}</div>{chips_html}</div>",
                unsafe_allow_html=True,
            )


def _render_chronological_list(events: list[dict]) -> None:
    """Render a clean sortable table of all upcoming earnings."""
    rows = []
    for ev in events:
        etf_txt = ", ".join(
            f"{e['symbol']} ({e['leverage']}{'L' if e['direction'] == 'Long' else 'S'})"
            for e in ev["etfs"]
        )
        rows.append(
            {
                "Fecha": ev["date"],
                "Día": ev["weekday"],
                "Faltan (d)": ev["days_left"],
                "Ticker": ev["ticker"],
                "Empresa": ev["name"],
                "Sector": ev["sector"],
                "Moneda": ev["currency"],
                "Precio": ev["price"],
                "EPS Est.": round(ev["eps_estimate"], 2) if ev["eps_estimate"] is not None else None,
                "Ingresos Est.": _fmt_compact_rev(ev["revenue_estimate"], ev["currency"]),
                "RSI 1D": round(ev["rsi_1d"], 1) if ev["rsi_1d"] is not None else None,
                "DD 52W (%)": ev["drawdown_52w_pct"],
                "ETFs Vinculados": etf_txt or "—",
                "Fuente": ev["source"],
            }
        )

    df = pd.DataFrame(rows)
    st.dataframe(
        df,
        width="stretch",
        hide_index=True,
        column_config={
            "Fecha": st.column_config.TextColumn("Fecha", width="small"),
            "Día": st.column_config.TextColumn("Día", width="small"),
            "Faltan (d)": st.column_config.NumberColumn("Faltan", format="%d d", width="small"),
            "Ticker": st.column_config.TextColumn("Ticker", width="small"),
            "Empresa": st.column_config.TextColumn("Empresa", width="medium"),
            "Sector": st.column_config.TextColumn("Sector", width="medium"),
            "Moneda": st.column_config.TextColumn("Moneda", width="small"),
            "Precio": st.column_config.NumberColumn("Precio", format="%,.2f"),
            "EPS Est.": st.column_config.NumberColumn("EPS Est.", format="%.2f", width="small"),
            "Ingresos Est.": st.column_config.TextColumn("Ingresos Est.", width="small"),
            "RSI 1D": st.column_config.NumberColumn("RSI 1D", format="%.1f", width="small"),
            "DD 52W (%)": st.column_config.NumberColumn("DD 52W", format="%.1f%%", width="small"),
            "ETFs Vinculados": st.column_config.TextColumn("ETFs Vinculados", width="medium"),
            "Fuente": st.column_config.TextColumn("Fuente", width="small"),
        },
    )


def render_earnings_view(results: list[ScreenerStockResult]) -> None:
    """Render the dedicated Earnings Whispers-style calendar tab."""
    st.markdown("### Calendario de Earnings *(Estilo Earnings Whispers)*")
    st.caption(
        "Agenda visual de próximos reportes trimestrales con **EPS estimado**, **ingresos estimados**, "
        "contexto técnico (`RSI 1D` y `Drawdown 52W`) y **ETFs vinculados** listos para operar."
    )

    if not results:
        st.info("No hay acciones que coincidan con los filtros laterales actuales.")
        return

    events = build_earnings_calendar_entries(results)
    if not events:
        st.warning(
            "No hay fechas de earnings cargadas todavía para las acciones filtradas. "
            "Haz clic en **Actualizar** (arriba a la derecha) para descargarlas desde TradingView."
        )
        return

    upcoming = [ev for ev in events if ev["days_left"] is not None and ev["days_left"] >= 0]
    in_14d = [ev for ev in upcoming if ev["days_left"] <= 14]
    in_30d = [ev for ev in upcoming if ev["days_left"] <= 30]
    next_ev = upcoming[0] if upcoming else events[0]

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Empresas con fecha", f"{len(events)}", f"de {len(results)} filtradas", delta_color="off")
    k2.metric(
        "Próximo reporte",
        next_ev["ticker"],
        f"{next_ev['date']} ({next_ev['days_left']}d)" if next_ev["days_left"] is not None else next_ev["date"],
        delta_color="off",
    )
    k3.metric("En los próximos 14 días", f"{len(in_14d)}", "alerta cercana", delta_color="off")
    k4.metric("En los próximos 30 días", f"{len(in_30d)}", "radar mensual", delta_color="off")

    st.markdown("")

    view_mode = (
        st.segmented_control(
            "Formato de visualización",
            options=["Tablero Semanal (Earnings Whispers)", "Calendario Mensual", "Lista Cronológica"],
            default="Tablero Semanal (Earnings Whispers)",
            key="ew_view_mode",
            label_visibility="collapsed",
        )
        or "Tablero Semanal (Earnings Whispers)"
    )

    st.markdown("")
    if view_mode == "Tablero Semanal (Earnings Whispers)":
        _render_weekly_board(events)
    elif view_mode == "Calendario Mensual":
        _render_monthly_calendar(events)
    else:
        _render_chronological_list(events)

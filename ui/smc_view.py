"""Smart Money Concepts (SMC) scanner and interactive OHLCV candlestick chart workspace."""

from __future__ import annotations

import html
from datetime import datetime
from typing import Optional

import altair as alt
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from core.cache import MarketCache
from core.fetcher import MarketDataService
from core.models import MarketQuote, OHLCVCandle, ScreenerETFResult, ScreenerStockResult
from core.smc import (
    SMCAnalysis,
    analyze_smc,
    compute_smc_summary,
    export_smc_to_csv,
    export_smc_to_markdown,
    format_candle_time,
    smc_analyses_to_dataframe,
)


def _fmt_ts_local(iso_ts: Optional[str]) -> str:
    if not iso_ts:
        return "Sin escanear"
    try:
        dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00")).astimezone()
        return dt.strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return iso_ts


def _style_bias(val: object) -> str:
    txt = str(val or "")
    if "Alcista" in txt or "SSL" in txt or "FVG Alc." in txt:
        return "color: #00E676; font-weight: 700;"
    if "Bajista" in txt or "BSL" in txt or "FVG Baj." in txt:
        return "color: #FF5252; font-weight: 700;"
    if "Mixta" in txt:
        return "color: #FBBF24; font-weight: 600;"
    return "color: #94A3B8;"


def _style_event(val: object) -> str:
    txt = str(val or "")
    if txt.startswith("CHoCH Alcista"):
        return "color: #00E676; background-color: rgba(0, 230, 118, 0.16); font-weight: 700;"
    if txt.startswith("CHoCH Bajista"):
        return "color: #FF5252; background-color: rgba(255, 82, 82, 0.16); font-weight: 700;"
    if txt.startswith("BOS Alcista"):
        return "color: #6EE7B7; font-weight: 700;"
    if txt.startswith("BOS Bajista"):
        return "color: #FCA5A5; font-weight: 700;"
    return "color: #64748B;"


def _style_score(val: object) -> str:
    if val is None or pd.isna(val):
        return "color: #64748B;"
    num = int(val)
    if num >= 6:
        return "color: #00D4AA; background-color: rgba(0, 212, 170, 0.18); font-weight: 800;"
    if num >= 4:
        return "color: #FBBF24; background-color: rgba(251, 191, 36, 0.14); font-weight: 700;"
    if num >= 2:
        return "color: #CBD5E1; font-weight: 600;"
    return "color: #64748B;"


def _build_smc_candlestick_chart(
    candles: list[OHLCVCandle],
    analysis: SMCAnalysis,
    timeframe: str,
    window_bars: int = 90,
    show_swings: bool = True,
    show_breaks: bool = True,
    show_fvgs: bool = True,
    show_liquidity: bool = True,
    show_volume: bool = True,
    asset_name: str = "",
    currency: Optional[str] = None,
) -> alt.VConcatChart | alt.LayerChart:
    """Build a dark-mode interactive Altair OHLCV candlestick chart with SMC overlays."""
    ordered = sorted(candles, key=lambda c: c.timestamp)
    total_n = len(ordered)
    start_idx = max(0, total_n - window_bars)
    view_bars = ordered[start_idx:]

    rows = []
    for offset, bar in enumerate(view_bars):
        abs_idx = start_idx + offset
        is_up = bar.close >= bar.open
        rows.append(
            {
                "idx": abs_idx,
                "label": format_candle_time(bar.timestamp, timeframe),
                "open": bar.open,
                "high": bar.high,
                "low": bar.low,
                "close": bar.close,
                "volume": bar.volume,
                "body_low": min(bar.open, bar.close),
                "body_high": max(bar.open, bar.close),
                "dir": "Alcista" if is_up else "Bajista",
            }
        )
    df = pd.DataFrame(rows)
    min_idx = int(df["idx"].min())
    max_idx = int(df["idx"].max())

    # Include visible liquidity levels lightly in y-domain without blowing out scale
    y_low = float(df["low"].min())
    y_high = float(df["high"].max())
    y_pad = max((y_high - y_low) * 0.08, y_high * 0.005)
    y_domain = [max(0.0, y_low - y_pad), y_high + y_pad]

    # Pick ~8 clean tick positions mapped to formatted timestamps
    tick_step = max(1, len(df) // 8)
    tick_indices = df["idx"].iloc[::tick_step].tolist()
    label_lookup = {int(r["idx"]): r["label"] for r in rows}
    label_expr = " || ".join(f"(datum.value == {k} ? '{v}' : '')" for k, v in label_lookup.items() if k in tick_indices)
    x_axis = alt.Axis(
        values=tick_indices,
        labelExpr=label_expr if label_expr else "datum.label",
        labelAngle=0,
        labelColor="#94A3B8",
        gridColor="#1E293B",
        title=None,
    )
    x_scale = alt.Scale(domain=[min_idx - 1, max_idx + 3])
    y_scale = alt.Scale(domain=y_domain, zero=False)

    layers: list[alt.Chart] = []

    # 1. Active FVG zones (rendered behind candles)
    if show_fvgs and analysis.active_fvgs:
        fvg_rows = []
        for fvg in analysis.active_fvgs:
            if fvg.top < y_domain[0] or fvg.bottom > y_domain[1]:
                continue
            fvg_rows.append(
                {
                    "x1": max(min_idx, fvg.created_index - 1),
                    "x2": max_idx + 2,
                    "y1": fvg.bottom,
                    "y2": fvg.top,
                    "mid": fvg.midpoint,
                    "dir": fvg.direction,
                    "tag": "FVG+" if fvg.direction == "Bullish" else "FVG-",
                }
            )
        if fvg_rows:
            fvg_df = pd.DataFrame(fvg_rows)
            fvg_rects = (
                alt.Chart(fvg_df)
                .mark_rect(opacity=0.22, strokeWidth=1)
                .encode(
                    x=alt.X("x1:Q", scale=x_scale, axis=x_axis),
                    x2="x2:Q",
                    y=alt.Y("y1:Q", scale=y_scale, title="Precio"),
                    y2="y2:Q",
                    color=alt.Color(
                        "dir:N",
                        scale=alt.Scale(domain=["Bullish", "Bearish"], range=["#00E676", "#FF5252"]),
                        legend=None,
                    ),
                    tooltip=[
                        alt.Tooltip("tag:N", title="Zona"),
                        alt.Tooltip("y1:Q", title="Inferior", format=",.2f"),
                        alt.Tooltip("y2:Q", title="Superior", format=",.2f"),
                    ],
                )
            )
            fvg_labels = (
                alt.Chart(fvg_df)
                .mark_text(align="right", dx=-4, fontSize=9, fontWeight="bold", opacity=0.85)
                .encode(
                    x=alt.X("x2:Q", scale=x_scale),
                    y=alt.Y("mid:Q", scale=y_scale),
                    text="tag:N",
                    color=alt.Color(
                        "dir:N",
                        scale=alt.Scale(domain=["Bullish", "Bearish"], range=["#6EE7B7", "#FCA5A5"]),
                        legend=None,
                    ),
                )
            )
            layers.extend([fvg_rects, fvg_labels])

    # 2. BSL / SSL Liquidity Lines
    if show_liquidity and analysis.liquidity_levels:
        liq_rows = []
        for lv in analysis.liquidity_levels:
            if lv.price < y_domain[0] or lv.price > y_domain[1]:
                continue
            lbl = ("EQH · BSL" if lv.is_equal else "BSL") if lv.kind == "BSL" else ("EQL · SSL" if lv.is_equal else "SSL")
            liq_rows.append(
                {
                    "x1": max(min_idx, lv.first_index),
                    "x2": max_idx + 2,
                    "y": lv.price,
                    "kind": lv.kind,
                    "tag": f"{lbl} ({lv.price:,.2f})",
                }
            )
        if liq_rows:
            liq_df = pd.DataFrame(liq_rows)
            liq_lines = (
                alt.Chart(liq_df)
                .mark_rule(strokeDash=[5, 4], strokeWidth=1.3, opacity=0.85)
                .encode(
                    x=alt.X("x1:Q", scale=x_scale),
                    x2="x2:Q",
                    y=alt.Y("y:Q", scale=y_scale),
                    color=alt.Color(
                        "kind:N",
                        scale=alt.Scale(domain=["BSL", "SSL"], range=["#C084FC", "#FBBF24"]),
                        legend=None,
                    ),
                )
            )
            liq_text = (
                alt.Chart(liq_df)
                .mark_text(align="right", dx=-4, dy=-6, fontSize=9, fontWeight="bold")
                .encode(
                    x=alt.X("x2:Q", scale=x_scale),
                    y=alt.Y("y:Q", scale=y_scale),
                    text="tag:N",
                    color=alt.Color(
                        "kind:N",
                        scale=alt.Scale(domain=["BSL", "SSL"], range=["#D8B4FE", "#FDE68A"]),
                        legend=None,
                    ),
                )
            )
            layers.extend([liq_lines, liq_text])

    # 3. OHLCV Candlesticks (Wicks + Bodies)
    color_enc = alt.Color(
        "dir:N",
        scale=alt.Scale(domain=["Alcista", "Bajista"], range=["#00D4AA", "#FF5252"]),
        legend=None,
    )
    candle_tooltip = [
        alt.Tooltip("label:N", title="Fecha"),
        alt.Tooltip("open:Q", title="Open", format=",.2f"),
        alt.Tooltip("high:Q", title="High", format=",.2f"),
        alt.Tooltip("low:Q", title="Low", format=",.2f"),
        alt.Tooltip("close:Q", title="Close", format=",.2f"),
        alt.Tooltip("volume:Q", title="Volumen", format=",.0f"),
    ]
    wicks = (
        alt.Chart(df)
        .mark_rule(strokeWidth=1.2)
        .encode(
            x=alt.X("idx:Q", scale=x_scale, axis=x_axis),
            y=alt.Y("low:Q", scale=y_scale, title="Precio"),
            y2="high:Q",
            color=color_enc,
            tooltip=candle_tooltip,
        )
    )
    bar_width = max(3, min(11, int(560 / max(len(df), 1))))
    bodies = (
        alt.Chart(df)
        .mark_bar(width=bar_width)
        .encode(
            x=alt.X("idx:Q", scale=x_scale, axis=x_axis),
            y=alt.Y("body_low:Q", scale=y_scale),
            y2="body_high:Q",
            color=color_enc,
            tooltip=candle_tooltip,
        )
    )
    layers.extend([wicks, bodies])

    # 4. BOS & CHoCH Horizontal Break Segments + Labels
    if show_breaks and analysis.breaks:
        brk_rows = []
        for b in analysis.breaks:
            if b.break_index < min_idx:
                continue
            brk_rows.append(
                {
                    "x1": max(min_idx, b.swing_index),
                    "x2": b.break_index,
                    "xm": (max(min_idx, b.swing_index) + b.break_index) / 2.0,
                    "y": b.level,
                    "tag": b.kind,
                    "style_key": f"{b.kind}_{b.direction}",
                    "dy": -7 if b.direction == "Bullish" else 11,
                }
            )
        if brk_rows:
            brk_df = pd.DataFrame(brk_rows)
            brk_scale = alt.Scale(
                domain=["BOS_Bullish", "BOS_Bearish", "CHoCH_Bullish", "CHoCH_Bearish"],
                range=["#38BDF8", "#FB7185", "#00E676", "#FF5252"],
            )
            brk_lines = (
                alt.Chart(brk_df)
                .mark_rule(strokeWidth=1.8, strokeDash=[3, 2])
                .encode(
                    x=alt.X("x1:Q", scale=x_scale),
                    x2="x2:Q",
                    y=alt.Y("y:Q", scale=y_scale),
                    color=alt.Color("style_key:N", scale=brk_scale, legend=None),
                )
            )
            brk_labels_bull = (
                alt.Chart(brk_df[brk_df["dy"] < 0])
                .mark_text(dy=-7, fontSize=10, fontWeight="bold")
                .encode(
                    x=alt.X("xm:Q", scale=x_scale),
                    y=alt.Y("y:Q", scale=y_scale),
                    text="tag:N",
                    color=alt.Color("style_key:N", scale=brk_scale, legend=None),
                )
            )
            brk_labels_bear = (
                alt.Chart(brk_df[brk_df["dy"] > 0])
                .mark_text(dy=11, fontSize=10, fontWeight="bold")
                .encode(
                    x=alt.X("xm:Q", scale=x_scale),
                    y=alt.Y("y:Q", scale=y_scale),
                    text="tag:N",
                    color=alt.Color("style_key:N", scale=brk_scale, legend=None),
                )
            )
            layers.extend([brk_lines, brk_labels_bull, brk_labels_bear])

    # 5. Swing High / Swing Low Labels (HH / HL / LH / LL)
    if show_swings and analysis.swings:
        vis_swings = [s for s in analysis.swings if min_idx <= s.index <= max_idx]
        hi_sw = [
            {"idx": s.index, "y": s.price, "label": s.label}
            for s in vis_swings
            if s.kind == "high"
        ]
        lo_sw = [
            {"idx": s.index, "y": s.price, "label": s.label}
            for s in vis_swings
            if s.kind == "low"
        ]
        if hi_sw:
            hi_df = pd.DataFrame(hi_sw)
            layers.append(
                alt.Chart(hi_df)
                .mark_text(dy=-11, fontSize=9, fontWeight="bold", color="#E2E8F0")
                .encode(
                    x=alt.X("idx:Q", scale=x_scale),
                    y=alt.Y("y:Q", scale=y_scale),
                    text="label:N",
                )
            )
        if lo_sw:
            lo_df = pd.DataFrame(lo_sw)
            layers.append(
                alt.Chart(lo_df)
                .mark_text(dy=13, fontSize=9, fontWeight="bold", color="#E2E8F0")
                .encode(
                    x=alt.X("idx:Q", scale=x_scale),
                    y=alt.Y("y:Q", scale=y_scale),
                    text="label:N",
                )
            )

    price_chart = alt.layer(*layers).properties(height=420)

    ccy = (currency or "USD").upper()
    px_str = (
        f"{analysis.last_price:,.0f} {ccy}"
        if (analysis.last_price is not None and ccy in ("KRW", "JPY") and abs(analysis.last_price) >= 100)
        else f"{analysis.last_price:,.2f} {ccy}"
        if analysis.last_price is not None
        else ""
    )
    sub_parts = [p for p in [asset_name, f"Estructura {analysis.structure_bias}", px_str] if p]
    chart_title = alt.TitleParams(
        text=f"{analysis.symbol}  ·  {timeframe}",
        subtitle=" · ".join(sub_parts) if sub_parts else None,
        anchor="start",
        fontSize=17,
        fontWeight="bold",
        color="#F8FAFC",
        subtitleColor="#94A3B8",
        subtitleFontSize=11,
        offset=10,
    )

    if show_volume:
        vol_chart = (
            alt.Chart(df)
            .mark_bar(width=bar_width, opacity=0.55)
            .encode(
                x=alt.X("idx:Q", scale=x_scale, axis=x_axis),
                y=alt.Y("volume:Q", title="Vol", axis=alt.Axis(format="~s", tickCount=3)),
                color=color_enc,
                tooltip=[
                    alt.Tooltip("label:N", title="Fecha"),
                    alt.Tooltip("volume:Q", title="Volumen", format=",.0f"),
                ],
            )
            .properties(height=95)
        )
        base_chart = alt.vconcat(price_chart, vol_chart, spacing=6).properties(title=chart_title)
    else:
        base_chart = price_chart.properties(title=chart_title)

    return (
        base_chart.configure(
            background="#0E1117",
            padding={"left": 14, "right": 16, "top": 14, "bottom": 12},
        )
        .configure_view(strokeWidth=0, fill="#0E1117")
        .configure_axis(labelColor="#94A3B8", titleColor="#94A3B8", gridColor="#1E293B")
    )


def _render_chart_export_toolbar(symbol: str, timeframe: str) -> None:
    """Render 1-click 'Copiar imagen (PNG)' and 'Descargar PNG' buttons targeting the SMC chart canvas."""
    safe_sym = html.escape(symbol, quote=True)
    safe_tf = html.escape(timeframe, quote=True)
    filename = f"{symbol}_{timeframe}_SMC.png".replace(" ", "_")
    safe_fn = html.escape(filename, quote=True)

    widget_html = f"""
    <div style="display:flex;align-items:center;gap:8px;font-family:system-ui,-apple-system,sans-serif;padding:2px 0;">
      <button id="btn-copy-png" type="button" style="
        background:#00D4AA;color:#0B0F19;border:none;border-radius:8px;
        padding:6px 14px;font-size:12.5px;font-weight:700;cursor:pointer;
        display:inline-flex;align-items:center;gap:6px;transition:opacity .15s;">
        📋 Copiar imagen (PNG)
      </button>
      <button id="btn-dl-png" type="button" style="
        background:#1E293B;color:#F8FAFC;border:1px solid #334155;border-radius:8px;
        padding:6px 14px;font-size:12.5px;font-weight:600;cursor:pointer;
        display:inline-flex;align-items:center;gap:6px;transition:opacity .15s;">
        ⬇ Descargar PNG
      </button>
      <span id="png-status" style="font-size:12px;color:#94A3B8;margin-left:4px;"></span>
    </div>
    <script>
      (function() {{
        const statusEl = document.getElementById('png-status');
        const filename = "{safe_fn}";
        const bgColor = "#0E1117";

        function setStatus(msg, color) {{
          statusEl.textContent = msg;
          statusEl.style.color = color || "#94A3B8";
        }}

        function findSmcChartElement() {{
          const doc = window.parent.document;
          const anchor = doc.getElementById('smc-chart-anchor');
          const allEmbeds = Array.from(doc.querySelectorAll('.vega-embed'));
          if (anchor) {{
            for (const el of allEmbeds) {{
              if (anchor.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING) {{
                const c = el.querySelector('canvas');
                if (c) return {{ type: 'canvas', node: c }};
                const s = el.querySelector('svg');
                if (s) return {{ type: 'svg', node: s }};
              }}
            }}
          }}
          // Fallback: last visible Vega chart on page
          for (let i = allEmbeds.length - 1; i >= 0; i--) {{
            const c = allEmbeds[i].querySelector('canvas');
            if (c && c.width > 0) return {{ type: 'canvas', node: c }};
            const s = allEmbeds[i].querySelector('svg');
            if (s) return {{ type: 'svg', node: s }};
          }}
          return null;
        }}

        function renderToPngBlob(target) {{
          return new Promise((resolve, reject) => {{
            if (!target) {{
              reject(new Error("No se encontró el gráfico en pantalla."));
              return;
            }}
            if (target.type === 'canvas') {{
              const src = target.node;
              const out = document.createElement('canvas');
              out.width = src.width;
              out.height = src.height;
              const ctx = out.getContext('2d');
              ctx.fillStyle = bgColor;
              ctx.fillRect(0, 0, out.width, out.height);
              ctx.drawImage(src, 0, 0);
              out.toBlob((blob) => blob ? resolve(blob) : reject(new Error("Error generando PNG.")), 'image/png');
            }} else {{
              const svg = target.node;
              const rect = svg.getBoundingClientRect();
              const scale = 2;
              const xml = new XMLSerializer().serializeToString(svg);
              const svgBlob = new Blob([xml], {{ type: 'image/svg+xml;charset=utf-8' }});
              const url = URL.createObjectURL(svgBlob);
              const img = new Image();
              img.onload = () => {{
                const out = document.createElement('canvas');
                out.width = Math.max(1, Math.round(rect.width * scale));
                out.height = Math.max(1, Math.round(rect.height * scale));
                const ctx = out.getContext('2d');
                ctx.fillStyle = bgColor;
                ctx.fillRect(0, 0, out.width, out.height);
                ctx.scale(scale, scale);
                ctx.drawImage(img, 0, 0);
                URL.revokeObjectURL(url);
                out.toBlob((blob) => blob ? resolve(blob) : reject(new Error("Error generando PNG.")), 'image/png');
              }};
              img.onerror = () => {{ URL.revokeObjectURL(url); reject(new Error("Error leyendo SVG.")); }};
              img.src = url;
            }}
          }});
        }}

        function triggerDownload(blob) {{
          const url = URL.createObjectURL(blob);
          const a = window.parent.document.createElement('a');
          a.href = url;
          a.download = filename;
          window.parent.document.body.appendChild(a);
          a.click();
          a.remove();
          setTimeout(() => URL.revokeObjectURL(url), 1500);
        }}

        document.getElementById('btn-dl-png').addEventListener('click', async () => {{
          try {{
            setStatus("Generando PNG...", "#CBD5E1");
            const blob = await renderToPngBlob(findSmcChartElement());
            triggerDownload(blob);
            setStatus("✓ Descargado " + filename, "#00E676");
          }} catch (err) {{
            setStatus("Error: " + err.message, "#FF5252");
          }}
        }});

        document.getElementById('btn-copy-png').addEventListener('click', async () => {{
          try {{
            setStatus("Copiando imagen...", "#CBD5E1");
            const blob = await renderToPngBlob(findSmcChartElement());
            const parentWin = window.parent;
            const clip = (parentWin && parentWin.navigator && parentWin.navigator.clipboard)
              ? parentWin.navigator.clipboard
              : navigator.clipboard;
            const ClipItem = (parentWin && parentWin.ClipboardItem) ? parentWin.ClipboardItem : window.ClipboardItem;
            if (clip && typeof clip.write === 'function' && ClipItem) {{
              await clip.write([new ClipItem({{ 'image/png': blob }})]);
              setStatus("✓ Imagen PNG copiada ({safe_sym} · {safe_tf}) — pega con Ctrl+V", "#00E676");
            }} else {{
              triggerDownload(blob);
              setStatus("PNG descargado (tu navegador no permitió copia directa)", "#FBBF24");
            }}
          }} catch (err) {{
            try {{
              const blob = await renderToPngBlob(findSmcChartElement());
              triggerDownload(blob);
              setStatus("PNG descargado (el navegador restringió portapapeles)", "#FBBF24");
            }} catch (err2) {{
              setStatus("Error: " + err2.message, "#FF5252");
            }}
          }}
        }});
      }})();
    </script>
    """
    if hasattr(st, "iframe"):
        st.iframe(widget_html, height=44)
    else:
        components.html(widget_html, height=44)


def _render_smc_detail_header(analysis: SMCAnalysis, quote: Optional[MarketQuote], meta: dict[str, str]) -> None:
    """Render a compact dark-mode SMC summary card above the candlestick chart."""
    bias_color = (
        "#00E676"
        if analysis.structure_bias == "Alcista"
        else "#FF5252"
        if analysis.structure_bias == "Bajista"
        else "#94A3B8"
    )
    lb = analysis.last_break
    if lb is not None:
        ev_color = "#00E676" if lb.direction == "Bullish" else "#FF5252"
        ev_badge = (
            f'<span style="background:rgba(15,23,42,0.9);border:1px solid {ev_color};color:{ev_color};'
            f'font-size:11px;font-weight:700;padding:2px 9px;border-radius:999px;">'
            f'{lb.kind} {"Alcista" if lb.direction == "Bullish" else "Bajista"} · hace {lb.bars_ago}v (@ {lb.level:,.2f})</span>'
        )
    else:
        ev_badge = ""

    conf_pills = "".join(
        f'<span style="background:#1E293B;color:#E2E8F0;font-size:11px;font-weight:600;'
        f'padding:3px 9px;border-radius:999px;border:1px solid #334155;">{tag}</span>'
        for tag in analysis.confluences
    )
    conf_row = (
        f'<div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin-top:8px;">'
        f'<span style="font-size:11px;color:#94A3B8;font-weight:700;">Confluencias (Score {analysis.confluence_score}):</span>'
        f"{conf_pills}</div>"
        if conf_pills
        else ""
    )

    st.markdown(
        f'<div style="background:linear-gradient(135deg,#131926 0%,#0F172A 100%);'
        f'border:1px solid #1E293B;border-left:4px solid {bias_color};border-radius:10px;'
        f'padding:13px 16px;margin:6px 0 10px 0;">'
        f'<div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">'
        f'<div style="display:flex;align-items:center;flex-wrap:wrap;gap:8px;">'
        f'<span style="font-size:20px;font-weight:800;color:#F8FAFC;">{analysis.symbol}</span>'
        f'<span style="font-size:13px;color:#94A3B8;">{meta.get("name", analysis.symbol)}</span>'
        f'<span style="font-size:11px;font-weight:700;color:{bias_color};background:#1E293B;'
        f'padding:2px 9px;border-radius:999px;">Estructura {analysis.structure_bias} ({analysis.timeframe})</span>'
        f"{ev_badge}"
        f"</div>"
        f'<span style="font-size:12px;color:#CBD5E1;font-weight:600;">Swings: {analysis.recent_swing_sequence}</span>'
        f"</div>"
        f"{conf_row}"
        f"</div>",
        unsafe_allow_html=True,
    )


def render_smc_view(
    results: list[ScreenerStockResult],
    etf_results: Optional[list[ScreenerETFResult]],
    quotes: dict[str, MarketQuote],
    cache: MarketCache,
    data_service: MarketDataService,
    universe_mode: str = "Acciones",
) -> None:
    """Render the Smart Money Concepts (SMC) multi-TF scanner and interactive candlestick workspace."""
    etfs_list = etf_results or []
    scope_stocks = results if universe_mode in ("Acciones", "Todos") else []
    scope_etfs = etfs_list if universe_mode in ("ETFs", "Todos") else []

    # Build ordered list of symbols & metadata in current scope
    asset_meta: dict[str, dict[str, str]] = {}
    symbols_with_exchange: dict[str, Optional[str]] = {}
    for item in scope_stocks:
        sym = item.entry.ticker
        q = item.quote or quotes.get(sym)
        asset_meta[sym] = {"type": "Acción", "name": item.entry.name, "sector": item.entry.sector}
        symbols_with_exchange[sym] = q.exchange if q else None
    for item in scope_etfs:
        sym = item.entry.symbol
        if sym in asset_meta:
            continue
        q = item.quote or quotes.get(sym)
        asset_meta[sym] = {"type": "ETF", "name": item.entry.name or sym, "sector": item.entry.category}
        symbols_with_exchange[sym] = q.exchange if q else None

    if "smc_tf" not in st.session_state:
        st.session_state["smc_tf"] = "1D"
    if "smc_swing_len" not in st.session_state:
        st.session_state["smc_swing_len"] = "3 velas"

    hdr_l, hdr_tf, hdr_sw, hdr_btn = st.columns([2.2, 1.35, 1.0, 1.25], vertical_alignment="center")
    with hdr_l:
        tf_preview = st.session_state.get("smc_tf") or "1D"
        st.markdown(f"### Smart Money Concepts (SMC · `{tf_preview}`) · *{universe_mode}*")
        st.caption(
            "OHLCV en caché SQLite local: **HH/HL/LH/LL**, **BOS / CHoCH**, **FVG sin mitigar**, "
            "**BSL / SSL (EQH/EQL)**, **Liquidity Sweeps** y confluencias con RSI/EMAs."
        )
    with hdr_tf:
        smc_tf = (
            st.segmented_control(
                "Temporalidad SMC",
                options=["1H", "4H", "1D", "1W"],
                key="smc_tf",
            )
            or "1D"
        )
    with hdr_sw:
        swing_choice = (
            st.segmented_control(
                "Pivotes",
                options=["3 velas", "5 velas"],
                key="smc_swing_len",
            )
            or "3 velas"
        )
    swing_length = 5 if swing_choice.startswith("5") else 3

    with hdr_btn:
        scan_clicked = st.button(
            f"Escanear SMC ({smc_tf})",
            type="primary",
            width="stretch",
            key="btn_scan_smc",
            disabled=not symbols_with_exchange,
            help="Descarga velas OHLCV en paralelo para el universo actual y las guarda en SQLite local.",
        )

    if not symbols_with_exchange:
        st.info("No hay activos que coincidan con los filtros laterales actuales.")
        return

    if scan_clicked:
        prog = st.progress(0.0, text=f"Descargando velas OHLCV ({smc_tf}) para {len(symbols_with_exchange)} activos...")

        def _on_progress(done: int, total: int) -> None:
            pct = min(1.0, done / max(1, total))
            prog.progress(pct, text=f"Escaneando OHLCV ({smc_tf}): {done}/{total} activos...")

        stored, failed = data_service.refresh_ohlcv(
            symbols_with_exchange=symbols_with_exchange,
            timeframe=smc_tf,
            max_workers=8,
            progress_callback=_on_progress,
        )
        prog.empty()
        if stored > 0:
            msg = f"Velas OHLCV ({smc_tf}) actualizadas para {stored} activos."
            if failed:
                msg += f" ({len(failed)} sin velas disponibles)"
            st.toast(msg)
        else:
            st.warning(f"No se pudieron descargar velas OHLCV para {smc_tf}.")

    # Load cached OHLCV for current scope & timeframe
    ohlcv_map = cache.get_ohlcv_batch(symbols_with_exchange.keys(), timeframe=smc_tf)
    stats = cache.get_ohlcv_stats(smc_tf)

    if not ohlcv_map:
        st.info(
            f"Aún no hay velas OHLCV descargadas en caché para **{smc_tf}**. "
            f"Haz clic en **Escanear SMC ({smc_tf})** arriba para analizar todo el universo (~4–6 segundos), "
            f"o elige un ticker abajo para cargar solo su gráfico al instante."
        )
        quick_sym = st.selectbox(
            "Analizar un activo individual al instante",
            options=list(symbols_with_exchange.keys()),
            key="smc_single_fallback_picker",
        )
        if st.button(f"Cargar velas de {quick_sym} ({smc_tf})", key="btn_smc_load_single_empty"):
            with st.spinner(f"Descargando velas {smc_tf} de {quick_sym}..."):
                bars = data_service.refresh_ohlcv_single(
                    symbol=quick_sym,
                    exchange=symbols_with_exchange.get(quick_sym),
                    timeframe=smc_tf,
                )
            if bars:
                st.rerun()
            else:
                st.warning(f"No se obtuvieron velas {smc_tf} para {quick_sym}.")
        return

    # Run SMC engine in milliseconds over cached OHLCV
    analyses: list[SMCAnalysis] = []
    for sym, bars in ohlcv_map.items():
        if len(bars) < (2 * swing_length + 3):
            continue
        analyses.append(
            analyze_smc(
                symbol=sym,
                candles=bars,
                timeframe=smc_tf,
                swing_length=swing_length,
                quote=quotes.get(sym),
            )
        )

    summary = compute_smc_summary(analyses)
    st.caption(
        f"Caché OHLCV `{smc_tf}`: **{len(analyses)}** de **{len(symbols_with_exchange)}** activos analizados · "
        f"Último escaneo: `{_fmt_ts_local(stats.get('last_refresh_at'))}`"
    )

    k1, k2, k3, k4, k5, k6 = st.columns(6)
    k1.metric("Analizados", f"{summary['total']}", f"{summary['bullish_struct']} Alc. · {summary['bearish_struct']} Baj.", delta_color="off")
    k2.metric("CHoCH (≤5v)", f"{summary['recent_choch']}", "Cambio de carácter", delta_color="off")
    k3.metric("BOS (≤5v)", f"{summary['recent_bos']}", "Continuación", delta_color="off")
    k4.metric("En / Cerca FVG", f"{summary['in_or_near_fvg']}", "≤ 2.0% del gap", delta_color="off")
    k5.metric("Sweeps (≤5v)", f"{summary['recent_sweeps']}", "Barrida BSL/SSL", delta_color="off")
    k6.metric("Alta Confluencia", f"{summary['high_confluence']}", "Score ≥ 4", delta_color="off")

    st.markdown("")

    # Quick SMC filter controls
    f1, f2, f3 = st.columns([1.8, 1.1, 2.0], vertical_alignment="center")
    with f1:
        ev_filter = (
            st.segmented_control(
                "Filtro de ruptura",
                options=["Todos", "CHoCH ≤5v", "BOS ≤5v", "Ruptura ≤8v"],
                default="Todos",
                key="smc_filter_event",
            )
            or "Todos"
        )
    with f2:
        dir_filter = (
            st.segmented_control(
                "Dirección",
                options=["Todas", "Alcista", "Bajista"],
                default="Todas",
                key="smc_filter_dir",
            )
            or "Todas"
        )
    with f3:
        zone_filter = (
            st.segmented_control(
                "Zonas y Confluencia",
                options=["Todas", "En/Cerca FVG", "Sweep ≤8v", "EQH/EQL", "Score ≥4"],
                default="Todas",
                key="smc_filter_zone",
            )
            or "Todas"
        )

    # Filter analyses cleanly
    filtered: list[SMCAnalysis] = []
    for a in analyses:
        if ev_filter == "CHoCH ≤5v":
            if not (a.last_break and a.last_break.kind == "CHoCH" and a.last_break.bars_ago <= 5):
                continue
        elif ev_filter == "BOS ≤5v":
            if not (a.last_break and a.last_break.kind == "BOS" and a.last_break.bars_ago <= 5):
                continue
        elif ev_filter == "Ruptura ≤8v":
            if not (a.last_break and a.last_break.bars_ago <= 8):
                continue

        if dir_filter == "Alcista":
            if a.structure_bias != "Alcista" and a.confluence_bias != "Alcista":
                continue
        elif dir_filter == "Bajista":
            if a.structure_bias != "Bajista" and a.confluence_bias != "Bajista":
                continue

        if zone_filter == "En/Cerca FVG":
            in_or_near = (
                a.price_in_fvg is not None
                or (a.dist_to_bull_fvg_pct is not None and a.dist_to_bull_fvg_pct <= 2.5)
                or (a.dist_to_bear_fvg_pct is not None and a.dist_to_bear_fvg_pct <= 2.5)
            )
            if not in_or_near:
                continue
        elif zone_filter == "Sweep ≤8v":
            if not (a.recent_sweep is not None and a.recent_sweep.bars_ago <= 8):
                continue
        elif zone_filter == "EQH/EQL":
            if not (a.has_eqh or a.has_eql):
                continue
        elif zone_filter == "Score ≥4":
            if a.confluence_score < 4:
                continue

        filtered.append(a)

    smc_df = smc_analyses_to_dataframe(filtered, quotes=quotes, asset_meta=asset_meta, timeframe=smc_tf)

    exp_l, exp_c1, exp_c2 = st.columns([3.4, 0.9, 1.0], vertical_alignment="center")
    with exp_l:
        st.markdown(f"#### Escáner SMC — **{len(smc_df)}** activos coincidentes")
    with exp_c1:
        st.download_button(
            "CSV SMC",
            data=export_smc_to_csv(smc_df).encode("utf-8"),
            file_name=f"smc_screener_{smc_tf}.csv",
            mime="text/csv",
            width="stretch",
            disabled=smc_df.empty,
        )
    with exp_c2:
        st.download_button(
            "Markdown SMC",
            data=export_smc_to_markdown(smc_df, timeframe=smc_tf, last_updated=stats.get("last_refresh_at")).encode("utf-8"),
            file_name=f"smc_screener_{smc_tf}.md",
            mime="text/markdown",
            width="stretch",
            disabled=smc_df.empty,
        )

    if smc_df.empty:
        st.info("Ningún activo cumple la combinación de filtros SMC seleccionada.")
    else:
        styled = (
            smc_df.style.map(_style_bias, subset=["Estructura", "FVG Activo", "Sweep", "Sesgo Conf."])
            .map(_style_event, subset=["Evento SMC"])
            .map(_style_score, subset=["Score"])
        )
        rsi_col = f"RSI ({smc_tf})"
        ema_col = f"Δ EMA200 ({smc_tf})"
        st.dataframe(
            styled,
            width="stretch",
            hide_index=True,
            height=420,
            column_config={
                "Ticker": st.column_config.TextColumn("Ticker", width="small", pinned=True),
                "Tipo": st.column_config.TextColumn("Tipo", width="small"),
                "Nombre": st.column_config.TextColumn("Nombre", width="medium"),
                "Sector / Cat.": st.column_config.TextColumn("Sector / Cat.", width="medium"),
                "Precio": st.column_config.NumberColumn("Precio", format="%,.2f"),
                "Moneda": st.column_config.TextColumn("Moneda", width="small"),
                "1D %": st.column_config.NumberColumn("1D %", format="%+.2f%%"),
                "Estructura": st.column_config.TextColumn("Estructura", width="small"),
                "Secuencia Swings": st.column_config.TextColumn("Swings", width="medium"),
                "Evento SMC": st.column_config.TextColumn("Evento SMC", width="medium"),
                "Hace (v)": st.column_config.NumberColumn("Hace (v)", format="%dv", width="small"),
                "FVG Activo": st.column_config.TextColumn("FVG Activo", width="medium"),
                "BSL Cercano": st.column_config.TextColumn("BSL (Liquidez ↑)", width="medium"),
                "SSL Cercano": st.column_config.TextColumn("SSL (Liquidez ↓)", width="medium"),
                "Sweep": st.column_config.TextColumn("Sweep", width="small"),
                rsi_col: st.column_config.NumberColumn(rsi_col, format="%.1f", width="small"),
                ema_col: st.column_config.NumberColumn(ema_col, format="%+.1f%%", width="small"),
                "Sesgo Conf.": st.column_config.TextColumn("Sesgo", width="small"),
                "Score": st.column_config.NumberColumn("Score", format="%d", width="small"),
                "Confluencias": st.column_config.TextColumn("Confluencias (SMC + Técnico)", width="large"),
            },
            key="smc_scanner_table",
        )

    # Interactive OHLCV + SMC Candlestick Chart Section
    st.divider()
    st.markdown(f"#### Visor de Velas OHLCV + Smart Money Concepts (`{smc_tf}`)")

    analysis_by_sym = {a.symbol: a for a in analyses}
    chart_options = list(smc_df["Ticker"]) if not smc_df.empty else list(analysis_by_sym.keys())
    if not chart_options:
        return

    c_pick, c_bars, c_btn = st.columns([1.8, 1.5, 1.2], vertical_alignment="bottom")
    with c_pick:
        selected_sym = st.selectbox(
            "Activo a graficar",
            options=chart_options,
            key="smc_chart_symbol",
        )
    with c_bars:
        win_lbl = (
            st.segmented_control(
                "Velas visibles",
                options=["60", "90", "120", "180"],
                default="90",
                key="smc_chart_window",
            )
            or "90"
        )
    with c_btn:
        if st.button(f"Refrescar {selected_sym}", width="stretch", key="btn_smc_refresh_single"):
            with st.spinner(f"Actualizando velas {smc_tf} de {selected_sym}..."):
                data_service.refresh_ohlcv_single(
                    symbol=selected_sym,
                    exchange=symbols_with_exchange.get(selected_sym),
                    timeframe=smc_tf,
                )
            st.rerun()

    ov1, ov2, ov3, ov4, ov5 = st.columns(5)
    show_swings = ov1.checkbox("Swings (HH/HL/LH/LL)", value=True, key="smc_ov_swings")
    show_breaks = ov2.checkbox("BOS / CHoCH", value=True, key="smc_ov_breaks")
    show_fvgs = ov3.checkbox("FVG Activos", value=True, key="smc_ov_fvgs")
    show_liq = ov4.checkbox("BSL / SSL (EQH/EQL)", value=True, key="smc_ov_liq")
    show_vol = ov5.checkbox("Volumen", value=True, key="smc_ov_vol")

    sel_analysis = analysis_by_sym[selected_sym]
    sel_candles = ohlcv_map[selected_sym]
    sel_quote = quotes.get(selected_sym)
    sel_meta = asset_meta.get(selected_sym, {})
    _render_smc_detail_header(sel_analysis, quote=sel_quote, meta=sel_meta)
    _render_chart_export_toolbar(symbol=selected_sym, timeframe=smc_tf)

    chart = _build_smc_candlestick_chart(
        candles=sel_candles,
        analysis=sel_analysis,
        timeframe=smc_tf,
        window_bars=int(win_lbl),
        show_swings=show_swings,
        show_breaks=show_breaks,
        show_fvgs=show_fvgs,
        show_liquidity=show_liq,
        show_volume=show_vol,
        asset_name=sel_meta.get("name", ""),
        currency=sel_quote.currency if sel_quote else None,
    )
    st.markdown('<div id="smc-chart-anchor" style="height:0;margin:0;padding:0;"></div>', unsafe_allow_html=True)
    st.altair_chart(chart, width="stretch", theme=None)

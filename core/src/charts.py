"""SVG charts, generated in pure Python.

No matplotlib, no JavaScript, no CDN: the final report is a single HTML file
that opens offline in any browser and can be shared by email.

Each function returns a complete SVG string (``<svg>...</svg>``). Colours
follow the standard clinical convention:

* green  — in range (70-180 mg/dL)
* yellow/orange — above range
* red    — below range
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html import escape
from typing import Final

from .analysis import (
    WEEKDAY_NAMES,
    Analysis,
    DailyPoint,
    HistogramBin,
    HourProfile,
    Reading,
    TimeInRange,
    Trend,
)

# ---------------------------------------------------------------------------
# Paleta
# ---------------------------------------------------------------------------

COLOR_BG: Final = "#0f1720"
COLOR_PANEL: Final = "#16212c"
COLOR_GRID: Final = "#24323f"
COLOR_AXIS: Final = "#5b6b7a"
COLOR_TEXT: Final = "#c8d3dc"
COLOR_TEXT_DIM: Final = "#8b9aa7"
COLOR_ACCENT: Final = "#4da3ff"
COLOR_TREND: Final = "#f5a3c7"      # rolling-mean line (pink)
COLOR_TREND_LINE: Final = "#ffffff"  # bold linear-regression line (white)

COLOR_VERY_LOW: Final = "#8b1e2d"
COLOR_LOW: Final = "#d4544a"
COLOR_IN_RANGE: Final = "#3fa66a"
COLOR_HIGH: Final = "#e0a33a"
COLOR_VERY_HIGH: Final = "#b5651d"

BAND_COLORS: Final = {
    "very_low": COLOR_VERY_LOW,
    "low": COLOR_LOW,
    "in_range": COLOR_IN_RANGE,
    "high": COLOR_HIGH,
    "very_high": COLOR_VERY_HIGH,
}

BAND_LABELS: Final = {
    "very_low": "Muito baixa",
    "low": "Baixa",
    "in_range": "Em faixa",
    "high": "Alta",
    "very_high": "Muito alta",
}

#: Canonical TIR band order.
BAND_ORDER: Final = ("very_low", "low", "in_range", "high", "very_high")

#: Default chart width.
WIDTH: Final = 720
HEIGHT: Final = 320

#: Margens do desenho (esquerda, topo, direita, baixo).
MARGIN_LEFT: Final = 56
MARGIN_RIGHT: Final = 18
MARGIN_TOP: Final = 18
MARGIN_BOTTOM: Final = 38


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------


def _text(
    x: float,
    y: float,
    content: str,
    size: int = 11,
    fill: str = COLOR_TEXT,
    anchor: str = "start",
    weight: str = "normal",
) -> str:
    """Um elemento ``<text>`` pronto para o SVG."""
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{fill}" '
        f'text-anchor="{anchor}" font-weight="{weight}">'
        f"{escape(content)}</text>"
    )


def _line(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    stroke: str = COLOR_GRID,
    width: float = 1,
    dash: str = "",
) -> str:
    """Um elemento ``<line>`` pronto para o SVG."""
    dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
    return (
        f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
        f'stroke="{stroke}" stroke-width="{width}"{dash_attr} />'
    )


def _rect(
    x: float,
    y: float,
    width: float,
    height: float,
    fill: str,
    opacity: float = 1.0,
    rx: float = 0,
    extra: str = "",
) -> str:
    """Um elemento ``<rect>`` pronto para o SVG."""
    return (
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" '
        f'height="{height:.1f}" fill="{fill}" opacity="{opacity}" rx="{rx}" {extra} />'
    )


def _circle(cx: float, cy: float, r: float, fill: str, extra: str = "") -> str:
    """Um elemento ``<circle>`` pronto para o SVG."""
    return f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="{fill}" {extra} />'


def _smoothed_polyline_path(points: Sequence[tuple[float, float]]) -> str:
    """Build a cubic Bezier path through points for a softly smoothed curve."""
    if not points:
        return ""
    if len(points) == 1:
        x, y = points[0]
        return f"M {x:.1f},{y:.1f}"

    path = [f"M {points[0][0]:.1f},{points[0][1]:.1f}"]
    for i in range(len(points) - 1):
        x0, y0 = points[i - 1] if i > 0 else points[i]
        x1, y1 = points[i]
        x2, y2 = points[i + 1]
        x3, y3 = points[i + 2] if i + 2 < len(points) else points[i + 1]
        cp1x = x1 + (x2 - x0) / 6.0
        cp1y = y1 + (y2 - y0) / 6.0
        cp2x = x2 - (x3 - x1) / 6.0
        cp2y = y2 - (y3 - y1) / 6.0
        path.append(
            f"C {cp1x:.1f},{cp1y:.1f} "
            f"{cp2x:.1f},{cp2y:.1f} "
            f"{x2:.1f},{y2:.1f}"
        )
    return " ".join(path)


def _nice_ceiling(value: float, step: float = 50.0) -> float:
    """Round an axis ceiling up to a multiple of ``step``."""
    if value <= 0:
        return step
    return math.ceil(value / step) * step


def _svg(body: str, width: int = WIDTH, height: int = HEIGHT) -> str:
    """Monta o elemento ``<svg>`` completo com o fundo."""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="100%" height="auto" font-family="system-ui, -apple-system, '
        f'Segoe UI, Roboto, sans-serif">'
        f'<rect x="0" y="0" width="{width}" height="{height}" '
        f'fill="{COLOR_BG}" />{body}</svg>'
    )


def _empty(width: int, height: int, message: str = "sem dados") -> str:
    """Fallback SVG when there is nothing to draw."""
    label = _text(width / 2, height / 2, message, 12, COLOR_TEXT_DIM, "middle")
    return _svg(label, width, height)


def _format_date(when: datetime | date) -> str:
    """Short date label for the X axis."""
    if isinstance(when, datetime):
        return when.strftime("%d/%m/%Y")
    return when.strftime("%d/%m/%Y")


def _anchor(index: int, total: int) -> str:
    """Text anchor for a series index (start, middle or end)."""
    if index == 0:
        return "start"
    if index == total - 1:
        return "end"
    return "middle"


def _value_color(value: float) -> str:
    """Cor de um ponto conforme a faixa-alvo."""
    if value < 70:
        return COLOR_LOW
    if value > 180:
        return COLOR_HIGH
    return COLOR_ACCENT


# ---------------------------------------------------------------------------
# 1. Time series
# ---------------------------------------------------------------------------


def time_series_svg(
    readings: Sequence[Reading],
    trend: Trend | None = None,
    smooth: Sequence[tuple[datetime, float]] | None = None,
    width: int = WIDTH,
    height: int = HEIGHT,
) -> str:
    """Longitudinal glucose timeline with time-proportional x-axis.

    X-axis maps **calendar time** directly to pixels: gaps between readings
    appear as gaps in the scatter, honestly reflecting monitoring frequency.

    Optional overlays:

    * **smooth** — centred rolling-mean values (one ``(timestamp, value)`` pair
      per reading, same chronological order); drawn as a solid pink line.
    * **trend** — :class:`~analysis.Trend` from :func:`~analysis.linear_trend`;
      the fitted slope is projected across the full time span as a solid,
      bold white line and annotated inline.

    A small top-right legend is drawn whenever at least one overlay is active.
    """
    if not readings:
        return _empty(width, height)

    left, right = MARGIN_LEFT, width - MARGIN_RIGHT
    top, bottom = MARGIN_TOP, height - MARGIN_BOTTOM
    plot_w = right - left
    plot_h = bottom - top

    # y-axis ceiling: ignore out-of-range sentinel values (e.g. 601 mg/dL)
    # so the chart is not squished by a single overflow reading.
    normal = [float(r.value_mgdl) for r in readings if not r.out_of_range]
    y_ceiling = max(normal) if normal else max(float(r.value_mgdl) for r in readings)
    y_max = _nice_ceiling(y_ceiling * 1.08)

    # --- time-proportional x-axis -------------------------------------------
    t_first = readings[0].timestamp
    t_last = readings[-1].timestamp
    span_secs = (t_last - t_first).total_seconds()

    def tx(ts: datetime) -> float:
        """Map a timestamp to a pixel x-coordinate."""
        if span_secs <= 0:
            return (left + right) / 2.0
        return left + plot_w * (ts - t_first).total_seconds() / span_secs

    def sy(value: float) -> float:
        """Map a glucose value to a pixel y-coordinate, clamped to the plot."""
        clamped = max(0.0, min(float(y_max), float(value)))
        return bottom - plot_h * clamped / y_max

    body: list[str] = []

    # ---- background clinical bands -----------------------------------------
    bands = (
        (0.0,   54.0,  COLOR_VERY_LOW, 0.55),
        (54.0,  70.0,  COLOR_LOW,      0.35),
        (70.0,  180.0, COLOR_IN_RANGE, 0.22),
        (180.0, 250.0, COLOR_HIGH,     0.30),
        (250.0, float(y_max), COLOR_VERY_HIGH, 0.40),
    )
    for lo, hi, color, opacity in bands:
        if hi <= 0 or lo >= y_max:
            continue
        y1 = sy(min(hi, y_max))
        y2 = sy(max(lo, 0.0))
        body.append(_rect(left, y1, plot_w, max(y2 - y1, 0), color, opacity))

    # ---- horizontal grid + y labels ----------------------------------------
    tick = 0.0
    while tick <= y_max:
        y = sy(tick)
        body.append(_line(left, y, right, y, COLOR_GRID, 1))
        body.append(_text(left - 8, y + 4, f"{tick:.0f}", 10, COLOR_TEXT_DIM, "end"))
        tick += 50.0

    # ---- target-range dashed boundaries ------------------------------------
    body.append(_line(left, sy(70),  right, sy(70),  COLOR_IN_RANGE, 1, "4 3"))
    body.append(_line(left, sy(180), right, sy(180), COLOR_IN_RANGE, 1, "4 3"))

    # ---- coloured readout dots ---------------------------------------------
    for reading in readings:
        body.append(
            _circle(
                tx(reading.timestamp),
                sy(reading.value_mgdl),
                2.5,
                _value_color(float(reading.value_mgdl)),
                f'fill-opacity="0.85" stroke="{COLOR_BG}" stroke-width="0.6"',
            )
        )

    # ---- rolling-mean smooth line (secondary, sits behind trend line) ------
    # Requires exactly one smoothed value per reading (same length & order).
    has_smooth = bool(smooth and len(smooth) >= 2 and len(smooth) == len(readings))
    if has_smooth:
        assert smooth is not None
        smooth_points = [(tx(ts), sy(v)) for ts, v in smooth]
        smooth_path = _smoothed_polyline_path(smooth_points)
        body.append(
            f'<path d="{smooth_path}" fill="none" '
            f'stroke="{COLOR_ACCENT}" stroke-width="2.0" stroke-opacity="0.9" '
            'stroke-linejoin="round" stroke-linecap="round" />'
        )

    # ---- linear-regression trend line (primary direction overlay) ----------
    # A single solid bold line across the full time span. Even a clinically
    # small slope (< 0.1 mg/dL/day) must read as a visible direction; endpoint
    # circles and an inline arrow label achieve this without chart distortion.
    has_trend = (
        trend is not None
        and not math.isnan(trend.slope)
        and not math.isnan(trend.intercept)
        and span_secs > 0
    )
    if has_trend:
        assert trend is not None
        day_end = (t_last.date() - t_first.date()).days
        y_at_start = trend.intercept
        y_at_end   = trend.intercept + trend.slope * day_end

        x0 = tx(t_first)
        y0 = sy(y_at_start)
        x1 = tx(t_last)
        y1 = sy(y_at_end)

        # A solid line keeps both endpoints equally visible.
        body.append(_line(x0, y0, x1, y1, COLOR_TREND_LINE, 5.0))

        # filled circles at both termini anchor the eye to start vs. end height
        body.append(_circle(x0, y0, 4.5, COLOR_TREND_LINE))
        body.append(_circle(x1, y1, 4.5, COLOR_TREND_LINE))

        # bold inline annotation placed above the right terminus so it is
        # always inside the chart and never obscured by the x-axis
        if abs(trend.slope) < 0.05:
            arrow, word = "\u2192", "steady"
        elif trend.slope > 0:
            arrow, word = "\u2197", "rising"
        else:
            arrow, word = "\u2198", "falling"
        label = f"{arrow} {word}  {trend.slope:+.3f} mg/dL/day"
        label_y = max(top + 14, min(y1 - 10, bottom - 10))
        body.append(_text(x1, label_y, label, 11, COLOR_TREND_LINE, "end", "bold"))

    # ---- x-axis + calendar-aware date labels --------------------------------
    body.append(_line(left, bottom, right, bottom, COLOR_AXIS, 1))

    span_days = max(1, (t_last.date() - t_first.date()).days)
    if span_days > 300:
        step_days = 60
    elif span_days > 90:
        step_days = 30
    elif span_days > 30:
        step_days = 14
    elif span_days > 10:
        step_days = 7
    else:
        step_days = max(1, span_days // 4)

    cur = t_first.date()
    prev_label_x = left - 60.0  # start far left so the first label always fits
    while cur <= t_last.date():
        x = tx(datetime(cur.year, cur.month, cur.day))
        if x - prev_label_x >= 48:   # minimum pixel gap to avoid overlap
            if x < left + 36:
                anchor = "start"
            elif x > right - 36:
                anchor = "end"
            else:
                anchor = "middle"
            body.append(
                _text(x, bottom + 16, cur.strftime("%d %b"), 9, COLOR_TEXT_DIM, anchor)
            )
            prev_label_x = x
        cur += timedelta(days=step_days)

    # always show the last date if it doesn't collide with the previous label
    last_x = tx(t_last)
    if last_x - prev_label_x >= 32:
        body.append(
            _text(
                last_x, bottom + 16, t_last.strftime("%d %b"), 9, COLOR_TEXT_DIM, "end"
            )
        )

    body.append(_text(left, bottom + 32, "mg/dL", 9, COLOR_TEXT_DIM))

    # ---- top-right corner: rolling-mean swatch + reading count ------------
    # The trend direction is already annotated inline on the line itself;
    # only the rolling-mean needs a small colour swatch here.
    corner_y = top + 12
    if has_smooth:
        label_sm = "7-day mean"
        body.append(_text(right - 2, corner_y, label_sm, 9, COLOR_TEXT_DIM, "end"))
        sw_r = right - len(label_sm) * 5.5 - 8
        body.append(
            _line(sw_r - 16, corner_y - 3, sw_r - 2, corner_y - 3, COLOR_TREND, 2.0)
        )
        corner_y += 14
    body.append(
        _text(
            right - 2, corner_y, f"{len(readings)} readings", 9, COLOR_TEXT_DIM, "end"
        )
    )

    return _svg("".join(body), width, height)


# ---------------------------------------------------------------------------
# 2. Histograma
# ---------------------------------------------------------------------------


def histogram_svg(
    bins: Sequence[HistogramBin],
    width: int = WIDTH,
    height: int = HEIGHT,
) -> str:
    """Histogram of the value distribution."""
    if not bins:
        return _empty(width, height)

    left, right = MARGIN_LEFT, width - MARGIN_RIGHT
    top, bottom = MARGIN_TOP, height - MARGIN_BOTTOM
    plot_w = right - left
    plot_h = bottom - top

    max_count = max(b.count for b in bins) or 1
    bar_w = plot_w / len(bins)

    def sy(value: float) -> float:
        return bottom - plot_h * value / max_count

    body: list[str] = []

    body.append(_rect(left, sy(180), plot_w, bottom - sy(180), COLOR_IN_RANGE, 0.15))
    body.append(_line(left, sy(180), right, sy(180), COLOR_IN_RANGE, 1, "4 3"))
    body.append(_line(left, sy(70), right, sy(70), COLOR_IN_RANGE, 1, "4 3"))

    for index, bin_ in enumerate(bins):
        bar_h = plot_h * bin_.count / max_count
        x = left + index * bar_w
        color = COLOR_ACCENT
        if bin_.high <= 70:
            color = COLOR_LOW
        elif bin_.low >= 180:
            color = COLOR_HIGH
        body.append(_rect(x + 1, bottom - bar_h, bar_w - 2, bar_h, color, 0.9, 2))
        if bin_.count:
            body.append(
                _text(
                    x + bar_w / 2,
                    bottom - bar_h - 5,
                    str(bin_.count),
                    9,
                    COLOR_TEXT_DIM,
                    "middle",
                )
            )

    body.append(_line(left, bottom, right, bottom, COLOR_AXIS, 1))

    for index, bin_ in enumerate(bins):
        if index % 2 == 0 or len(bins) <= 8:
            body.append(
                _text(
                    left + index * bar_w + bar_w / 2,
                    bottom + 15,
                    f"{bin_.low:.0f}",
                    9,
                    COLOR_TEXT_DIM,
                    "middle",
                )
            )
    body.append(_text(right, bottom + 15, "mg/dL", 9, COLOR_TEXT_DIM, "end"))
    body.append(
        _text(left, bottom + 30, "faixa verde = alvo 70-180", 9, COLOR_TEXT_DIM)
    )

    return _svg("".join(body), width, height)


# ---------------------------------------------------------------------------
# 3. Boxplot por hora do dia
# ---------------------------------------------------------------------------


def boxplot_svg(
    profiles: Sequence[HourProfile],
    width: int = WIDTH,
    height: int = HEIGHT,
) -> str:
    """Boxplot das leituras por hora do dia."""
    if not profiles:
        return _empty(width, height)

    left, right = MARGIN_LEFT, width - MARGIN_RIGHT
    top, bottom = MARGIN_TOP, height - MARGIN_BOTTOM
    plot_w = right - left
    plot_h = bottom - top

    y_max = _nice_ceiling(max(p.max for p in profiles) * 1.05)
    slot = plot_w / 24.0
    box_w = min(slot * 0.6, 22.0)

    def sy(value: float) -> float:
        return bottom - plot_h * value / y_max

    body: list[str] = []

    body.append(_rect(left, sy(180), plot_w, bottom - sy(180), COLOR_IN_RANGE, 0.15))
    body.append(_rect(left, sy(70), plot_w, sy(70) - sy(180), COLOR_LOW, 0.10))
    body.append(_line(left, sy(70), right, sy(70), COLOR_IN_RANGE, 1, "4 3"))
    body.append(_line(left, sy(180), right, sy(180), COLOR_IN_RANGE, 1, "4 3"))

    for index, profile in enumerate(profiles):
        hour = profile.slot if profile.slot is not None else index
        cx = left + slot * (hour + 0.5)
        body.append(_line(cx, sy(profile.min), cx, sy(profile.max), COLOR_AXIS, 1))
        body.append(
            _line(
                cx - box_w / 2,
                sy(profile.q1),
                cx + box_w / 2,
                sy(profile.q1),
                COLOR_ACCENT,
                1,
            )
        )
        body.append(
            _line(
                cx - box_w / 2,
                sy(profile.q3),
                cx + box_w / 2,
                sy(profile.q3),
                COLOR_ACCENT,
                1,
            )
        )
        body.append(
            _rect(
                cx - box_w / 2,
                sy(profile.q3),
                box_w,
                sy(profile.q1) - sy(profile.q3),
                COLOR_ACCENT,
                0.28,
                2,
                f'stroke="{COLOR_ACCENT}" stroke-width="1.2"',
            )
        )
        body.append(
            _circle(cx, sy(profile.median), 2.6, "#ffffff", f'stroke="{COLOR_ACCENT}"')
        )

    for hour in range(0, 24, 3):
        cx = left + slot * (hour + 0.5)
        body.append(_text(cx, bottom + 15, f"{hour:02d}h", 9, COLOR_TEXT_DIM, "middle"))

    body.append(_line(left, bottom, right, bottom, COLOR_AXIS, 1))
    body.append(_text(left, bottom + 31, "hora do dia", 9, COLOR_TEXT_DIM))
    body.append(_text(left - 8, top + 4, "mg/dL", 9, COLOR_TEXT_DIM, "end"))

    return _svg("".join(body), width, height)


# ---------------------------------------------------------------------------
# 4. Daily mean + trend
# ---------------------------------------------------------------------------


def daily_trend_svg(
    points: Sequence[DailyPoint],
    trend: Trend,
    width: int = WIDTH,
    height: int = HEIGHT,
) -> str:
    """Daily mean readings with the linear trend line."""
    if not points:
        return _empty(width, height)

    left, right = MARGIN_LEFT, width - MARGIN_RIGHT
    top, bottom = MARGIN_TOP, height - MARGIN_BOTTOM
    plot_w = right - left
    plot_h = bottom - top

    values = [p.mean for p in points]
    values += [p.min for p in points]
    values += [p.max for p in points]
    y_max = _nice_ceiling(max(values) * 1.08)
    y_min = max(0.0, math.floor(min(values) / 50.0) * 50 - 20)
    total = len(points)

    def sx(index: int) -> float:
        if total == 1:
            return (left + right) / 2
        return left + plot_w * index / (total - 1)

    def sy(value: float) -> float:
        return bottom - plot_h * (value - y_min) / (y_max - y_min)

    body: list[str] = []

    body.append(_rect(left, sy(180), plot_w, bottom - sy(180), COLOR_IN_RANGE, 0.15))
    body.append(_line(left, sy(70), right, sy(70), COLOR_IN_RANGE, 1, "4 3"))
    body.append(_line(left, sy(180), right, sy(180), COLOR_IN_RANGE, 1, "4 3"))

    value = y_min
    while value <= y_max:
        y = sy(value)
        body.append(_line(left, y, right, y, COLOR_GRID, 1))
        body.append(_text(left - 8, y + 4, f"{value:.0f}", 10, COLOR_TEXT_DIM, "end"))
        value += 50.0

    if not math.isnan(trend.slope) and not math.isnan(trend.intercept):
        y1 = trend.intercept
        y2 = trend.intercept + trend.slope * (total - 1)
        body.append(
            _line(sx(0), sy(y1), sx(total - 1), sy(y2), COLOR_TREND_LINE, 5.0)
        )
        label = f"trend {trend.slope:+.3f} mg/dL/day (r²={trend.r_squared:.2f})"
        body.append(_text(right, top + 12, label, 10, COLOR_TREND, "end"))

    for index, point in enumerate(points):
        body.append(
            _line(sx(index), sy(point.min), sx(index), sy(point.max), COLOR_GRID, 1)
        )
        body.append(_circle(sx(index), sy(point.mean), 2.4, COLOR_ACCENT))

    body.append(_line(left, bottom, right, bottom, COLOR_AXIS, 1))
    for index in (0, total // 2, total - 1):
        body.append(
            _text(
                sx(index),
                bottom + 16,
                _format_date(points[index].day),
                9,
                COLOR_TEXT_DIM,
                _anchor(index, total),
            )
        )

    return _svg("".join(body), width, height)


# ---------------------------------------------------------------------------
# 5. Rosca do Tempo em Faixa
# ---------------------------------------------------------------------------


def tir_donut_svg(
    tir: TimeInRange,
    width: int = 340,
    height: int = 340,
) -> str:
    """Donut chart showing the Time-in-Range distribution."""
    center_x = width / 2
    center_y = height / 2 - 12
    radius = 92.0
    thickness = 30.0
    circumference = 2 * math.pi * radius

    body: list[str] = []

    if not tir.total:
        body.append(
            _text(center_x, center_y, "sem dados", 12, COLOR_TEXT_DIM, "middle")
        )
        return _svg("".join(body), width, height)

    offset = 0.0
    for key in BAND_ORDER:
        count = tir.count(key)
        if not count:
            continue
        length = circumference * count / tir.total
        body.append(
            f'<circle cx="{center_x:.1f}" cy="{center_y:.1f}" r="{radius:.1f}" '
            f'fill="none" stroke="{BAND_COLORS[key]}" stroke-width="{thickness:.1f}" '
            f'stroke-dasharray="{length:.2f} {circumference - length:.2f}" '
            f'stroke-dashoffset="{-offset:.2f}" '
            f'transform="rotate(-90 {center_x:.1f} {center_y:.1f})" />'
        )
        offset += length

    body.append(
        _text(
            center_x,
            center_y - 4,
            f"{tir.in_range_pct:.0f}%",
            30,
            COLOR_TEXT,
            "middle",
            "bold",
        )
    )
    body.append(
        _text(center_x, center_y + 18, "em faixa", 12, COLOR_TEXT_DIM, "middle")
    )
    body.append(
        _text(
            center_x,
            center_y + 38,
            f"({tir.total} leituras)",
            10,
            COLOR_TEXT_DIM,
            "middle",
        )
    )

    for index, key in enumerate(BAND_ORDER):
        y = height - 92 + index * 16
        body.append(_rect(width / 2 - 84, y - 8, 10, 10, BAND_COLORS[key], 1, 2))
        body.append(_text(width / 2 - 68, y + 1, BAND_LABELS[key], 10, COLOR_TEXT))
        body.append(
            _text(
                width / 2 + 84,
                y + 1,
                f"{tir.percentage(key):.1f}%",
                10,
                COLOR_TEXT_DIM,
                "end",
            )
        )

    return _svg("".join(body), width, height)


# ---------------------------------------------------------------------------
# 6. Mapa de calor hora × dia da semana
# ---------------------------------------------------------------------------


def heatmap_svg(
    readings: Sequence[Reading],
    width: int = WIDTH,
    height: int = 300,
) -> str:
    """Heat map: hour of day × weekday, colour = mean mg/dL."""
    if not readings:
        return _empty(width, height)

    left, top = 74.0, 24.0
    cell_w = (width - left - 16) / 24.0
    cell_h = (height - top - 34) / 7.0

    buckets: dict[tuple[int, int], list[float]] = {}
    for reading in readings:
        key = (reading.timestamp.weekday(), reading.timestamp.hour)
        buckets.setdefault(key, []).append(float(reading.value_mgdl))

    body: list[str] = []

    for weekday in range(7):
        for hour in range(24):
            values = buckets.get((weekday, hour))
            x = left + hour * cell_w
            y = top + weekday * cell_h
            if not values:
                body.append(_rect(x, y, cell_w - 1, cell_h - 1, COLOR_PANEL, 1, 2))
                continue
            mean = sum(values) / len(values)
            body.append(
                _rect(
                    x,
                    y,
                    cell_w - 1,
                    cell_h - 1,
                    _heat_color(mean),
                    0.9,
                    2,
                    f'stroke="{COLOR_BG}" stroke-width="0.5"',
                )
            )

    for weekday, name in enumerate(WEEKDAY_NAMES):
        body.append(
            _text(
                left - 8,
                top + weekday * cell_h + cell_h / 2 + 3,
                name[:3],
                9,
                COLOR_TEXT_DIM,
                "end",
            )
        )

    for hour in range(0, 24, 3):
        body.append(
            _text(
                left + hour * cell_w + cell_w / 2,
                top - 8,
                f"{hour:02d}",
                9,
                COLOR_TEXT_DIM,
                "middle",
            )
        )

    body.append(_text(left, height - 12, "hora do dia", 9, COLOR_TEXT_DIM))
    body.append(
        _text(width - 16, height - 12, "colour = mean mg/dL", 9, COLOR_TEXT_DIM, "end")
    )

    return _svg("".join(body), width, height)


def _heat_color(mean: float) -> str:
    """Heat-map cell colour based on the mean glucose band."""
    if mean < 54:
        return COLOR_VERY_LOW
    if mean < 70:
        return COLOR_LOW
    if mean <= 180:
        factor = min(abs(mean - 100) / 60.0, 1.0)
        base = (63, 166, 106)
        faded = (46, 96, 74)
        rgb = tuple(
            int(faded[i] + (base[i] - faded[i]) * (1 - factor)) for i in range(3)
        )
        return "#{:02x}{:02x}{:02x}".format(*rgb)
    if mean <= 250:
        return COLOR_HIGH
    return COLOR_VERY_HIGH


# ---------------------------------------------------------------------------
# 7. Reading time distribution (strip plot)
# ---------------------------------------------------------------------------


def day_strip_svg(
    readings: Sequence[Reading],
    width: int = WIDTH,
    height: int = 260,
) -> str:
    """Cada leitura como um ponto, espalhado pela hora do dia (0-24 h)."""
    if not readings:
        return _empty(width, height)

    left, right = MARGIN_LEFT, width - MARGIN_RIGHT
    top, bottom = MARGIN_TOP, height - 52
    plot_w = right - left
    plot_h = bottom - top

    y_max = _nice_ceiling(max(float(r.value_mgdl) for r in readings) * 1.05)

    def sy(value: float) -> float:
        return bottom - plot_h * value / y_max

    body: list[str] = []

    body.append(_rect(left, sy(180), plot_w, bottom - sy(180), COLOR_IN_RANGE, 0.15))
    body.append(_line(left, sy(70), right, sy(70), COLOR_IN_RANGE, 1, "4 3"))
    body.append(_line(left, sy(180), right, sy(180), COLOR_IN_RANGE, 1, "4 3"))

    value = 0.0
    while value <= y_max:
        y = sy(value)
        body.append(_line(left, y, right, y, COLOR_GRID, 1))
        body.append(_text(left - 8, y + 4, f"{value:.0f}", 10, COLOR_TEXT_DIM, "end"))
        value += 50.0

    for reading in readings:
        hour = reading.timestamp.hour + reading.timestamp.minute / 60.0
        x = left + plot_w * hour / 24.0
        body.append(
            _circle(
                x,
                sy(reading.value_mgdl),
                3.0,
                _value_color(float(reading.value_mgdl)),
                f'fill-opacity="0.65" stroke="{COLOR_BG}" stroke-width="0.5"',
            )
        )

    body.append(_line(left, bottom, right, bottom, COLOR_AXIS, 1))
    for hour in range(0, 25, 3):
        x = left + plot_w * hour / 24.0
        body.append(
            _text(
                x,
                bottom + 16,
                f"{hour:02d}h",
                9,
                COLOR_TEXT_DIM,
                "start" if hour == 0 else "end" if hour == 24 else "middle",
            )
        )
    body.append(_text(left, bottom + 32, "mg/dL", 9, COLOR_TEXT_DIM))

    return _svg("".join(body), width, height)


# ---------------------------------------------------------------------------
# 8. Metric cards
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StatCard:
    """A single metric card for the report."""

    label: str
    value: str
    detail: str = ""
    accent: str = COLOR_ACCENT


def stat_cards(analysis: Analysis) -> list[StatCard]:
    """Build the main metric cards."""
    descriptive = analysis.descriptive
    indicators = analysis.indicators
    tir = analysis.tir
    return [
        StatCard(
            "Leituras",
            f"{descriptive.n}",
            f"across {analysis.monitoring.days_with_data} day(s) with readings",
        ),
        StatCard(
            "Mean",
            f"{descriptive.mean:.0f} mg/dL",
            f"{descriptive.mean_mmol:.1f} mmol/L · mediana {descriptive.median:.0f}",
        ),
        StatCard(
            "GMI",
            f"{indicators.gmi:.1f}%",
            f"eA1c (ADAG) {indicators.ea1c_adag:.1f}%",
            COLOR_IN_RANGE if indicators.gmi < 7 else COLOR_HIGH,
        ),
        StatCard(
            "Tempo em faixa",
            f"{tir.in_range_pct:.0f}%",
            f"70-180 mg/dL · abaixo {tir.below_range_pct:.1f}%",
            COLOR_IN_RANGE if tir.in_range_pct > 70 else COLOR_HIGH,
        ),
        StatCard(
            "Variabilidade (CV)",
            f"{descriptive.cv:.1f}%",
            "below 36% = stable",
            COLOR_HIGH if descriptive.cv_high else COLOR_IN_RANGE,
        ),
        StatCard(
            "Amplitude",
            f"{descriptive.min:.0f}–{descriptive.max:.0f}",
            f"IQR {descriptive.iqr:.0f} mg/dL",
        ),
    ]

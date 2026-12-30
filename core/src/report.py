"""Self-contained HTML report.

Generates **a single ``.html`` file** with all charts embedded as inline SVG,
no JavaScript, no external CSS, no external images. Opens offline in any
browser and can be sent by email.

The same module also builds the plain-text summary for the terminal (``show``).
"""

from __future__ import annotations

import html
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Final

from .analysis import (
    Analysis,
    Reading,
    TimeInRange,
)
from .charts import (
    BAND_COLORS,
    BAND_LABELS,
    BAND_ORDER,
    boxplot_svg,
    daily_trend_svg,
    day_strip_svg,
    heatmap_svg,
    histogram_svg,
    stat_cards,
    time_series_svg,
    tir_donut_svg,
)

#: Clinical disclaimer shown at the top and bottom of the report.
DISCLAIMER: Final = (
    "This report is informational and <strong>does not replace</strong> medical "
    "advice. Data comes from a <strong>glucometer (SMBG)</strong>, not a "
    "continuous sensor (CGM): Time in Range, GMI and variability are "
    "<strong>approximations</strong> and underestimate real variability."
)

#: References used in the formulas and targets.
REFERENCES: Final = (
    ("GMI", "Bergenstal et al., Diabetes Care 2018;41(11):2275-2280"),
    ("eA1c (ADAG)", "Nathan et al., Diabetes Care 2008;31(8):1571-1580"),
    ("Time in Range", "Battelino et al., Diabetes Care 2019;42(8):1593-1603"),
    ("Variabilidade (CV)", "Danne et al., Diabetes Care 2017;40(6):1591-1603"),
    ("Clinical targets", "ADA, Standards of Care in Diabetes-2026"),
)

CSS: Final = """
:root {
  --bg: #0b1117;
  --panel: #16212c;
  --panel-2: #1c2836;
  --border: #24323f;
  --text: #c8d3dc;
  --dim: #8b9aa7;
  --accent: #4da3ff;
  --green: #3fa66a;
  --amber: #e0a33a;
  --red: #d4544a;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  padding: 0 0 60px;
  background: var(--bg);
  color: var(--text);
  font: 15px/1.55 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
}
.wrap { max-width: 980px; margin: 0 auto; padding: 0 18px; }
header { padding: 34px 0 10px; }
h1 { font-size: 26px; margin: 0 0 6px; letter-spacing: -0.3px; }
h2 {
  font-size: 16px;
  margin: 34px 0 12px;
  padding-bottom: 7px;
  border-bottom: 1px solid var(--border);
  text-transform: uppercase;
  letter-spacing: 1.2px;
  color: var(--dim);
}
h3 { font-size: 14px; margin: 0 0 8px; color: var(--text); }
.sub { color: var(--dim); font-size: 13px; margin: 0; }
.panel {
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 16px 18px;
  margin: 12px 0;
}
.cards { display: flex; flex-wrap: wrap; gap: 12px; margin: 16px 0 4px; }
.card {
  flex: 1 1 160px;
  background: var(--panel);
  border: 1px solid var(--border);
  border-left: 3px solid var(--accent);
  border-radius: 8px;
  padding: 12px 14px;
}
.card .label {
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.8px;
  color: var(--dim);
}
.card .value { font-size: 22px; font-weight: 600; margin: 3px 0 2px; }
.card .detail { font-size: 12px; color: var(--dim); }
.alert {
  background: rgba(212, 84, 74, 0.12);
  border: 1px solid rgba(212, 84, 74, 0.45);
  border-radius: 8px;
  padding: 11px 14px;
  margin: 8px 0;
  font-size: 14px;
}
.note {
  background: rgba(77, 163, 255, 0.10);
  border: 1px solid rgba(77, 163, 255, 0.35);
  border-radius: 8px;
  padding: 11px 14px;
  font-size: 13px;
  color: var(--dim);
}
.ok { border-color: rgba(63, 166, 106, 0.5); background: rgba(63, 166, 106, 0.12); }
.note.warn {
  background: rgba(224, 163, 58, 0.10);
  border-color: rgba(224, 163, 58, 0.45);
  color: var(--text);
}
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { padding: 6px 8px; text-align: right; border-bottom: 1px solid var(--border); }
th:first-child, td:first-child { text-align: left; }
th { color: var(--dim); font-weight: 600; font-size: 11px; text-transform: uppercase; }
tbody tr:hover { background: var(--panel-2); }
.swatch {
  display: inline-block; width: 9px; height: 9px; border-radius: 2px;
  margin-right: 6px; vertical-align: baseline;
}
.chart { margin: 6px 0 2px; }
.chart svg { display: block; border-radius: 8px; }
.grid-2 { display: flex; flex-wrap: wrap; gap: 14px; }
.grid-2 > * { flex: 1 1 420px; }
details { margin-top: 10px; }
summary { cursor: pointer; color: var(--dim); font-size: 13px; }
footer { margin-top: 40px; color: var(--dim); font-size: 12px; }
ul.refs { padding-left: 18px; }
ul.refs li { margin: 3px 0; }
code {
  background: var(--panel-2); padding: 1px 5px; border-radius: 4px;
  font-size: 12px;
}
"""


# ---------------------------------------------------------------------------
# Blocos de HTML
# ---------------------------------------------------------------------------


def _esc(text: object) -> str:
    """Escape text for HTML."""
    return html.escape(str(text))


def _card_block(analysis: Analysis) -> str:
    """Main metric cards."""
    parts = ['<div class="cards">']
    for card in stat_cards(analysis):
        parts.append(
            f'<div class="card" style="border-left-color:{card.accent}">'
            f'<div class="label">{_esc(card.label)}</div>'
            f'<div class="value">{_esc(card.value)}</div>'
            f'<div class="detail">{_esc(card.detail)}</div>'
            "</div>"
        )
    parts.append("</div>")
    return "".join(parts)


def _alerts_block(analysis: Analysis) -> str:
    """Highlighted clinical alerts."""
    alerts = analysis.alerts
    if not alerts:
        return (
            '<div class="alert ok">No automatic alerts: no severe hypoglycaemia, '
            "variability within target and TIR above 70%.</div>"
        )
    return "".join(f'<div class="alert">{_esc(message)}</div>' for message in alerts)


def _tir_table(tir: TimeInRange) -> str:
    """Time-in-Range distribution table."""
    rows = []
    for key in BAND_ORDER:
        rows.append(
            "<tr>"
            f'<td><span class="swatch" style="background:{BAND_COLORS[key]}"></span>'
            f"{_esc(BAND_LABELS[key])}</td>"
            f"<td>{tir.count(key)}</td>"
            f"<td>{tir.percentage(key):.1f}%</td>"
            "</tr>"
        )
    return (
        '<div class="panel"><h3>Time in Range (70-180 mg/dL)</h3>'
        "<table><thead><tr><th>Band</th><th>Readings</th><th>%</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )


def _profile_table(title: str, profiles: Sequence, key_header: str) -> str:
    """Generic profile table (by hour or by weekday)."""
    rows = []
    for profile in profiles:
        rows.append(
            "<tr>"
            f"<td>{_esc(profile.label)}</td>"
            f"<td>{profile.count}</td>"
            f"<td>{profile.mean:.0f}</td>"
            f"<td>{profile.median:.0f}</td>"
            f"<td>{profile.min:.0f}</td>"
            f"<td>{profile.max:.0f}</td>"
            "</tr>"
        )
    return (
        f'<div class="panel"><h3>{_esc(title)}</h3>'
        f"<table><thead><tr><th>{_esc(key_header)}</th><th>n</th><th>Mean</th>"
        "<th>Median</th><th>Min</th><th>Max</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )


def _hypo_table(analysis: Analysis) -> str:
    """Hypoglycaemia events table."""
    events = [r for r in analysis.dataset.readings if r.value_mgdl < 70]
    if not events:
        return (
            '<div class="panel"><h3>Hypoglycaemia events</h3>'
            "<p class=\"sub\">No readings below 70 mg/dL.</p></div>"
        )
    rows = []
    for reading in events:
        flag = ""
        if reading.out_of_range:
            flag = f' <span class="sub">({_esc(reading.out_of_range)})</span>'
        rows.append(
            "<tr>"
            f"<td>{reading.timestamp.strftime('%Y-%m-%d %H:%M')}</td>"
            f"<td>{reading.value_mgdl}</td>"
            f"<td>{reading.value_mmol:.1f}</td>"
            f"<td>{flag}</td>"
            "</tr>"
        )
    return (
        '<div class="panel"><h3>Eventos de hipoglicemia (&lt; 70 mg/dL)</h3>'
        "<table><thead><tr><th>Timestamp</th><th>mg/dL</th><th>mmol/L</th>"
        f"<th>Note</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    )


def _readings_table(readings: Sequence[Reading]) -> str:
    """Full readings table (collapsed by default)."""
    rows = []
    for reading in reversed(readings):
        rows.append(
            "<tr>"
            f"<td>{reading.timestamp.strftime('%Y-%m-%d %H:%M')}</td>"
            f"<td>{reading.value_mgdl}</td>"
            f"<td>{reading.value_mmol:.1f}</td>"
            "</tr>"
        )
    return (
        "<details><summary>Show all "
        f"{len(readings)} readings</summary>"
        '<div class="panel"><table><thead><tr><th>Timestamp</th><th>mg/dL</th>'
        f"<th>mmol/L</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
        "</details>"
    )


def _device_block(analysis: Analysis) -> str:
    """Meter and period metadata line."""
    device = analysis.dataset.device or {}
    first, last = analysis.dataset.period
    period = "no readings"
    if first and last:
        period = f"{first.strftime('%Y-%m-%d')} → {last.strftime('%Y-%m-%d')}"
    parts = [f"<p class=\"sub\">Period: <strong>{_esc(period)}</strong>"]
    for label, key in (
        ("Meter", "model"),
        ("Serial", "serial"),
        ("Firmware", "fw_revision"),
        ("Device clock", "device_time"),
    ):
        value = device.get(key)
        if value:
            parts.append(f" · {_esc(label)}: <strong>{_esc(value)}</strong>")
    parts.append("</p>")
    return "".join(parts)


def _clock_note(analysis: Analysis) -> str:
    """Warning when the meter's internal clock is clearly wrong.

    The Active stores timestamps from its own clock, which may be reset
    (battery removed) or simply wrong. In such cases absolute timestamps
    are suspect — but this does **not** invalidate the intervals between
    readings, the rates, or the glucose values.
    """
    device_time = (analysis.dataset.device or {}).get("device_time")
    if not device_time or analysis.dataset.read_at is None:
        return ""
    try:
        device_when = datetime.fromisoformat(device_time)
    except ValueError:
        return ""
    drift = abs((analysis.dataset.read_at - device_when).total_seconds())
    if drift < 86400:
        return ""
    days = int(drift // 86400)
    return (
        '<div class="note warn">'
        "<strong>Meter clock out of sync.</strong> "
        f"The meter reports {device_time}, but the sync was performed at "
        f"{analysis.dataset.read_at.strftime('%Y-%m-%d %H:%M')} "
        f"({days} day(s) apart). Absolute timestamps come from the meter's "
        "internal clock and should be treated as approximate; "
        "the <em>intervals</em>, rates of change and mg/dL values "
        "do not depend on clock accuracy."
        "</div>"
    )


# ---------------------------------------------------------------------------
# Full report
# ---------------------------------------------------------------------------


def render_html(analysis: Analysis, title: str = "Glucose Report") -> str:
    """Build the complete self-contained HTML report."""
    readings = analysis.dataset.readings
    descriptive = analysis.descriptive
    indicators = analysis.indicators
    monitoring = analysis.monitoring
    trend = analysis.trend
    tir = analysis.tir

    charts = {
        "serie": time_series_svg(readings, trend=trend, smooth=analysis.smooth),
        "tir": tir_donut_svg(tir),
        "histograma": histogram_svg(analysis.histogram),
        "horas": boxplot_svg(analysis.hourly),
        "faixa": day_strip_svg(readings),
        "tendencia": daily_trend_svg(analysis.daily, trend),
        "mapa": heatmap_svg(readings),
    }

    ref_items = [
        f"<li><strong>{_esc(name)}</strong> — {_esc(ref)}</li>"
        for name, ref in REFERENCES
    ]

    generated = datetime.now().strftime("%Y-%m-%d %H:%M")
    period = ""
    if analysis.dataset.period[0] and analysis.dataset.period[1]:
        period = (
            f"{analysis.dataset.period[0].strftime('%Y-%m-%d')} to "
            f"{analysis.dataset.period[1].strftime('%Y-%m-%d')}"
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{_esc(title)}</title>
<style>{CSS}</style>
</head>
<body>
<div class="wrap">

<header>
  <h1>{_esc(title)}</h1>
  { _device_block(analysis) }
  <p class="sub">Generated on {generated}</p>
</header>

<div class="note">{DISCLAIMER}</div>
{_clock_note(analysis)}

<h2>Summary</h2>
{_card_block(analysis)}

<h2>Alerts</h2>
{_alerts_block(analysis)}

<h2>Time in Range</h2>
<div class="grid-2">
  <div class="panel chart">{charts["tir"]}</div>
  <div>{_tir_table(tir)}</div>
</div>
<p class="sub">
  Reference target (T1D): &gt; 70% in range, &lt; 4% below 70 mg/dL,
  &lt; 1% below 54 mg/dL, &lt; 25% above 180 mg/dL.
  {'Met' if analysis.tir_meets_target else 'Not met'} in this dataset.
</p>

<h2>Value Distribution</h2>
<div class="panel chart">{charts["histograma"]}</div>

<h2>Glucose Over Time</h2>
<div class="panel chart">{charts["serie"]}</div>

<h2>Daily Mean & Trend</h2>
<div class="panel chart">{charts["tendencia"]}</div>
<p class="sub">
  Slope: <strong>{trend.slope:+.4f} mg/dL/day</strong>
  ({trend.slope_per_month:+.2f} mg/dL/month) · r² = {trend.r_squared:.3f} ·
  {trend.days} day(s) with readings. Correlation is
  {'moderate or strong' if trend.significant else 'weak (normal variation)'}.
</p>

<h2>Hourly Profile</h2>
<div class="panel chart">{charts["horas"]}</div>

<h2>Reading Time Distribution</h2>
<div class="panel chart">{charts["faixa"]}</div>

<h2>Heat Map (hour × weekday)</h2>
<div class="panel chart">{charts["mapa"]}</div>

<h2>Tables</h2>
{_profile_table("By hour of day", analysis.hourly, "Hour")}
{_profile_table("By weekday", analysis.weekday, "Day")}
{_hypo_table(analysis)}

<h2>Monitoring</h2>
<div class="panel">
  <table>
    <tbody>
      <tr><td>Median interval between readings</td>
          <td>{monitoring.median_interval_hours:.1f} h</td></tr>
      <tr><td>Readings per day (days with data)</td>
          <td>{monitoring.measurements_per_day:.1f}</td></tr>
      <tr><td>Days with readings</td>
          <td>{monitoring.days_with_data} de {monitoring.total_span_days}</td></tr>
      <tr><td>Period coverage</td>
          <td>{monitoring.coverage_pct:.1f}%</td></tr>
      <tr><td>Standard deviation</td>
          <td>{descriptive.sd:.1f} mg/dL</td></tr>
      <tr><td>Coefficient of variation</td>
          <td>{descriptive.cv:.1f}%</td></tr>
      <tr><td>Quartis (Q1 / Q3)</td>
          <td>{descriptive.q1:.0f} / {descriptive.q3:.0f} mg/dL</td></tr>
      <tr><td>GMI / eA1c (ADAG)</td>
          <td>{indicators.gmi:.1f}% / {indicators.ea1c_adag:.1f}%</td></tr>
      <tr><td>Mean / median</td>
          <td>{descriptive.mean:.0f} / {descriptive.median:.0f} mg/dL</td></tr>
    </tbody>
  </table>
</div>

{_readings_table(readings)}

<h2>References</h2>
<div class="panel">
  <ul class="refs">
    {"".join(ref_items)}
  </ul>
</div>

<footer>
  <p>{DISCLAIMER}</p>
  <p>
    Generated by <code>accuchek</code> — direct USB read from the Roche
    Accu-Chek meter (ISO/IEEE 11073-20601 / PHDC).
    {'Period: ' + _esc(period) if period else ''}
  </p>
</footer>

</div>
</body>
</html>
"""


def write_report(
    analysis: Analysis,
    path: str | Path,
    title: str = "Glucose Report",
) -> Path:
    """Write the HTML report to ``path`` and return the path."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_html(analysis, title), encoding="utf-8")
    return target


# ---------------------------------------------------------------------------
# Terminal summary
# ---------------------------------------------------------------------------


def terminal_summary(analysis: Analysis) -> str:
    """Plain-text summary for the terminal (``show``)."""
    descriptive = analysis.descriptive
    indicators = analysis.indicators
    monitoring = analysis.monitoring
    trend = analysis.trend
    tir = analysis.tir
    meals = analysis.meals
    dawn = analysis.dawn

    lines: list[str] = []
    add = lines.append

    add("=" * 62)
    add("  GLUCOSE REPORT — Roche Accu-Chek")
    add("=" * 62)

    first, last = analysis.dataset.period
    if first and last:
        add(
            f"  Period    : {first.strftime('%Y-%m-%d')} → "
            f"{last.strftime('%Y-%m-%d')}  ({descriptive.n} readings)"
        )
    device = analysis.dataset.device or {}
    if device.get("model"):
        add(
            f"  Meter     : {device.get('model')}"
            + (f"  serial {device['serial']}" if device.get("serial") else "")
        )
    add("")

    add("  STATISTICS")
    add(
        f"    mean   {descriptive.mean:7.1f} mg/dL  "
        f"({descriptive.mean_mmol:.1f} mmol/L)"
    )
    add(f"    median {descriptive.median:7.1f} mg/dL")
    add(f"    SD     {descriptive.sd:7.1f} mg/dL   CV {descriptive.cv:.1f}%")
    add(
        f"    Q1/Q3  {descriptive.q1:.0f} / {descriptive.q3:.0f} mg/dL"
        f"   IQR {descriptive.iqr:.0f}"
    )
    add(
        f"    min/max {descriptive.min:.0f} / {descriptive.max:.0f} mg/dL"
        f"   range {descriptive.amplitude:.0f}"
    )
    add(f"    GMI {indicators.gmi:.2f}%   eA1c (ADAG) {indicators.ea1c_adag:.2f}%")
    add("")

    add("  TIME IN RANGE (70-180 mg/dL)")
    for key in BAND_ORDER:
        add(
            f"    {BAND_LABELS[key]:<12} {tir.count(key):>4}  "
            f"{tir.percentage(key):>5.1f}%"
        )
    add(
        f"    target (> 70% in range): "
        f"{'MET' if analysis.tir_meets_target else 'not met'}"
    )
    add("")

    add("  HYPOGLYCAEMIA")
    add(
        f"    < 70 mg/dL: {analysis.hypoglycemia.below_70} "
        f"({analysis.hypoglycemia.below_70_pct:.1f}%)"
    )
    add(
        f"    < 54 mg/dL: {analysis.hypoglycemia.below_54} "
        f"({analysis.hypoglycemia.below_54_pct:.1f}%)"
    )
    add(f"    longest consecutive run: {analysis.hypoglycemia.longest_run}")
    add("")

    add("  MONITORING")
    add(f"    median interval        {monitoring.median_interval_hours:.1f} h")
    add(f"    readings per day       {monitoring.measurements_per_day:.1f}")
    add(
        f"    period coverage        {monitoring.days_with_data}/"
        f"{monitoring.total_span_days} days"
        f" ({monitoring.coverage_pct:.1f}%)"
    )
    add("")

    add("  CONTEXT (approximate, no meal markers)")
    if meals.fasting_mean is not None:
        add(
            f"    fasting (1st of day, <10h) {meals.fasting_mean:7.1f} mg/dL"
            f"  (n={len(meals.fasting)})"
        )
    if meals.postprandial_mean is not None:
        add(
            f"    postprandial (+1.5 to +3h) {meals.postprandial_mean:7.1f} mg/dL"
            f"  (n={len(meals.postprandial)})"
        )
    add(f"    other readings           {len(meals.other)}")  # noqa: E501
    if dawn.first_half_mean == dawn.first_half_mean:  # not NaN
        add(
            f"    madrugada (0-6h) 1ª metade {dawn.first_half_mean:.1f} → "
            f"2ª metade {dawn.second_half_mean:.1f} mg/dL "
            f"(Δ {dawn.difference:+.1f})"
        )
    add("")

    add("  TREND")
    add(
        f"    {trend.slope:+.4f} mg/dL/day ({trend.slope_per_month:+.2f} mg/dL/month)"
        f"   r² = {trend.r_squared:.3f}   ({trend.days} days)"
    )
    add("")

    if analysis.alerts:
        add("  ALERTS")
        for message in analysis.alerts:
            add(f"    ! {message}")
        add("")

    add("-" * 62)
    add("  Note: glucometer (SMBG) data, not CGM. TIR, GMI and")
    add("  variability are approximations. Not a diagnosis.")
    add("-" * 62)

    return "\n".join(lines)

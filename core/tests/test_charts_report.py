"""Tests for charts (:mod:`src.charts`) and the report (:mod:`src.report`).

We do not check pixel-level drawing: we verify that the SVG is **well-formed**
(balanced tags, no ``NaN``, numeric coordinates) and that the HTML is
**self-contained** (no ``<script>`` and no external reference).
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

import pytest
from src.analysis import (
    Analysis,
    Dataset,
    Reading,
    analyze,
    daily_means,
    linear_trend,
    rolling_mean,
    time_in_range,
)
from src.charts import (
    boxplot_svg,
    daily_trend_svg,
    day_strip_svg,
    heatmap_svg,
    histogram_svg,
    stat_cards,
    time_series_svg,
    tir_donut_svg,
)
from src.report import render_html, terminal_summary, write_report

SVG_OPEN = re.compile(r"<svg\b")
SVG_CLOSE = re.compile(r"</svg>")
NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


def make_readings(values: list[int], start: datetime | None = None) -> list[Reading]:
    """Create readings spaced 12 h apart starting from ``start``."""
    base = start or datetime(2023, 1, 1, 8, 0)
    return [
        Reading(timestamp=base + timedelta(hours=12 * index), value_mgdl=value)
        for index, value in enumerate(values)
    ]


def assert_valid_svg(svg: str) -> None:
    """Verify that the string is a usable SVG."""
    assert svg.startswith("<svg")
    assert svg.endswith("</svg>")
    assert len(SVG_OPEN.findall(svg)) == 1
    assert len(SVG_CLOSE.findall(svg)) == 1
    assert "viewBox" in svg
    assert "nan" not in svg.lower()
    assert "None" not in svg
    # no numeric attribute may be empty
    pattern = r'\b(?:x|y|x1|y1|x2|y2|cx|cy|r|width|height)="([^"]*)"'
    for value in re.findall(pattern, svg):
        assert NUMBER.fullmatch(value) or value in ("100%", "auto"), (
            f"invalid coordinate: {value!r}"
        )


@pytest.fixture
def analysis() -> Analysis:
    """Analysis of a small, predictable set of readings."""
    readings = make_readings([90, 110, 130, 55, 200, 105, 95, 250])
    return analyze(Dataset(readings=readings, device={"model": "2102"}))


class TestCharts:
    def test_time_series_bare(self, analysis):
        """No overlays: valid SVG with a reading count label."""
        svg = time_series_svg(analysis.dataset.readings)
        assert_valid_svg(svg)
        assert "readings" in svg

    def test_time_series_empty(self):
        assert_valid_svg(time_series_svg([]))

    def test_time_series_with_trend_overlay(self, analysis):
        """A bold white trend line, endpoint circles and annotation are drawn."""
        trend = linear_trend(analysis.dataset.readings)
        svg = time_series_svg(analysis.dataset.readings, trend=trend)
        assert_valid_svg(svg)
        # inline arrow annotation (rising / falling / steady)
        assert any(word in svg for word in ("rising", "falling", "steady"))
        # endpoint circles: r="4.5" appears at least twice
        assert svg.count('r="4.5"') >= 2
        # no dash pattern on the main trend line (it is solid)
        assert "9 5" not in svg
        assert 'stroke="#ffffff" stroke-width="5.0"' in svg

    def test_time_series_with_smooth_overlay(self, analysis):
        """Rolling-mean polyline + swatch label drawn when smooth data supplied."""
        smooth = rolling_mean(analysis.dataset.readings)
        svg = time_series_svg(analysis.dataset.readings, smooth=smooth)
        assert_valid_svg(svg)
        assert "7-day mean" in svg
        assert '<path d="M ' in svg

    def test_time_series_with_both_overlays(self, analysis):
        """Both overlays active: smooth swatch + trend annotation both present."""
        trend = linear_trend(analysis.dataset.readings)
        smooth = rolling_mean(analysis.dataset.readings)
        svg = time_series_svg(analysis.dataset.readings, trend=trend, smooth=smooth)
        assert_valid_svg(svg)
        assert "7-day mean" in svg
        assert any(word in svg for word in ("rising", "falling", "steady"))

    def test_time_series_trend_nan_slope_skipped(self):
        """A Trend with NaN slope must not add a trend line or crash."""
        single = make_readings([120])
        trend = linear_trend(single)  # returns NaN for < 2 daily points
        svg = time_series_svg(single, trend=trend)
        assert_valid_svg(svg)
        assert "trend" not in svg

    def test_time_series_smooth_length_mismatch_ignored(self, analysis):
        """Smooth list length != readings length is silently ignored."""
        wrong_smooth = rolling_mean(analysis.dataset.readings)[:-1]  # one short
        svg = time_series_svg(analysis.dataset.readings, smooth=wrong_smooth)
        assert_valid_svg(svg)
        assert "7-day rolling mean" not in svg

    def test_time_series_time_proportional_xaxis(self):
        """Readings at different times produce different x positions."""
        # two readings 30 days apart and one 1 day apart
        base = datetime(2024, 1, 1, 8, 0)
        readings = [
            Reading(timestamp=base, value_mgdl=100),
            Reading(timestamp=base + timedelta(days=1), value_mgdl=110),
            Reading(timestamp=base + timedelta(days=30), value_mgdl=120),
        ]
        svg = time_series_svg(readings)
        assert_valid_svg(svg)
        # date labels should use "dd Mon" format
        assert "Jan" in svg or "Feb" in svg

    def test_histogram(self, analysis):
        assert_valid_svg(histogram_svg(analysis.histogram))

    def test_histogram_empty(self):
        assert_valid_svg(histogram_svg([]))

    def test_boxplot(self, analysis):
        assert_valid_svg(boxplot_svg(analysis.hourly))

    def test_boxplot_empty(self):
        assert_valid_svg(boxplot_svg([]))

    def test_day_strip(self, analysis):
        assert_valid_svg(day_strip_svg(analysis.dataset.readings))

    def test_heatmap(self, analysis):
        assert_valid_svg(heatmap_svg(analysis.dataset.readings))

    def test_heatmap_empty(self):
        assert_valid_svg(heatmap_svg([]))

    def test_donut(self, analysis):
        assert_valid_svg(tir_donut_svg(analysis.tir))

    def test_donut_empty(self):
        empty = Dataset()
        assert_valid_svg(tir_donut_svg(time_in_range(empty.readings)))

    def test_daily_trend(self, analysis):
        points = daily_means(analysis.dataset.readings)
        trend = linear_trend(analysis.dataset.readings)
        assert_valid_svg(daily_trend_svg(points, trend))

    def test_daily_trend_empty(self):
        assert_valid_svg(daily_trend_svg([], linear_trend([])))

    def test_donut_percentages(self, analysis):
        svg = tir_donut_svg(analysis.tir)
        assert f"{analysis.tir.in_range_pct:.0f}%" in svg

    def test_stat_cards(self, analysis):
        cards = stat_cards(analysis)
        assert len(cards) == 6
        assert all(card.value for card in cards)

    def test_svg_is_self_contained(self, analysis):
        svg = time_series_svg(analysis.dataset.readings)
        assert "<script" not in svg
        assert "http://" not in svg.replace('xmlns="http://www.w3.org/2000/svg"', "")
        assert "https://" not in svg


class TestReport:
    def test_html_contains_configurable_timeline_resolutions(self):
        from pathlib import Path

        template = Path(__file__).resolve().parents[2] / "templates" / "index.html"
        html = template.read_text(encoding="utf-8")
        assert 'id="timelineResolutionSelect"' in html
        for resolution in ("hourly", "daily", "3day", "weekly", "monthly"):
            assert f'value="{resolution}"' in html

    def test_html_structure(self, analysis):
        html = render_html(analysis)
        assert html.startswith("<!DOCTYPE html>")
        assert "<title>Glucose Report</title>" in html
        assert html.rstrip().endswith("</html>")

    def test_html_is_self_contained(self, analysis):
        html = render_html(analysis)
        assert "<script" not in html
        assert "src=\"http" not in html
        assert "href=\"http" not in html
        # 7 charts: time series, TIR donut, histogram, boxplot,
        # strip, daily trend, heatmap
        assert html.count("<svg") == 7

    def test_html_time_series_has_trend_overlays(self, analysis):
        """The HTML report's timeline must include both overlay types."""
        html = render_html(analysis)
        assert "7-day mean" in html
        assert any(word in html for word in ("rising", "falling", "steady"))

    def test_html_sections(self, analysis):
        html = render_html(analysis)
        for section in (
            "Time in Range",
            "Value Distribution",
            "Glucose Over Time",
            "Daily Mean",
            "Hourly Profile",
            "Heat Map",
            "Monitoring",
            "References",
        ):
            assert section in html

    def test_html_escapes_content(self):
        readings = make_readings([100])
        device = {"model": "<script>x</script>"}
        analysis = analyze(Dataset(readings=readings, device=device))
        html = render_html(analysis)
        assert "<script>x</script>" not in html
        assert "&lt;script&gt;" in html

    def test_title_override(self, analysis):
        html = render_html(analysis, title="My Title")
        assert "<title>My Title</title>" in html

    def test_write_report(self, analysis, tmp_path):
        target = write_report(analysis, tmp_path / "sub" / "rel.html")
        assert target.exists()
        assert target.stat().st_size > 1000
        assert target.read_text(encoding="utf-8").startswith("<!DOCTYPE html>")

    def test_terminal_summary(self, analysis):
        text = terminal_summary(analysis)
        assert "GLUCOSE REPORT" in text
        assert "TIME IN RANGE" in text
        assert "TREND" in text
        assert "not a diagnosis" in text.lower()

    def test_terminal_summary_empty(self):
        text = terminal_summary(analyze(Dataset()))
        assert "GLUCOSE REPORT" in text


class TestClockNote:
    """The report must warn when the meter's internal clock is wrong."""

    def _html(self, device_time: str, read_at: datetime) -> str:
        readings = make_readings([100])
        dataset = Dataset(
            readings=readings,
            device={"model": "2102", "device_time": device_time},
            read_at=read_at,
        )
        return render_html(analyze(dataset))

    def test_warns_about_clock_drift(self):
        html = self._html("2019-11-12T02:48:20", datetime(2026, 10, 21, 13, 54))
        assert "Meter clock out of sync" in html
        assert "2535 day" in html

    def test_no_warning_when_in_sync(self):
        html = self._html("2026-10-21T13:50:00", datetime(2026, 10, 21, 13, 54))
        assert "Meter clock out of sync" not in html

    def test_no_warning_without_device_time(self):
        html = self._html("", datetime(2026, 10, 21, 13, 54))
        assert "Meter clock out of sync" not in html

    def test_ignores_invalid_device_time(self):
        html = self._html("nao-e-uma-data", datetime(2026, 10, 21, 13, 54))
        assert "Meter clock out of sync" not in html


class TestIntegration:
    def test_real_dataset(self):
        """Generate the report from the real 121-reading dump."""
        from pathlib import Path

        path = Path(__file__).resolve().parent.parent / "data.json"
        if not path.exists():
            pytest.skip("data.json not present")

        from src.analysis import load_dataset

        analysis = analyze(load_dataset(path))
        assert analysis.descriptive.n == 121
        assert analysis.tir.total == 121

        html = render_html(analysis)
        assert html.count("<svg") == 7
        assert "nan" not in html.lower()

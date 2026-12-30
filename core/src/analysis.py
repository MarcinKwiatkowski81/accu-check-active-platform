"""Clinical statistics and metrics for glucose readings.

This module is **pure**: it receives readings (or the ``dump`` JSON) and
returns dataclasses with the computed numbers. No I/O, no network, no UI —
the visual report lives in :mod:`src.charts` and :mod:`src.report`.

⚠️ **Important clinical caveat.** Data comes from a **glucometer (SMBG)**,
not from a continuous glucose monitor (CGM). Time in Range (TIR) was defined
for 24-hour CGM data; when applied to a glucometer it is an **approximation**
that underestimates real glycaemic variability. The same applies to GMI and
variability interpretation. Nothing here is a diagnosis or treatment advice.

Formula references (see also ``docs/estudos.md``):

* **GMI** = ``3.31 + 0.02392 × mean mg/dL``
  — Bergenstal et al., *Diabetes Care* 2018;41(11):2275-2280,
  DOI `10.2337/dc18-1581`.
* **eA1c (ADAG)** = ``(mean mg/dL + 46.7) / 28.7``
  — Nathan et al., *Diabetes Care* 2008;31(8):1571-1580.
* **TIR bands** — Battelino et al., *Diabetes Care* 2019;42(8):1593-1603.
* **CV** (coefficient of variation) — high variability if > 36%
  (Danne et al., *Diabetes Care* 2017;40(6):1591-1603).
"""

from __future__ import annotations

import json
import math
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from statistics import fmean, median, stdev
from typing import Final

# ---------------------------------------------------------------------------
# Clinical constants
# ---------------------------------------------------------------------------

#: Conversion factor from mg/dL to mmol/L.
MGDL_PER_MMOL: Final = 18.0

#: Time-in-Range bands (Battelino 2019), in mg/dL.
TIR_BANDS: Final = (
    ("very_low", "Very Low", 0.0, 54.0),
    ("low", "Low", 54.0, 70.0),
    ("in_range", "In Range", 70.0, 180.0),
    ("high", "High", 180.0, 250.0),
    ("very_high", "Very High", 250.0, float("inf")),
)

#: TIR targets for an adult with type 1 diabetes (insulin-treated).
TIR_TARGETS_T1D: Final = {
    "very_low": 0.04,
    "low": 0.01,
    "in_range": 0.70,
    "high": 0.25,
    "very_high": 0.05,
}

#: CV threshold above which glycaemic variability is considered high.
CV_HIGH_THRESHOLD: Final = 36.0

#: Hour window used to identify a postprandial reading within the same day.
POSTPRANDIAL_WINDOW: Final = (1.5, 3.0)

#: Inclusive hour limit for a reading to be classified as "morning / fasting".
MORNING_HOUR_LIMIT: Final = 10


def mgdl_to_mmol(value_mgdl: float) -> float:
    """Convert mg/dL to mmol/L."""
    return value_mgdl / MGDL_PER_MMOL


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Reading:
    """A single normalised glucose reading."""

    timestamp: datetime
    value_mgdl: int
    out_of_range: str | None = None

    @property
    def value_mmol(self) -> float:
        """Value in mmol/L."""
        return mgdl_to_mmol(self.value_mgdl)

    @property
    def date(self) -> date:
        """Calendar date of the reading (no time component)."""
        return self.timestamp.date()

    @property
    def day_index(self) -> int:
        """Days since 1 January 1970 (used in linear regressions)."""
        return (self.timestamp - datetime(1970, 1, 1)).days


@dataclass
class Dataset:
    """A collection of readings together with meter metadata."""

    readings: list[Reading] = field(default_factory=list)
    device: dict = field(default_factory=dict)
    read_at: datetime | None = None

    @property
    def n(self) -> int:
        """Number of readings."""
        return len(self.readings)

    @property
    def period(self) -> tuple[datetime | None, datetime | None]:
        """Timestamps of the first and last reading."""
        if not self.readings:
            return (None, None)
        return (self.readings[0].timestamp, self.readings[-1].timestamp)


def reading_from_dict(data: dict) -> Reading:
    """Convert a ``dump`` JSON record (dict) into a :class:`Reading`."""
    stamp = data.get("timestamp")
    when = (
        datetime.fromisoformat(stamp)
        if stamp
        else datetime.fromtimestamp(data["epoch"], tz=None)
    )
    return Reading(
        timestamp=when,
        value_mgdl=int(data["mg/dL"]),
        out_of_range=data.get("out_of_range"),
    )


def dataset_from_payload(payload: dict) -> Dataset:
    """Convert a ``dump`` JSON payload (dict) into a :class:`Dataset`."""
    records = payload.get("records", [])
    readings = sorted(
        (reading_from_dict(item) for item in records),
        key=lambda r: r.timestamp,
    )
    read_at = payload.get("read_at")
    return Dataset(
        readings=readings,
        device=dict(payload.get("device", {})),
        read_at=datetime.fromisoformat(read_at) if read_at else None,
    )


def load_dataset(path: str | Path) -> Dataset:
    """Read the ``dump`` JSON from disk and return a :class:`Dataset`."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return dataset_from_payload(payload)


# ---------------------------------------------------------------------------
# Descriptive statistics
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Descriptive:
    """Descriptive statistics for a set of readings."""

    n: int
    mean: float
    median: float
    sd: float
    cv: float
    q1: float
    q3: float
    iqr: float
    min: float
    max: float
    amplitude: float
    mean_mmol: float
    median_mmol: float

    @property
    def cv_high(self) -> bool:
        """True when glycaemic variability is high (CV > 36%)."""
        return self.cv > CV_HIGH_THRESHOLD

    @property
    def high_variability(self) -> bool:
        """Explicit alias for :attr:`cv_high`."""
        return self.cv_high


def _quantile(values: Sequence[float], fraction: float) -> float:
    """Linear-interpolation quantile (method 7, same as NumPy)."""
    if not values:
        return float("nan")
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    position = (len(ordered) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return float(ordered[int(position)])
    weight = position - lower
    return float(ordered[lower] * (1 - weight) + ordered[upper] * weight)


def describe(readings: Iterable[Reading]) -> Descriptive:
    """Compute descriptive statistics.

    Standard deviation is **sample** (n-1) when there are two or more readings.
    """
    values = [float(r.value_mgdl) for r in readings]
    n = len(values)
    if n == 0:
        nan = float("nan")
        return Descriptive(
            0, nan, nan, nan, nan, nan, nan, nan, nan, nan, nan, nan, nan
        )

    mean = fmean(values)
    sd = stdev(values) if n > 1 else 0.0
    q1 = _quantile(values, 0.25)
    q3 = _quantile(values, 0.75)
    return Descriptive(
        n=n,
        mean=mean,
        median=median(values),
        sd=sd,
        cv=(sd / mean * 100.0) if mean else float("nan"),
        q1=q1,
        q3=q3,
        iqr=q3 - q1,
        min=min(values),
        max=max(values),
        amplitude=max(values) - min(values),
        mean_mmol=mgdl_to_mmol(mean),
        median_mmol=mgdl_to_mmol(median(values)),
    )


# ---------------------------------------------------------------------------
# Time in Range (TIR)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TimeInRange:
    """Distribution of readings across TIR bands."""

    counts: dict[str, int]
    total: int

    def count(self, key: str) -> int:
        """Number of readings in a band."""
        return self.counts.get(key, 0)

    def percentage(self, key: str) -> float:
        """Percentage of readings within a range (0 to 100)."""
        if not self.total:
            return 0.0
        return self.counts.get(key, 0) / self.total * 100.0

    @property
    def in_range_pct(self) -> float:
        """Percentage within the target range (70-180 mg/dL)."""
        return self.percentage("in_range")

    @property
    def below_range_pct(self) -> float:
        """Percentage below 70 mg/dL."""
        return self.percentage("very_low") + self.percentage("low")

    @property
    def above_range_pct(self) -> float:
        """Percentage above 180 mg/dL."""
        return self.percentage("high") + self.percentage("very_high")


def time_in_range(readings: Iterable[Reading]) -> TimeInRange:
    """Classify readings into TIR bands."""
    counts = {key: 0 for key, _, _, _ in TIR_BANDS}
    items = list(readings)
    for reading in items:
        value = float(reading.value_mgdl)
        for key, _, low, high in TIR_BANDS:
            if low <= value < high:
                counts[key] += 1
                break
    return TimeInRange(counts=counts, total=len(items))


# ---------------------------------------------------------------------------
# Glycaemic indicators
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GlycemicIndicators:
    """GMI, eA1c and mean glucose."""

    mean_mgdl: float
    gmi: float
    ea1c_adag: float

    @property
    def mean_mmol(self) -> float:
        """Mean glucose in mmol/L."""
        return mgdl_to_mmol(self.mean_mgdl)


def glycemic_indicators(readings: Iterable[Reading]) -> GlycemicIndicators:
    """Calculate GMI and eA1c (ADAG) from the mean of the readings.

    **GMI** (Glucose Management Indicator) replaced "eA1c" in practice
    because the FDA prohibits the "eA1c" name and because GMI makes no
    promise of matching a lab HbA1c. The two formulas are similar; the
    difference is in the constant term.
    """
    values = [float(r.value_mgdl) for r in readings]
    if not values:
        return GlycemicIndicators(float("nan"), float("nan"), float("nan"))
    mean = fmean(values)
    return GlycemicIndicators(
        mean_mgdl=mean,
        gmi=3.31 + 0.02392 * mean,
        ea1c_adag=(mean + 46.7) / 28.7,
    )


# ---------------------------------------------------------------------------
# Hypoglycaemia
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Hypoglycemia:
    """Hypoglycaemia summary."""

    below_70: int
    below_54: int
    below_70_pct: float
    below_54_pct: float
    longest_run: int
    """Longest consecutive run of readings below 70 mg/dL."""
    severe_events: list[Reading] = field(default_factory=list)
    """Readings below 54 mg/dL (severe events)."""

    @property
    def has_events(self) -> bool:
        """True if there was at least one reading below 70 mg/dL."""
        return self.below_70 > 0


def hypoglycemia_index(readings: Iterable[Reading]) -> Hypoglycemia:
    """Count hypoglycaemia events and the longest consecutive run.

    The run considers **consecutive readings in the list** (sorted by time),
    without looking at the gap between them: on a glucometer, a sequence of
    low readings 30 minutes apart counts as a single episode.
    """
    items = sorted(readings, key=lambda r: r.timestamp)
    total = len(items)
    below_70 = [r for r in items if r.value_mgdl < 70]
    below_54 = [r for r in items if r.value_mgdl < 54]
    severe = [r for r in items if r.value_mgdl < 54]

    longest = 0
    current = 0
    for reading in items:
        if reading.value_mgdl < 70:
            current += 1
            longest = max(longest, current)
        else:
            current = 0

    return Hypoglycemia(
        below_70=len(below_70),
        below_54=len(below_54),
        below_70_pct=(len(below_70) / total * 100.0) if total else 0.0,
        below_54_pct=(len(below_54) / total * 100.0) if total else 0.0,
        longest_run=longest,
        severe_events=severe,
    )


# ---------------------------------------------------------------------------
# Time series
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DailyPoint:
    """Summary of one day of readings."""

    day: date
    count: int
    mean: float
    min: float
    max: float


def daily_means(readings: Iterable[Reading]) -> list[DailyPoint]:
    """Daily mean, min and max in chronological order."""
    buckets: dict[date, list[float]] = {}
    for reading in readings:
        buckets.setdefault(reading.date, []).append(float(reading.value_mgdl))
    points = [
        DailyPoint(
            day=day,
            count=len(values),
            mean=fmean(values),
            min=min(values),
            max=max(values),
        )
        for day, values in buckets.items()
    ]
    return sorted(points, key=lambda p: p.day)


@dataclass(frozen=True)
class Trend:
    """Linear trend of daily means."""

    slope: float
    """Change in mg/dL per day (positive = glucose rising)."""
    intercept: float
    r_squared: float
    days: int
    first_day: date | None
    last_day: date | None

    @property
    def slope_per_month(self) -> float:
        """Change in mg/dL per month (30 days)."""
        return self.slope * 30.0

    @property
    def significant(self) -> bool:
        """True when the correlation is at least moderate (r² >= 0.25)."""
        return self.r_squared >= 0.25


def rolling_mean(
    readings: Sequence[Reading],
    window_days: float = 7.0,
) -> list[tuple[datetime, float]]:
    """Centred rolling mean over a ±``window_days``/2 time window.

    For each reading, averages every reading whose timestamp falls within
    ``window_days / 2`` days of it. Returns one ``(timestamp, smoothed_value)``
    pair per reading, in chronological order.

    Returns an empty list when fewer than 2 readings are present (a single
    point is not meaningful as a trend indicator).
    """
    items = sorted(readings, key=lambda r: r.timestamp)
    if len(items) < 2:
        return []
    half_secs = window_days * 86400.0 / 2.0
    result: list[tuple[datetime, float]] = []
    for reading in items:
        t = reading.timestamp
        window_values = [
            float(r.value_mgdl)
            for r in items
            if abs((r.timestamp - t).total_seconds()) <= half_secs
        ]
        result.append((t, fmean(window_values)))
    return result


def linear_trend(readings: Iterable[Reading]) -> Trend:
    """Linear regression of daily means (x = days since the first day).

    This follows the form used in glucose trend studies: each point is the
    daily mean and the fitted line indicates the direction of change.
    """
    points = daily_means(readings)
    if len(points) < 2:
        nan = float("nan")
        return Trend(nan, nan, nan, len(points), None, None)

    origin = points[0].day
    xs = [(p.day - origin).days for p in points]
    ys = [p.mean for p in points]
    n = len(xs)

    mean_x = fmean(xs)
    mean_y = fmean(ys)
    sxx = sum((x - mean_x) ** 2 for x in xs)
    sxy = sum(
        (x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True)
    )
    if sxx == 0:
        nan = float("nan")
        return Trend(nan, nan, nan, n, points[0].day, points[-1].day)

    slope = sxy / sxx
    intercept = mean_y - slope * mean_x

    syy = sum((y - mean_y) ** 2 for y in ys)
    r_squared = (sxy**2) / (sxx * syy) if syy else 0.0

    return Trend(
        slope=slope,
        intercept=intercept,
        r_squared=r_squared,
        days=n,
        first_day=points[0].day,
        last_day=points[-1].day,
    )


@dataclass(frozen=True)
class HourProfile:
    """Statistics for one hourly slot (or one weekday)."""

    label: str
    count: int
    mean: float
    median: float
    q1: float
    q3: float
    min: float
    max: float
    slot: int | None = None
    """Grid position: hour of day (0-23) or weekday (0 = Monday)."""


def hourly_profile(readings: Iterable[Reading]) -> list[HourProfile]:
    """Perfil por hora do dia (0-23), com o boxplot de cada hora."""
    buckets: dict[int, list[float]] = {hour: [] for hour in range(24)}
    for reading in readings:
        buckets[reading.timestamp.hour].append(float(reading.value_mgdl))

    profiles: list[HourProfile] = []
    for hour in range(24):
        values = buckets[hour]
        if not values:
            continue
        profiles.append(
            HourProfile(
                label=f"{hour:02d}h",
                count=len(values),
                mean=fmean(values),
                median=median(values),
                q1=_quantile(values, 0.25),
                q3=_quantile(values, 0.75),
                min=min(values),
                max=max(values),
                slot=hour,
            )
        )
    return profiles


#: Weekday names, Monday first.
WEEKDAY_NAMES: Final = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)


def weekday_profile(readings: Iterable[Reading]) -> list[HourProfile]:
    """Profile by weekday (Monday first)."""
    buckets: dict[int, list[float]] = {i: [] for i in range(7)}
    for reading in readings:
        buckets[reading.timestamp.weekday()].append(float(reading.value_mgdl))

    profiles: list[HourProfile] = []
    for weekday in range(7):
        values = buckets[weekday]
        if not values:
            continue
        profiles.append(
            HourProfile(
                label=WEEKDAY_NAMES[weekday],
                count=len(values),
                mean=fmean(values),
                median=median(values),
                q1=_quantile(values, 0.25),
                q3=_quantile(values, 0.75),
                min=min(values),
                max=max(values),
                slot=weekday,
            )
        )
    return profiles


@dataclass(frozen=True)
class MealContext:
    """Readings grouped by approximate meal context."""

    fasting: list[Reading]
    postprandial: list[Reading]
    other: list[Reading]

    @property
    def fasting_mean(self) -> float | None:
        """Mean of fasting readings."""
        if not self.fasting:
            return None
        return fmean(float(r.value_mgdl) for r in self.fasting)

    @property
    def postprandial_mean(self) -> float | None:
        """Mean of postprandial readings."""
        if not self.postprandial:
            return None
        return fmean(float(r.value_mgdl) for r in self.postprandial)


def classify_by_meal(readings: Iterable[Reading]) -> MealContext:
    """Classify readings into fasting / postprandial / other **without** meal markers.

    ⚠️ Heuristic, not real data. The meter has a meal segment (``PMSegMeal``)
    that is not yet read; in the meantime, the classification is:

    * **fasting**: the first reading of the day, taken before 10h;
    * **postprandial**: readings between 1.5 h and 3 h after that first
      reading of the day;
    * all others are "other".
    """
    items = sorted(readings, key=lambda r: r.timestamp)
    by_day: dict[date, list[Reading]] = {}
    for reading in items:
        by_day.setdefault(reading.date, []).append(reading)

    fasting: list[Reading] = []
    postprandial: list[Reading] = []
    other: list[Reading] = []

    for day_readings in by_day.values():
        first = day_readings[0]
        if first.timestamp.hour <= MORNING_HOUR_LIMIT:
            fasting.append(first)
        anchor = first.timestamp
        for reading in day_readings:
            if reading is first:
                continue
            delta = (reading.timestamp - anchor).total_seconds() / 3600.0
            if POSTPRANDIAL_WINDOW[0] <= delta <= POSTPRANDIAL_WINDOW[1]:
                postprandial.append(reading)
            else:
                other.append(reading)

    return MealContext(fasting=fasting, postprandial=postprandial, other=other)


@dataclass(frozen=True)
class DawnEffect:
    """Dawn-phenomenon summary: mean of early-morning readings over time."""

    first_half_mean: float
    second_half_mean: float
    difference: float
    n_days: int


def dawn_effect(readings: Iterable[Reading]) -> DawnEffect:
    """Compare early-morning means between the first and second half of the period.

    The *dawn phenomenon* is the rise in glucose during early morning caused
    by counter-regulatory hormones. Because the meter only has point-in-time
    readings, we use readings taken between 00h and 06h and compare the first
    half of the period with the second.
    """
    points = daily_means(readings)
    if len(points) < 2:
        nan = float("nan")
        return DawnEffect(nan, nan, nan, len(points))

    early: list[float] = []
    for reading in readings:
        if reading.timestamp.hour < 6:
            early.append(float(reading.value_mgdl))
    if len(early) < 2:
        return DawnEffect(float("nan"), float("nan"), float("nan"), len(points))

    half = len(points) // 2
    first_days = {p.day for p in points[:half]}
    second_days = {p.day for p in points[half:]}

    first_values = [
        float(r.value_mgdl)
        for r in readings
        if r.timestamp.hour < 6 and r.date in first_days
    ]
    second_values = [
        float(r.value_mgdl)
        for r in readings
        if r.timestamp.hour < 6 and r.date in second_days
    ]

    if not first_values or not second_values:
        return DawnEffect(float("nan"), float("nan"), float("nan"), len(points))

    first_mean = fmean(first_values)
    second_mean = fmean(second_values)
    return DawnEffect(
        first_half_mean=first_mean,
        second_half_mean=second_mean,
        difference=second_mean - first_mean,
        n_days=len(points),
    )


# ---------------------------------------------------------------------------
# Monitoring frequency
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Monitoring:
    """How and when the user measured."""

    median_interval_hours: float
    """Median interval between readings, in hours."""
    measurements_per_day: float
    """Mean readings per day (only days that had at least one reading)."""
    days_with_data: int
    total_span_days: int
    coverage_pct: float
    """Percentage of days in the span that had at least one reading."""
    hour_histogram: dict[int, int]
    """Contagem de leituras por hora do dia."""


def monitoring_profile(readings: Iterable[Reading]) -> Monitoring:
    """Summarise reading frequency and period coverage."""
    items = sorted(readings, key=lambda r: r.timestamp)
    if not items:
        return Monitoring(0.0, 0.0, 0, 0, 0.0, {})

    gaps = [
        (b.timestamp - a.timestamp).total_seconds() / 3600.0
        for a, b in zip(items, items[1:], strict=False)
    ]
    days = {r.date for r in items}
    if len(items) > 1:
        span = (items[-1].timestamp - items[0].timestamp).total_seconds() / 86400.0
    else:
        span = 0.0
    total_days = int(round(span)) + 1

    histogram = Counter(r.timestamp.hour for r in items)

    return Monitoring(
        median_interval_hours=median(gaps) if gaps else 0.0,
        measurements_per_day=len(items) / len(days) if days else 0.0,
        days_with_data=len(days),
        total_span_days=total_days,
        coverage_pct=(len(days) / total_days * 100.0) if total_days else 0.0,
        hour_histogram=dict(sorted(histogram.items())),
    )


# ---------------------------------------------------------------------------
# Histograma
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HistogramBin:
    """Uma barra do histograma de valores."""

    low: float
    high: float
    count: int

    @property
    def label(self) -> str:
        """Label "a–b" of the histogram bar."""
        if math.isinf(self.high):
            return f"≥{self.low:.0f}"
        return f"{self.low:.0f}–{self.high:.0f}"


def histogram(readings: Iterable[Reading], bins: int = 12) -> list[HistogramBin]:
    """Histograma dos valores, com larguras iguais."""
    values = [float(r.value_mgdl) for r in readings]
    if not values:
        return []

    low = min(values)
    high = max(values)
    if high == low:
        return [HistogramBin(low, high, len(values))]

    width = (high - low) / bins
    counts = [0] * bins
    for value in values:
        index = min(int((value - low) / width), bins - 1)
        counts[index] += 1

    return [
        HistogramBin(low + i * width, low + (i + 1) * width, counts[i])
        for i in range(bins)
    ]


# ---------------------------------------------------------------------------
# Resumo completo
# ---------------------------------------------------------------------------


@dataclass
class Analysis:
    """All analysis results in a single object."""

    dataset: Dataset
    descriptive: Descriptive
    tir: TimeInRange
    indicators: GlycemicIndicators
    hypoglycemia: Hypoglycemia
    trend: Trend
    daily: list[DailyPoint]
    hourly: list[HourProfile]
    weekday: list[HourProfile]
    meals: MealContext
    dawn: DawnEffect
    monitoring: Monitoring
    histogram: list[HistogramBin]
    #: 7-day centred rolling mean — one smoothed value per reading.
    smooth: list[tuple[datetime, float]] = field(default_factory=list)

    @property
    def tir_meets_target(self) -> bool:
        """True when TIR meets the >70% in-range target (SMBG approximation)."""
        return self.tir.in_range_pct > TIR_TARGETS_T1D["in_range"] * 100.0

    @property
    def alerts(self) -> list[str]:
        """Short clinical alerts for highlighting in the report."""
        messages: list[str] = []
        if self.hypoglycemia.below_54:
            messages.append(
                f"{self.hypoglycemia.below_54} reading(s) below 54 mg/dL "
                "(severe hypoglycaemia) — consult your doctor."
            )
        if self.hypoglycemia.below_70:
            messages.append(
                f"{self.hypoglycemia.below_70} reading(s) below 70 mg/dL "
                f"({self.hypoglycemia.below_70_pct:.1f}% of total)."
            )
        if self.descriptive.cv_high:
            messages.append(
                f"High variability (CV {self.descriptive.cv:.1f}% > 36%)."
            )
        if self.tir.in_range_pct < 70.0:
            messages.append(
                f"Time in Range {self.tir.in_range_pct:.1f}% "
                "(target: > 70%) — SMBG estimate."
            )
        if self.indicators.gmi >= 9.0:
            messages.append(
                f"GMI {self.indicators.gmi:.1f}% above the 7% target "
                "used in the STeP trial."
            )
        return messages


def analyze(dataset: Dataset) -> Analysis:
    """Run all analyses on a :class:`Dataset`."""
    readings = dataset.readings
    return Analysis(
        dataset=dataset,
        descriptive=describe(readings),
        tir=time_in_range(readings),
        indicators=glycemic_indicators(readings),
        hypoglycemia=hypoglycemia_index(readings),
        trend=linear_trend(readings),
        daily=daily_means(readings),
        hourly=hourly_profile(readings),
        weekday=weekday_profile(readings),
        meals=classify_by_meal(readings),
        dawn=dawn_effect(readings),
        monitoring=monitoring_profile(readings),
        histogram=histogram(readings),
        smooth=rolling_mean(readings),
    )

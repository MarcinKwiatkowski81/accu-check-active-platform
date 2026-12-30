"""Timeline aggregation and regression helpers for desktop charts."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta
from typing import Any

RESOLUTIONS = ("hourly", "daily", "3day", "weekly", "monthly")


def _bucket_start(timestamp: datetime, resolution: str) -> datetime:
    if resolution == "hourly":
        return timestamp.replace(minute=0, second=0, microsecond=0)
    if resolution == "daily":
        return datetime.combine(timestamp.date(), time.min)
    if resolution == "3day":
        epoch = date(1970, 1, 1)
        day_number = (timestamp.date() - epoch).days
        start_day = epoch + timedelta(days=(day_number // 3) * 3)
        return datetime.combine(start_day, time.min)
    if resolution == "weekly":
        monday = timestamp.date() - timedelta(days=timestamp.weekday())
        return datetime.combine(monday, time.min)
    if resolution == "monthly":
        return datetime.combine(timestamp.date().replace(day=1), time.min)
    raise ValueError(f"Unsupported timeline resolution: {resolution}")


def aggregate_timeline(
    records: list[dict[str, Any]], resolution: str
) -> list[dict[str, Any]]:
    """Return sorted bucket averages with counts for the selected resolution."""
    if resolution not in RESOLUTIONS:
        raise ValueError(f"Unsupported timeline resolution: {resolution}")

    buckets: dict[datetime, list[float]] = defaultdict(list)
    for record in records:
        timestamp = record.get("timestamp")
        if not timestamp:
            continue
        try:
            parsed = datetime.fromisoformat(str(timestamp))
            if parsed.tzinfo is not None:
                parsed = parsed.astimezone().replace(tzinfo=None)
            value = float(record.get("mg_dL", record.get("mg/dL", 0)))
        except (TypeError, ValueError):
            continue
        buckets[_bucket_start(parsed, resolution)].append(value)

    return [
        {
            "timestamp": timestamp,
            "value": sum(values) / len(values),
            "count": len(values),
        }
        for timestamp, values in sorted(buckets.items())
    ]


def linear_trend(
    points: list[dict[str, Any]],
) -> tuple[tuple[datetime, float], tuple[datetime, float]] | None:
    """Return the two endpoints of an OLS line through time-bucket averages."""
    if len(points) < 2:
        return None

    first = points[0]["timestamp"]
    xs = [(point["timestamp"] - first).total_seconds() / 86400 for point in points]
    ys = [float(point["value"]) for point in points]
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if sxx == 0:
        return None
    slope = sum(
        (x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True)
    ) / sxx
    intercept = mean_y - slope * mean_x
    return (
        (points[0]["timestamp"], intercept),
        (points[-1]["timestamp"], intercept + slope * xs[-1]),
    )

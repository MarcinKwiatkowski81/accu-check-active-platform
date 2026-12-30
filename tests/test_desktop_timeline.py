from datetime import datetime

import pytest

from desktop_timeline import aggregate_timeline, linear_trend


@pytest.mark.parametrize(
    ("resolution", "expected"),
    [
        ("hourly", datetime(2025, 1, 6, 8)),
        ("daily", datetime(2025, 1, 6)),
        ("weekly", datetime(2025, 1, 6)),
        ("monthly", datetime(2025, 1, 1)),
    ],
)
def test_aggregation_averages_readings_in_time_buckets(resolution, expected):
    points = aggregate_timeline(
        [
            {"timestamp": "2025-01-06T08:10:00", "mg_dL": 100},
            {"timestamp": "2025-01-06T08:40:00", "mg_dL": 140},
        ],
        resolution,
    )

    assert points == [{"timestamp": expected, "value": 120, "count": 2}]


def test_three_day_resolution_uses_epoch_aligned_buckets():
    points = aggregate_timeline(
        [
            {"timestamp": "2025-01-01T10:00:00", "mg_dL": 90},
            {"timestamp": "2025-01-03T10:00:00", "mg_dL": 120},
            {"timestamp": "2025-01-04T10:00:00", "mg_dL": 150},
        ],
        "3day",
    )

    assert points == [
        {"timestamp": datetime(2024, 12, 31), "value": 90, "count": 1},
        {"timestamp": datetime(2025, 1, 3), "value": 135, "count": 2},
    ]


def test_aggregation_ignores_invalid_timestamps_and_sorts_points():
    points = aggregate_timeline(
        [
            {"timestamp": "2025-01-07T08:00:00", "mg_dL": 120},
            {"timestamp": "not-a-date", "mg_dL": 10},
            {"timestamp": "2025-01-06T08:00:00", "mg_dL": 100},
        ],
        "daily",
    )

    assert [point["value"] for point in points] == [100, 120]


def test_linear_trend_returns_regression_endpoints():
    points = [
        {"timestamp": datetime(2025, 1, 1), "value": 100},
        {"timestamp": datetime(2025, 1, 2), "value": 110},
        {"timestamp": datetime(2025, 1, 3), "value": 120},
    ]

    assert linear_trend(points) == (
        (datetime(2025, 1, 1), 100),
        (datetime(2025, 1, 3), 120),
    )


def test_linear_trend_is_omitted_without_two_distinct_timestamps():
    assert linear_trend([{"timestamp": datetime(2025, 1, 1), "value": 100}]) is None
    assert linear_trend(
        [
            {"timestamp": datetime(2025, 1, 1), "value": 100},
            {"timestamp": datetime(2025, 1, 1), "value": 120},
        ]
    ) is None

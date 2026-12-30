from desktop_storage import SQLiteStore


def test_snapshot_persists_measurements_and_device(tmp_path):
    database = tmp_path / "app.sqlite3"
    data = {
        "device": {
            "model": "2102",
            "serial": "DEMO",
            "vendor_id": 5946,
            "product_id": 8652,
            "device_time": "2025-01-01T08:00:00",
        },
        "read_at": "2025-01-01T08:05:00",
        "records": [
            {
                "index": 7,
                "timestamp": "2025-01-01T07:30:00",
                "mg/dL": 126,
                "mmol/L": 7,
                "status": 0,
                "out_of_range": False,
            }
        ],
    }

    store = SQLiteStore(database)
    session_id = store.save_snapshot(data)

    assert session_id == 1
    assert store.has_snapshots()
    assert store.latest_snapshot() == {
        "device": data["device"],
        "read_at": data["read_at"],
        "count": 1,
        "records": [
            {
                "index": 7,
                "timestamp": "2025-01-01T07:30:00",
                "epoch": None,
                "mg_dL": 126.0,
                "mg/dL": 126.0,
                "mmol_L": 7.0,
                "mmol/L": 7.0,
                "status": 0,
                "out_of_range": False,
            }
        ],
        "is_synthetic": False,
    }


def test_snapshots_keep_history_and_latest_is_current(tmp_path):
    store = SQLiteStore(tmp_path / "app.sqlite3")
    first_id = store.save_snapshot(
        {"device": {}, "read_at": "first", "records": []}, synthetic=True
    )
    second_id = store.save_snapshot(
        {"device": {"model": "Instant"}, "read_at": "second", "records": []}
    )

    assert second_id == first_id + 1
    assert store.latest_snapshot()["read_at"] == "second"
    assert store.latest_snapshot()["is_synthetic"] is False


def test_duplicate_meter_indices_do_not_discard_readings(tmp_path):
    store = SQLiteStore(tmp_path / "app.sqlite3")
    store.save_snapshot(
        {
            "device": {},
            "read_at": "now",
            "records": [
                {"index": 4, "timestamp": "2025-01-01T08:00:00", "mg_dL": 100},
                {"index": 4, "timestamp": "2025-01-01T09:00:00", "mg_dL": 120},
            ],
        }
    )

    snapshot = store.latest_snapshot()
    assert snapshot["count"] == 2
    assert [record["index"] for record in snapshot["records"]] == [4, 4]


def test_settings_are_persisted_between_store_instances(tmp_path):
    database = tmp_path / "app.sqlite3"
    store = SQLiteStore(database)

    assert store.get_settings() == {
        "target_min": 70,
        "target_max": 180,
        "severe_low": 54,
        "severe_high": 250,
    }

    updated = {
        "target_min": 80,
        "target_max": 160,
        "severe_low": 55,
        "severe_high": 240,
    }
    store.save_settings(updated)

    assert SQLiteStore(database).get_settings() == updated


def test_language_and_timeline_preferences_are_persisted(tmp_path):
    database = tmp_path / "app.sqlite3"
    store = SQLiteStore(database)
    store.save_preference("language", "pl")
    store.save_preference("timeline_resolution", "weekly")

    reopened = SQLiteStore(database)
    assert reopened.get_preference("language", "en") == "pl"
    assert reopened.get_preference("timeline_resolution", "daily") == "weekly"
    assert reopened.get_settings()["target_min"] == 70

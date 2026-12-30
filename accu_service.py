"""
Accu-Chek USB Service & Protocol Interface — Linux
Supports Accu-Chek Active (173a:21cc) and Accu-Chek Instant (173a:21d7).
Uses the ISO/IEEE 11073-20601 PHDC protocol engine in core/src/.
"""

from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
CORE_DIR = BASE_DIR / "core"
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

from src.device import DeviceModel, VID_ROCHE  # noqa: E402

PID_ACTIVE = DeviceModel.ACTIVE.pid    # 0x21CC
PID_INSTANT = DeviceModel.INSTANT.pid  # 0x21D7


# ---------------------------------------------------------------------------
# Device detection (Linux — no Windows registry, no Zadig)
# ---------------------------------------------------------------------------

def check_device_status() -> dict[str, Any]:
    """
    Returns the connection status of any supported Accu-Chek meter.
    Uses pyusb directly; no kernel driver installation required on Linux
    once the udev rule is in place.
    """
    import usb.core

    for model in DeviceModel:
        dev = usb.core.find(idVendor=VID_ROCHE, idProduct=model.pid)
        if dev is not None:
            return {
                "connected": True,
                "model": model.name,
                "display_name": model.display_name,
                "vid": VID_ROCHE,
                "pid": model.pid,
                "bus": dev.bus,
                "address": dev.address,
                "status": "OK",
                "message": f"{model.display_name} connected and ready.",
            }

    return {
        "connected": False,
        "model": None,
        "display_name": None,
        "status": "NOT_CONNECTED",
        "message": (
            "No Accu-Chek meter found on USB. "
            "Connect the meter via USB and navigate to the data-transfer screen."
        ),
    }


# ---------------------------------------------------------------------------
# Data read
# ---------------------------------------------------------------------------

def read_device_records(
    model_name: str = "auto",
    timeout_ms: int = 10000,
    wait_seconds: int = 15,
    persist_json: bool = True,
) -> dict[str, Any]:
    """
    Communicate with the meter over USB using ISO/IEEE 11073-20601.

    *model_name* is ``"active"``, ``"instant"``, or ``"auto"`` (default).
    Set *persist_json* to false when the caller provides its own persistence.
    """
    from src.association import ProtocolError, associate
    from src.device import (
        Device,
        DeviceNotFoundError,
        DeviceOpenError,
    )
    from src.transfer import read_records, release

    model: DeviceModel | None = {
        "active": DeviceModel.ACTIVE,
        "instant": DeviceModel.INSTANT,
        "auto": None,
    }.get(model_name)

    start = datetime.datetime.now()

    while True:
        try:
            dev = Device.open(model=model, timeout_ms=timeout_ms)
            break
        except DeviceNotFoundError as exc:
            elapsed = (datetime.datetime.now() - start).total_seconds()
            if elapsed >= wait_seconds:
                return {
                    "success": False,
                    "error": (
                        f"{exc} "
                        "Ensure the udev rule is installed (core/udev/99-accuchek.rules) "
                        "and the meter is showing the data-transfer screen."
                    ),
                }
            import time
            time.sleep(1.0)
        except DeviceOpenError as exc:
            return {
                "success": False,
                "error": (
                    f"{exc} "
                    "Install the udev rule or run with sudo:\n"
                    "  sudo cp core/udev/99-accuchek.rules /etc/udev/rules.d/\n"
                    "  sudo udevadm control --reload-rules && sudo udevadm trigger"
                ),
            }
        except Exception as exc:  # noqa: BLE001
            return {"success": False, "error": f"Error opening device: {exc}"}

    try:
        with dev:
            session = associate(dev)
            try:
                records = read_records(session)
            finally:
                release(session)

            data: dict[str, Any] = {
                "device": {
                    "vendor_id": dev.vid,
                    "product_id": dev.pid,
                    "model": session.info.model,
                    "serial": session.info.serial,
                    "device_time": (
                        session.info.device_time
                    ),
                },
                "read_at": datetime.datetime.now().isoformat(),
                "count": len(records),
                "records": [
                    {
                        "index": r.index,
                        "timestamp": r.timestamp.isoformat(),
                        "epoch": int(r.timestamp.timestamp()),
                        "mg_dL": r.value_mgdl,
                        # keep both key styles for template compatibility
                        "mg/dL": r.value_mgdl,
                        "mmol_L": round(r.value_mmol, 3),
                        "mmol/L": round(r.value_mmol, 3),
                        "status": r.status,
                        **({"out_of_range": r.out_of_range} if r.out_of_range else {}),
                    }
                    for r in records
                ],
            }

        if persist_json:
            save_path = BASE_DIR / "data" / "last_sync.json"
            save_path.parent.mkdir(parents=True, exist_ok=True)
            save_path.write_text(
                json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

        return {
            "success": True,
            "data": data,
            "message": (
                f"Successfully read {len(records)} measurement(s) "
                f"from {data['device'].get('model') or 'Accu-Chek meter'}."
            ),
        }

    except ProtocolError as exc:
        return {"success": False, "error": f"Protocol error: {exc}"}
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "error": f"Failed to read data from meter: {exc}"}


# ---------------------------------------------------------------------------
# Data helpers
# ---------------------------------------------------------------------------

def apply_year_offset(
    records: list[dict[str, Any]], offset_years: int
) -> list[dict[str, Any]]:
    """Adjust record timestamps by *offset_years* years."""
    if not offset_years:
        return records
    adjusted = []
    for r in records:
        r_copy = dict(r)
        ts_str = r.get("timestamp")
        if ts_str:
            try:
                dt = datetime.datetime.fromisoformat(ts_str)
                new_year = dt.year + offset_years
                try:
                    new_dt = dt.replace(year=new_year)
                except ValueError:
                    new_dt = dt.replace(year=new_year, day=28)
                r_copy["timestamp"] = new_dt.isoformat()
                r_copy["epoch"] = int(new_dt.timestamp())
                r_copy["original_timestamp"] = ts_str
            except Exception:  # noqa: BLE001
                pass
        adjusted.append(r_copy)
    return adjusted


def get_current_data(offset_years: int = 0) -> dict[str, Any]:
    """Return the latest saved data, falling back to synthetic sample data."""
    data: dict[str, Any] | None = None

    last_sync = BASE_DIR / "data" / "last_sync.json"
    if last_sync.exists():
        try:
            data = json.loads(last_sync.read_text(encoding="utf-8"))
            data["is_synthetic"] = False
        except Exception:  # noqa: BLE001
            pass

    if data is None:
        sample_path = CORE_DIR / "examples" / "data_sintetico.json"
        if sample_path.exists():
            try:
                data = json.loads(sample_path.read_text(encoding="utf-8"))
                for r in data.get("records", []):
                    # normalise key names produced by the old service
                    if "mg/dL" in r and "mg_dL" not in r:
                        r["mg_dL"] = r["mg/dL"]
                    if "mmol/L" in r and "mmol_L" not in r:
                        r["mmol_L"] = r["mmol/L"]
                data["is_synthetic"] = True
            except Exception:  # noqa: BLE001
                pass

    if data is None:
        data = {
            "device": {"model": "demo", "serial": "DEMO-000000"},
            "count": 0,
            "records": [],
            "is_synthetic": True,
        }

    if offset_years and "records" in data:
        data["records"] = apply_year_offset(data["records"], offset_years)
        data["applied_year_offset"] = offset_years

    return data


# ---------------------------------------------------------------------------
# Clinical analytics
# ---------------------------------------------------------------------------

def compute_clinical_analytics(
    records: list[dict[str, Any]],
    target_min: int = 70,
    target_max: int = 180,
    severe_low: int = 54,
    severe_high: int = 250,
) -> dict[str, Any]:
    """
    Calculate international standard diabetes clinical indicators:
    TIR (5-tier), GMI/eA1c, Mean, SD, CV%, hypo/hyper counts, time-of-day slots.
    """
    empty: dict[str, Any] = {
        "total_count": 0,
        "mean_mg_dl": 0,
        "mean_mmol_l": 0,
        "gmi_percent": 0,
        "sd": 0,
        "cv_percent": 0,
        "cv_target_met": True,
        "target_range": {
            "min": target_min,
            "max": target_max,
            "severe_low": severe_low,
            "severe_high": severe_high,
        },
        "tir": {"very_low": 0, "low": 0, "in_range": 0, "high": 0, "very_high": 0},
        "tir_percentages": {"very_low": 0, "low": 0, "in_range": 0, "high": 0, "very_high": 0},
        "hypo_count": 0,
        "severe_hypo_count": 0,
        "hyper_count": 0,
        "severe_hyper_count": 0,
        "time_slots": {},
    }
    if not records:
        return empty

    values = [r["mg_dL"] for r in records if r.get("mg_dL", 0) > 0]
    n = len(values)
    if n == 0:
        return empty

    mean_mg = sum(values) / n
    mean_mmol = round(mean_mg / 18.0, 2)
    gmi = round(3.31 + 0.02392 * mean_mg, 1)

    variance = sum((x - mean_mg) ** 2 for x in values) / (n - 1 if n > 1 else 1)
    sd = round(variance ** 0.5, 1)
    cv = round((sd / mean_mg) * 100, 1) if mean_mg > 0 else 0

    very_low  = sum(1 for x in values if x < severe_low)
    low       = sum(1 for x in values if severe_low <= x < target_min)
    in_range  = sum(1 for x in values if target_min <= x <= target_max)
    high      = sum(1 for x in values if target_max < x <= severe_high)
    very_high = sum(1 for x in values if x > severe_high)

    tir = {"very_low": very_low, "low": low, "in_range": in_range,
           "high": high, "very_high": very_high}
    tir_pct = {k: round(v / n * 100, 1) for k, v in tir.items()}

    slots: dict[str, list[float]] = {
        "morning": [], "midday": [], "afternoon": [], "evening": [], "night": []
    }
    for r in records:
        ts_str = r.get("timestamp")
        if not ts_str:
            continue
        try:
            h = datetime.datetime.fromisoformat(ts_str).hour
            v = r["mg_dL"]
            if 6 <= h < 10:
                slots["morning"].append(v)
            elif 10 <= h < 14:
                slots["midday"].append(v)
            elif 14 <= h < 18:
                slots["afternoon"].append(v)
            elif 18 <= h < 23:
                slots["evening"].append(v)
            else:
                slots["night"].append(v)
        except Exception:  # noqa: BLE001
            pass

    time_slots_summary = {
        name: {
            "count": len(vals),
            "mean": round(sum(vals) / len(vals), 1) if vals else 0,
        }
        for name, vals in slots.items()
    }

    return {
        "total_count": n,
        "mean_mg_dl": round(mean_mg, 1),
        "mean_mmol_l": mean_mmol,
        "gmi_percent": gmi,
        "sd": sd,
        "cv_percent": cv,
        "cv_target_met": cv <= 36.0,
        "tir": tir,
        "tir_percentages": tir_pct,
        "hypo_count": very_low + low,
        "severe_hypo_count": very_low,
        "hyper_count": high + very_high,
        "severe_hyper_count": very_high,
        "target_range": {
            "min": target_min,
            "max": target_max,
            "severe_low": severe_low,
            "severe_high": severe_high,
        },
        "time_slots": time_slots_summary,
    }

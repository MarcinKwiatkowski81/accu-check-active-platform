"""Generate synthetic fixtures and a dataset with the same layout as real data.

Why this script exists
-----------------------
The 10-byte-per-record layout, the 36-byte segment header and the MDS response
structure are only credible if they come from real bytes. But the real bytes
**are a person's glucose readings** — health data with date and time that
identifies the routine (wake-up, meals, hypoglycaemia) and the physical device
(serial ``XXXXXXXXX``).

This script generates a synthetic dataset **structurally identical byte-for-byte**
to the real one:

* same APDU (``e7 00 ...``), same length, same fields;
* same 36-byte segment header with the counter, the "last segment" bit and
  ``u1`` calculated the same way;
* same 10-byte record layout: BCD year (century, year), month, day, hour,
  minute, BCD second, reserved, uint16 BE value in mg/dL;
* same MDS response with the 8 attributes, at the same offsets, with the same
  ``MODEL`` (``Roche`` / ``2102``) and ``fw-revision`` — only the serial and
  device clock are replaced.

The fixtures and ``examples/data_sintetico.json`` produced here are what the
repository tracks. For a fork that wants real data: delete the fixtures, delete
this script and use the actual meter.

Usage::

    python tools/make_synthetic_fixtures.py

Deterministic: the same seed always produces the same bytes.
"""

from __future__ import annotations

import json
import random
from datetime import datetime, timedelta
from pathlib import Path

#: Generator seed — changing this changes all bytes.
SEED = 20261021

#: Start and end of the period covered by the synthetic dataset.
PERIOD_START = datetime(2024, 1, 1, 0, 0, 0)
PERIOD_END = datetime(2024, 11, 30, 23, 59, 59)

#: Number of records and days with readings.
N_RECORDS = 121
N_MEASURED_DAYS = 60

#: Maximum records per segment (the meter splits into 80 + remainder).
MAX_RECORDS_PER_SEGMENT = 80

#: Serial and device clock used in the synthetic MDS response.
SYNTHETIC_SERIAL = "XXXXXXXXX"
SYNTHETIC_DEVICE_TIME = datetime(2024, 12, 1, 9, 15, 0)

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"
EXAMPLES = ROOT / "examples"


# ---------------------------------------------------------------------------
# Encoding
# ---------------------------------------------------------------------------


def bcd(value: int) -> int:
    """Encode an integer 0-99 as BCD (2 nibbles)."""
    if not 0 <= value <= 99:
        raise ValueError(f"out of BCD range: {value}")
    return ((value // 10) << 4) | (value % 10)


def encode_record(when: datetime, value_mgdl: int) -> bytes:
    """Codifica um registro no layout de 10 bytes do Accu-Chek Active.

    ``+0..+1`` BCD year (century, year) · ``+2`` month · ``+3`` day · ``+4`` hour ·
    ``+5`` minute · ``+6`` BCD second · ``+7`` reserved · ``+8..+9`` value.
    """
    return bytes(
        [
            bcd(when.year // 100),
            bcd(when.year % 100),
            bcd(when.month),
            bcd(when.day),
            bcd(when.hour),
            bcd(when.minute),
            bcd(when.second),
            0x00,
            (value_mgdl >> 8) & 0xFF,
            value_mgdl & 0xFF,
        ]
    )


# ---------------------------------------------------------------------------
# Data generation
# ---------------------------------------------------------------------------


#: (hour range, mean, SD) of glucose value in mg/dL.
#: Reproduces physiological behaviour: drop in early morning, postprandial
#: peak at lunch, and another rise in the evening.
VALUE_PROFILE = (
    ((0, 5), 96, 17),
    ((5, 9), 118, 21),
    ((9, 15), 143, 31),
    ((15, 18), 124, 24),
    ((18, 24), 139, 29),
)


def _value_for_hour(rng: random.Random, hour: int) -> int:
    """Draw a plausible glucose value for the given hour of the day.

    The floor is 60 mg/dL: hypoglycaemia events are injected deliberately
    later, so the final dataset has a controlled number of events.
    """
    for (start, end), mean, sd in VALUE_PROFILE:
        if start <= hour < end:
            return max(60, min(320, int(rng.gauss(mean, sd))))
    return 120


def synthetic_readings(
    count: int = N_RECORDS,
    days: int = N_MEASURED_DAYS,
    seed: int = SEED,
) -> list[tuple[datetime, int]]:
    """Generate plausible readings: routine times and realistic values.

    The routine is intentionally irregular: most days have two readings
    (fasting on waking and at night), some have three (with lunch),
    some have only one — and occasionally there is an early-morning reading
    that makes the dawn effect visible.
    """
    rng = random.Random(seed)
    span_days = (PERIOD_END.date() - PERIOD_START.date()).days
    measured = sorted(rng.sample(range(span_days), days))

    readings: list[tuple[datetime, int]] = []
    for day_offset in measured:
        day = PERIOD_START + timedelta(days=day_offset)
        profile = rng.random()
        if profile < 0.66:  # fasting + night
            hours = [rng.randint(5, 9), rng.randint(18, 23)]
        elif profile < 0.90:  # fasting + lunch + night
            morning = rng.randint(5, 9)
            # lunch is 2-3 h after fasting: this is the postprandial reading
            midday = min(15, morning + rng.randint(2, 3))
            hours = [morning, midday, rng.randint(18, 23)]
        elif profile < 0.97:  # single morning reading
            hours = [rng.randint(6, 11)]
        else:  # early morning — user woke up with symptoms
            hours = [rng.randint(1, 5)]

        for hour in hours:
            when = day.replace(
                hour=hour,
                minute=rng.randint(0, 59),
                second=rng.randint(0, 59),
            )
            readings.append((when, _value_for_hour(rng, hour)))

    readings.sort(key=lambda item: item[0])

    # Ajusta o total para exatamente `count` leituras, mantendo a ordem.
    if len(readings) > count:
        step = len(readings) / count
        readings = [readings[int(i * step)] for i in range(count)]
    while len(readings) < count:
        extra = readings[len(readings) % max(1, len(readings))]
        readings.append(extra)

    # Hypoglycaemia events: one severe and three mild, so the report has content.
    for position, value in ((17, 47), (64, 58), (92, 61), (110, 65)):
        readings[position] = (readings[position][0], value)

    readings.sort(key=lambda item: item[0])
    assert len(readings) == count, f"{len(readings)} != {count}"
    return readings


# ---------------------------------------------------------------------------
# APDU assembly
# ---------------------------------------------------------------------------


def build_segment(
    records: list[tuple[datetime, int]],
    *,
    already_sent: int,
    is_last: bool,
) -> bytes:
    """Build the APDU for a data segment (``0D 21``).

    The header is 36 bytes and records start at offset 36. Relevant fields:

    * offset 20-21: length of the data area (records + 14);
    * offset 26-29: ``u1`` — how many records were already sent;
    * offset 30-31: number of records in this segment;
    * offset 32-33: status — bit ``0x40`` marks the last segment;
    * offset 34-35: length of the record area.
    """
    payload = b"".join(encode_record(when, value) for when, value in records)
    count = len(records)
    status = 0x8000 | (0x4000 if is_last else 0x0000)
    u1 = (already_sent << 16) & 0xFFFFFFFF

    header = bytearray(36)
    header[0:4] = b"\xe7\x00\x00\x00"  # APDU + comprimento (preenchido depois)
    header[6:8] = (already_sent + 1).to_bytes(2, "big")  # invoke-id
    header[8:12] = b"\x01\x01\x01\x03"  # data-choice
    header[12:14] = b"\x00\x05"  # handle
    header[14:18] = b"\xff\xff\xff\xff"  # handle de contexto
    header[18:20] = b"\x0d\x21"  # EVENT_REPORT: segment data
    header[20:22] = (len(payload) + 14).to_bytes(2, "big")
    header[22:26] = (0).to_bytes(4, "big")  # u0
    header[26:30] = u1.to_bytes(4, "big")
    header[30:32] = count.to_bytes(2, "big")
    header[32:34] = status.to_bytes(2, "big")
    header[34:36] = len(payload).to_bytes(2, "big")

    apdu = bytes(header) + payload
    total = len(apdu)
    apdu = apdu[:2] + (total - 4).to_bytes(2, "big") + apdu[4:]
    return apdu


def build_mds_response(
    serial: str = SYNTHETIC_SERIAL,
    device_time: datetime = SYNTHETIC_DEVICE_TIME,
) -> bytes:
    """Build the MDS response (data-choice ``02 03``) with 8 attributes.

    The attribute list starts at **offset 18**: ``[attr-count(2)]``
    ``[list-length(2)]`` and, for each attribute, ``[class(2)][size(2)][value]``.
    """
    model = b"\x00\x06Roche\x00\x00\x042102"
    sys_id = bytes([0x00, 0x08, 0x00, 0x60, 0x19, 0x08, 0x37, 0x03, 0x92, 0x6E])
    dev_config_id = b"\x40\x40"

    entries = [
        (1, 0, f"serial-number: {serial}".encode("ascii")),
        (5, 0, b"fw-rev:   V02.04"),
        (5, 1, b"fw-rev:     V02.04"),
    ]
    prod_spec = (len(entries)).to_bytes(2, "big")
    body = b""
    for entry_type, language, text in entries:
        body += (
            entry_type.to_bytes(2, "big")
            + language.to_bytes(2, "big")
            + len(text).to_bytes(2, "big")
            + text
        )
    prod_spec += len(body).to_bytes(2, "big") + body

    time_abs = bytes(
        [
            bcd(device_time.year // 100),
            bcd(device_time.year % 100),
            bcd(device_time.month),
            bcd(device_time.day),
            bcd(device_time.hour),
            bcd(device_time.minute),
            bcd(device_time.second),
            0x00,
        ]
    )
    mds_time_info = bytes.fromhex("c0001f00ffffffff0064000000000000")
    reg_cert = bytes.fromhex("00020012020100080400000100022011020200020000")
    sys_type = bytes.fromhex("0001000410110002")

    attributes = [
        (0x0928, model),
        (0x0984, sys_id),
        (0x0A44, dev_config_id),
        (0x092D, prod_spec),
        (0x0987, time_abs),
        (0x0A45, mds_time_info),
        (0x0A4B, reg_cert),
        (0x0A5A, sys_type),
    ]

    body = b"".join(
        cls.to_bytes(2, "big") + len(value).to_bytes(2, "big") + value
        for cls, value in attributes
    )

    apdu = bytearray(18)
    apdu[0:4] = b"\xe7\x00\x00\x00"
    apdu[4:6] = b"\x00\xcc"
    apdu[6:8] = b"\x00\x01"  # invoke-id
    apdu[8:10] = b"\x02\x03"  # data-choice: resposta a um GET
    apdu[10:12] = b"\x00\xc6"
    apdu[12:14] = b"\x00\x00"
    apdu[14:16] = len(attributes).to_bytes(2, "big")
    apdu[16:18] = len(body).to_bytes(2, "big")

    result = bytes(apdu) + body
    return result[:2] + (len(result) - 4).to_bytes(2, "big") + result[4:]


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


def write_hex(path: Path, data: bytes) -> None:
    """Write an APDU as a hex string, one line, no spaces."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data.hex() + "\n", encoding="utf-8")


def write_example_json(readings: list[tuple[datetime, int]]) -> Path:
    """Write the synthetic dataset in the same format as ``src.cli dump``."""
    EXAMPLES.mkdir(parents=True, exist_ok=True)
    target = EXAMPLES / "data_sintetico.json"
    payload = {
        "device": {
            "vendor_id": 0x173A,
            "product_id": 0x21CC,
            "model": "2102",
            "serial": SYNTHETIC_SERIAL,
            "device_time": SYNTHETIC_DEVICE_TIME.isoformat(),
        },
        "read_at": datetime(2024, 12, 1, 9, 30, 0).isoformat(),
        "count": len(readings),
        "records": [
            {
                "index": index,
                "timestamp": when.isoformat(),
                "epoch": int(when.timestamp()),
                "mg/dL": value,
                "mmol/L": round(value / 18.0182, 3),
                "status": 0,
            }
            for index, (when, value) in enumerate(readings)
        ],
    }
    target.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return target


def main() -> None:
    """Generate the three fixtures and the example dataset."""
    readings = synthetic_readings()

    first = readings[:MAX_RECORDS_PER_SEGMENT]
    second = readings[MAX_RECORDS_PER_SEGMENT:]

    write_hex(
        FIXTURES / "segment_80.hex",
        build_segment(first, already_sent=0, is_last=False),
    )
    write_hex(
        FIXTURES / "segment_41.hex",
        build_segment(second, already_sent=len(first), is_last=True),
    )
    write_hex(FIXTURES / "mds_response.hex", build_mds_response())

    example = write_example_json(readings)

    print(f"segment_80.hex   {len(first)} records")
    print(f"segment_41.hex   {len(second)} records")
    print("mds_response.hex 8 attributes")
    print(f"{example.relative_to(ROOT)}  {len(readings)} readings")


if __name__ == "__main__":
    main()

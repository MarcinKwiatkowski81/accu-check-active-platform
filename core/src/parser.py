"""Decoding of ISO 11073-10417 structures received from the meter.

This module is **pure**: it receives bytes and returns dataclasses. No I/O.

Supported record layouts (auto-detected by :func:`detect_layout`):

* **10 bytes, value at +8** — Accu-Chek Active (``0x21cc``), confirmed from
  real captures.  Base offset 36::

      +0..+1  year (century, year, BCD)   e.g. 20 24 -> 2024
      +2      month  (BCD)
      +3      day    (BCD)
      +4      hour   (BCD)
      +5      minute (BCD)
      +6      second (BCD)
      +7      reserved (0x00)
      +8..+9  glucose value, uint16 BE, mg/dL

* **12 bytes, value at +8** — Accu-Chek Instant (``0x21d7``), confirmed
  by cross-referencing mySugr CSV export with raw USB captures.  Layout is
  identical to the Active through byte +9; bytes +10..+11 are extra flags::

      +0..+1  year (century, year, BCD)
      +2      month  (BCD)
      +3      day    (BCD)
      +4      hour   (BCD)
      +5      minute (BCD)
      +6      second (BCD)      ← same offset as Active, same BCD encoding
      +7      reserved / flags
      +8..+9  glucose value, uint16 BE, mg/dL   ← same offset as Active
      +10..+11 extra flags (0x0000 or status)

* **12 bytes, value at +10** — Accu-Chek Guide (``0x21d5``, used by
  emogenet).  Base offset 34, value after two extra bytes.

* **8 bytes, value at +6** — compact layout (no second, no flags)::

      +0..+5  year/month/day/hour/minute (BCD)
      +6..+7  glucose value, uint16 BE, mg/dL
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Final

from . import phdc

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Offsets dentro do APDU de dados "segment stream" (event-type 0D 21)
# ---------------------------------------------------------------------------

SEGMENT_U0_OFFSET: Final = 22
"""uint32 no offset 22 — devolvemos isto no ACK do segmento."""

SEGMENT_U1_OFFSET: Final = 26
"""uint32 no offset 26 — devolvemos isto no ACK do segmento."""

SEGMENT_ENTRY_COUNT_OFFSET: Final = 30
"""uint16 at offset 30 — number of records in this segment."""

SEGMENT_STATUS_OFFSET: Final = 32
"""Byte at offset 32 — bit ``0x40`` marks the last segment."""

#: Base offset of the first record inside the segment APDU, measured on real
#: Active captures: records start at byte 36 (after the 36-byte header).
SEGMENT_RECORD_BASE: Final = 36

#: Candidate base offsets for the first record. The one that produces the most
#: plausible dates wins.
RECORD_BASE_CANDIDATES: Final = (36, 34, 38, 32, 40, 30)

RECORD_SIZE: Final = 10
"""Default record size in bytes (measured on the Active). Used by tests."""

RECORD_DATE_OFFSET: Final = 0
"""Year (2 BCD bytes) + month, day, hour, minute."""

RECORD_SECOND_OFFSET: Final = 6
"""Second field, BCD.  Present and valid in 10-byte (Active) and 12-byte
(Instant) records; not present in 8-byte compact records."""

RECORD_VALUE_OFFSET: Final = 8
"""Default glucose value offset (10-byte Active records)."""

# ---------------------------------------------------------------------------
# Layout candidates: (record_size, value_offset)
#
# The detector scores every (candidate, base) combination and picks the one
# that decodes the most plausible records.  Order matters on ties: put the
# most common layouts first.
#
# Key rule: the second field (byte +6) is ONLY validated as BCD for
# record_size == 10 (Active). For all other sizes byte +6 is treated as an
# opaque flags field.
# ---------------------------------------------------------------------------
LAYOUT_CANDIDATES: Final[tuple[tuple[int, int], ...]] = (
    (10, 8),   # Accu-Chek Active  (21cc): 10 bytes, value at +8
    (12, 8),   # Accu-Chek Instant (21d7): 12 bytes, value at +8
    (12, 10),  # Accu-Chek Guide   (21d5): 12 bytes, value at +10
    (8,  6),   # compact layout:          8 bytes, value at +6
)

# Keep for backwards compatibility with any external code that referenced it.
RECORD_SIZE_CANDIDATES: Final = tuple(dict.fromkeys(s for s, _ in LAYOUT_CANDIDATES))

#: Bit ``0x40`` of the segment status byte: no more segments follow.
SEGMENT_STATUS_LAST: Final = 0x40

#: Status value meaning "valid record" (the C++ driver only exports status 0).
RECORD_STATUS_OK: Final = 0x0000

# ---------------------------------------------------------------------------
# Out-of-range sentinel values
# ---------------------------------------------------------------------------

VALUE_POSITIVE_INFINITY: Final = 0x07FE
"""``+INF`` — meter cannot read above this value (Tidepool clamp: 601 mg/dL)."""

VALUE_NEGATIVE_INFINITY: Final = 0x0802
"""``-INF`` — reading below the meter minimum (Tidepool clamp: 9 mg/dL)."""

VALUE_POSITIVE_INFINITY_CLAMP: Final = 601
"""Substituto para ``+INF``, em mg/dL (mesmo valor do driver do Tidepool)."""

VALUE_NEGATIVE_INFINITY_CLAMP: Final = 9
"""Substituto para ``-INF``, em mg/dL (mesmo valor do driver do Tidepool)."""

# ---------------------------------------------------------------------------
# Offsets dentro do APDU "config info" (event-type 0D 1C)
# ---------------------------------------------------------------------------

CONFIG_OBJECT_COUNT_OFFSET: Final = 24
"""uint16 at offset 24 — number of objects in the config info APDU."""

CONFIG_OBJECT_HEADER_SIZE: Final = 8
"""class(2) + handle(2) + attr-count(2) + size(2)."""

CONFIG_ATTR_HEADER_SIZE: Final = 4
"""class(2) + size(2)."""

# ---------------------------------------------------------------------------
# Offsets dentro da resposta a um GET (data-choice 02 03)
# ---------------------------------------------------------------------------

GET_ATTR_LIST_OFFSET: Final = 18
"""Start offset of the attribute list in a GET response."""

GET_ATTR_LIST_LENGTH_OFFSET: Final = 16
"""uint16 com o comprimento da lista de atributos."""

# ---------------------------------------------------------------------------
# Field decoding
# ---------------------------------------------------------------------------


def decode_bcd(byte: int) -> int:
    """Decode a standard BCD byte (high nibble = tens, low nibble = units).

    >>> decode_bcd(0x21)
    21
    >>> decode_bcd(0x10)
    10

    ``emogenet`` uses an equivalent but fragile approach (``sprintf("%02X")``
    followed by ``sscanf("%d")``), which breaks when any nibble exceeds 9.
    Here the arithmetic is done directly.
    """
    return (byte >> 4) * 10 + (byte & 0x0F)


def encode_bcd(value: int) -> int:
    """Encode an integer 0–99 as a standard BCD byte.

    >>> hex(encode_bcd(21))
    '0x21'
    >>> hex(encode_bcd(10))
    '0x10'
    """
    if not 0 <= value <= 99:
        raise ValueError(f"fora da faixa de BCD: {value}")
    return ((value // 10) << 4) | (value % 10)



def mgdl_to_mmol(value_mgdl: float) -> float:
    """Converte mg/dL para mmol/L (fator 18,0)."""
    return value_mgdl / 18.0


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Object:
    """A single object (class + handle) from the extended config info."""

    obj_class: int
    handle: int
    attributes: tuple[tuple[int, bytes], ...] = ()

    @property
    def class_name(self) -> str:
        """Nome MDC da classe do objeto."""
        return phdc.mdc_name(self.obj_class)


@dataclass
class ConfigInfo:
    """Parsed content of a "config info" APDU (``E7 00 … 0D 1C``)."""

    objects: list[Object] = field(default_factory=list)
    pm_store_handle: int | None = None
    num_segments: int | None = None
    raw: bytes = b""

    def find_attribute(self, attr_class: int) -> bytes | None:
        """Devolve o valor bruto do primeiro atributo com a classe pedida."""
        for obj in self.objects:
            for ac, value in obj.attributes:
                if ac == attr_class:
                    return value
        return None


@dataclass(frozen=True)
class GlucoseRecord:
    """Uma leitura de glicemia."""

    timestamp: datetime
    value_mgdl: int
    status: int = RECORD_STATUS_OK
    raw_status: int = 0
    index: int = 0
    out_of_range: str | None = None
    """``"high"``, ``"low"`` ou ``None`` — leitura fora da faixa do aparelho."""

    @property
    def value_mmol(self) -> float:
        """Valor convertido para mmol/L."""
        return mgdl_to_mmol(self.value_mgdl)

    @property
    def is_valid(self) -> bool:
        """True when the record represents a valid reading.

        The Active does not send a per-record status field (unlike the Guide),
        so every record is considered valid.
        """
        return self.status == RECORD_STATUS_OK

    def to_dict(self) -> dict[str, object]:
        """JSON-serialisable representation of this record."""
        data: dict[str, object] = {
            "index": self.index,
            "timestamp": self.timestamp.isoformat(),
            "epoch": int(self.timestamp.timestamp()),
            "mg/dL": self.value_mgdl,
            "mmol/L": round(self.value_mmol, 3),
            "status": self.status,
        }
        if self.out_of_range:
            data["out_of_range"] = self.out_of_range
        return data


@dataclass
class Segment:
    """Um segmento de dados recebido do aparelho."""

    records: list[GlucoseRecord] = field(default_factory=list)
    is_last: bool = False
    u0: int = 0
    u1: int = 0
    u2: int = 0
    raw: bytes = b""


# ---------------------------------------------------------------------------
# Parsers
# ---------------------------------------------------------------------------


def parse_config(buffer: bytes) -> ConfigInfo:
    """Parseia o APDU "config info" e extrai PM-Store e nº de segmentos.

    Layout follows ``emogenet``: from offset 24 comes the object count, and
    each object has an 8-byte header (``class, handle, attr-count, size``)
    followed by its attribute list (``class, size`` + value, repeated).
    """
    config = ConfigInfo(raw=bytes(buffer))

    if len(buffer) < CONFIG_OBJECT_COUNT_OFFSET + 2:
        raise ValueError(
            f"Config info buffer too short: {len(buffer)} byte(s), "
            f"expected >= {CONFIG_OBJECT_COUNT_OFFSET + 2}"
        )

    count = phdc.be16(buffer, CONFIG_OBJECT_COUNT_OFFSET)
    offset = CONFIG_OBJECT_COUNT_OFFSET + 4  # +4: pula count e o campo "length"

    for _ in range(count):
        if offset + CONFIG_OBJECT_HEADER_SIZE > len(buffer):
            logger.warning(
                "Config info truncated at offset %d (of %d object(s))",
                offset,
                count,
            )
            break

        obj_class = phdc.be16(buffer, offset)
        handle = phdc.be16(buffer, offset + 2)
        attr_count = phdc.be16(buffer, offset + 4)
        obj_size = phdc.be16(buffer, offset + 6)
        offset += CONFIG_OBJECT_HEADER_SIZE

        attributes: list[tuple[int, bytes]] = []
        attr_offset = offset
        for _ in range(attr_count):
            if attr_offset + CONFIG_ATTR_HEADER_SIZE > len(buffer):
                logger.warning("Attribute list truncated at offset %d", attr_offset)
                break
            attr_class = phdc.be16(buffer, attr_offset)
            attr_size = phdc.be16(buffer, attr_offset + 2)
            value_start = attr_offset + CONFIG_ATTR_HEADER_SIZE
            value = bytes(buffer[value_start : value_start + attr_size])
            attributes.append((attr_class, value))
            attr_offset += CONFIG_ATTR_HEADER_SIZE + attr_size

        config.objects.append(Object(obj_class, handle, tuple(attributes)))
        offset += obj_size

    for obj in config.objects:
        if obj.obj_class == phdc.MDC_MOC_VMO_PMSTORE:
            config.pm_store_handle = obj.handle
            for attr_class, value in obj.attributes:
                if attr_class == phdc.MDC_ATTR_NUM_SEG and len(value) >= 2:
                    config.num_segments = phdc.be16(value, 0)
            break

    logger.info(
        "Config: %d object(s), pm_store_handle=%s, num_segments=%s",
        len(config.objects),
        config.pm_store_handle,
        config.num_segments,
    )
    for obj in config.objects:
        logger.info(
            "  object %s (handle %d) with %d attribute(s)",
            obj.class_name,
            obj.handle,
            len(obj.attributes),
        )
    return config


def _decode_record_at(
    buffer: bytes,
    base: int,
    index: int,
    record_size: int = RECORD_SIZE,
    value_offset: int | None = None,
) -> GlucoseRecord | None:
    """Decode the record at *index* starting from *base*.

    *record_size* is the number of bytes per record.
    *value_offset* is the byte offset of the uint16 BE glucose value inside
    the record; if ``None`` the default for the record size is used.

    Returns ``None`` if the fields do not form a plausible date/value.
    """
    start = base + index * record_size
    end = start + record_size
    if end > len(buffer):
        return None

    cc = decode_bcd(buffer[start + RECORD_DATE_OFFSET + 0])
    yy = decode_bcd(buffer[start + RECORD_DATE_OFFSET + 1])
    mm = decode_bcd(buffer[start + RECORD_DATE_OFFSET + 2])
    dd = decode_bcd(buffer[start + RECORD_DATE_OFFSET + 3])
    hh = decode_bcd(buffer[start + RECORD_DATE_OFFSET + 4])
    mn = decode_bcd(buffer[start + RECORD_DATE_OFFSET + 5])

    if not (1 <= mm <= 12 and 1 <= dd <= 31 and hh <= 23 and mn <= 59):
        return None
    if yy > 99 or cc > 99:
        return None

    # Byte +6 is the second field for both 10-byte (Active) and 12-byte
    # (Instant) records — confirmed by comparing parsed timestamps against
    # a mySugr CSV export of the same device.
    # 8-byte records have no byte +6 at all.
    ss = 0
    if record_size >= 10:
        ss = decode_bcd(buffer[start + RECORD_SECOND_OFFSET])
        if ss > 59:
            return None

    # Determine value offset: explicit arg > per-layout default > RECORD_VALUE_OFFSET
    if value_offset is None:
        value_offset = dict(LAYOUT_CANDIDATES).get(record_size, RECORD_VALUE_OFFSET)
    if start + value_offset + 2 > len(buffer):
        return None
    value = phdc.be16(buffer, start + value_offset)

    # Reject clearly invalid glucose readings (meter range is 10-600 mg/dL)
    # unless they are the special +INF / -INF sentinels.
    if value == 0:
        return None
    if value not in (VALUE_POSITIVE_INFINITY, VALUE_NEGATIVE_INFINITY) and not (
        9 <= value <= 650
    ):
        return None

    year = cc * 100 + yy
    if year < 1900:  # device without century byte: assume 21st century
        year = 2000 + yy

    try:
        timestamp = datetime(year, mm, dd, hh, mn, ss)
    except ValueError:
        return None

    # Reject timestamps more than 24 hours in the future.
    # This filters out corrupted records with nonsense dates while tolerating
    # meter clocks that are slightly ahead of the PC clock.
    if timestamp > datetime.now() + timedelta(hours=24):
        return None

    out_of_range = None
    if value == VALUE_POSITIVE_INFINITY:
        value = VALUE_POSITIVE_INFINITY_CLAMP
        out_of_range = "high"
    elif value == VALUE_NEGATIVE_INFINITY:
        value = VALUE_NEGATIVE_INFINITY_CLAMP
        out_of_range = "low"

    return GlucoseRecord(
        timestamp=timestamp,
        value_mgdl=value,
        status=RECORD_STATUS_OK,
        index=index,
        out_of_range=out_of_range,
    )


def _score_layout(
    buffer: bytes, count: int, base: int, record_size: int, value_offset: int
) -> int:
    """Count records that decode plausibly for the given layout."""
    return sum(
        1
        for i in range(count)
        if _decode_record_at(buffer, base, i, record_size, value_offset) is not None
    )


# Keep the old name as an alias so existing tests don't break.
def _score_base(buffer: bytes, count: int, base: int) -> int:
    return _score_layout(buffer, count, base, RECORD_SIZE, RECORD_VALUE_OFFSET)


def detect_layout(buffer: bytes, count: int) -> tuple[int, int, int] | None:
    """Discover the record layout by plausibility scoring.

    Tries every combination from :data:`LAYOUT_CANDIDATES` ×
    :data:`RECORD_BASE_CANDIDATES` and returns
    ``(base, record_size, value_offset)`` for the combination that cleanly
    decodes the most records.  Returns ``None`` if nothing works.  On a tie
    the first candidate pair in :data:`LAYOUT_CANDIDATES` wins.
    """
    best: tuple[int, int, int] | None = None
    best_score = 0
    for record_size, val_off in LAYOUT_CANDIDATES:
        for base in RECORD_BASE_CANDIDATES:
            score = _score_layout(buffer, count, base, record_size, val_off)
            logger.debug(
                "base=%d size=%d val_off=%d: %d/%d plausible",
                base, record_size, val_off, score, count,
            )
            if score > best_score:
                best_score = score
                best = (base, record_size, val_off)
    if best is None:
        return None
    logger.info(
        "Record layout: base=%d size=%d value_offset=%d (%d/%d records plausible)",
        best[0], best[1], best[2], best_score, count,
    )
    return best


def detect_record_base(buffer: bytes, count: int) -> int | None:
    """Backwards-compatible wrapper — returns only the base offset.

    Existing code and tests that call this function continue to work.
    """
    result = detect_layout(buffer, count)
    return result[0] if result else None


def parse_get_response(buffer: bytes) -> list[tuple[int, bytes]]:
    """Parseia a resposta a um GET (``data-choice 02 03``).

    The attribute list starts at offset 18; each attribute is
    ``[class(2)][size(2)][value(size)]``. The total list length is at offset 16.
    """
    attributes: list[tuple[int, bytes]] = []
    if len(buffer) < GET_ATTR_LIST_OFFSET:
        raise ValueError(
            f"GET response buffer too short: {len(buffer)} byte(s)"
        )

    length = phdc.be16(buffer, GET_ATTR_LIST_LENGTH_OFFSET)
    offset = GET_ATTR_LIST_OFFSET
    end = min(offset + length, len(buffer))

    while offset + CONFIG_ATTR_HEADER_SIZE <= end:
        attr_class = phdc.be16(buffer, offset)
        attr_size = phdc.be16(buffer, offset + 2)
        value_start = offset + CONFIG_ATTR_HEADER_SIZE
        if value_start + attr_size > len(buffer):
            logger.warning("Attribute truncated at offset %d", value_start)
            break
        attributes.append(
            (attr_class, bytes(buffer[value_start : value_start + attr_size]))
        )
        offset = value_start + attr_size

    return attributes


#: Nomes das entradas de "production spec" (ISO 11073-20601), na ordem em
#: que o aparelho as usa (mesma lista do ``utils.js`` do Tidepool).
PROD_SPEC_ENTRIES: Final = (
    "unspecified",
    "serial-number",
    "part-number",
    "hw-revision",
    "sw-revision",
    "fw-revision",
    "protocol-revision",
    "prod-spec-gmdn",
)

#: Header of each "production spec" entry: type(2) + language(2) + text-length(2).
PROD_SPEC_ENTRY_HEADER_SIZE: Final = 6


def parse_production_spec(value: bytes) -> dict[str, str]:
    """Parseia o atributo ``MDC_ATTR_ID_PROD_SPECN``.

    Layout medido nos bytes reais do Active
    (``docs/captures/sessao-01/dump2.log``)::

        [contagem(2)][comprimento-total(2)]
        [tipo(2)][?2][tamanho(2)][texto(tamanho)]   x contagem

    O ``tipo`` segue a tabela ``prd_spec_type`` do ISO 11073-20601 (a mesma
    do ``utils.js`` do Tidepool): 1 = ``serial-number``, 5 = ``fw-revision``.
    The ``?`` field (2 bytes) appears to be a language code and is ignored.
    """
    entries: dict[str, str] = {}
    if len(value) < 4:
        return entries

    count = phdc.be16(value, 0)
    offset = 4
    for _ in range(count):
        if offset + PROD_SPEC_ENTRY_HEADER_SIZE > len(value):
            break
        type_index = phdc.be16(value, offset)
        length = phdc.be16(value, offset + 4)
        start = offset + PROD_SPEC_ENTRY_HEADER_SIZE
        if start + length > len(value):
            break
        text = bytes(value[start : start + length]).decode("ascii", errors="replace")
        name = (
            PROD_SPEC_ENTRIES[type_index]
            if type_index < len(PROD_SPEC_ENTRIES)
            else f"entry-{type_index}"
        )
        entries.setdefault(name, text.strip())
        offset = start + length

    return entries


def parse_segment(buffer: bytes) -> Segment:
    """Parse a segment data APDU (``E7 00 ... 0D 21``)."""
    segment = Segment(raw=bytes(buffer))

    if len(buffer) < SEGMENT_ENTRY_COUNT_OFFSET + 2:
        raise ValueError(
            f"Segment buffer too short: {len(buffer)} byte(s), "
            f"expected >= {SEGMENT_ENTRY_COUNT_OFFSET + 2}"
        )

    count = phdc.be16(buffer, SEGMENT_ENTRY_COUNT_OFFSET)
    has_u0 = len(buffer) >= SEGMENT_U0_OFFSET + 4
    has_u1 = len(buffer) >= SEGMENT_U1_OFFSET + 4
    segment.u0 = phdc.be32(buffer, SEGMENT_U0_OFFSET) if has_u0 else 0
    segment.u1 = phdc.be32(buffer, SEGMENT_U1_OFFSET) if has_u1 else 0
    segment.u2 = count
    segment.is_last = bool(
        len(buffer) > SEGMENT_STATUS_OFFSET
        and buffer[SEGMENT_STATUS_OFFSET] & SEGMENT_STATUS_LAST
    )

    if count == 0:
        logger.info("Segment is empty (0 records)")
        return segment

    layout = detect_layout(buffer, count)
    if layout is None:
        logger.warning("Could not locate records in segment buffer")
        return segment

    base, record_size, value_offset = layout
    for i in range(count):
        record = _decode_record_at(buffer, base, i, record_size, value_offset)
        if record is None:
            logger.warning(
                "Record %d unreadable (base=%d, size=%d, val_off=%d)",
                i, base, record_size, value_offset,
            )
            continue
        segment.records.append(record)
    logger.info(
        "Segment: %d/%d records decoded, last=%s, layout=base%d/size%d/val+%d",
        len(segment.records),
        count,
        segment.is_last,
        base,
        record_size,
        value_offset,
    )
    for record in segment.records:
        logger.info(
            "  %s => %d mg/dL (%.3f mmol/L) status=0x%04x",
            record.timestamp.isoformat(),
            record.value_mgdl,
            record.value_mmol,
            record.status,
        )
    return segment

"""Logging utilities: ``logging`` setup and buffer hexdump.

Project log format (fixed, to allow easy capture parsing)::

    [2026-10-21 11:20:33.123] INFO  src.device: OUT 000000  45 30 00 02 ...

Hexdump uses 16 bytes per line, offset on the left and ASCII on the right.
"""

from __future__ import annotations

import logging
import time
from typing import Final

LOG_FORMAT: Final = "[%(asctime)s.%(msecs)03d] %(levelname)-5s %(name)s: %(message)s"
LOG_DATEFMT: Final = "%Y-%m-%d %H:%M:%S"

_BYTES_PER_LINE: Final = 16


def setup_logging(verbose: bool = False) -> None:
    """Configure the root ``logging`` for the project.

    ``verbose=True`` raises the level to ``DEBUG``; default is ``INFO``.
    """
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format=LOG_FORMAT,
        datefmt=LOG_DATEFMT,
    )
    # pyusb is too verbose at DEBUG level.
    logging.getLogger("usb.core").setLevel(logging.INFO)


def hexdump(data: bytes, base_offset: int = 0, show_ascii: bool = True) -> str:
    """Return a multi-line hexdump of ``data``.

    Each line has the offset (8 hex digits), bytes in hex separated by spaces,
    and the ASCII representation on the right (``.`` for non-printable bytes).
    """
    if not data:
        return "<empty>"

    lines: list[str] = []
    for start in range(0, len(data), _BYTES_PER_LINE):
        chunk = data[start : start + _BYTES_PER_LINE]
        hex_part = " ".join(f"{b:02x}" for b in chunk)
        hex_part = hex_part.ljust(_BYTES_PER_LINE * 3 - 1)
        ascii_part = ""
        if show_ascii:
            ascii_part = "".join(chr(b) if 0x20 <= b < 0x7F else "." for b in chunk)
            ascii_part = ascii_part.ljust(_BYTES_PER_LINE)
        lines.append(f"{base_offset + start:08x}  {hex_part}  |{ascii_part}|")
    return "\n".join(lines)


def log_hex(
    logger: logging.Logger,
    direction: str,
    data: bytes,
    label: str = "",
    base_offset: int = 0,
) -> None:
    """Log a buffer as a hexdump, prefixed with direction and timestamp.

    ``direction`` should be ``"OUT"`` (sent) or ``"IN"`` (received).
    """
    stamp = time.monotonic()
    prefix = f"{direction} {label}".rstrip()
    logger.debug("%s @%.6f\n%s", prefix, stamp, hexdump(data, base_offset))


def log_apdu(
    logger: logging.Logger,
    direction: str,
    data: bytes,
    label: str = "",
) -> None:
    """Log an APDU, identifying its type from the header when possible."""
    from . import phdc

    try:
        apdu_type, invoke_id = phdc.parse_apdu_header(data)
    except ValueError:
        apdu_type, invoke_id = 0, 0

    name = {
        phdc.APDU_TYPE_ASSOCIATION_REQUEST: "ASSOC_REQ",
        phdc.APDU_TYPE_ASSOCIATION_RESPONSE: "ASSOC_RESP",
        phdc.APDU_TYPE_ASSOCIATION_RELEASE_REQUEST: "RELEASE_REQ",
        phdc.APDU_TYPE_ASSOCIATION_RELEASE_RESPONSE: "RELEASE_RESP",
        phdc.APDU_TYPE_PRESENTATION_APDU: "DATA",
    }.get(apdu_type, f"0x{apdu_type:04X}")

    extra = f" invoke={invoke_id}" if invoke_id else ""
    log_hex(logger, direction, data, f"{name}{extra} {label}".strip())

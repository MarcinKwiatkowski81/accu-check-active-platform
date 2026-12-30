"""Association handshake with the meter (APDUs ``E2``/``E3``/``E7``).

Implemented flow (identical to ``emogenet/accuchek``, phases 1–9)::

    1. control transfer GET_STATUS
    2. IN  — pairing request from the meter      (E2 00)
    3. OUT — pairing confirmation                 (E3 00 + 44 B)
    4. IN  — config info (extended configuration)
    5. OUT — config received confirmation         (E7 00 … 02 01 … 0D 1C)
    6. OUT — MDS attribute request                (E7 00 … 01 03)
    7. IN  — MDS response (model, serial, device clock)
    8. OUT — action request GET_INFO              (E7 00 … 01 07 … 0C 0D)
    9. IN  — action response

⚠️ The **meter** initiates the association: step 2 is a read, not a write.
If the meter screen shows "transferring data", the request is already queued.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

from . import phdc
from .device import Device, DeviceTimeoutError
from .parser import (
    ConfigInfo,
    decode_bcd,
    parse_config,
    parse_get_response,
    parse_production_spec,
)

logger = logging.getLogger(__name__)

#: Read attempts for the pairing request. The meter **initiates** association
#: and sends the request once, right after the USB connection is made.
#: Empty reads (ZLP) or timeouts mean the request is no longer buffered.
PAIRING_REQUEST_ATTEMPTS: Final = 100

#: Delay between pairing-request read attempts.
PAIRING_REQUEST_DELAY: Final = 0.2


class ProtocolError(RuntimeError):
    """The meter replied in an unexpected way.

    The original message is usually useful; the hexdump was already logged at
    DEBUG level.
    """


@dataclass
class DeviceInfo:
    """Meter identification, read from the MDS attribute list (handle 0)."""

    model: str | None = None
    serial: str | None = None
    device_time: str | None = None
    raw_attributes: dict[str, bytes] = field(default_factory=dict)


@dataclass
class Session:
    """State of an open session with the meter."""

    device: Device
    invoke_id: int = 0
    config: ConfigInfo | None = None
    pm_store_handle: int | None = None
    num_segments: int | None = None
    info: DeviceInfo = field(default_factory=DeviceInfo)

    def next_invoke_id(self) -> int:
        """Return the next invoke-id to use in a request.

        The protocol rule is: the next request must use ``invoke_id + 1``.
        Getting this wrong causes the meter to **silently drop the session**.
        """
        return self.invoke_id + 1

    def sync_invoke_id(self, response: bytes) -> int:
        """Atualiza o invoke-id a partir da resposta recebida (offset 6)."""
        _, invoke_id = phdc.parse_apdu_header(response)
        logger.debug("response invoke-id: %d", invoke_id)
        self.invoke_id = invoke_id
        return invoke_id


def associate(dev: Device, deadline: float | None = None) -> Session:
    """Run the full association handshake and return a session ready for reading.

    Raises :class:`ProtocolError` if any response is not what is expected.

    ``deadline`` is an absolute ``time.monotonic()`` deadline for waiting for
    the pairing request; if omitted, the full attempt budget is used.
    """
    session = Session(device=dev)

    # --- step 1: GET_STATUS (control transfer) ---------------------------
    logger.info("step 1: GET_STATUS (control transfer)")
    dev.control_get_status()

    # --- step 2: pairing request (sent by the meter) ---------------------
    logger.info("step 2: reading pairing request")
    request = _read_pairing_request(dev, deadline)
    apdu_type, _ = phdc.parse_apdu_header(request)
    if apdu_type != phdc.APDU_TYPE_ASSOCIATION_REQUEST:
        raise ProtocolError(
            f"expected pairing request (E2 00), got 0x{apdu_type:04X}: "
            f"{request.hex()}"
        )

    # --- step 3: pairing confirmation ------------------------------------
    logger.info("step 3: sending pairing confirmation")
    dev.bulk_out(phdc.association_response())

    # --- step 4: config info ---------------------------------------------
    logger.info("step 4: reading config info")
    config_raw = dev.read_apdu()
    session.sync_invoke_id(config_raw)
    session.config = parse_config(config_raw)
    session.pm_store_handle = session.config.pm_store_handle
    session.num_segments = session.config.num_segments

    if session.pm_store_handle is None:
        raise ProtocolError(
            "PM-Store object (MDC_MOC_VMO_PMSTORE) not found in config info; "
            f"objects seen: {[o.class_name for o in session.config.objects]}"
        )

    # --- step 5: config received confirmation ----------------------------
    logger.info("step 5: sending config received confirmation")
    dev.bulk_out(phdc.config_confirmation(session.invoke_id))

    # --- steps 6 and 7: MDS attributes (model, serial, device clock) -----
    logger.info("step 6: requesting MDS attributes")
    dev.bulk_out(phdc.get_request(handle=0, invoke_id=session.next_invoke_id()))

    logger.info("step 7: reading MDS response")
    mds_raw = dev.read_apdu()
    session.sync_invoke_id(mds_raw)
    session.info = parse_mds_info(mds_raw)

    logger.info(
        "meter: model=%s serial=%s device_time=%s",
        session.info.model,
        session.info.serial,
        session.info.device_time,
    )

    # --- step 8: action request GET_INFO ---------------------------------
    logger.info("step 8: action request GET_INFO")
    dev.bulk_out(
        phdc.action_request(
            handle=session.pm_store_handle,
            action=phdc.ACTION_TYPE_MDC_ACT_SEG_GET_INFO,
            action_args=phdc.ACTION_ARGS_SEG_GET_INFO,
            invoke_id=session.next_invoke_id(),
        )
    )

    logger.info("step 9: reading action response")
    action_raw = dev.read_apdu()
    session.sync_invoke_id(action_raw)

    return session


def _read_pairing_request(dev: Device, deadline: float | None = None) -> bytes:
    """Read the pairing request, ignoring empty reads and timeouts.

    The Accu-Chek Active **re-sends** the association request (``E2 00``)
    approximately every second while waiting for the host confirmation, so
    keeping the read loop open until it arrives is sufficient. ZLPs that
    arrive first are discarded.
    """
    for attempt in range(1, PAIRING_REQUEST_ATTEMPTS + 1):
        if deadline is not None and time.monotonic() >= deadline:
            break
        try:
            request = dev.bulk_in()
        except DeviceTimeoutError:
            logger.debug("attempt %d: nothing on IN endpoint (timeout)", attempt)
            continue
        if request:
            return request
        logger.debug("attempt %d: empty read (ZLP)", attempt)
        time.sleep(PAIRING_REQUEST_DELAY)

    raise ProtocolError(
        "meter did not send the pairing request (E2 00) within the deadline. "
        "Leave the meter on the data-transfer screen and try again; if the "
        "meter is idle, power-cycle it to restart the association request."
    )


def parse_mds_info(buffer: bytes) -> DeviceInfo:
    """Extract model, serial and device time from the MDS GET-response APDU.

    The GET response carries an attribute list at offset 18 (measured on real
    Active captures). Each attribute is ``[class(2)][size(2)][value]``.
    """
    info = DeviceInfo()
    try:
        attributes = parse_get_response(buffer)
    except ValueError as exc:
        logger.warning("Could not parse MDS response: %s", exc)
        return info

    for attr_class, value in attributes:
        info.raw_attributes[phdc.mdc_name(attr_class)] = value

        if attr_class == phdc.MDC_ATTR_ID_MODEL:
            info.model = _extract_model(value)
        elif attr_class == phdc.MDC_ATTR_ID_PROD_SPECN:
            info.serial = _extract_serial(value)
        elif attr_class == phdc.MDC_ATTR_TIME_ABS:
            info.device_time = _format_device_time(value)

    if not info.model:
        for attr_class, value in attributes:
            if attr_class == phdc.MDC_ATTR_ID_LABEL_STRING:
                info.model = _decode_text(value)
                break

    return info


def _extract_model(value: bytes) -> str | None:
    """Extract the meter model from the ``MDC_ATTR_ID_MODEL`` attribute.

    On the Active the attribute carries two MDER strings: the manufacturer
    (``"Roche"``) and the model number (``"2102"``). The model is what matters.
    """
    texts = _decode_mder_strings(value)
    for text in texts:
        if any(char.isdigit() for char in text):
            return text
    return texts[0] if texts else None


def _extract_serial(value: bytes) -> str | None:
    """Extract the serial number from the meter's "production spec" attribute.

    The meter sends the value pre-labelled (``"serial-number: XXXXXXXXX"``);
    the label prefix is stripped and the remainder is returned.
    """
    entries = parse_production_spec(value)
    text = entries.get("serial-number", "")
    if not text:
        return None
    # Strip the "serial-number: " (or similar) prefix that the meter prepends.
    stripped = re.sub(r"^[^:]*:\s*", "", text).strip()
    match = re.search(r"\d+", stripped)
    if match:
        return match.group(0)
    return stripped or None


def _format_device_time(value: bytes) -> str | None:
    """Formata o atributo ``MDC_ATTR_TIME_ABS`` (BCD, 7 bytes)."""
    if len(value) < 7:
        return None
    parts = [decode_bcd(byte) for byte in value[:7]]
    try:
        when = datetime(
            parts[0] * 100 + parts[1], parts[2], parts[3], parts[4], parts[5], parts[6]
        )
    except ValueError:
        return value.hex()
    return when.isoformat()


def _decode_mder_strings(value: bytes) -> list[str]:
    """Extract strings from an MDER OCTET STRING (``[length(2)][text]``)."""
    strings: list[str] = []
    offset = 0
    while offset + 2 <= len(value):
        length = phdc.be16(value, offset)
        offset += 2
        if length == 0 or offset + length > len(value):
            break
        text = bytes(value[offset : offset + length]).decode("ascii", errors="replace")
        strings.append(text.strip("\x00").strip())
        offset += length
    return strings


def _decode_text(value: bytes) -> str | None:
    """Try to decode a plain-text attribute (MDER wraps it in a raw OCTET STRING)."""
    if not value:
        return None
    try:
        text = value.decode("ascii", errors="strict").strip("\x00").strip()
    except UnicodeDecodeError:
        return None
    return text or None

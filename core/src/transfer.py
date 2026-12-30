"""PM-Store data-segment transfer.

Flow (phases 10–14 of ``emogenet/accuchek``)::

    10. OUT — action request TRIG_XFER      (E7 00 … 01 07 … 0C 1C)
    11. IN  — segment stream                (E7 00 … 02 01 … 0D 21)
    12. OUT — segment ACK                   (E7 00 … 02 01 … 0D 21 … 00 80)
    13. OUT — release request               (E4 00 + 00 00)
    14. IN  — release response              (E5 00)

The segment stream is a loop: the meter sends one segment, the host
confirms with an ACK, and the meter sends the next until the final segment
(bit ``0x40`` set in the segment status byte).
"""

from __future__ import annotations

import logging

import usb.core

from . import phdc
from .association import ProtocolError, Session
from .parser import GlucoseRecord, parse_segment

logger = logging.getLogger(__name__)

#: Safety cap for the segment loop (prevents an infinite loop).
MAX_SEGMENTS = 64


def read_records(session: Session) -> list[GlucoseRecord]:
    """Trigger the transfer and return all glucose records.

    Raises :class:`ProtocolError` on any unexpected response.
    """
    dev = session.device
    if session.pm_store_handle is None:
        raise ProtocolError("session has no PM-Store: call associate() first")

    # --- step 10: TRIG_XFER ------------------------------------------------
    logger.info("step 10: action request TRIG_XFER")
    dev.bulk_out(
        phdc.action_request(
            handle=session.pm_store_handle,
            action=phdc.ACTION_TYPE_MDC_ACT_SEG_TRIG_XFER,
            action_args=phdc.ACTION_ARGS_SEG_TRIG_XFER,
            invoke_id=session.next_invoke_id(),
        )
    )

    # --- step 10b: TRIG_XFER response header --------------------------------
    # Before segments arrive, the meter responds to TRIG_XFER with a 22-byte
    # APDU (action-type = TRIG_XFER at offset 14, data-response at offset 20).
    # If data-response is 3 ("segment is empty") there is nothing to read.
    logger.info("step 10b: reading TRIG_XFER response header")
    header = dev.read_apdu()
    session.sync_invoke_id(header)

    if len(header) >= 22:
        data_response = phdc.be16(header, 20)
        if data_response != phdc.DATA_RESPONSE_TRANSFER_SUCCESSFUL:
            if data_response == phdc.DATA_RESPONSE_SEGMENT_EMPTY:
                logger.info("meter responded: segment is empty")
                return []
            raise ProtocolError(
                "Failed to retrieve segment: "
                f"{phdc.data_response_name(data_response)}"
            )
        action = phdc.be16(header, 14)
        if action != phdc.ACTION_TYPE_MDC_ACT_SEG_TRIG_XFER:
            raise ProtocolError(
                f"unexpected TRIG_XFER response: action-type 0x{action:04X} "
                f"(expected 0x{phdc.ACTION_TYPE_MDC_ACT_SEG_TRIG_XFER:04X})"
            )
    else:
        logger.warning("TRIG_XFER response header too short: %d byte(s)", len(header))

    # --- steps 11 and 12: segment loop -----------------------------------
    records: list[GlucoseRecord] = []
    for index in range(MAX_SEGMENTS):
        logger.info("step 11: reading segment %d", index)
        raw = dev.read_apdu()
        session.sync_invoke_id(raw)

        segment = parse_segment(raw)
        records.extend(segment.records)

        logger.info("step 12: ACK for segment %d", index)
        dev.bulk_out(
            phdc.segment_ack(
                invoke_id=session.invoke_id,
                store_handle=session.pm_store_handle,
                u0=segment.u0,
                u1=segment.u1,
                u2=segment.u2,
            )
        )

        if segment.is_last:
            logger.info(
                "segment %d is the last (%d record(s) total)",
                index,
                len(records),
            )
            break
    else:
        logger.warning("segment limit of %d reached", MAX_SEGMENTS)

    logger.info("total of %d record(s) read", len(records))
    return records


def release(session: Session) -> None:
    """Close the association cleanly (steps 13 and 14).

    Failures here do not invalidate already-read data — they are only logged.
    """
    dev = session.device
    logger.info("step 13: release request")
    try:
        dev.bulk_out(phdc.release_request())
    except (OSError, usb.core.USBError, RuntimeError) as exc:  # pragma: no cover
        logger.warning("failed to send release request: %s", exc)
        return

    logger.info("step 14: release response")
    try:
        dev.read_apdu()
    except (OSError, usb.core.USBError, RuntimeError) as exc:  # pragma: no cover
        logger.warning("failed to read release response: %s", exc)

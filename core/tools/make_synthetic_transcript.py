#!/usr/bin/env python3
"""Generate a **synthetic** protocol transcript of the session with the meter.

The transcript reproduces the full APDU exchange (association, config info,
MDS attributes, GET_INFO, TRIG_XFER, segments, release) using a **fake
device** that replays the bytes. The project code
(``src/association.py``, ``src/transfer.py``, ``src/device.py``) runs
unchanged — only the USB backend is swapped out.

Why it exists: real captures contain glucose readings (health data) and the
meter serial number, so they are **not** published. This transcript shows the
same log format, byte-for-byte comparable with the real one, without any
personal data.

Usage::

    python tools/make_synthetic_transcript.py
"""

from __future__ import annotations

import logging
import pathlib
import sys
from datetime import datetime

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from src import phdc  # noqa: E402
from src.association import associate  # noqa: E402
from src.device import Device, Endpoints  # noqa: E402
from src.logging_utils import LOG_FORMAT, setup_logging  # noqa: E402
from src.transfer import read_records, release  # noqa: E402

FIXTURES = REPO_ROOT / "tests" / "fixtures"
OUTPUT_DIR = REPO_ROOT / "docs" / "captures" / "synthetic-example"
OUTPUT_LOG = OUTPUT_DIR / "dump-synthetic.log"

#: Config info (270 bytes) captured from the real meter. These are **protocol
#: data** — the PM-Store and metric descriptions — with no personal data.
#: Config info (270 bytes) from the real meter.
CONFIG_INFO_HEX = (
    "e700010a01080000010101020000ffffffff0d1c00f84040000500f20006000100"
    "040024092f0004000272700a460002f0400996000208520a55000c000200080990"
    "00080a4c00020006000200040024092f0004000271d00a460002f0400996000208"
    "520a55000c00020008099000080a4c0002000500030003001e092f0004008071d8"
    "0a460002f0400a55000c00020008099000080a660002000500040003001e092f00"
    "04008072480a460002f0480a55000c00020008099000080a490002003d00050008"
    "00460a4d0002082009430002000009410004000005dc094400040000007a095300"
    "0200000a570012001050617469656e7420526573756c7473000951000200040a63"
    "000400005dc0"
)

#: Pairing request (54 bytes) sent by the meter.
#: Pairing request (54 bytes) sent by the meter.
PAIRING_REQUEST_HEX = (
    "e2000032800000000001002a507900268000000080008000000000000000008000"
    "000008000000000000000000400001010000000000"
)

#: GET_INFO action response (422 bytes) with the 4 PM-Store segments
#: (Gluc, Ctrl, Err, Meal). The 3 timestamps in it are replaced with those
#: from the synthetic dataset — on the real meter they are real dates.
#: GET_INFO response (422 bytes) with 4 segments.
ACTION_RESPONSE_HEX = (
    "e70001a201a000020207019a00050c0d01940004019000000008005e0922000200"
    "000a4e00168000000100100006000272700001000100040a4c0002095300020000"
    "099200082020010322071200098a00082023082812422600097b0004000000790a"
    "640004000138800a58000c000a504d536567476c75632000010008005e09220002"
    "00010a4e00168000000100100006000271d00002000100040a4c00020953000200"
    "00099200080000000000000000098a00080000000000000000097b000400000000"
    "0a640004000138800a58000c000a504d5365674374726c2000020008005e092200"
    "0200020a4e00168000000100100005008071d80003000100040a66000209530002"
    "0000099200082020062301314500098a00082020062301314500097b0004000000"
    "010a640004000138800a58000c000a504d5365674572726f7200030008005e0922"
    "000200030a4e00168000000100100005008072480004000100040a490002095300"
    "020000099200080000000000000000098a00080000000000000000097b00040000"
    "00000a640004000138800a58000c000a504d536567434d65616c"
)

#: Real timestamps embedded in ACTION_RESPONSE_HEX that are replaced
#: with synthetic dataset timestamps.
TIMESTAMP_PATCHES = (
    ("20200103220712", "20240101074649"),  # first reading
    ("20230828124226", "20241129055216"),  # last reading
    ("20200623013145", "20240101074649"),  # error segment
)


def _patch_timestamps(data: bytes) -> bytes:
    """Replace ACTION_RESPONSE timestamps with synthetic dataset timestamps."""
    for real, fake in TIMESTAMP_PATCHES:
        old = bytes.fromhex(real)
        new = bytes.fromhex(fake)
        if old not in data:
            raise SystemExit(f"marker {real} not found in response")
        data = data.replace(old, new)
    return data


class FakeUsbDevice:
    """Fake ``usb.core.Device`` that replays APDUs.

    Implements only what :class:`src.device.Device` uses: ``read``,
    ``write`` and ``ctrl_transfer``.
    """

    def __init__(self, script: list[bytes]) -> None:
        #: Responses the meter "sends", in the order they are requested.
        self._pending: list[bytes] = list(script)
        self._chunks: list[bytes] = []
        self.written: list[bytes] = []

    # -- helpers ------------------------------------------------------------

    def _queue(self, payload: bytes) -> None:
        """Queue a response, split into 64-byte packets."""
        for start in range(0, len(payload), 64):
            self._chunks.append(payload[start : start + 64])

    def feed(self, payload: bytes) -> None:
        """Enqueue a response for the next read."""
        self._queue(payload)

    # -- interface do pyusb -------------------------------------------------

    def read(self, endpoint: int, size: int, timeout: int | None = None) -> bytes:
        if not self._chunks:
            # No data: the meter "sent nothing". The real Device would raise
            # USBTimeoutError; here we return a ZLP, which is what the real
            # meter does while waiting.
            return b""
        return self._chunks.pop(0)

    def write(self, endpoint: int, data: bytes, timeout: int | None = None) -> int:
        self.written.append(bytes(data))
        self._dispatch(bytes(data))
        return len(data)

    def ctrl_transfer(
        self,
        request_type: int,
        request: int,
        value: int,
        index: int,
        length: int,
        timeout: int | None = None,
    ) -> bytes:
        return b"\x00\x00"

    # -- meter state machine ------------------------------------------------

    def _dispatch(self, request: bytes) -> None:
        """Queue the response the meter gives to each host request."""
        apdu_type = int.from_bytes(request[:2], "big")

        if apdu_type == phdc.APDU_TYPE_ASSOCIATION_RESPONSE:
            self.feed(bytes.fromhex(CONFIG_INFO_HEX))
            return
        if apdu_type == phdc.APDU_TYPE_ASSOCIATION_RELEASE_REQUEST:
            release = phdc.APDU_TYPE_ASSOCIATION_RELEASE_RESPONSE.to_bytes(2, "big")
            self.feed(release + b"\x00\x02\x00\x00")
            return
        if apdu_type != phdc.APDU_TYPE_PRESENTATION_APDU or len(request) < 16:
            return

        # offset 8-9: data-choice.  01 03 = GET,  01 07 = ACTION.
        data_choice = request[8:10]
        if data_choice == b"\x01\x03":
            self.feed(self._mds_response)
            return
        if data_choice == b"\x01\x07":
            # offset 14-15: action-type.
            action = int.from_bytes(request[14:16], "big")
            if action == phdc.ACTION_TYPE_MDC_ACT_SEG_GET_INFO:
                self.feed(_patch_timestamps(bytes.fromhex(ACTION_RESPONSE_HEX)))
            elif action == phdc.ACTION_TYPE_MDC_ACT_SEG_TRIG_XFER:
                self.feed(self._trig_xfer_header)
                self.feed(self._segment_1)
                self.feed(self._segment_2)

    # -- payloads -----------------------------------------------------------

    @property
    def _mds_response(self) -> bytes:
        return bytes.fromhex(
            (FIXTURES / "mds_response.hex").read_text(encoding="utf-8").strip()
        )

    @property
    def _segment_1(self) -> bytes:
        return bytes.fromhex(
            (FIXTURES / "segment_80.hex").read_text(encoding="utf-8").strip()
        )

    @property
    def _segment_2(self) -> bytes:
        return bytes.fromhex(
            (FIXTURES / "segment_41.hex").read_text(encoding="utf-8").strip()
        )

    @property
    def _trig_xfer_header(self) -> bytes:
        """22-byte TRIG_XFER response header."""
        return bytes.fromhex("e7000012001000030207000a00050c1c000400000000")


def build_device() -> Device:
    """Build a :class:`src.device.Device` on top of the fake backend."""
    fake = FakeUsbDevice([])
    dev = Device(fake, Endpoints(in_ep=0x82, out_ep=0x01), timeout_ms=5000)
    dev._fake = fake  # type: ignore[attr-defined]
    return dev


def main() -> int:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    handler = logging.FileHandler(OUTPUT_LOG, mode="w", encoding="utf-8")
    handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt="%Y-%m-%d %H:%M:%S"))
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    root.addHandler(handler)
    setup_logging(verbose=True)
    logging.getLogger("usb.core").setLevel(logging.INFO)

    dev = build_device()
    fake: FakeUsbDevice = dev._fake  # type: ignore[attr-defined]

    # The meter sends the pairing request right away, preceded by ZLPs
    # (what the Accu-Chek Active does while waiting for confirmation).
    fake.feed(b"")
    fake.feed(b"")
    fake.feed(b"")
    fake.feed(b"")
    fake.feed(bytes.fromhex(PAIRING_REQUEST_HEX))

    started = datetime.now().astimezone()
    session = associate(dev)
    records = read_records(session)
    release(session)

    handler.flush()
    root.removeHandler(handler)
    handler.close()

    print(f"{OUTPUT_LOG.relative_to(REPO_ROOT)}: {len(records)} record(s)")
    print(f"  model={session.info.model} serial={session.info.serial}")
    print(f"  device_time={session.info.device_time}")
    print(f"  started={started.isoformat(timespec='seconds')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

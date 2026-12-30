"""USB layer — the only module in the project that imports ``usb`` (pyusb).

Isolating pyusb here makes it easy to write tests with mocks: the rest of
the client only speaks to the :class:`Device` interface defined here.

Supported devices (all use the same ISO/IEEE 11073-20601 PHDC protocol):
* Accu-Chek Active  — VID 0x173A, PID 0x21CC
* Accu-Chek Instant — VID 0x173A, PID 0x21D7

References:
* ISO/IEEE 11073-20601 — PHDC transport layer.
* ``emogenet/accuchek`` — same flow, using libusb-1.0 directly.
"""

from __future__ import annotations

import errno
import logging
from dataclasses import dataclass
from enum import Enum
from types import TracebackType
from typing import Final, Self

import usb.core
import usb.util

from .logging_utils import log_hex

logger = logging.getLogger(__name__)

VID_ROCHE: Final = 0x173A
"""Roche USB vendor ID."""


class DeviceModel(Enum):
    """Known Accu-Chek glucometer models and their USB product IDs."""

    ACTIVE = 0x21CC
    """Accu-Chek Active."""

    INSTANT = 0x21D7
    """Accu-Chek Instant."""

    @property
    def pid(self) -> int:
        """USB product ID for this model."""
        return self.value

    @property
    def display_name(self) -> str:
        """Human-readable model name."""
        return {
            DeviceModel.ACTIVE: "Accu-Chek Active",
            DeviceModel.INSTANT: "Accu-Chek Instant",
        }[self]

    @classmethod
    def from_pid(cls, pid: int) -> DeviceModel | None:
        """Return the model for a given PID, or None if unknown."""
        for member in cls:
            if member.pid == pid:
                return member
        return None


# Keep these aliases for backwards compatibility with existing callers.
DEFAULT_VID: Final = VID_ROCHE
DEFAULT_PID: Final = DeviceModel.ACTIVE.pid

DEFAULT_TIMEOUT_MS: Final = 5000
"""Generous timeout: the device handshake is slow."""

DEFAULT_INTERFACE: Final = 0
"""Interface 0 — the only one, PHDC class (15)."""

MAX_BULK_PACKET: Final = 64
"""Maximum bulk packet size for the device."""

MAX_EMPTY_READS: Final = 5
"""Consecutive empty reads before giving up on completing an APDU."""


class DeviceNotFoundError(RuntimeError):
    """No Roche device with the expected VID/PID was found."""


class DeviceOpenError(RuntimeError):
    """The device was found but could not be opened or claimed."""


class DeviceTimeoutError(RuntimeError):
    """The IN endpoint read timed out with no data."""


class DeviceIOError(RuntimeError):
    """USB I/O failure (stale handle, device disconnected, etc.)."""


@dataclass(frozen=True)
class Endpoints:
    """Bulk endpoints used by the PHDC interface.

    Endpoint numbers vary between Roche models (the ``emogenet`` article
    documents this explicitly), so they are read from the descriptor rather
    than hard-coded.
    """

    in_ep: int
    out_ep: int


class Device:
    """An open and claimed Roche glucometer.

    Use as a context managerr de contexto::

        with Device.open() as dev:
            dev.bulk_out(b"\\xe2\\x00")
    """

    def __init__(
        self,
        dev: usb.core.Device,
        endpoints: Endpoints,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
    ) -> None:
        self._dev = dev
        self.endpoints = endpoints
        self.timeout_ms = timeout_ms

    # -- construction -------------------------------------------------------

    @classmethod
    def open(
        cls,
        model: DeviceModel | None = None,
        interface: int = DEFAULT_INTERFACE,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
        # Legacy keyword arguments kept for backwards compatibility.
        vid: int = VID_ROCHE,
        pid: int | None = None,
    ) -> Device:
        """Find, open, and claim the device.

        If *model* is ``None`` (the default), every known model is tried in
        turn and the first one found is used.  Pass an explicit
        :class:`DeviceModel` to restrict to a single PID.

        Raises :class:`DeviceNotFoundError` if no device is connected and
        :class:`DeviceOpenError` if claiming the interface fails.
        """
        # Resolve which PIDs to try.
        if pid is not None:
            # Legacy call-site: open(pid=0x21CC)
            candidates = [pid]
        elif model is not None:
            candidates = [model.pid]
        else:
            candidates = [m.pid for m in DeviceModel]

        dev = None
        for candidate_pid in candidates:
            dev = usb.core.find(idVendor=vid, idProduct=candidate_pid)
            if dev is not None:
                break

        if dev is None:
            id_str = ", ".join(
                f"{vid:04x}:{p:04x}" for p in candidates
            )
            raise DeviceNotFoundError(
                f"No device found ({id_str}). "
                "Is the meter connected via USB and showing the data-transfer screen?"
            )

        # On Linux the kernel may have bound the cdc_acm or usbhid driver.
        # Detach it before claiming the interface so bulk transfers work.
        try:
            if dev.is_kernel_driver_active(interface):
                logger.info(
                    "Detaching kernel driver from interface %d", interface
                )
                dev.detach_kernel_driver(interface)
        except (NotImplementedError, usb.core.USBError):
            pass

        try:
            dev.set_configuration()
        except (usb.core.USBError, NotImplementedError) as exc:
            logger.debug("set_configuration: %s", exc)

        try:
            usb.util.claim_interface(dev, interface)
        except (usb.core.USBError, NotImplementedError) as exc:
            raise DeviceOpenError(
                f"Could not claim interface {interface}: {exc}\n"
                "Hint: install the udev rule or run with sudo."
            ) from exc

        endpoints = _read_endpoints(dev, interface)
        detected_model = DeviceModel.from_pid(dev.idProduct)
        logger.info(
            "Device opened: %s (%s), endpoints IN=0x%02x OUT=0x%02x",
            _describe(dev),
            detected_model.display_name if detected_model else "unknown model",
            endpoints.in_ep,
            endpoints.out_ep,
        )
        return cls(dev, endpoints, timeout_ms)

    @property
    def model(self) -> DeviceModel | None:
        """The detected model, or None if the PID is not in :class:`DeviceModel`."""
        return DeviceModel.from_pid(self._dev.idProduct)

    @property
    def vid(self) -> int:
        """USB vendor ID of the open device."""
        return int(self._dev.idVendor)

    @property
    def pid(self) -> int:
        """USB product ID of the open device."""
        return int(self._dev.idProduct)

    # -- I/O ----------------------------------------------------------------

    def bulk_out(self, data: bytes) -> int:
        """Send *data* on the OUT endpoint. Returns the number of bytes sent."""
        logger.debug("-> %d byte(s) to OUT", len(data))
        try:
            sent = self._dev.write(
                self.endpoints.out_ep, data, timeout=self.timeout_ms
            )
        except usb.core.USBError as exc:
            raise DeviceIOError(f"Write to OUT endpoint failed: {exc}") from exc
        log_hex(logger, "OUT", bytes(data[:sent]))
        return int(sent)

    def bulk_in(self, size: int = MAX_BULK_PACKET) -> bytes:
        """Read from the IN endpoint. Returns the bytes received.

        Raises :class:`DeviceTimeoutError` if the device sends nothing within
        ``timeout_ms``. A read returning **0 bytes** is a ZLP (zero-length
        packet) meaning "nothing yet" — that is not a timeout.
        """
        logger.debug("<- reading up to %d byte(s) from IN", size)
        try:
            data = self._dev.read(self.endpoints.in_ep, size, timeout=self.timeout_ms)
        except usb.core.USBError as exc:
            if isinstance(exc, usb.core.USBTimeoutError) or (
                exc.errno == errno.ETIMEDOUT
            ):
                raise DeviceTimeoutError(
                    f"No data on IN endpoint within {self.timeout_ms} ms"
                ) from exc
            raise DeviceIOError(f"Read from IN endpoint failed: {exc}") from exc
        data = bytes(data)
        log_hex(logger, "IN", data)
        return data

    def control_get_status(self) -> bytes:
        """Issue GET_STATUS (control transfer IN) — first phase of the handshake."""
        request_type = 0x80 | 0x00 | 0x80  # STANDARD | DEVICE | IN
        try:
            data = self._dev.ctrl_transfer(
                request_type, 0x00, 0, 0, 2, timeout=self.timeout_ms
            )
        except usb.core.USBError as exc:
            raise DeviceIOError(f"GET_STATUS failed: {exc}") from exc
        data = bytes(data)
        log_hex(logger, "IN", data, "GET_STATUS")
        return data

    def read_apdu(self) -> bytes:
        """Read a **complete** APDU, assembling 64-byte bulk packets.

        The device sends large APDUs (the config-info is ~270 bytes) across
        multiple 64-byte bulk packets. A single read returns only the first
        packet; we keep reading until we have as many bytes as the APDU
        header (bytes 2–3, big-endian, exclusive of the first 4 bytes)
        declares.
        """
        data = self.bulk_in()
        if len(data) < 4:
            return data

        total = int.from_bytes(data[2:4], "big") + 4
        empty_reads = 0
        while len(data) < total:
            chunk = self.bulk_in()
            if not chunk:
                empty_reads += 1
                if empty_reads >= MAX_EMPTY_READS:
                    logger.warning(
                        "Incomplete APDU: %d of %d byte(s)", len(data), total
                    )
                    break
                continue
            empty_reads = 0
            data += chunk

        if len(data) > total:
            logger.warning(
                "APDU larger than declared: %d byte(s) for %d", len(data), total
            )
        return data

    # -- lifecycle ----------------------------------------------------------

    def close(self) -> None:
        """Release the interface and close the handle. Idempotent."""
        try:
            usb.util.release_interface(self._dev, DEFAULT_INTERFACE)
        except Exception as exc:  # noqa: BLE001
            logger.debug("release_interface: %s", exc)
        try:
            usb.util.dispose_resources(self._dev)
        except Exception as exc:  # noqa: BLE001
            logger.debug("dispose_resources: %s", exc)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def __repr__(self) -> str:
        return f"<Device {_describe(self._dev)}>"


def _read_endpoints(dev: usb.core.Device, interface: int) -> Endpoints:
    """Discover the bulk IN/OUT endpoints on *interface*."""
    cfg = dev.get_active_configuration()
    intf = cfg[(interface, 0)]

    in_ep = out_ep = None
    for endpoint in intf:
        if endpoint.bEndpointAddress & usb.util.ENDPOINT_IN:
            in_ep = endpoint.bEndpointAddress
        else:
            out_ep = endpoint.bEndpointAddress

    if in_ep is None or out_ep is None:
        raise DeviceOpenError(
            f"Interface {interface} has no bulk IN/OUT endpoints "
            f"(in={in_ep}, out={out_ep})"
        )
    return Endpoints(in_ep=in_ep, out_ep=out_ep)


def _describe(dev: usb.core.Device) -> str:
    """Short human-readable description of the device, for logging."""
    try:
        product = usb.util.get_string(dev, dev.iProduct) or "?"
    except (usb.core.USBError, ValueError):  # pragma: no cover
        product = "?"
    return (
        f"{dev.idVendor:04x}:{dev.idProduct:04x} {product} "
        f"(bus {dev.bus}, addr {dev.address})"
    )

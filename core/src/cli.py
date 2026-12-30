"""Entry point for the command-line client — ``python -m src.cli``."""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
import webbrowser
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from . import __version__
from .analysis import analyze, load_dataset
from .association import ProtocolError, Session, associate
from .device import (
    Device,
    DeviceIOError,
    DeviceModel,
    DeviceNotFoundError,
    DeviceOpenError,
)
from .logging_utils import setup_logging
from .report import terminal_summary, write_report
from .transfer import read_records, release

logger = logging.getLogger("src.cli")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.cli",
        description=(
            "Read blood glucose measurements from Roche Accu-Chek meters over USB."
        ),
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="log a full hex dump of every byte sent and received (DEBUG)",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"accuchek {__version__}",
    )
    parser.add_argument(
        "--model",
        choices=["active", "instant", "auto"],
        default="auto",
        help=(
            "meter model to connect to: 'active' (PID 21cc), 'instant' (PID 21d7), "
            "or 'auto' to try every known model (default: auto)"
        ),
    )

    sub = parser.add_subparsers(dest="command", required=True)

    dump = sub.add_parser("dump", help="read measurements and save as JSON")
    dump.add_argument(
        "--out",
        type=Path,
        default=None,
        help="output file (default: stdout)",
    )
    dump.add_argument(
        "--include-device",
        action="store_true",
        help="include device information in the JSON output",
    )

    info = sub.add_parser("info", help="show device information and exit")
    probe = sub.add_parser(
        "probe",
        help="perform only the association handshake with full hex dump (diagnostics)",
    )

    show = sub.add_parser(
        "show",
        help="print a statistical summary of a readings JSON file",
    )
    show.add_argument(
        "--data",
        type=Path,
        default=Path("data.json"),
        help="JSON file produced by 'dump' (default: data.json)",
    )

    report = sub.add_parser(
        "report",
        help="generate a self-contained HTML report from a readings JSON file",
    )
    report.add_argument(
        "--data",
        type=Path,
        default=Path("data.json"),
        help="JSON file produced by 'dump' (default: data.json)",
    )
    report.add_argument(
        "--out",
        type=Path,
        default=Path("report.html"),
        help="HTML output file (default: report.html)",
    )
    report.add_argument(
        "--title",
        default="Blood glucose report",
        help="report title",
    )
    report.add_argument(
        "--open",
        action="store_true",
        help="open the report in the default browser when done",
    )

    for sub_parser in (dump, info, probe):
        sub_parser.add_argument(
            "--wait",
            type=float,
            default=0.0,
            metavar="SECONDS",
            help=(
                "wait up to N seconds for the meter to appear (useful when "
                "connecting the USB cable while the command is already running)"
            ),
        )
    return parser


def _dump_payload(records, session, dev: Device, include_device: bool) -> dict:
    payload: dict = {
        "device": {
            "vendor_id": dev.vid,
            "product_id": dev.pid,
            "model": session.info.model,
            "serial": session.info.serial,
            "device_time": session.info.device_time,
        },
        "read_at": datetime.now().isoformat(),
        "count": len(records),
        "records": [r.to_dict() for r in records],
    }
    if not include_device:
        payload.pop("device")
    return payload


def cmd_dump(args: argparse.Namespace) -> int:
    """Read the meter and save measurements as JSON."""

    def run() -> tuple[list, object, Device]:
        dev = Device.open(model=_resolve_model(args))
        with dev:
            session = associate(dev, deadline=_deadline(args))
            try:
                records = read_records(session)
            finally:
                release(session)
        return records, session, dev

    records, session, dev = _with_retry(args, run)

    payload = _dump_payload(records, session, dev, args.include_device)
    text = json.dumps(payload, indent=2, ensure_ascii=False)

    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
        logger.info("%d record(s) saved to %s", len(records), args.out)
    else:
        print(text)
    return 0


def cmd_info(args: argparse.Namespace) -> int:
    """Connect, read the meter identification, and exit."""

    def run() -> Session:
        with Device.open(model=_resolve_model(args)) as dev:
            return associate(dev, deadline=_deadline(args))

    session = _with_retry(args, run)
    info = session.info
    print(f"Model:        {info.model or '(not reported)'}")
    print(f"Serial:       {info.serial or '(not reported)'}")
    print(f"Device time:  {info.device_time or '(not reported)'}")
    print(f"PM-Store:     handle {session.pm_store_handle}")
    print(f"Segments:     {session.num_segments}")
    if info.raw_attributes:
        print("\nMDS attributes:")
        for name, value in info.raw_attributes.items():
            print(f"  {name}: {value.hex()}")
    return 0


def cmd_probe(args: argparse.Namespace) -> int:
    """Perform only the association handshake with full hex dump (diagnostics).

    Useful for comparing our traffic against a usbmon capture.
    """

    def run() -> Session:
        with Device.open(model=_resolve_model(args)) as dev:
            session = associate(dev, deadline=_deadline(args))
            logger.info(
                "handshake ok: pm_store=%s segments=%s",
                session.pm_store_handle,
                session.num_segments,
            )
            release(session)
            return session

    _with_retry(args, run)
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    """Print a statistical summary of a readings JSON file."""
    analysis = analyze(load_dataset(args.data))
    print(terminal_summary(analysis))
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    """Generate a self-contained HTML report."""
    analysis = analyze(load_dataset(args.data))
    target = write_report(analysis, args.out, args.title)
    logger.info("report written to %s", target)
    print(f"Report: {target.resolve()}")
    if args.open:
        _open_browser(target)
    return 0


def _open_browser(path: Path) -> None:
    """Open the report in the default browser (best effort)."""
    webbrowser.open(path.resolve().as_uri())


def _resolve_model(args: argparse.Namespace) -> DeviceModel | None:
    """Translate the ``--model`` CLI argument to a :class:`DeviceModel`."""
    choice = getattr(args, "model", "auto")
    return {
        "active": DeviceModel.ACTIVE,
        "instant": DeviceModel.INSTANT,
        "auto": None,
    }[choice]


def _deadline(args: argparse.Namespace) -> float | None:
    """Absolute monotonic time limit to wait for the meter, or ``None``."""
    wait = getattr(args, "wait", 0.0) or 0.0
    if wait <= 0:
        return None
    return time.monotonic() + wait


def _with_retry[T](args: argparse.Namespace, run: Callable[[], T]) -> T:
    """Run *run*, retrying until the meter is ready or the deadline passes.

    The Accu-Chek sends its association request only right after the USB
    connection. With ``--wait``, the command stays alive: each attempt
    re-opens the device from scratch because reconnecting the cable assigns
    a new USB address.
    """
    deadline = _deadline(args)
    if deadline is None:
        return run()

    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            return run()
        except (
            DeviceNotFoundError,
            DeviceOpenError,
            DeviceIOError,
            ProtocolError,
        ) as exc:
            last_error = exc
            logger.warning("%s -- retrying in 1 s", exc)
            time.sleep(1)

    raise SystemExit(f"Could not communicate with the meter: {last_error}")


def main(argv: list[str] | None = None) -> int:
    """Entry point. Returns the process exit code."""
    args = _build_parser().parse_args(argv)
    setup_logging(args.verbose)

    handlers = {
        "dump": cmd_dump,
        "info": cmd_info,
        "probe": cmd_probe,
        "show": cmd_show,
        "report": cmd_report,
    }

    try:
        return handlers[args.command](args)
    except DeviceNotFoundError as exc:
        logger.error("%s", exc)
        return 2
    except DeviceOpenError as exc:
        logger.error("%s", exc)
        logger.error(
            "Hint: /dev/bus/usb is not writable by regular users -- "
            "either run with sudo or install the udev rule:\n"
            "  sudo cp core/udev/99-accuchek.rules /etc/udev/rules.d/\n"
            "  sudo udevadm control --reload-rules && sudo udevadm trigger"
        )
        return 3
    except KeyboardInterrupt:
        logger.warning("interrupted by user")
        return 130


if __name__ == "__main__":
    sys.exit(main())

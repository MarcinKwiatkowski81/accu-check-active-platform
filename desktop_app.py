"""Native PyQt6 desktop dashboard for Accu-Chek glucose meters."""

from __future__ import annotations

import csv
import html
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QTextDocument
from PyQt6.QtPrintSupport import QPrintDialog, QPrinter
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

import accu_service
from desktop_storage import SQLiteStore
from desktop_i18n import RANGE_TRANSLATION_KEYS, TRANSLATIONS, translate
from desktop_timeline import aggregate_timeline, linear_trend

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB_PATH = BASE_DIR / "data" / "accu_check.sqlite3"
RANGE_COLORS = {
    "very_low": QColor("#ef4444"),
    "low": QColor("#f97316"),
    "in_range": QColor("#10b981"),
    "high": QColor("#f59e0b"),
    "very_high": QColor("#dc2626"),
}
RANGE_ORDER = ("very_low", "low", "in_range", "high", "very_high")
CSV_RANGE_LABELS = {
    "very_low": "Severe Hypo",
    "low": "Low",
    "in_range": "In Target Range",
    "high": "High",
    "very_high": "Severe Hyper",
}
RESOLUTION_TRANSLATION_KEYS = {
    "hourly": "hourly",
    "daily": "daily",
    "3day": "three_days",
    "weekly": "weekly",
    "monthly": "monthly",
}


def _reading_value(record: dict[str, Any]) -> float:
    return float(record.get("mg_dL", record.get("mg/dL", 0)))


def _category(value: float, settings: dict[str, int]) -> str:
    if value < settings["severe_low"]:
        return "very_low"
    if value < settings["target_min"]:
        return "low"
    if value <= settings["target_max"]:
        return "in_range"
    if value <= settings["severe_high"]:
        return "high"
    return "very_high"


class NumericTableWidgetItem(QTableWidgetItem):
    def __init__(self, text: str, sort_value: float) -> None:
        super().__init__(text)
        self.sort_value = sort_value

    def __lt__(self, other: QTableWidgetItem) -> bool:
        if isinstance(other, NumericTableWidgetItem):
            return self.sort_value < other.sort_value
        return super().__lt__(other)


class SyncWorker(QThread):
    result_ready = pyqtSignal(dict)

    def run(self) -> None:
        try:
            result = accu_service.read_device_records(persist_json=False)
        except Exception as exc:
            result = {"success": False, "error": str(exc)}
        self.result_ready.emit(result)


class TargetRangeDialog(QDialog):
    def __init__(
        self,
        settings: dict[str, int],
        language: str,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.language = language
        self.setWindowTitle(translate("target_dialog", language))
        self.setMinimumWidth(360)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.inputs: dict[str, QSpinBox] = {}
        ranges = {
            "target_min": ("target_min", 40, 150),
            "target_max": ("target_max", 100, 350),
            "severe_low": ("severe_low", 30, 70),
            "severe_high": ("severe_high", 180, 400),
        }
        for key, (label_key, minimum, maximum) in ranges.items():
            field = QSpinBox()
            field.setRange(minimum, maximum)
            field.setValue(settings[key])
            field.setSuffix(" mg/dL")
            self.inputs[key] = field
            form.addRow(translate(label_key, language), field)
        layout.addLayout(form)
        layout.addWidget(
            QLabel(
                translate("target_note", language)
            )
        )

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(
            translate("ok", language)
        )
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(
            translate("cancel", language)
        )
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self) -> dict[str, int]:
        return {key: field.value() for key, field in self.inputs.items()}

    def _accept_if_valid(self) -> None:
        values = self.values()
        if not (
            values["severe_low"] < values["target_min"]
            < values["target_max"] < values["severe_high"]
        ):
            QMessageBox.warning(
                self,
                translate("invalid_range", self.language),
                translate("invalid_range_text", self.language),
            )
            return
        self.accept()


class ChartWidget(QWidget):
    """Small dependency-free chart widget for overview trends and profiles."""

    def __init__(self, kind: str, title_key: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.kind = kind
        self.title_key = title_key
        self.language = "en"
        self.resolution = "daily"
        self.records: list[dict[str, Any]] = []
        self.stats: dict[str, Any] = {}
        self.settings: dict[str, int] = {}
        self.setMinimumHeight(230)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_data(
        self,
        records: list[dict[str, Any]],
        stats: dict[str, Any],
        settings: dict[str, int],
        language: str,
        resolution: str,
    ) -> None:
        self.records = records
        self.stats = stats
        self.settings = settings
        self.language = language
        self.resolution = resolution
        self.update()

    def paintEvent(self, _event: Any) -> None:
        painter = QPainter(self)
        painter.setClipRect(_event.rect())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#111827"))
        painter.setPen(QColor("#e5e7eb"))
        painter.setFont(QFont("Sans Serif", 10, QFont.Weight.DemiBold))
        title = translate(self.title_key, self.language)
        if self.kind == "timeline":
            resolution_name = translate(
                RESOLUTION_TRANSLATION_KEYS[self.resolution], self.language
            )
            title = (
                f"{translate(self.title_key, self.language)} • {resolution_name} - "
                f"{translate('smoothed_readouts', self.language)}"
            )
        painter.drawText(16, 23, title)

        chart = self.rect().adjusted(
            48, 56 if self.kind == "timeline" else 42, -16, -30
        )
        if chart.width() < 40 or chart.height() < 40:
            return

        if self.kind in {"tir", "hourly", "slots"}:
            self._draw_bars(painter, chart)
        else:
            self._draw_timeline(painter, chart)

    def _draw_timeline(self, painter: QPainter, chart: Any) -> None:
        points = aggregate_timeline(self.records, self.resolution)
        if not points:
            self._draw_empty(painter, chart)
            return

        values = [_reading_value(record) for record in self.records]
        low = min(40, self.settings.get("severe_low", 54) - 10)
        high = max(max(values), self.settings.get("severe_high", 250)) + 20
        high = max(high, low + 10)

        def y_for(value: float) -> float:
            return chart.bottom() - (
                (value - low) / (high - low) * chart.height()
            )

        minimum = self.settings.get("target_min", 70)
        maximum = self.settings.get("target_max", 180)
        painter.fillRect(
            chart.left(),
            int(y_for(maximum)),
            chart.width(),
            max(1, int(y_for(minimum) - y_for(maximum))),
            QColor(16, 185, 129, 26),
        )
        painter.setPen(QPen(QColor("#374151"), 1, Qt.PenStyle.DotLine))
        for fraction in (0.0, 0.5, 1.0):
            y = chart.bottom() - fraction * chart.height()
            painter.drawLine(int(chart.left()), int(y), int(chart.right()), int(y))

        first_timestamp = points[0]["timestamp"]
        last_timestamp = points[-1]["timestamp"]
        span_seconds = (last_timestamp - first_timestamp).total_seconds()

        def x_for(timestamp: datetime) -> float:
            if span_seconds <= 0:
                return chart.left() + chart.width() / 2
            elapsed = (timestamp - first_timestamp).total_seconds()
            return chart.left() + elapsed / span_seconds * chart.width()

        smooth_path = QPainterPath()
        for index, point in enumerate(points):
            x = x_for(point["timestamp"])
            y = y_for(point["value"])
            if index == 0:
                smooth_path.moveTo(x, y)
            else:
                smooth_path.lineTo(x, y)
        painter.setPen(QPen(QColor("#60a5fa"), 2))
        painter.drawPath(smooth_path)

        trend = linear_trend(points)
        if trend is not None:
            trend_path = QPainterPath()
            trend_path.moveTo(x_for(trend[0][0]), y_for(trend[0][1]))
            trend_path.lineTo(x_for(trend[1][0]), y_for(trend[1][1]))
            painter.setPen(QPen(QColor("#f9fafb"), 1.5, Qt.PenStyle.DashLine))
            painter.drawPath(trend_path)

        painter.setPen(Qt.PenStyle.NoPen)
        raw_records = []
        for record in self.records:
            try:
                timestamp = datetime.fromisoformat(str(record.get("timestamp", "")))
                if timestamp.tzinfo is not None:
                    timestamp = timestamp.astimezone().replace(tzinfo=None)
            except ValueError:
                continue
            raw_records.append((timestamp, _reading_value(record)))
        painter.setPen(Qt.PenStyle.NoPen)
        stride = max(1, len(raw_records) // 240)
        for index, (timestamp, value) in enumerate(raw_records):
            if index % stride:
                continue
            x = x_for(timestamp)
            point_color = QColor(RANGE_COLORS[_category(value, self.settings)])
            point_color.setAlpha(190)
            painter.setBrush(point_color)
            painter.drawEllipse(int(x - 2), int(y_for(value) - 2), 4, 4)

        painter.setFont(QFont("Sans Serif", 7))
        painter.setPen(QColor("#93c5fd"))
        painter.setBrush(QColor("#93c5fd"))
        painter.drawEllipse(16, 42, 6, 6)
        painter.drawText(26, 49, translate("raw_readouts", self.language))
        painter.setPen(QPen(QColor("#f9fafb"), 1.5, Qt.PenStyle.DashLine))
        painter.drawLine(184, 45, 202, 45)
        painter.setPen(QColor("#d1d5db"))
        painter.drawText(207, 49, translate("trend", self.language))

        painter.setPen(QColor("#9ca3af"))
        painter.setFont(QFont("Sans Serif", 8))
        first = first_timestamp.strftime("%Y-%m-%d")
        last = last_timestamp.strftime("%Y-%m-%d")
        painter.drawText(int(chart.left()), int(chart.bottom() + 18), first)
        painter.drawText(
            int(chart.right() - 72), int(chart.bottom() + 18), last
        )
        painter.drawText(4, int(chart.top() + 4), f"{high:.0f}")
        painter.drawText(4, int(chart.bottom()), f"{low:.0f}")

    def _draw_bars(self, painter: QPainter, chart: Any) -> None:
        if self.kind == "tir":
            values = self.stats.get("tir_percentages", {})
            entries = [(key, float(values.get(key, 0))) for key in RANGE_ORDER]
            scale_max = 100.0
        elif self.kind == "hourly":
            grouped: dict[int, list[float]] = {hour: [] for hour in range(24)}
            for record in self.records:
                timestamp = record.get("timestamp")
                if not timestamp:
                    continue
                try:
                    hour = datetime.fromisoformat(timestamp).hour
                    grouped[hour].append(_reading_value(record))
                except ValueError:
                    continue
            entries = [
                (
                    f"{hour:02}",
                    sum(values) / len(values) if values else 0,
                )
                for hour, values in grouped.items()
            ]
            scale_max = max(
                [self.settings.get("target_max", 180), *[value for _, value in entries]]
            ) * 1.15
        else:
            slots = self.stats.get("time_slots", {})
            entries = [
                (name, float(slots.get(name, {}).get("mean", 0)))
                for name in ("morning", "midday", "afternoon", "evening", "night")
            ]
            scale_max = max(
                [self.settings.get("target_max", 180), *[value for _, value in entries]]
            ) * 1.15

        if not entries or not any(value for _, value in entries):
            self._draw_empty(painter, chart)
            return

        painter.setPen(QPen(QColor("#374151"), 1, Qt.PenStyle.DotLine))
        painter.drawLine(
            int(chart.left()), int(chart.bottom()), int(chart.right()), int(chart.bottom())
        )
        gap = chart.width() / len(entries)
        bar_width = max(3.0, gap * (0.58 if self.kind != "hourly" else 0.68))
        for index, (key, value) in enumerate(entries):
            height = value / max(1, scale_max) * chart.height()
            x = chart.left() + index * gap + (gap - bar_width) / 2
            y = chart.bottom() - height
            if self.kind == "tir":
                color = RANGE_COLORS[key]
                label = translate(RANGE_TRANSLATION_KEYS[key], self.language)
            elif self.kind == "hourly":
                color = (
                    RANGE_COLORS["low"]
                    if value and value < self.settings.get("target_min", 70)
                    else RANGE_COLORS["in_range"]
                )
                label = key
            else:
                color = RANGE_COLORS["in_range"]
                label = translate(key, self.language)
            painter.fillRect(int(x), int(y), int(bar_width), int(height), color)
            painter.setPen(QColor("#9ca3af"))
            painter.setFont(QFont("Sans Serif", 7))
            if self.kind == "tir":
                label = f"{value:.0f}%"
                painter.drawText(
                    int(x - gap * 0.2), int(y - 4), int(gap * 1.4), 14,
                    Qt.AlignmentFlag.AlignHCenter, label
                )
            elif self.kind != "hourly" or index % 3 == 0:
                painter.drawText(
                    int(x - gap * 0.25), int(chart.bottom() + 15),
                    int(gap * 1.5), 15, Qt.AlignmentFlag.AlignHCenter, label
                )
        if self.kind == "tir":
            painter.setPen(QColor("#d1d5db"))
            painter.setFont(QFont("Sans Serif", 8))
            painter.drawText(
                int(chart.left()), int(chart.bottom() + 18),
                translate("clinical_distribution", self.language)
            )
        else:
            painter.setPen(QColor("#9ca3af"))
            painter.setFont(QFont("Sans Serif", 8))
            painter.drawText(4, int(chart.top() + 4), f"{scale_max:.0f}")
            painter.drawText(4, int(chart.bottom()), "0")

    def _draw_empty(self, painter: QPainter, chart: Any) -> None:
        painter.setPen(QColor("#9ca3af"))
        painter.drawText(
            chart,
            Qt.AlignmentFlag.AlignCenter,
            translate("no_readings", self.language),
        )


class AccuChekWindow(QMainWindow):
    def __init__(self, store: SQLiteStore):
        super().__init__()
        self.store = store
        self.settings = store.get_settings()
        saved_language = store.get_preference("language", "en")
        self.language = saved_language if saved_language in TRANSLATIONS else "en"
        saved_resolution = store.get_preference("timeline_resolution", "daily")
        self.timeline_resolution = (
            saved_resolution if saved_resolution in RESOLUTION_TRANSLATION_KEYS else "daily"
        )
        self.data = store.latest_snapshot()
        self.worker: SyncWorker | None = None

        if self.data is None:
            self.data = accu_service.get_current_data()
            self.store.save_snapshot(
                self.data, synthetic=bool(self.data.get("is_synthetic"))
            )
            self.data = self.store.latest_snapshot()

        self.records: list[dict[str, Any]] = self.data.get("records", [])
        self.stats: dict[str, Any] = {}
        self.setWindowTitle(translate("window_title", self.language))
        self.resize(1280, 860)
        self.setMinimumSize(900, 680)
        self._build_ui()
        self._retranslate_ui()
        self._refresh_data()
        QTimer.singleShot(0, self.refresh_device_status)

    def _build_ui(self) -> None:
        self.setStyleSheet(
            """
            QWidget { background: #0b1220; color: #e5e7eb; font-family: sans-serif; }
            QFrame#card, QFrame#panel {
                background: #111827; border: 1px solid #263244; border-radius: 10px;
            }
            QLabel#muted { color: #9ca3af; }
            QPushButton {
                background: #1f2937; border: 1px solid #374151; border-radius: 7px;
                padding: 8px 12px; color: #e5e7eb;
            }
            QPushButton:hover { background: #273449; }
            QPushButton#primary { background: #047857; border-color: #059669; }
            QPushButton#primary:hover { background: #059669; }
            QTabWidget::pane { border: 1px solid #263244; border-radius: 8px; }
            QTabBar::tab {
                background: #111827; color: #9ca3af; padding: 10px 18px;
                border-top-left-radius: 6px; border-top-right-radius: 6px;
            }
            QTabBar::tab:selected { color: #fff; background: #1f2937; }
            QTableWidget {
                background: #111827; alternate-background-color: #172033;
                gridline-color: #263244; selection-background-color: #1d4ed8;
                border: 1px solid #263244; border-radius: 8px;
            }
            QHeaderView::section {
                background: #1f2937; color: #d1d5db; padding: 8px;
                border: none; border-bottom: 1px solid #374151;
            }
            QSpinBox, QComboBox {
                background: #111827; border: 1px solid #374151; padding: 5px;
                border-radius: 5px;
            }
            """
        )

        central = QWidget()
        outer = QVBoxLayout(central)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(14)
        header = QHBoxLayout()
        title_block = QVBoxLayout()
        self.header_title = QLabel()
        self.header_title.setStyleSheet("font-size: 23px; font-weight: 700;")
        self.header_subtitle = QLabel()
        self.header_subtitle.setObjectName("muted")
        title_block.addWidget(self.header_title)
        title_block.addWidget(self.header_subtitle)
        header.addLayout(title_block)
        header.addStretch()

        self.language_label = QLabel()
        header.addWidget(self.language_label)
        self.language_combo = QComboBox()
        self.language_combo.addItem("English", "en")
        self.language_combo.addItem("Polski", "pl")
        self.language_combo.setCurrentIndex(0 if self.language == "en" else 1)
        self.language_combo.currentIndexChanged.connect(self._language_changed)
        header.addWidget(self.language_combo)

        self.device_status_label = QLabel()
        self.device_status_label.setObjectName("muted")
        header.addWidget(self.device_status_label)
        outer.addLayout(header)

        actions = QHBoxLayout()
        self.sync_button = QPushButton()
        self.sync_button.setObjectName("primary")
        self.sync_button.clicked.connect(self.sync_device)
        actions.addWidget(self.sync_button)

        self.status_button = QPushButton()
        self.status_button.clicked.connect(self.refresh_device_status)
        actions.addWidget(self.status_button)

        self.target_button = QPushButton()
        self.target_button.clicked.connect(self.configure_targets)
        actions.addWidget(self.target_button)
        actions.addStretch()

        self.export_button = QPushButton()
        self.export_button.clicked.connect(self.export_csv)
        actions.addWidget(self.export_button)
        self.report_button = QPushButton()
        self.report_button.clicked.connect(self.open_report)
        actions.addWidget(self.report_button)
        outer.addLayout(actions)

        self.tabs = QTabWidget()
        self.overview_tab = self._create_overview_tab()
        self.readings_tab = self._create_readings_tab()
        self.tabs.addTab(self.overview_tab, "")
        self.tabs.addTab(self.readings_tab, "")
        outer.addWidget(self.tabs, 1)
        self.setCentralWidget(central)

    def t(self, key: str, **values: object) -> str:
        return translate(key, self.language, **values)

    def _retranslate_ui(self) -> None:
        self.setWindowTitle(self.t("window_title"))
        self.header_title.setText(self.t("header_title"))
        self.header_subtitle.setText(self.t("subtitle"))
        self.language_label.setText(self.t("language"))
        self.device_status_label.setText(self.t("checking_device"))
        self.sync_button.setText(
            self.t("reading_meter") if self.worker is not None else self.t("read_meter")
        )
        self.status_button.setText(self.t("check_usb"))
        self.target_button.setText(self.t("target_range"))
        self.export_button.setText(self.t("export_csv"))
        self.report_button.setText(self.t("clinical_report"))
        self.tabs.setTabText(0, self.t("overview"))
        self.tabs.setTabText(1, self.t("readings"))

        notes = {
            "count": "meter_memory",
            "mean": "mg_dl",
            "gmi": "estimated_percent",
            "cv": "cv_target",
            "tir": "target_range_note",
            "hypo": "below_target",
        }
        for key in self.metric_headings:
            self.metric_headings[key].setText(self.t({
                "count": "card_readings",
                "mean": "card_mean",
                "gmi": "gmi",
                "cv": "variability",
                "tir": "tir",
                "hypo": "low_readings",
            }[key]))
            self.metric_subtitles[key].setText(self.t(notes[key]))

        self.resolution_label.setText(self.t("resolution"))
        for index, resolution in enumerate(RESOLUTION_TRANSLATION_KEYS):
            self.timeline_resolution_combo.setItemText(
                index, self.t(RESOLUTION_TRANSLATION_KEYS[resolution])
            )
        self.readings_intro.setText(self.t("table_intro"))
        self.readings_table.setHorizontalHeaderLabels(
            [
                self.t("index"),
                self.t("date_time"),
                self.t("glucose_mgdl"),
                self.t("glucose_mmol"),
                self.t("status"),
                self.t("range"),
            ]
        )
        if self.stats:
            self._refresh_metrics()
            self._refresh_charts()
            self._refresh_table()

    def _language_changed(self, index: int) -> None:
        language = str(self.language_combo.itemData(index))
        if language == self.language:
            return
        previous = self.language
        try:
            self.store.save_preference("language", language)
        except sqlite3.Error as exc:
            self.language_combo.blockSignals(True)
            self.language_combo.setCurrentIndex(
                self.language_combo.findData(previous)
            )
            self.language_combo.blockSignals(False)
            QMessageBox.critical(
                self,
                translate("storage_error_title", previous),
                str(exc),
            )
            return
        self.language = language
        self._retranslate_ui()
        self.refresh_device_status()

    def _timeline_resolution_changed(self, index: int) -> None:
        resolution = str(self.timeline_resolution_combo.itemData(index))
        if resolution == self.timeline_resolution:
            return
        previous = self.timeline_resolution
        try:
            self.store.save_preference("timeline_resolution", resolution)
        except sqlite3.Error as exc:
            self.timeline_resolution_combo.blockSignals(True)
            self.timeline_resolution_combo.setCurrentIndex(
                self.timeline_resolution_combo.findData(previous)
            )
            self.timeline_resolution_combo.blockSignals(False)
            QMessageBox.critical(self, self.t("storage_error_title"), str(exc))
            return
        self.timeline_resolution = resolution
        self._refresh_charts()

    def _create_overview_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(14)

        self.source_label = QLabel()
        self.source_label.setObjectName("muted")
        layout.addWidget(self.source_label)

        metric_layout = QGridLayout()
        metric_layout.setSpacing(10)
        self.metric_values: dict[str, QLabel] = {}
        self.metric_subtitles: dict[str, QLabel] = {}
        cards = [
            ("count", "card_readings", "meter_memory"),
            ("mean", "card_mean", "mg_dl"),
            ("gmi", "gmi", "estimated_percent"),
            ("cv", "variability", "cv_target"),
            ("tir", "tir", "target_range_note"),
            ("hypo", "low_readings", "below_target"),
        ]
        self.metric_headings: dict[str, QLabel] = {}
        for index, (key, heading, note) in enumerate(cards):
            card = QFrame()
            card.setObjectName("card")
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(15, 12, 15, 12)
            heading_label = QLabel(self.t(heading).upper())
            heading_label.setObjectName("muted")
            heading_label.setStyleSheet("font-size: 10px; font-weight: 700;")
            value_label = QLabel("--")
            value_label.setStyleSheet("font-size: 24px; font-weight: 700;")
            note_label = QLabel(self.t(note))
            note_label.setObjectName("muted")
            card_layout.addWidget(heading_label)
            card_layout.addWidget(value_label)
            card_layout.addWidget(note_label)
            self.metric_values[key] = value_label
            self.metric_subtitles[key] = note_label
            self.metric_headings[key] = heading_label
            metric_layout.addWidget(card, index // 3, index % 3)
        layout.addLayout(metric_layout)

        resolution_row = QHBoxLayout()
        self.resolution_label = QLabel()
        resolution_row.addWidget(self.resolution_label)
        self.timeline_resolution_combo = QComboBox()
        for resolution in RESOLUTION_TRANSLATION_KEYS:
            self.timeline_resolution_combo.addItem("", resolution)
        self.timeline_resolution_combo.setCurrentIndex(
            self.timeline_resolution_combo.findData(self.timeline_resolution)
        )
        self.timeline_resolution_combo.currentIndexChanged.connect(
            self._timeline_resolution_changed
        )
        resolution_row.addWidget(self.timeline_resolution_combo)
        resolution_row.addStretch()
        layout.addLayout(resolution_row)

        first_charts = QHBoxLayout()
        self.timeline_chart = ChartWidget("timeline", "chart_glucose_trend")
        self.tir_chart = ChartWidget("tir", "chart_tir")
        first_charts.addWidget(self._panel(self.timeline_chart), 2)
        first_charts.addWidget(self._panel(self.tir_chart), 1)
        layout.addLayout(first_charts)

        second_charts = QHBoxLayout()
        self.hourly_chart = ChartWidget("hourly", "chart_hourly")
        self.slots_chart = ChartWidget("slots", "chart_slots")
        second_charts.addWidget(self._panel(self.hourly_chart), 1)
        second_charts.addWidget(self._panel(self.slots_chart), 1)
        layout.addLayout(second_charts)
        layout.addStretch()
        scroll.setWidget(content)
        return scroll

    @staticmethod
    def _panel(widget: QWidget) -> QFrame:
        panel = QFrame()
        panel.setObjectName("panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(widget)
        return panel

    def _create_readings_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.readings_intro = QLabel()
        self.readings_intro.setObjectName("muted")
        layout.addWidget(self.readings_intro)
        self.readings_table = QTableWidget(0, 6)
        self.readings_table.setHorizontalHeaderLabels(
            ["Index", "Date / time", "Glucose (mg/dL)", "Glucose (mmol/L)", "Status", "Range"]
        )
        self.readings_table.setAlternatingRowColors(True)
        self.readings_table.setSortingEnabled(True)
        self.readings_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.readings_table)
        return page

    def _refresh_data(self) -> None:
        self.data = self.store.latest_snapshot() or self.data
        self.records = self.data.get("records", [])
        self.stats = accu_service.compute_clinical_analytics(
            self.records,
            target_min=self.settings["target_min"],
            target_max=self.settings["target_max"],
            severe_low=self.settings["severe_low"],
            severe_high=self.settings["severe_high"],
        )
        self._refresh_metrics()
        self._refresh_charts()
        self._refresh_table()

    def _refresh_metrics(self) -> None:
        tir_percent = self.stats["tir_percentages"]["in_range"]
        self.metric_values["count"].setText(str(self.stats["total_count"]))
        self.metric_values["mean"].setText(
            f'{self.stats["mean_mg_dl"]:.1f} <span style="font-size:12px">{self.t("mg_dl")}</span>'
        )
        self.metric_values["gmi"].setText(f'{self.stats["gmi_percent"]:.1f}%')
        self.metric_values["cv"].setText(f'{self.stats["cv_percent"]:.1f}%')
        self.metric_values["tir"].setText(f"{tir_percent:.1f}%")
        self.metric_values["hypo"].setText(str(self.stats["hypo_count"]))
        self.metric_subtitles["mean"].setText(
            f'{self.stats["mean_mmol_l"]:.2f} mmol/L'
        )
        self.metric_subtitles["cv"].setText(
            self.t("consensus_target_met")
            if self.stats["cv_target_met"]
            else self.t("above_cv_target")
        )
        self.metric_subtitles["tir"].setText(
            f'{self.settings["target_min"]}–{self.settings["target_max"]} mg/dL'
        )
        self.metric_subtitles["hypo"].setText(
            self.t(
                "severe_low_count",
                count=self.stats["severe_hypo_count"],
                threshold=self.settings["severe_low"],
            )
        )
        self.source_label.setText(
            f'{self.data.get("device", {}).get("model") or "Accu-Chek"} • '
            f'{self.t("readings_count", count=len(self.records))} • '
            f'{self.t("last_sync")}: {self.data.get("read_at") or self.t("unknown")} • '
            f'{self.t("demo_data") if self.data.get("is_synthetic") else self.t("meter_data")}'
        )

    def _refresh_charts(self) -> None:
        for chart in (
            self.timeline_chart,
            self.tir_chart,
            self.hourly_chart,
            self.slots_chart,
        ):
            chart.set_data(
                self.records,
                self.stats,
                self.settings,
                self.language,
                self.timeline_resolution,
            )

    def _refresh_table(self) -> None:
        table = self.readings_table
        table.setSortingEnabled(False)
        table.setRowCount(len(self.records))
        for row, record in enumerate(self.records):
            value = _reading_value(record)
            category = _category(value, self.settings)
            items = [
                NumericTableWidgetItem(
                    str(record.get("index", row)), float(record.get("index", row))
                ),
                QTableWidgetItem(str(record.get("timestamp", ""))),
                NumericTableWidgetItem(f"{value:.0f}", value),
                NumericTableWidgetItem(
                    f'{float(record.get("mmol_L", record.get("mmol/L", value / 18))):.2f}',
                    float(record.get("mmol_L", record.get("mmol/L", value / 18))),
                ),
                NumericTableWidgetItem(
                    str(record.get("status", 0)), float(record.get("status", 0))
                ),
                QTableWidgetItem(self.t(RANGE_TRANSLATION_KEYS[category])),
            ]
            items[-1].setForeground(RANGE_COLORS[category])
            for column, item in enumerate(items):
                table.setItem(row, column, item)
        table.resizeColumnsToContents()
        table.setSortingEnabled(True)
        table.sortItems(0, Qt.SortOrder.DescendingOrder)

    def refresh_device_status(self) -> None:
        try:
            status = accu_service.check_device_status()
        except Exception as exc:
            self.device_status_label.setText(self.t("usb_error", error=exc))
            return
        if status.get("connected"):
            model = status.get("display_name") or status.get("model") or "Accu-Chek"
            self.device_status_label.setText(self.t("meter_connected", model=model))
        else:
            self.device_status_label.setText(self.t("meter_not_connected"))

    def sync_device(self) -> None:
        if self.worker is not None:
            return
        self.sync_button.setEnabled(False)
        self.sync_button.setText(self.t("reading_meter"))
        self.device_status_label.setText(self.t("connect_prompt"))
        self.worker = SyncWorker(self)
        self.worker.result_ready.connect(self._sync_finished)
        self.worker.finished.connect(self._worker_stopped)
        self.worker.start()

    def _sync_finished(self, result: dict[str, Any]) -> None:
        if not result.get("success"):
            QMessageBox.warning(
                self,
                self.t("sync_failed"),
                str(result.get("error", self.t("unknown_usb_error"))),
            )
            return
        data = result["data"]
        try:
            self.store.save_snapshot(data)
        except (OSError, ValueError, sqlite3.Error) as exc:
            QMessageBox.critical(self, self.t("save_sync_failed"), str(exc))
            return
        self._refresh_data()
        device_model = data.get("device", {}).get("model") or "Accu-Chek"
        self.device_status_label.setText(
            self.t("sync_complete", count=len(data.get("records", [])), model=device_model)
        )

    def _worker_stopped(self) -> None:
        self.worker = None
        self.sync_button.setEnabled(True)
        self.sync_button.setText(self.t("read_meter"))

    def configure_targets(self) -> None:
        dialog = TargetRangeDialog(self.settings, self.language, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.settings = dialog.values()
        try:
            self.store.save_settings(self.settings)
        except sqlite3.Error as exc:
            QMessageBox.critical(self, self.t("target_dialog"), str(exc))
            self.settings = self.store.get_settings()
            return
        self._refresh_data()

    def export_csv(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            self.t("export_dialog"),
            "accu_chek_readings.csv",
            self.t("csv_files"),
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as output:
                writer = csv.writer(output)
                writer.writerow(
                    [
                        "Index",
                        "Timestamp",
                        "Blood_Glucose_mg_dL",
                        "Blood_Glucose_mmol_L",
                        "Status_Code",
                        "Clinical_Category",
                    ]
                )
                for record in self.records:
                    value = _reading_value(record)
                    category = _category(value, self.settings)
                    writer.writerow(
                        [
                            record.get("index", ""),
                            record.get("timestamp", ""),
                            value,
                            record.get("mmol_L", record.get("mmol/L", value / 18)),
                            record.get("status", 0),
                            CSV_RANGE_LABELS[category],
                        ]
                    )
        except OSError as exc:
            QMessageBox.critical(self, self.t("csv_failed"), str(exc))
            return
        self.device_status_label.setText(self.t("csv_exported", path=path))

    def open_report(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle(self.t("report_title"))
        dialog.resize(900, 720)
        layout = QVBoxLayout(dialog)
        preview = QTextBrowser()
        preview.setHtml(self._report_html())
        layout.addWidget(preview, 1)

        actions = QHBoxLayout()
        print_button = QPushButton(self.t("print"))
        print_button.clicked.connect(lambda: self._print_report(dialog))
        actions.addWidget(print_button)
        pdf_button = QPushButton(self.t("save_pdf"))
        pdf_button.clicked.connect(lambda: self._save_report_pdf(dialog))
        actions.addWidget(pdf_button)
        actions.addStretch()
        close_button = QPushButton(self.t("close"))
        close_button.clicked.connect(dialog.accept)
        actions.addWidget(close_button)
        layout.addLayout(actions)
        dialog.exec()

    def _report_html(self) -> str:
        t = lambda key: html.escape(self.t(key))
        safe_device = html.escape(
            str(self.data.get("device", {}).get("model") or "Accu-Chek")
        )
        safe_serial = html.escape(
            str(self.data.get("device", {}).get("serial") or self.t("unknown"))
        )
        target = f'{self.settings["target_min"]}–{self.settings["target_max"]} mg/dL'
        body_rows = []
        for record in sorted(
            self.records, key=lambda item: item.get("timestamp", ""), reverse=True
        ):
            value = _reading_value(record)
            category = t(RANGE_TRANSLATION_KEYS[_category(value, self.settings)])
            body_rows.append(
                "<tr>"
                f"<td>{html.escape(str(record.get('index', '')))}</td>"
                f"<td>{html.escape(str(record.get('timestamp', '')))}</td>"
                f"<td>{value:.0f}</td>"
                f"<td>{float(record.get('mmol_L', record.get('mmol/L', value / 18))):.2f}</td>"
                f"<td>{category}</td>"
                "</tr>"
            )
        tir_rows = []
        for key in RANGE_ORDER:
            tir_rows.append(
                "<tr>"
                f"<td>{t(RANGE_TRANSLATION_KEYS[key])}</td>"
                f"<td>{self.stats['tir'][key]}</td>"
                f"<td>{self.stats['tir_percentages'][key]:.1f}%</td>"
                "</tr>"
            )
        demo_tag = f" • {t('demo_data')}" if self.data.get("is_synthetic") else ""
        return f"""
        <html><head><style>
        body {{ font-family: sans-serif; color: #172033; }}
        h1 {{ color: #075985; }} h2 {{ margin-top: 28px; }}
        .summary {{ display: flex; gap: 24px; margin: 18px 0; }}
        .metric {{ padding: 12px; border: 1px solid #cbd5e1; min-width: 120px; }}
        table {{ border-collapse: collapse; width: 100%; margin-top: 10px; }}
        th, td {{ border: 1px solid #cbd5e1; padding: 6px 8px; text-align: left; }}
        th {{ background: #e2e8f0; }}
        .note {{ color: #475569; font-size: 10pt; }}
        </style></head><body>
        <h1>{t("clinical_report")}</h1>
        <p>{t("report_device")}: {safe_device} &nbsp;|&nbsp;
        {t("serial")}: {safe_serial}<br>
        {t("report_generated")}: {
            html.escape(datetime.now().astimezone().isoformat(timespec="minutes"))
        }
        &nbsp;|&nbsp; {t("last_sync")}: {
            html.escape(str(self.data.get("read_at") or self.t("unknown")))
        }</p>
        <p>{t("report_target")}: <strong>{html.escape(target)}</strong> •
        {t("report_readings")}: {self.stats["total_count"]}{demo_tag}</p>
        <div class="summary">
          <div class="metric"><b>{t("report_mean")}</b><br>{self.stats["mean_mg_dl"]:.1f} mg/dL<br>{
              self.stats["mean_mmol_l"]:.2f} mmol/L</div>
          <div class="metric"><b>{t("report_gmi")}</b><br>{self.stats["gmi_percent"]:.1f}%</div>
          <div class="metric"><b>{t("report_variability")}</b><br>CV {self.stats["cv_percent"]:.1f}%<br>
              SD {self.stats["sd"]:.1f} mg/dL</div>
          <div class="metric"><b>{t("report_tir")}</b><br>{
              self.stats["tir_percentages"]["in_range"]:.1f}%</div>
        </div>
        <h2>{t("report_distribution")}</h2>
        <table><thead><tr><th>{t("clinical_band")}</th><th>{t("count")}</th>
        <th>{t("observed")}</th></tr></thead>
        <tbody>{"".join(tir_rows)}</tbody></table>
        <h2>{t("report_logbook")}</h2>
        <table><thead><tr><th>{t("index")}</th><th>{t("date_time")}</th>
        <th>{t("glucose_mgdl")}</th><th>{t("glucose_mmol")}</th>
        <th>{t("range")}</th></tr></thead>
        <tbody>{"".join(body_rows)}</tbody></table>
        <p class="note">{t("report_note")}</p>
        </body></html>
        """

    def _save_report_pdf(self, parent: QDialog) -> None:
        path, _ = QFileDialog.getSaveFileName(
            parent,
            self.t("pdf_dialog"),
            "accu_chek_report.pdf",
            self.t("pdf_files"),
        )
        if not path:
            return
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(path)
        document = QTextDocument()
        document.setHtml(self._report_html())
        document.print(printer)
        self.device_status_label.setText(self.t("report_saved", path=path))

    def _print_report(self, parent: QDialog) -> None:
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        dialog = QPrintDialog(printer, parent)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        document = QTextDocument()
        document.setHtml(self._report_html())
        document.print(printer)


def main() -> int:
    application = QApplication(sys.argv)
    application.setApplicationName("Accu-Chek Glucose Analytics")
    db_path = Path(os.environ.get("ACCUCHEK_DB_PATH", DEFAULT_DB_PATH))
    try:
        store = SQLiteStore(db_path)
        window = AccuChekWindow(store)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        QMessageBox.critical(None, "Application startup failed", str(exc))
        return 1
    window.show()
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())

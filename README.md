# Accu-Chek Active Diabetes Management & Clinical Analytics Platform

[![Python](https://img.shields.io/badge/Python-3.10%20%7C%203.11%20%7C%203.12%20%7C%203.13%20%7C%203.14-blue.svg)](https://www.python.org/)
[![Protocol](https://img.shields.io/badge/Protocol-ISO%2FIEEE%2011073--20601%20%7C%2010417-emerald.svg)](https://standards.ieee.org/)
[![Framework](https://img.shields.io/badge/Framework-PyQt6%20%7C%20SQLite-orange.svg)](https://www.riverbankcomputing.com/software/pyqt/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20Linux-purple.svg)](https://github.com/)

---

## 🌍 Overview

The **Roche Accu-Chek Active** is one of the world's most widely used blood glucose meters. However, Roche has **officially discontinued** its consumer desktop software (*Accu-Chek 360°*), and the *Accu-Chek Active* hardware **lacks Bluetooth** (communicating exclusively over a Micro-USB cable), leaving millions of patients and healthcare providers unable to sync or analyze their readings on modern operating systems.

This open-source platform bridges that gap. It provides a complete, modern, privacy-first desktop solution that connects directly to the meter over USB using the **ISO/IEEE 11073-20601** personal health device standard. It calculates international consensus metrics (**TIR**, **GMI / eA1c**, **AGP 24-Hour Profile**, **CV%**), supports printable medical clinical reports, provides customizable target ranges, and exports data directly to CSV / Excel.

---

## ⚠️ Medical Safety Guarantee

> **STRICTLY READ-ONLY ARCHITECTURE:**  
> This system communicates with the meter in strict read-only mode.  
> It **NEVER** attempts firmware updates, calibration modifications, or memory erasing.  
> Only standard read APDUs (`E2`/`E3`/`E4`, `01 03`, `0C 0D` / `0C 1C`, and `02 01`) are used. Commands such as `SET_TIME` (`0C 17`) and `ABORT` are blocked to guarantee physical device integrity.

---

## ✨ Key Features

* **🩺 Clinical Diabetes Metrics:**
  * **TIR (Time in Range):** Full 5-tier clinical consensus breakdown (<54, 54-69, 70-180, 181-250, >250 mg/dL).
  * **GMI (Glucose Management Indicator):** Formula-derived estimated HbA1c %.
  * **Variability (CV% & SD):** Evaluates glycemic stability (consensus target $\le 36\%$).
  * **Customizable Target Ranges:** Easily adjust clinical target thresholds (e.g. 70-140, 70-180 mg/dL) with instantaneous metric recalculation.
* **📊 Interactive Analytics & Charts:**
  * Chronological glucose timeline with hourly, daily, 3-day, weekly, and monthly smoothed averages, raw readings, clinical threshold bands, and a trend line.
  * The desktop dashboard and clinical report are available in English and Polish. The selected language and timeline resolution are saved in SQLite. The legacy browser interface also supports English and Polish and saves its choice in the browser.
  * 24-Hour AGP Modal Profile (Ambulatory Glucose Profile) detecting daytime and nocturnal hypoglycemia patterns.
  * Meal and time-of-day slots breakdown (Dawn, Morning, Afternoon, Evening, Night).
* **🔢 Physical Hardware Index Preservation:**
  * Displays the true physical memory sequence (`Index 1..500`) stored inside the meter.
  * Interactive multi-column sorting by Index or Timestamp to easily resolve historical meter clock shifts or incorrect dates.
* **📄 Print-Ready Medical Clinical Report:**
  * Formatted clinical report ready to be saved as PDF or printed for endocrinologists and physicians.
* **📥 Excel / CSV Export:**
  * Direct CSV export with UTF-8 BOM encoding ensuring seamless compatibility with Microsoft Excel.
* **🔒 100% Offline & Private:**
  * Operates locally on your PC. No cloud accounts, no subscriptions, and zero patient data uploaded to external servers.

---

## 🚀 Quick Start

### Requirements:
* **Operating System:** Windows 10/11 or Linux.
* **Python:** 3.10 or higher.
* **Cable:** Standard Micro-USB data cable (ensure it supports data transfer, not charge-only).

### 1. Installation:
```bash
# Clone the repository
git clone https://github.com/serajbaltu/accu-check-active-platform.git
cd accu-check-active-platform

# Install dependencies
pip install -r requirements.txt
```

### 2. Running the desktop app:
On Windows, double-click `start_desktop.bat`. On Linux, run:
```bash
./start_desktop.sh
```
Or launch it directly with `python3 desktop_app.py`. The app creates its local SQLite
database at `data/accu_check.sqlite3`; existing saved readings or bundled synthetic
example data are imported on the first launch. Synthetic readings are marked as demo
data. The database and readings remain on this computer.

The previous browser interface is still available separately with
`python3 server.py` at **[http://localhost:5050](http://localhost:5050)**.

---

## 🔌 Driver Setup (Windows & Linux)

### Windows:
Accu-Chek Active uses the USB Personal Healthcare Device Class (PHDC). To allow Windows user-mode applications to communicate with it:
1. Connect the meter via USB (the meter screen will display **`PC`**).
2. Launch `zadig-2.9.exe` and select `Accu-Chek Active USB`
   (`VID 0x173A, PID 0x21CC`).
3. The included `zadig.ini` preset will automatically select `Accu-Chek Active USB` (`VID 0x173A, PID 0x21CC`).
4. Click **Install Driver** (or **Replace Driver**).
5. Done! Open the desktop app and click **"Read meter"**.

### Linux:
Install the udev rule to allow reading without root permissions:
```bash
sudo cp core/udev/99-accuchek.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger
```

---

## 🛠️ Project Architecture

```text
ACCU-CHEK/
├── core/                       # ISO/IEEE 11073-20601 protocol engine & parser
│   ├── src/                    # Device communication, association, APDUs
│   ├── tests/                  # 145+ comprehensive protocol unit tests
│   ├── examples/               # Synthetic fixtures for offline development
│   └── udev/                   # Linux udev rules
├── templates/                  # Legacy browser interface
│   ├── index.html              # Modern clinical diabetes dashboard
│   ├── report.html             # Print-ready medical clinical report
│   └── _timeline_*.html        # Shared timeline calculations and translations
├── data/                       # Local SQLite database (excluded from Git for privacy)
├── desktop_app.py              # PyQt6 desktop dashboard and reporting
├── desktop_storage.py          # SQLite snapshots, readings, and target settings
├── desktop_i18n.py             # Desktop English and Polish translations
├── desktop_timeline.py         # Desktop smoothed timeline aggregation and trend
├── accu_service.py             # USB device access and clinical analytics
├── server.py                   # Optional legacy Flask interface
├── zadig-2.9.exe               # Microsoft WinUSB helper utility
├── zadig.ini                   # Pre-configured Zadig hardware profile
├── start_desktop.bat           # Windows desktop launcher
├── start_desktop.sh            # Linux desktop launcher
├── requirements.txt            # Python dependencies
├── AUTHORS.md                  # Original authors and project credits
├── CONTRIBUTING.md             # Contribution guidelines
├── LICENSE                     # MIT License
└── README.md                   # Project documentation
```

---

## 🧪 Testing

The protocol engine includes a test suite covering APDU encoding, segment reconstruction, status flags, and association lifecycles. SQLite storage has focused persistence tests:

```bash
# Desktop storage, timeline, and language tests
python3 -m pytest tests

# Windows
cmd /c "set PYTHONPATH=core && python -m pytest core/tests"

# Linux / macOS
PYTHONPATH=core pytest core/tests
```

---

## 🤝 Acknowledgements

The original platform was authored by **Seraj Baltu**:
[upstream repository](https://github.com/serajbaltu/accu-check-active-platform).
**Marcin Kwiatkowski** (<marcin@kwiatkowski.info.pl>) is the author of the
Accu-Chek Instant support and PyQt6 desktop version.
The USB/PHDC protocol implementation builds on foundations by
**Henrique Gouveia** ([`accu-chek-active-linux`](https://github.com/henriquegouveia85/accu-chek-active-linux)).
Protocol research and reverse-engineering work by **Tidepool**
([`uploader`](https://github.com/tidepool-org/uploader)) and the **IEEE 11073**
Personal Health Device standards community are also acknowledged.

See [AUTHORS.md](./AUTHORS.md) for the full author and attribution details.

---

## 📄 License

This project is licensed under the [MIT License](LICENSE) - feel free to use, modify, and distribute for personal, educational, and clinical research purposes.

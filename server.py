"""
Accu-Chek Diabetes Management & Analytics Web Server
Supports Accu-Chek Active (173a:21cc) and Accu-Chek Instant (173a:21d7) on Linux.
"""

import csv
import io
from pathlib import Path

from flask import Flask, Response, jsonify, render_template, request

import accu_service

app = Flask(__name__, template_folder="templates", static_folder="static")
BASE_DIR = Path(__file__).resolve().parent


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/status")
def api_status():
    """Return connection status for any supported Accu-Chek meter."""
    return jsonify(accu_service.check_device_status())


@app.route("/api/data")
def api_data():
    offset_years = int(request.args.get("offset_years", 0))
    target_min   = int(request.args.get("target_min", 70))
    target_max   = int(request.args.get("target_max", 180))
    severe_low   = int(request.args.get("severe_low", 54))
    severe_high  = int(request.args.get("severe_high", 250))

    raw_data = accu_service.get_current_data(offset_years=offset_years)
    records  = raw_data.get("records", [])
    analytics = accu_service.compute_clinical_analytics(
        records,
        target_min=target_min,
        target_max=target_max,
        severe_low=severe_low,
        severe_high=severe_high,
    )
    return jsonify({
        "device":       raw_data.get("device", {}),
        "read_at":      raw_data.get("read_at"),
        "count":        len(records),
        "records":      records,
        "analytics":    analytics,
    })


@app.route("/api/sync", methods=["POST"])
def api_sync():
    """Trigger a live read from the connected meter."""
    model      = request.args.get("model", "auto")
    timeout_ms = int(request.args.get("timeout", 10000))
    wait       = int(request.args.get("wait", 15))
    res = accu_service.read_device_records(
        model_name=model,
        timeout_ms=timeout_ms,
        wait_seconds=wait,
    )
    return jsonify(res)


@app.route("/api/export-csv")
def api_export_csv():
    target_min = int(request.args.get("target_min", 70))
    target_max = int(request.args.get("target_max", 180))
    raw_data   = accu_service.get_current_data(offset_years=0)
    records    = raw_data.get("records", [])

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Index", "Timestamp", "Blood_Glucose_mg_dL",
        "Blood_Glucose_mmol_L", "Status_Code", "Clinical_Category",
    ])

    for r in records:
        mg   = r.get("mg_dL", 0)
        mmol = r.get("mmol_L", round(mg / 18.0, 3))
        if mg < 54:
            cat = "Severe Hypo (< 54 mg/dL)"
        elif mg < target_min:
            cat = f"Low (< {target_min} mg/dL)"
        elif mg <= target_max:
            cat = f"In Target Range ({target_min}-{target_max} mg/dL)"
        elif mg <= 250:
            cat = f"High (> {target_max} mg/dL)"
        else:
            cat = "Severe Hyper (> 250 mg/dL)"

        writer.writerow([
            r.get("index", ""),
            r.get("timestamp", ""),
            mg,
            mmol,
            r.get("status", 0),
            cat,
        ])

    output.seek(0)
    return Response(
        "\ufeff" + output.getvalue(),   # UTF-8 BOM for Excel compatibility
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment;filename=accu_chek_readings.csv"},
    )


@app.route("/report")
def serve_report():
    return render_template("report.html")


if __name__ == "__main__":
    port = 5050
    print(f"Starting Accu-Chek Dashboard on http://localhost:{port}")
    app.run(host="0.0.0.0", port=port, debug=False)

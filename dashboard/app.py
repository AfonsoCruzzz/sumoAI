# dashboard/app.py
"""Servidor HTTP leve (apenas stdlib) para o Dashboard Interativo do sumoAI.

Endpoints:
  GET /              -> UI interativa (index.html)
  GET /api/overview  -> Estatísticas reais de cada execução em dados/*.csv
  GET /api/trace     -> Trace JSON da simulação (outputs/sim_trace.jsonl ou sample_trace.json)
  GET /api/health    -> Healthcheck do contentor
"""
import csv
import glob
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DASH_DIR = os.path.dirname(os.path.abspath(__file__))
DADOS_DIR = os.path.join(BASE_DIR, "dados")
OUTPUT_DIR = os.getenv("OUTPUT_DIR", os.path.join(BASE_DIR, "outputs"))


def _safe_float(val, default=0.0):
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _load_runs_summary() -> list[dict]:
    runs = []
    pattern = os.path.join(DADOS_DIR, "global_metrics*.csv")
    for path in sorted(glob.glob(pattern)):
        name = os.path.basename(path)
        m = re.search(r"global_metrics(\d+)\.csv$", name)
        run_id = m.group(1) if m else "default"

        steps = 0
        avg_speed = 0.0
        total_co2_kg = 0.0
        avg_halting = 0.0
        speed_series = []
        co2_series = []
        cum_co2 = 0.0

        with open(path, encoding="utf-8", errors="ignore") as f:
            rows = list(csv.DictReader(f))
            steps = len(rows)
            if rows:
                avg_speed = sum(_safe_float(r.get("Avg_Speed_m_s")) for r in rows) / steps
                avg_halting = sum(_safe_float(r.get("Halting_Vehicles")) for r in rows) / steps
                stride = max(1, steps // 60)
                for i, r in enumerate(rows):
                    c = _safe_float(r.get("Total_CO2_mg")) / 1_000_000.0
                    cum_co2 += c
                    if i % stride == 0 or i == steps - 1:
                        speed_series.append(round(_safe_float(r.get("Avg_Speed_m_s")), 2))
                        co2_series.append(round(cum_co2, 3))
                total_co2_kg = cum_co2

        # Deduplicar viagens históricas (evita contar a mesma linha 2x nos CSVs antigos)
        trips_path = os.path.join(DADOS_DIR, f"completed_trips{run_id}.csv")
        seen_trips = {}
        if os.path.exists(trips_path):
            with open(trips_path, encoding="utf-8", errors="ignore") as f:
                for r in csv.DictReader(f):
                    vid = (r.get("VehicleID") or "").strip()
                    if not vid:
                        continue
                    seen_trips[vid] = (
                        _safe_float(r.get("Duration_s")),
                        _safe_float(r.get("Waiting_Time_s")),
                    )
        avg_dur = (sum(v[0] for v in seen_trips.values()) / len(seen_trips)) if seen_trips else 0.0
        avg_wait = (sum(v[1] for v in seen_trips.values()) / len(seen_trips)) if seen_trips else 0.0

        emerg_path = os.path.join(DADOS_DIR, f"emergency_trips{run_id}.csv")
        emerg_waits = []
        emerg_durs = []
        if os.path.exists(emerg_path):
            with open(emerg_path, encoding="utf-8", errors="ignore") as f:
                reader = csv.reader(f)
                next(reader, None)
                for row in reader:
                    if len(row) >= 5:
                        # Suporta tanto o formato antigo (5 col) como o novo (6 col)
                        emerg_durs.append(_safe_float(row[1]))
                        emerg_waits.append(_safe_float(row[2]))
        emerg_avg_dur = (sum(emerg_durs) / len(emerg_durs)) if emerg_durs else 0.0
        emerg_avg_wait = (sum(emerg_waits) / len(emerg_waits)) if emerg_waits else 0.0

        runs.append({
            "id": run_id,
            "label": f"Execução #{run_id}",
            "steps": steps,
            "avg_speed_m_s": round(avg_speed, 2),
            "total_co2_kg": round(total_co2_kg, 3),
            "avg_halting": round(avg_halting, 2),
            "completed_trips": len(seen_trips),
            "avg_duration_s": round(avg_dur, 2),
            "avg_wait_s": round(avg_wait, 2),
            "emergency_trips": len(emerg_durs),
            "emergency_avg_dur_s": round(emerg_avg_dur, 2),
            "emergency_avg_wait_s": round(emerg_avg_wait, 2),
            "speed_series": speed_series,
            "co2_series": co2_series,
        })
    return runs


def _load_trace() -> list[dict]:
    live_trace = os.path.join(OUTPUT_DIR, "sim_trace.jsonl")
    if os.path.exists(live_trace) and os.path.getsize(live_trace) > 0:
        frames = []
        with open(live_trace, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    frames.append(json.loads(line))
        return frames

    sample = os.path.join(DASH_DIR, "sample_trace.json")
    if os.path.exists(sample):
        with open(sample, encoding="utf-8") as f:
            return json.load(f)
    return []


def _load_safety_events() -> list[dict]:
    path = os.path.join(OUTPUT_DIR, "safety_events.csv")
    if not os.path.exists(path):
        return []
    events = []
    with open(path, encoding="utf-8", errors="ignore") as f:
        for r in csv.DictReader(f):
            events.append({
                "step": int(_safe_float(r.get("Step"))),
                "type": r.get("Type", ""),
                "veh": r.get("VehicleID", ""),
                "other": r.get("OtherID", ""),
                "val": _safe_float(r.get("Value")),
                "x": _safe_float(r.get("X")),
                "y": _safe_float(r.get("Y")),
                "lane": r.get("Lane", ""),
            })
    return events


def _load_training_report() -> dict | None:
    path = os.path.join(OUTPUT_DIR, "training_report.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


class DashboardHandler(BaseHTTPRequestHandler):
    def _send_json(self, payload, status=200):
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            index_path = os.path.join(DASH_DIR, "index.html")
            with open(index_path, "rb") as f:
                raw = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        elif self.path == "/api/health":
            self._send_json({"status": "ok"})
        elif self.path == "/api/overview":
            self._send_json({"runs": _load_runs_summary()})
        elif self.path == "/api/trace":
            self._send_json({"frames": _load_trace()})
        elif self.path == "/api/safety":
            self._send_json({"events": _load_safety_events()})
        elif self.path == "/api/training_report":
            self._send_json({"report": _load_training_report()})
        else:
            self._send_json({"error": "not found"}, status=404)

    def do_POST(self):
        if self.path == "/api/train":
            try:
                import sys
                if BASE_DIR not in sys.path:
                    sys.path.insert(0, BASE_DIR)
                from train_model import train_with_early_stopping

                length = int(self.headers.get("Content-Length", "0") or "0")
                body = self.rfile.read(length) if length > 0 else b"{}"
                params = json.loads(body.decode("utf-8") or "{}")
                report = train_with_early_stopping(
                    max_rounds=int(params.get("max_rounds", 60)),
                    patience=int(params.get("patience", 6)),
                    lr=float(params.get("lr", 0.03)),
                    seed=int(params.get("seed", 42)),
                )
                self._send_json({"report": report})
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=500)
        else:
            self._send_json({"error": "not found"}, status=404)

    def log_message(self, format, *args):
        return


def main():
    port = int(os.getenv("PORT", "8080"))
    server = ThreadingHTTPServer(("0.0.0.0", port), DashboardHandler)
    print(f"sumoAI Dashboard a correr em http://0.0.0.0:{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()

# run_benchmark.py
"""Benchmark automatizado para comparar os cenários 1, 2 e 3 com a mesma seed.

Uso:
    python3 run_benchmark.py --steps 300 --seed 42
"""
import argparse
import csv
import json
import os
import subprocess
import sys

from config import BASE_DIR, OUTPUT_DIR, ensure_output_dir


def _summarize_scenario(scenario: int, out_dir: str) -> dict:
    global_csv = os.path.join(out_dir, "global_metrics.csv")
    trips_csv = os.path.join(out_dir, "completed_trips.csv")
    emerg_csv = os.path.join(out_dir, "emergency_trips.csv")

    avg_speed = 0.0
    total_co2 = 0.0
    avg_halting = 0.0
    steps = 0

    if os.path.exists(global_csv):
        with open(global_csv, encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
            steps = len(rows)
            if rows:
                avg_speed = sum(float(r["Avg_Speed_m_s"]) for r in rows) / len(rows)
                total_co2 = sum(float(r["Total_CO2_mg"]) for r in rows)
                avg_halting = sum(float(r["Halting_Vehicles"]) for r in rows) / len(rows)

    completed_trips = 0
    avg_duration = 0.0
    avg_wait = 0.0
    if os.path.exists(trips_csv):
        with open(trips_csv, encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
            completed_trips = len(rows)
            if rows:
                avg_duration = sum(float(r["Duration_s"]) for r in rows) / len(rows)
                avg_wait = sum(float(r["Waiting_Time_s"]) for r in rows) / len(rows)

    emerg_trips = 0
    emerg_avg_wait = 0.0
    if os.path.exists(emerg_csv):
        with open(emerg_csv, encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
            emerg_trips = len(rows)
            if rows:
                emerg_avg_wait = sum(float(r["Waiting_Time_s"]) for r in rows) / len(rows)

    return {
        "scenario": scenario,
        "steps": steps,
        "avg_speed_m_s": round(avg_speed, 2),
        "total_co2_kg": round(total_co2 / 1_000_000.0, 3),
        "avg_halting": round(avg_halting, 2),
        "completed_trips": completed_trips,
        "avg_duration_s": round(avg_duration, 2),
        "avg_wait_s": round(avg_wait, 2),
        "emergency_trips": emerg_trips,
        "emergency_avg_wait_s": round(emerg_avg_wait, 2),
    }


def main():
    parser = argparse.ArgumentParser(description="Executa benchmark dos cenários 1, 2 e 3.")
    parser.add_argument("--scenarios", nargs="+", type=int, default=[1, 2, 3])
    parser.add_argument("--steps", type=int, default=300)
    parser.add_argument("--sleep", type=float, default=0.05)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    ensure_output_dir()
    results = []

    for sc in args.scenarios:
        sc_dir = os.path.join(OUTPUT_DIR, f"benchmark_s{sc}")
        os.makedirs(sc_dir, exist_ok=True)
        env = os.environ.copy()
        env.update({
            "SCENARIO": str(sc),
            "SIM_MAX_STEPS": str(args.steps),
            "STEP_SLEEP": str(args.sleep),
            "ROUTE_GEN_SEED": str(args.seed),
            "SUMO_BINARY": "sumo",
            "OUTPUT_DIR": sc_dir,
        })
        print(f"\n=== Benchmark Cenário {sc} ({args.steps} steps, seed={args.seed}) ===")
        proc = subprocess.run([sys.executable, os.path.join(BASE_DIR, "main.py")], env=env)
        if proc.returncode != 0:
            print(f"[AVISO] Cenário {sc} terminou com código {proc.returncode}.")
        results.append(_summarize_scenario(sc, sc_dir))

    summary_path = os.path.join(OUTPUT_DIR, "benchmark_summary.json")
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    print(f"\nResumo gravado em {summary_path}:")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()

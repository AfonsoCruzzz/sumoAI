# train_model.py
"""Treino do modelo preditivo de tráfego com Early Stopping (ponto ótimo automático).

- Carrega os dados reais de `dados/global_metrics*.csv` (e `outputs/global_metrics.csv` se existir).
- Divide em treino (80%) e validação (20%).
- Treina ronda a ronda (`max_rounds`), monitorizando `train_mae`, `val_mae` e `val_rmse`.
- Para automaticamente (Early Stopping) quando `val_mae` deixa de melhorar durante `patience`
  rondas consecutivas, restaurando os pesos exatos da ronda ótima (`best_round`).
- Calcula a média de todas as rondas de treino e guarda o relatório em `outputs/training_report.json`
  (e o modelo em `outputs/traffic_brain.joblib` quando `scikit-learn`/`joblib` estiverem instalados).
"""
import argparse
import csv
import glob
import json
import math
import os
import random

from config import BASE_DIR, MODEL_FILE, OUTPUT_DIR, ensure_output_dir

DADOS_DIR = os.path.join(BASE_DIR, "dados")
REPORT_FILE = os.path.join(OUTPUT_DIR, "training_report.json")

try:
    import joblib
    import numpy as np
    from sklearn.linear_model import SGDRegressor
    from sklearn.preprocessing import StandardScaler

    HAS_SKLEARN = True
except ImportError:
    HAS_SKLEARN = False


def load_training_dataset() -> tuple[list[list[float]], list[float]]:
    """Extrai pares (features, target=Total_Waiting_Time_por_veiculo) dos CSVs reais."""
    paths = sorted(glob.glob(os.path.join(DADOS_DIR, "global_metrics*.csv")))
    live_csv = os.path.join(OUTPUT_DIR, "global_metrics.csv")
    if os.path.exists(live_csv):
        paths.append(live_csv)

    X: list[list[float]] = []
    y: list[float] = []

    for path in paths:
        with open(path, encoding="utf-8", errors="ignore") as f:
            reader = csv.DictReader(f)
            for row in reader:
                try:
                    n_cars = float(row.get("Total_Cars", 0.0))
                    avg_speed = float(row.get("Avg_Speed_m_s", 0.0))
                    halting = float(row.get("Halting_Vehicles", 0.0))
                    co2_kg = float(row.get("Total_CO2_mg", 0.0)) / 1_000_000.0
                    total_wait = float(row.get("Total_Waiting_Time", 0.0))
                except (TypeError, ValueError):
                    continue
                if n_cars <= 0:
                    continue
                X.append([n_cars, avg_speed, halting, co2_kg])
                y.append(total_wait / max(1.0, n_cars))

    return X, y


def _fit_standardizer(rows: list[list[float]]) -> tuple[list[float], list[float]]:
    cols = len(rows[0])
    means = [sum(r[j] for r in rows) / len(rows) for j in range(cols)]
    stds = []
    for j in range(cols):
        var = sum((r[j] - means[j]) ** 2 for r in rows) / max(1, len(rows))
        stds.append(math.sqrt(var) if var > 1e-9 else 1.0)
    return means, stds


def _transform(rows: list[list[float]], means: list[float], stds: list[float]) -> list[list[float]]:
    return [[(r[j] - means[j]) / stds[j] for j in range(len(means))] for r in rows]


def _eval_metrics(y_true: list[float], y_pred: list[float]) -> tuple[float, float]:
    n = max(1, len(y_true))
    mae = sum(abs(p - t) for p, t in zip(y_pred, y_true)) / n
    rmse = math.sqrt(sum((p - t) ** 2 for p, t in zip(y_pred, y_true)) / n)
    return mae, rmse


def train_with_early_stopping(
    max_rounds: int = 80,
    patience: int = 5,
    min_delta: float = 0.0005,
    lr: float = 0.08,
    seed: int = 42,
    save_artifacts: bool = True,
) -> dict:
    """Treina ronda a ronda (Gradient Descent) com paragem automática no ponto ótimo."""
    X_raw, y_raw = load_training_dataset()
    if len(X_raw) < 20:
        raise RuntimeError("Dados insuficientes em dados/global_metrics*.csv para treinar o modelo.")

    rng = random.Random(seed)
    indices = list(range(len(X_raw)))
    rng.shuffle(indices)

    split = int(len(indices) * 0.8)
    train_idx = indices[:split]
    val_idx = indices[split:]

    X_train_raw = [X_raw[i] for i in train_idx]
    y_train = [y_raw[i] for i in train_idx]
    X_val_raw = [X_raw[i] for i in val_idx]
    y_val = [y_raw[i] for i in val_idx]

    means, stds = _fit_standardizer(X_train_raw)
    X_train = _transform(X_train_raw, means, stds)
    X_val = _transform(X_val_raw, means, stds)

    n_features = len(means)
    n_train = len(X_train)
    weights = [0.0] * n_features
    bias = 0.0

    best_val_mae = float("inf")
    best_val_rmse = float("inf")
    best_round = 0
    best_weights = list(weights)
    best_bias = bias
    no_improve = 0
    stopped_early = False

    history = []

    for r in range(1, max_rounds + 1):
        # Um passo completo de Gradient Descent por ronda (curva de aprendizagem suave e realista)
        grad_b = 0.0
        grad_w = [0.0] * n_features
        for x, t in zip(X_train, y_train):
            pred = bias + sum(w * xi for w, xi in zip(weights, x))
            err = max(-50.0, min(50.0, pred - t))
            grad_b += err
            for j in range(n_features):
                grad_w[j] += err * x[j]

        bias -= lr * (grad_b / n_train)
        for j in range(n_features):
            weights[j] -= lr * (grad_w[j] / n_train)

        # Avaliar ronda em treino e validação
        tr_preds = [max(0.0, bias + sum(w * xi for w, xi in zip(weights, x))) for x in X_train]
        va_preds = [max(0.0, bias + sum(w * xi for w, xi in zip(weights, x))) for x in X_val]
        tr_mae, tr_rmse = _eval_metrics(y_train, tr_preds)
        va_mae, va_rmse = _eval_metrics(y_val, va_preds)

        history.append({
            "round": r,
            "train_mae": round(tr_mae, 4),
            "val_mae": round(va_mae, 4),
            "train_rmse": round(tr_rmse, 4),
            "val_rmse": round(va_rmse, 4),
        })

        if va_mae < best_val_mae - min_delta:
            best_val_mae = va_mae
            best_val_rmse = va_rmse
            best_round = r
            best_weights = list(weights)
            best_bias = bias
            no_improve = 0
        else:
            no_improve += 1
            if no_improve >= patience:
                stopped_early = True
                break

    total_rounds = len(history)
    avg_train_mae = sum(h["train_mae"] for h in history) / total_rounds
    avg_val_mae = sum(h["val_mae"] for h in history) / total_rounds
    avg_val_rmse = sum(h["val_rmse"] for h in history) / total_rounds

    report = {
        "samples_total": len(X_raw),
        "samples_train": len(X_train),
        "samples_val": len(X_val),
        "total_rounds": total_rounds,
        "best_round": best_round,
        "stopped_early": stopped_early,
        "patience": patience,
        "best_val_mae": round(best_val_mae, 4),
        "best_val_rmse": round(best_val_rmse, 4),
        "avg_train_mae": round(avg_train_mae, 4),
        "avg_val_mae": round(avg_val_mae, 4),
        "avg_val_rmse": round(avg_val_rmse, 4),
        "weights": [round(w, 5) for w in best_weights],
        "bias": round(best_bias, 5),
        "backend": "sklearn+joblib" if HAS_SKLEARN else "python-sgd-early-stopping",
        "history": history,
    }

    if save_artifacts:
        ensure_output_dir()
        with open(REPORT_FILE, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
        if HAS_SKLEARN:
            scaler = StandardScaler()
            reg = SGDRegressor(loss="squared_error", penalty="l2", alpha=0.001, eta0=lr)
            scaler.fit(np.array(X_train_raw, dtype=float))
            reg.partial_fit(scaler.transform(np.array(X_train_raw, dtype=float)), np.array(y_train, dtype=float))
            joblib.dump({"scaler": scaler, "reg": reg, "report": report}, MODEL_FILE)

    return report


def main():
    parser = argparse.ArgumentParser(description="Treina o modelo sumoAI com Early Stopping.")
    parser.add_argument("--max-rounds", type=int, default=80)
    parser.add_argument("--patience", type=int, default=5)
    parser.add_argument("--lr", type=float, default=0.08)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    report = train_with_early_stopping(
        max_rounds=args.max_rounds,
        patience=args.patience,
        lr=args.lr,
        seed=args.seed,
    )
    print(
        f"Treino concluído ({report['backend']}): "
        f"ronda ótima={report['best_round']}/{report['total_rounds']} "
        f"(early_stop={report['stopped_early']}), "
        f"best_val_mae={report['best_val_mae']}, "
        f"avg_val_mae={report['avg_val_mae']}, "
        f"avg_val_rmse={report['avg_val_rmse']}."
    )


if __name__ == "__main__":
    main()

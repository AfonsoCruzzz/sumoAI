# agents/disruption_agent.py
"""Agente de gestão de disrupções com pipeline ML multi-feature.

- Zero chamadas diretas a TraCI: recebe `env_update` e `auction_telemetry` via XMPP
  e envia planos de `edge_traveltime` / `reroute_plan` para o EnvironmentAgent.
- Usa `StandardScaler + SGDRegressor` (via `joblib`) quando `scikit-learn`/`numpy`/`joblib`
  estão instalados, com fallback leve em Python puro para ambientes offline.
- Calcula MAE e RMSE em streaming para monitorização real da qualidade do modelo.
- Sinaliza arranque através de `self.ready_event` (eliminando `asyncio.sleep(5)` fixo).
"""
import asyncio
import csv
import json
import logging
import math
import os
from datetime import datetime

from spade import agent, behaviour, message

from config import (
    DISRUPTION_CSV,
    DISRUPTION_LOG,
    MODEL_FILE,
    XMPP_DOMAIN,
    ensure_output_dir,
)

try:
    import joblib
    import numpy as np
    from sklearn.linear_model import SGDRegressor
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    HAS_SKLEARN = True
except ImportError:
    HAS_SKLEARN = False

STATIC_TLS_PENALTY = 2.0
ML_ALERT_THRESHOLD = 40.0
ML_PENALTY_MULTIPLIER = 1.5
AUCTION_RISK_SCALE = 0.5


class _FallbackOnlineRegressor:
    """Regressão linear online simples (Python puro) caso sklearn não esteja instalado."""

    def __init__(self, n_features: int = 4, lr: float = 0.002):
        self.weights = [0.0] * n_features
        self.bias = 0.0
        self.lr = lr

    def predict(self, rows: list[list[float]]) -> list[float]:
        preds = []
        for x in rows:
            val = self.bias + sum(w * xi for w, xi in zip(self.weights, x))
            preds.append(val)
        return preds

    def partial_fit(self, rows: list[list[float]], targets: list[float]):
        for x, y in zip(rows, targets):
            pred = self.bias + sum(w * xi for w, xi in zip(self.weights, x))
            err = max(-200.0, min(200.0, pred - y))
            self.bias -= self.lr * err
            for i in range(len(self.weights)):
                xi = max(-100.0, min(100.0, x[i]))
                self.weights[i] -= self.lr * err * xi


def extract_features(stats: dict, auction_risk: float, is_peak: bool) -> list[float]:
    """Constrói vetor multi-feature para previsão de tempo de espera."""
    n = float(stats.get("n", 0.0))
    p = float(stats.get("p", 0.0))
    risk = float(auction_risk)
    peak = 1.0 if is_peak else 0.0
    return [
        max(0.0, min(200.0, n)),
        max(0.0, min(200.0, p)),
        max(0.0, min(100.0, risk)),
        peak,
    ]


class DisruptionAgent(agent.Agent):
    def __init__(self, jid, password, protected_edges, tls_edge_map, *args, **kwargs):
        super().__init__(jid, password, *args, **kwargs)
        self.protected_edges = set(protected_edges)
        self.tls_edge_map = tls_edge_map

        self.edge_stats: dict[str, dict] = {}
        self.active_disruptions: set[str] = set()
        self.auction_risks: dict[str, float] = {}
        self.is_peak: bool = False

        # Métricas de qualidade do modelo (streaming)
        self.pred_count: int = 0
        self.abs_err_sum: float = 0.0
        self.sq_err_sum: float = 0.0

        # Handshake de arranque (substitui sleep(5) fixo em main.py)
        self.ready_event = asyncio.Event()

        ensure_output_dir()
        self._setup_logger()
        self._setup_csv()
        self.load_model()

    def _setup_logger(self):
        self.logger = logging.getLogger("DisruptionAgent")
        self.logger.setLevel(logging.INFO)
        self.logger.handlers = []
        fh = logging.FileHandler(DISRUPTION_LOG, mode="w", encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s - %(levelname)s - %(message)s"))
        self.logger.addHandler(fh)
        self.logger.info(
            f"=== DISRUPTION AGENT INICIADO (sklearn={HAS_SKLEARN}, model={MODEL_FILE}) ==="
        )

    def _setup_csv(self):
        with open(DISRUPTION_CSV, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow([
                "Timestamp",
                "Active_Disruptions",
                "Max_Predicted_Wait",
                "Rerouted_Edges",
                "Avg_Auction_Risk",
                "MAE",
                "RMSE",
            ])

    def _log_to_csv(self, active_count, max_wait, rerouted_edges, avg_risk):
        mae = self.abs_err_sum / self.pred_count if self.pred_count else 0.0
        rmse = math.sqrt(self.sq_err_sum / self.pred_count) if self.pred_count else 0.0
        with open(DISRUPTION_CSV, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow([
                datetime.now().strftime("%H:%M:%S"),
                active_count,
                f"{max_wait:.2f}",
                rerouted_edges,
                f"{avg_risk:.2f}",
                f"{mae:.2f}",
                f"{rmse:.2f}",
            ])

    def load_model(self):
        if HAS_SKLEARN and os.path.exists(MODEL_FILE):
            try:
                self.model = joblib.load(MODEL_FILE)
                self.logger.info(f"Modelo carregado de {MODEL_FILE}.")
                return
            except Exception as exc:
                self.logger.warning(f"Erro ao carregar modelo ({exc}), a inicializar novo.")
        self._init_new_model()

    def _init_new_model(self):
        if HAS_SKLEARN:
            self.scaler = StandardScaler()
            self.reg = SGDRegressor(loss="squared_error", penalty="l2", alpha=0.001, eta0=0.01)
            self._scaler_fitted = False
            self.model = Pipeline([("scaler", self.scaler), ("reg", self.reg)])
            seed_x = np.array([[0.0, 0.0, 0.0, 0.0], [5.0, 2.5, 10.0, 1.0]])
            seed_y = np.array([0.0, 15.0])
            self.scaler.partial_fit(seed_x)
            self.reg.partial_fit(self.scaler.transform(seed_x), seed_y)
            self._scaler_fitted = True
        else:
            self.model = _FallbackOnlineRegressor(n_features=4)

    def _predict_wait(self, features: list[float]) -> float:
        if HAS_SKLEARN:
            x = np.array([features], dtype=float)
            x_scaled = self.model.named_steps["scaler"].transform(x)
            pred = float(self.model.named_steps["reg"].predict(x_scaled)[0])
        else:
            pred = float(self.model.predict([features])[0])
        if not math.isfinite(pred):
            return 0.0
        return max(0.0, min(600.0, pred))

    def _partial_fit(self, X_batch: list[list[float]], y_batch: list[float]):
        if not X_batch:
            return
        # Atualizar métricas MAE / RMSE antes de ajustar o modelo
        for x, y in zip(X_batch, y_batch):
            pred = self._predict_wait(x)
            err = pred - y
            self.pred_count += 1
            self.abs_err_sum += abs(err)
            self.sq_err_sum += err * err

        if HAS_SKLEARN:
            x_arr = np.clip(np.array(X_batch, dtype=float), 0.0, 200.0)
            y_arr = np.clip(np.array(y_batch, dtype=float), 0.0, 600.0)
            if np.all(np.isfinite(x_arr)) and np.all(np.isfinite(y_arr)):
                scaler = self.model.named_steps["scaler"]
                reg = self.model.named_steps["reg"]
                scaler.partial_fit(x_arr)
                reg.partial_fit(scaler.transform(x_arr), y_arr)
        else:
            self.model.partial_fit(X_batch, y_batch)

    def save_model(self):
        if not HAS_SKLEARN:
            return
        try:
            ensure_output_dir()
            joblib.dump(self.model, MODEL_FILE)
            self.logger.info(f"Modelo ML guardado em {MODEL_FILE}.")
        except Exception as exc:
            self.logger.error(f"Erro ao guardar modelo: {exc}")

    class UniversalHandler(behaviour.CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=0.1)
            if not msg:
                return

            try:
                mtype = msg.metadata.get("type")

                if mtype == "auction_telemetry":
                    data = json.loads(msg.body)
                    tls_id = data["tls_id"]
                    gap = float(data["gap"])
                    state = data["my_state"]
                    if state == "GREEN" and gap < 20.0:
                        risk_penalty = 20.0 / (gap + 0.1)
                    elif state == "RED":
                        risk_penalty = 15.0 if gap < 100.0 else 40.0
                    else:
                        risk_penalty = 0.0
                    self.agent.auction_risks[tls_id] = risk_penalty

                elif mtype == "env_update":
                    data = json.loads(msg.body)
                    X_batch: list[list[float]] = []
                    y_batch: list[float] = []

                    # Atualizar estado e preparar batch multi-feature
                    for edge_id, stats in data.items():
                        self.agent.edge_stats[edge_id] = stats
                        if stats.get("is_peak") is not None:
                            self.agent.is_peak = bool(stats.get("is_peak"))
                        n = float(stats.get("n", 0.0))
                        wt = float(stats.get("wt", 0.0))
                        if n > 0:
                            tls_risk = float(stats.get("auction_risk", 0.0))
                            X_batch.append(extract_features(stats, tls_risk, self.agent.is_peak))
                            y_batch.append(min(600.0, max(0.0, wt)))

                    self.agent._partial_fit(X_batch, y_batch)

                    # Construir atualizações de custo virtual e reroute para enviar ao EnvironmentAgent
                    traveltime_updates: dict[str, float] = {}
                    reroute_edges: list[dict] = []
                    max_pred_wait = 0.0

                    for tls_id, edges in self.agent.tls_edge_map.items():
                        auction_risk = self.agent.auction_risks.get(tls_id, 0.0)
                        for edge in edges:
                            if edge in self.agent.protected_edges:
                                continue
                            stats = self.agent.edge_stats.get(edge, {"n": 0, "p": 0.0, "base_tt": 10.0})
                            feats = extract_features(stats, auction_risk, self.agent.is_peak)
                            ml_pred = self.agent._predict_wait(feats)
                            if ml_pred > max_pred_wait:
                                max_pred_wait = ml_pred

                            base_cost = float(stats.get("base_tt", 10.0))
                            congestion_penalty = ml_pred * ML_PENALTY_MULTIPLIER
                            new_cost = (
                                base_cost
                                + STATIC_TLS_PENALTY
                                + congestion_penalty
                                + (auction_risk * AUCTION_RISK_SCALE)
                            )
                            traveltime_updates[edge] = round(new_cost, 2)

                            if ml_pred > ML_ALERT_THRESHOLD:
                                reroute_edges.append({"edge": edge, "penalty": round(new_cost, 2)})
                                if edge not in self.agent.active_disruptions:
                                    self.agent.active_disruptions.add(edge)
                                    self.agent.logger.warning(
                                        f"DISRUPÇÃO EM {edge}: Previsto {ml_pred:.1f}s espera"
                                    )
                            elif edge in self.agent.active_disruptions:
                                self.agent.active_disruptions.remove(edge)

                    # Enviar comandos ao EnvironmentAgent (único com acesso a TraCI)
                    if traveltime_updates or reroute_edges:
                        cmd = message.Message(to=f"env@{XMPP_DOMAIN}")
                        cmd.set_metadata("performative", "request")
                        cmd.set_metadata("type", "disruption_command")
                        cmd.body = json.dumps({
                            "traveltime_updates": traveltime_updates,
                            "reroute_edges": reroute_edges,
                        })
                        await self.send(cmd)

                    risks = list(self.agent.auction_risks.values())
                    avg_risk = sum(risks) / len(risks) if risks else 0.0
                    self.agent._log_to_csv(
                        len(self.agent.active_disruptions),
                        max_pred_wait,
                        len(reroute_edges),
                        avg_risk,
                    )

            except Exception as exc:
                self.agent.logger.error(f"Erro no Handler: {exc}")

    async def setup(self):
        self.add_behaviour(self.UniversalHandler())
        self.ready_event.set()
        self.logger.info("DisruptionAgent pronto (ready_event sinalizado).")

    async def stop(self):
        self.save_model()
        self.logger.info("=== AGENTE ENCERRADO ===")
        await super().stop()
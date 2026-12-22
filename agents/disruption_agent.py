import asyncio
import json
import traci
import numpy as np
import os
import pickle
import logging
import csv
from datetime import datetime
from spade import agent, behaviour
from sklearn.linear_model import SGDRegressor
from config import XMPP_DOMAIN

# --- CONFIGURAÇÕES VISUAIS E FICHEIROS ---
CYAN = "\033[96m"
MAGENTA = "\033[95m"
RESET = "\033[0m"

MODEL_FILE = "traffic_brain.pkl"
LOG_FILE = "disruption_events.log"
CSV_FILE = "disruption_stats.csv"

## --- TUNABLES AJUSTADOS (Menos Desvios, Mais Inteligência) ---

# Baixar a penalização fixa. 
# Antes estava 12.0. Vamos pôr 5.0.
# Isto diz ao carro: "Se o sinal estiver verde/vazio, o centro é bom. Não fujas."
STATIC_TLS_PENALTY = 2.0 

# Aumentar o gatilho de alerta.
# Só consideramos "Disrupção" se a espera prevista for > 40s (antes era 25s).
# Isto evita que ele mande carros dar a volta por causa de uma fila pequena.
ML_ALERT_THRESHOLD = 40.0

# Reduzir o multiplicador.
# Antes multiplicávamos por 2.0. Agora 1.5.
# Se a fila for 20s, a penalização é 30s. É mais realista.
ML_PENALTY_MULTIPLIER = 1.5

# Manter baixo
AUCTION_RISK_SCALE = 0.5


class DisruptionAgent(agent.Agent):
    def __init__(self, jid, password, protected_edges, tls_edge_map, *args, **kwargs):
        super().__init__(jid, password, *args, **kwargs)
        
        # Conhecimento do Mapa
        self.protected_edges = protected_edges  # Set de arestas intocáveis (Sources/Sinks)
        self.tls_edge_map = tls_edge_map      # Dict {tls_id: [edge1, edge2...]}
        
        # Estado Interno
        self.edge_stats = {} 
        self.active_disruptions = set()
        self.auction_risks = {}               # Risco calculado pela volatilidade do leilão
        
        # Inicialização de Sistemas
        self._setup_logger()
        self._setup_csv()
        self.load_model()

    def _setup_logger(self):
        self.logger = logging.getLogger("DisruptionAgent")
        self.logger.setLevel(logging.INFO)
        if self.logger.handlers:
            self.logger.handlers = []  # Limpar anteriores
        file_handler = logging.FileHandler(LOG_FILE, mode='w')
        formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
        file_handler.setFormatter(formatter)
        self.logger.addHandler(file_handler)
        self.logger.info("=== AGENTE DISRUPTION INICIADO (Modo Universal) ===")

    def _setup_csv(self):
        if not os.path.exists(CSV_FILE):
            with open(CSV_FILE, 'w', newline='') as f:
                writer = csv.writer(f)
                writer.writerow(["Timestamp", "Active_Disruptions", "Max_Predicted_Wait", "Rerouted_Vehicles", "Avg_Auction_Risk"])

    def _log_to_csv(self, active_count, max_wait, rerouted_count, avg_risk):
        with open(CSV_FILE, 'a', newline='') as f:
            writer = csv.writer(f)
            writer.writerow([
                datetime.now().strftime("%H:%M:%S"), 
                active_count, 
                f"{max_wait:.2f}", 
                rerouted_count,
                f"{avg_risk:.2f}"
            ])

    def load_model(self):
        if os.path.exists(MODEL_FILE):
            try:
                with open(MODEL_FILE, 'rb') as f:
                    self.model = pickle.load(f)
                msg = f"Cérebro ML carregado de {MODEL_FILE}."
                print(f"{CYAN}[ML] {msg}{RESET}")
                self.logger.info(msg)
            except Exception as e:
                self.logger.error(f"Erro ao carregar modelo: {e}")
                self._init_new_model()
        else:
            print(f"{CYAN}[ML] Cérebro novo. A iniciar aprendizagem.{RESET}")
            self._init_new_model()

    def _init_new_model(self):
        self.model = SGDRegressor(loss='squared_error', penalty='l2', eta0=0.01)
        self.model.partial_fit([[0]], [0]) 

    def save_model(self):
        try:
            with open(MODEL_FILE, 'wb') as f:
                pickle.dump(self.model, f)
            self.logger.info("Modelo ML guardado com sucesso.")
        except Exception as e:
            self.logger.error(f"Erro ao guardar modelo: {e}")

    # --- O GRANDE UNIFICADOR: Um comportamento para governar todos ---
    # Isto resolve o erro "No behaviour matched" recebendo tudo num só sítio.
    class UniversalHandler(behaviour.CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=0.1)
            if not msg: return
            
            try:
                mtype = msg.metadata.get("type")

                # --- CASO 1: TELEMETRIA DE LEILÃO (Atualizar Riscos) ---
                if mtype == "auction_telemetry":
                    data = json.loads(msg.body)
                    tls_id = data["tls_id"]
                    gap = float(data["gap"])
                    state = data["my_state"]
                    
                    risk_penalty = 0.0
                    if state == "GREEN" and gap < 20.0:
                        risk_penalty = 20.0 / (gap + 0.1)
                    elif state == "RED":
                        risk_penalty = 15.0 if gap < 100 else 40.0
                    
                    self.agent.auction_risks[tls_id] = risk_penalty

                # --- CASO 2: ATUALIZAÇÃO DO AMBIENTE (ML & Decisão) ---
                elif mtype == "env_update":
                    data = json.loads(msg.body)
                    
                    # A. TREINO (LEARNING)
                    X_batch, y_batch = [], []
                    for edge_id, stats in data.items():
                        n = stats['n']; wt = stats['wt']
                        if n > 0:
                            X_batch.append([n])
                            y_batch.append(wt)
                        self.agent.edge_stats[edge_id] = n
                    if X_batch:
                        X_arr = np.clip(np.array(X_batch, dtype=float), 0.0, 200.0)
                        y_arr = np.clip(np.array(y_batch, dtype=float), 0.0, 600.0)
                        if np.all(np.isfinite(X_arr)) and np.all(np.isfinite(y_arr)):
                            self.agent.model.partial_fit(X_arr, y_arr)

                    # B. ANÁLISE E CUSTOS GLOBAIS
                    high_congestion_edges = []
                    max_pred_wait = 0.0
                    
                    for tls_id, edges in self.agent.tls_edge_map.items():
                        auction_risk = self.agent.auction_risks.get(tls_id, 0.0)
                        
                        for edge in edges:
                            if edge in self.agent.protected_edges: continue
                            
                            n_cars = self.agent.edge_stats.get(edge, 0)
                            ml_pred = float(self.agent.model.predict([[n_cars]])[0])
                            if not np.isfinite(ml_pred):
                                ml_pred = 0.0
                            ml_pred = float(np.clip(ml_pred, 0.0, 600.0))
                            if ml_pred > max_pred_wait: max_pred_wait = ml_pred
                            
                            # --- CUSTO VIRTUAL INTELIGENTE ---
                            try:
                                base_cost = traci.edge.getTraveltime(edge)
                            except traci.TraCIException:
                                continue
                            
                            # Penalização progressiva baseada nos Tunables
                            congestion_penalty = ml_pred * ML_PENALTY_MULTIPLIER
                            
                            # Custo Final = Físico + Fixo de Sinal + Congestionamento + Risco Leilão
                            new_virtual_cost = base_cost + STATIC_TLS_PENALTY + congestion_penalty + (auction_risk * AUCTION_RISK_SCALE)
                            
                            # Atualiza o mapa global (Influência Suave)
                            try:
                                traci.edge.adaptTraveltime(edge, new_virtual_cost)
                            except traci.TraCIException as exc:
                                self.agent.logger.debug(f"adaptTraveltime falhou em {edge}: {exc}")

                            # Decidir se precisa de Reroute Imediato (Se passar do Limiar de Alerta)
                            if ml_pred > ML_ALERT_THRESHOLD:
                                high_congestion_edges.append({
                                    "edge": edge,
                                    "penalty": new_virtual_cost # Passamos o custo exato calculado
                                })
                                if edge not in self.agent.active_disruptions:
                                    self.agent.active_disruptions.add(edge)
                                    self.agent.logger.warning(f"DISRUPÇÃO EM {edge}: Previsto {ml_pred:.1f}s espera")
                            else:
                                if edge in self.agent.active_disruptions:
                                    self.agent.active_disruptions.remove(edge)

                    # C. GESTÃO (REROUTE)
                    rerouted_count = 0
                    if high_congestion_edges:
                        rerouted_count = await self.agent.manage_traffic(high_congestion_edges)

                    # D. LOGS
                    avg_risk = np.mean(list(self.agent.auction_risks.values())) if self.agent.auction_risks else 0
                    self.agent._log_to_csv(len(self.agent.active_disruptions), max_pred_wait, rerouted_count, avg_risk)

            except Exception as e:
                # Log de erro silencioso para não sujar o terminal com spam
                self.agent.logger.error(f"Erro no Handler: {e}")

    async def manage_traffic(self, problems_list):
        """
        problems_list: Lista de dicts [{'edge': 'E1', 'penalty': 85.5}, ...]
        """
        count = 0
        try:
            # Mapa rápido para acesso
            problem_map = {p['edge']: p['penalty'] for p in problems_list}
            bad_edges_ids = set(problem_map.keys())
            
            vehicle_list = traci.vehicle.getIDList()
            for vid in vehicle_list:
                try:
                    route = traci.vehicle.getRoute(vid)
                    idx = traci.vehicle.getRouteIndex(vid)
                    future_route = route[idx+1:] # Rota futura
                    
                    # Interseção: O carro vai passar em alguma estrada má?
                    intersect = bad_edges_ids.intersection(future_route)
                    
                    if intersect:
                        v_type = traci.vehicle.getTypeID(vid)
                        
                        # --- AMBULÂNCIA (Só Catástrofe) ---
                        if v_type == "emergency":
                            # Só desvia se a penalização for > 150 (aprox 2 min parado)
                            max_penalty = max([problem_map[e] for e in intersect])
                            if max_penalty > 150.0:
                                for bad in intersect:
                                    traci.vehicle.setAdaptedTraveltime(vid, bad, 10000.0)
                                traci.vehicle.rerouteTraveltime(vid, current=True)
                                count += 1

                        # --- CARRO NORMAL (Balança Custo-Benefício) ---
                        else:
                            # Aplicamos o custo calculado.
                            # O SUMO decide: Se Custo Calculado > Caminho Canto -> Ele Muda.
                            # Se Custo Calculado < Caminho Canto -> Ele Mantém.
                            
                            apply_reroute = False
                            for bad in intersect:
                                calculated_cost = problem_map[bad]
                                traci.vehicle.setAdaptedTraveltime(vid, bad, calculated_cost)
                                apply_reroute = True
                            
                            if apply_reroute:
                                # Probabilidade de 80% para evitar "flickering"
                                if np.random.rand() < 0.8:
                                    traci.vehicle.rerouteTraveltime(vid, current=True)
                                    count += 1
                                    
                except: pass
        except: pass
        return count

    async def setup(self):
        print(f"{CYAN}Disruption Agent STARTING (Logs: {LOG_FILE}){RESET}")
        # Registar apenas UM comportamento para receber tudo
        self.add_behaviour(self.UniversalHandler())

    async def stop(self):
        self.save_model()
        self.logger.info("=== AGENTE ENCERRADO ===")
        await super().stop()
# environment/environment_agent.py
import asyncio
import shutil
import json
import traci
import csv
import os
from spade import agent, behaviour, message
from spade.template import Template
from agents.vehicle_agent import EmergencyVehicleAgent, VehicleAgent
from config import SUMO_CONFIG, XMPP_DOMAIN, SIM_MAX_STEPS, AGENT_PASSWORD, STEP_SLEEP

class EnvironmentAgent(agent.Agent):
    """
    Interface com o ambiente SUMO.
    Inclui:
    1. Safety Layer Stateless (Física + Orientação)
    2. Gestão de Agentes Veículo
    3. Integração com Gerador de Tráfego
    """

    def __init__(self, jid, password, tls_ids, traffic_generator=None, *args, **kwargs):
        super().__init__(jid, password, *args, **kwargs)
        self.sumocfg = SUMO_CONFIG
        self.tls_ids = list(tls_ids)
        self.vehicle_agents = {} 
        self._sumo_started = False
        
        # Para calcular decremento de score (Carro passou)
        self.last_step_vehicles = {}
        
        # Mapa de Orientação Aprendido (Para saber quem é parceiro e quem é inimigo)
        # { tls_id: { index: 'vertical' | 'horizontal' } }
        self.index_orientations = {tid: {} for tid in self.tls_ids}
        
        # O Gerador de Tráfego Dinâmico
        self.traffic_generator = traffic_generator
        # --- SISTEMA DE DADOS (CSV) ---
        self.step_count = 0
        # track when each vehicle entered: { vid: { 'start': float, 'type': str } }
        self.vehicle_tracker = {}
        self.global_csv = "global_metrics.csv"
        self.trips_csv = "completed_trips.csv"
        self.emergency_csv = "emergency_trips.csv"

        # Initialize global CSV (overwrite old)
        try:
            with open(self.global_csv, 'w', newline='') as f:
                writer = csv.writer(f)
                writer.writerow([
                    "Step",
                    "Total_Cars",
                    "Avg_Speed_m_s",
                    "Total_Waiting_Time",
                    "Total_CO2_mg",
                    "Halting_Vehicles"
                ])
        except Exception:
            pass

        try:
            with open(self.emergency_csv, 'w', newline='') as f:
                writer = csv.writer(f)
                writer.writerow([
                    "VehicleID",
                    "Duration_s",
                    "Waiting_Time_s",
                    "Route_Length_m",
                    "Avg_Speed_m_s",
                    "Arrival_Step"
                ])
        except Exception:
            pass

        # Initialize trips CSV
        try:
            with open(self.trips_csv, 'w', newline='') as f:
                writer = csv.writer(f)
                writer.writerow([
                    "VehicleID",
                    "Type",
                    "Duration_s",
                    "Waiting_Time_s",
                    "Route_Length_m",
                    "Arrival_Step"
                ])
        except Exception:
            pass

    class RunSimulationBehaviour(behaviour.CyclicBehaviour):
        async def on_start(self):
            print("[ENV] A iniciar SUMO...")
            preferred = os.getenv("SUMO_BINARY", "sumo-gui")
            if preferred == "sumo-gui" and os.name == "posix" and not os.environ.get("DISPLAY"):
                sumo_cmd = shutil.which("sumo") or shutil.which("sumo-gui")
            else:
                sumo_cmd = shutil.which(preferred) or shutil.which("sumo") or shutil.which("sumo-gui")
            if not sumo_cmd:
                raise RuntimeError("Não encontrei sumo-gui nem sumo no PATH.")
            traci.start([sumo_cmd, "-c", self.agent.sumocfg, "--start"])
            
            # Inicializar tudo a vermelho para segurança no arranque
            for tls_id in self.agent.tls_ids:
                num_links = len(traci.trafficlight.getControlledLinks(tls_id))
                traci.trafficlight.setRedYellowGreenState(tls_id, "r" * num_links)
                
            self.agent._sumo_started = True
            self.step = 0

        async def run(self):
            # Mantemos o ritmo de tempo real
            await asyncio.sleep(STEP_SLEEP)
            
            if not self.agent._sumo_started: return
            
            # 1. Gerar Tráfego (Antes do step físico)
            if self.agent.traffic_generator:
                self.agent.traffic_generator.step()

            try:
                traci.simulationStep()
            except traci.TraCIException:
                self.kill()
                return

            self.step += 1
            # keep a step counter for CSV logs
            self.agent.step_count = self.step
            current_time = traci.simulation.getTime()

            # 2. Gestão Automática de Agentes Veículo
            # Cria um agente SPADE para cada carro novo que entra no mapa
            departed = traci.simulation.getDepartedIDList()
            for vid in departed:
                if vid not in self.agent.vehicle_agents:
                    # Substituir pontos por underscore para JID válido
                    safe_vid = vid.replace(".", "_")
                    v_jid = f"car_{safe_vid}@{XMPP_DOMAIN}"
                    
                    # --- DECISÃO DE TIPO ---
                    v_type = traci.vehicle.getTypeID(vid)
                    
                    if v_type == "emergency":
                        # Cria Agente de Emergência
                        v_agent = EmergencyVehicleAgent(v_jid, AGENT_PASSWORD, vid)
                        # Opcional: print de debug
                        # print(f"[ENV] 🚑 Nova Ambulância detetada: {vid}")
                    else:
                        # Cria Agente Normal
                        v_agent = VehicleAgent(v_jid, AGENT_PASSWORD, vid)

                    await v_agent.start(auto_register=True)
                    self.agent.vehicle_agents[vid] = v_agent
                    # register vehicle entry for trips CSV (store start, type, route_len, acc_wait)
                    try:
                        route_len = 0.0
                        try:
                            route = traci.vehicle.getRoute(vid)
                            for e in route:
                                if not e.startswith(":"): 
                                    try:
                                        route_len += traci.edge.getLength(e)
                                    except: 
                                        pass
                        except Exception:
                            route_len = 'N/A'

                        v_type = traci.vehicle.getTypeID(vid)

                        self.agent.vehicle_tracker[vid] = {
                            'start': current_time,
                            'type': v_type,
                            'acc_wait': 0.0, # Inicializa a zero
                            'route_len': route_len if route_len != 'N/A' else 0.0
                        }
                    except Exception as e:
                        print(f"Erro no tracker setup: {e}")
            
            # Remover agentes que saíram do mapa
            arrived = traci.simulation.getArrivedIDList()
            for vid in arrived:
                if vid in self.agent.vehicle_agents:
                    await self.agent.vehicle_agents.pop(vid).stop()
                # Log trip info to CSV if we tracked its start (use accumulated wait & route_len)
                try:
                    vdata = self.agent.vehicle_tracker.pop(vid, None)
                    if vdata is None:
                        continue

                    duration = current_time - float(vdata.get('start', current_time))
                    vtype = vdata.get('type', 'passenger')
                    route_len_val = float(vdata.get('route_len', 0.0))
                    waiting_val = float(vdata.get('acc_wait', 0.0))
                    avg_speed_val = (route_len_val / duration) if duration > 0 else 0.0

                    waiting_str = f"{waiting_val:.2f}"
                    route_len_str = f"{route_len_val:.1f}"
                    duration_str = f"{duration:.2f}"
                    avg_speed_str = f"{avg_speed_val:.2f}"

                    if vtype == "emergency":
                        print(f"[🚑 CHEGADA] Ambulância {vid} completou em {duration_str}s (Wait: {waiting_str}s)")
                        with open(self.agent.emergency_csv, 'a', newline='') as f:
                            writer = csv.writer(f)
                            writer.writerow([
                                vid,
                                duration_str,
                                waiting_str,
                                route_len_str,
                                avg_speed_str,
                                self.agent.step_count
                            ])
                    else:
                        with open(self.agent.trips_csv, 'a', newline='') as f:
                            writer = csv.writer(f)
                            writer.writerow([
                                vid,
                                vtype,
                                duration_str,
                                waiting_str,
                                route_len_str,
                                self.agent.step_count
                            ])
                except Exception as exc:
                    print(f"[ENV] Erro ao gravar trip CSV para {vid}: {exc}")
            
            # 3. Global Snapshot CSV (network-level metrics)
            try:
                vehicle_list = traci.vehicle.getIDList()
                n_cars = len(vehicle_list)
                if n_cars > 0:
                    total_speed = 0.0
                    total_wait = 0.0
                    total_co2 = 0.0
                    halting = 0
                    for vid in vehicle_list:
                        try:
                            if vid in self.agent.vehicle_tracker:
                                w = traci.vehicle.getAccumulatedWaitingTime(vid)
                                self.agent.vehicle_tracker[vid]['acc_wait'] = float(w)
                            sp = traci.vehicle.getSpeed(vid)
                            total_speed += sp
                            total_wait += traci.vehicle.getWaitingTime(vid)
                            total_co2 += float(traci.vehicle.getCO2Emission(vid))
                            if sp < 0.1:
                                halting += 1
                        except traci.TraCIException:
                            pass
                    avg_speed = total_speed / n_cars if n_cars else 0.0
                    try:
                        with open(self.agent.global_csv, 'a', newline='') as f:
                            writer = csv.writer(f)
                            writer.writerow([
                                self.agent.step_count,
                                n_cars,
                                f"{avg_speed:.2f}",
                                f"{total_wait:.1f}",
                                f"{total_co2:.1f}",
                                halting
                            ])
                    except Exception:
                        pass
            except Exception:
                pass

            # 4. Processar Sensores e Enviar Eventos aos Sinais
            await self.process_sensors_and_broadcast()

            if self.step >= SIM_MAX_STEPS:
                traci.close()
                self.kill()

        async def process_sensors_and_broadcast(self):
            for tls_id in self.agent.tls_ids:
                current_light_state = traci.trafficlight.getRedYellowGreenState(tls_id)
                links = traci.trafficlight.getControlledLinks(tls_id)
                controlled_edges = set()
                for lg in links:
                    if lg: controlled_edges.add(traci.lane.getEdgeID(lg[0][0]))
                
                edge_stats = {
                    eid: {
                        "n": 0,
                        "wt": 0.0,
                        "p": 0.0,
                        "lights": current_light_state,
                        "emergency": False,
                        "emergency_dist": 0.0,
                    }
                    for eid in controlled_edges
                }

                # Deduplicar lanes: um mesmo cruzamento tem vários links para a mesma lane
                seen_lanes = set()
                for lg in links:
                    if not lg:
                        continue
                    lane_id = lg[0][0]
                    if lane_id in seen_lanes:
                        continue
                    seen_lanes.add(lane_id)

                    edge_id = traci.lane.getEdgeID(lane_id)
                    current_vehs = set(traci.lane.getLastStepVehicleIDs(lane_id))

                    # --- DETEÇÃO DE "CARRO PASSOU" (Evento Rápido) ---
                    previous_vehs = self.agent.last_step_vehicles.get(lane_id, set())
                    cars_left = previous_vehs - current_vehs
                    if cars_left:
                        target_jid = f"{edge_id}_{tls_id}@{XMPP_DOMAIN}"
                        msg = message.Message(to=target_jid)
                        msg.set_metadata("type", "car_passed")
                        msg.body = str(len(cars_left))
                        await self.send(msg)

                    lane_len = traci.lane.getLength(lane_id)
                    has_emergency = False
                    emergency_dist = 0.0
                    force_extend_sent = False

                    for vid in current_vehs:
                        try:
                            speed = traci.vehicle.getSpeed(vid)
                            pos = traci.vehicle.getLanePosition(vid)
                            dist = max(0.0, lane_len - pos)

                            # Segurança (Force Extend)
                            if not force_extend_sent and speed > 10.0 and 2.0 < dist < ((speed ** 2) / 8.0):
                                target_jid = f"{edge_id}_{tls_id}@{XMPP_DOMAIN}"
                                msg = message.Message(to=target_jid)
                                msg.set_metadata("type", "force_extend")
                                await self.send(msg)
                                force_extend_sent = True

                            # Emergência e proximidade
                            if traci.vehicle.getTypeID(vid) == "emergency":
                                has_emergency = True
                                emergency_dist = max(emergency_dist, max(0.0, 150.0 - dist))

                            # Proximidade normalizada
                            if dist < 150.0:
                                edge_stats[edge_id]["p"] += (150.0 - dist) / 150.0
                        except traci.TraCIException:
                            continue

                    # Contagem ÚNICA por lane (corrige dupla/múltipla contagem anterior)
                    edge_stats[edge_id]["n"] += len(current_vehs)
                    edge_stats[edge_id]["wt"] += traci.lane.getWaitingTime(lane_id)

                    if has_emergency:
                        edge_stats[edge_id]["emergency"] = True
                        edge_stats[edge_id]["emergency_dist"] = max(
                            edge_stats[edge_id]["emergency_dist"], emergency_dist
                        )

                    self.agent.last_step_vehicles[lane_id] = current_vehs

                # Enviar Broadcast JSON (Update periódico para corrigir desvios)
                if edge_stats:
                    msg_body = json.dumps(edge_stats)
                    for eid in edge_stats:
                        msg = message.Message(to=f"{eid}_{tls_id}@{XMPP_DOMAIN}")
                        msg.set_metadata("type", "env_update")
                        msg.body = msg_body
                        await self.send(msg)

                    # --- 2. NOVO: ENVIAR PARA O DISRUPTION AGENT ---
                    # Enviar uma cópia completa dos dados para o gestor de tráfego
                    disruption_msg = message.Message(to=f"disruption@{XMPP_DOMAIN}")
                    disruption_msg.set_metadata("type", "env_update")
                    disruption_msg.body = msg_body
                    await self.send(disruption_msg)

    class HandleSignalCommandsBehaviour(behaviour.CyclicBehaviour):
        async def run(self):
            # Timeout curto para processar comandos o mais rápido possível
            msg = await self.receive(timeout=0.05)
            if not msg: return
            
            try:
                data = json.loads(msg.body)
                tls_id = data["tls_id"]
                my_indexes = data["indexes"] 
                desired_char = data["state"] 
                my_orientation = data.get("orientation", "unknown")
                
                # 1. Aprender Orientação (Auto-Discovery)
                if my_orientation != "unknown":
                    for idx in my_indexes:
                        self.agent.index_orientations[tls_id][idx] = my_orientation

                # 2. Ler Estado Físico Atual
                current_str = traci.trafficlight.getRedYellowGreenState(tls_id)
                
                # --- SAFETY LAYER STATELESS (O JUÍZ) ---
                if desired_char == 'G':
                    is_safe = True
                    for i, char in enumerate(current_str):
                        # Se o índice 'i' não é meu e está Aberto (Verde ou Amarelo)
                        if i not in my_indexes and char.lower() in ['g', 'y']:
                            
                            # Verificar quem é este índice 'i'
                            other_orientation = self.agent.index_orientations[tls_id].get(i, "unknown")
                            
                            # REGRA: Se a orientação for DIFERENTE, é colisão -> Bloqueia
                            # Se for IGUAL (Parceiro), é compatível -> Deixa passar
                            if other_orientation != my_orientation:
                                is_safe = False
                                # print(f"[ENV] ⛔ Bloqueio: {my_orientation} vs {other_orientation} (idx {i})")
                                break
                    
                    if not is_safe:
                        return # Ignora silenciosamente, o agente tenta depois

                # 3. Aplicar Mudança (respeita complex_state G/g quando enviado pelo SignalAgent)
                complex_state = data.get("complex_state", {}) or {}
                state_list = list(current_str)
                changed = False
                for idx in my_indexes:
                    if idx < len(state_list):
                        target_char = complex_state.get(str(idx), complex_state.get(idx, desired_char))
                        if state_list[idx] != target_char:
                            state_list[idx] = target_char
                            changed = True
                
                if changed:
                    traci.trafficlight.setRedYellowGreenState(tls_id, "".join(state_list))

            except Exception as e:
                print(f"[ENV ERROR] {e}")

    async def setup(self):
        print(f"EnvironmentAgent {self.jid} ready.")
        self.add_behaviour(self.RunSimulationBehaviour())
        
        cmd = Template()
        cmd.set_metadata("type", "set_light_state")
        self.add_behaviour(self.HandleSignalCommandsBehaviour(), cmd)
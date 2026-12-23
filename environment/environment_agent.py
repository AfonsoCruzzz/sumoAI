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
                    "step",
                    "average_speed_m_s",
                    "Duration_s",
                    "Total_Waiting_Time",
                    "Total_Route_Length",
                    "Waiting_Time_s",
                    "Route_Length_m",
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
            sumo_cmd = shutil.which("sumo-gui") or shutil.which("sumo")
            traci.start([sumo_cmd, "-c", self.agent.sumocfg, "--start"])
            
            # Inicializar tudo a vermelho para segurança no arranque
            for tls_id in self.agent.tls_ids:
                traci.trafficlight.setRedYellowGreenState(tls_id, "r" * 20)
                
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
                    duration = None
                    if vdata is not None:
                        try:
                            duration = current_time - float(vdata.get('start', current_time))
                        except Exception:
                            duration = None
                    vtype = vdata.get('type', 'passenger') # Default para passenger

                    # 3. Formatar Strings (com a correção do waiting time acumulado)
                    waiting_str = f"{float(vdata.get('acc_wait', 0.0)):.2f}"
                    route_len_str = f"{float(vdata.get('route_len', 0.0)):.1f}"
                    duration_str = f"{duration:.2f}"
                    co2_str = 'N/A'

                    # --- LÓGICA DE SEPARAÇÃO ---
                    # Se for emergência, escreve no ficheiro especial
                    if vtype == "emergency":
                        filename = self.agent.emergency_csv
                        # Opcional: Print no terminal para veres em tempo real
                        print(f"[🚑 CHEGADA] Ambulância {vid} completou em {duration_str}s (Wait: {waiting_str}s)")
                        
                        # Escreve no CSV de emergência
                        with open(filename, 'a', newline='') as f:
                            writer = csv.writer(f)
                            writer.writerow([
                                vid,
                                duration_str,
                                waiting_str,
                                route_len_str,
                                self.agent.step_count
                            ])
                    else:
                        # Carros normais vão para o ficheiro habitual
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

                    if vdata:
                        if 'acc_wait' in vdata:
                            try:
                                waiting_str = f"{float(vdata['acc_wait']):.2f}"
                            except Exception:
                                waiting_str = 'N/A'
                        if 'route_len' in vdata:
                            try:
                                route_len_str = f"{float(vdata['route_len']):.1f}" if isinstance(vdata['route_len'], float) else str(vdata['route_len'])
                            except Exception:
                                route_len_str = 'N/A'

                    with open(self.agent.trips_csv, 'a', newline='') as f:
                        writer = csv.writer(f)
                        writer.writerow([
                            vid,
                            vtype,
                            f"{duration:.2f}" if duration is not None else 'N/A',
                            waiting_str,
                            route_len_str,
                            self.agent.step_count
                        ])
                except Exception:
                    pass
            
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
                        # --- ATUALIZAÇÃO CRÍTICA DO TRACKER ---
                        if vid in self.agent.vehicle_tracker:
                            try:
                                # Tenta obter o acumulado. Se o carro ainda está vivo, isto funciona.
                                # Nota: getAccumulatedWaitingTime retorna o tempo desde o início da viagem
                                w = traci.vehicle.getAccumulatedWaitingTime(vid)
                                self.agent.vehicle_tracker[vid]['acc_wait'] = float(w)
                            except:
                                pass
                        try:
                            sp = traci.vehicle.getSpeed(vid)
                            total_speed += sp
                            # update per-vehicle accumulated waiting if we're tracking it
                            try:
                                if vid in self.agent.vehicle_tracker:
                                    try:
                                        acc_wait = traci.vehicle.getAccumulatedWaitingTime(vid)
                                        self.agent.vehicle_tracker[vid]['acc_wait'] = float(acc_wait)
                                    except Exception:
                                        pass
                            except Exception:
                                pass
                            try:
                                total_wait += traci.vehicle.getWaitingTime(vid)
                            except Exception:
                                pass
                            try:
                                total_co2 += float(traci.vehicle.getCO2Emission(vid))
                            except Exception:
                                pass
                            if sp < 0.1:
                                halting += 1
                        except Exception:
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
                
                # Adicionamos o campo 'emergency' às estatísticas
                edge_stats = {
                    eid: {"n": 0, "wt": 0.0, "p": 0.0, "lights": current_light_state, "emergency": False} 
                    for eid in controlled_edges
                }
                
                for lg in links:
                    if not lg: continue
                    lane_id = lg[0][0]
                    edge_id = traci.lane.getEdgeID(lane_id)
                    
                    # Veículos na lane neste instante
                    current_vehs = set(traci.lane.getLastStepVehicleIDs(lane_id))
                    
                    # --- DETEÇÃO DE "CARRO PASSOU" (Evento Rápido) ---
                    previous_vehs = self.agent.last_step_vehicles.get(lane_id, set())
                    cars_left = previous_vehs - current_vehs
                    
                    if cars_left:
                        # Envia mensagem direta para reduzir score imediatamente
                        target_jid = f"{edge_id}_{tls_id}@{XMPP_DOMAIN}"
                        msg = message.Message(to=target_jid)
                        msg.set_metadata("type", "car_passed")
                        msg.body = str(len(cars_left))
                        await self.send(msg)

                    # --- DETEÇÃO DE SEGURANÇA (Force Extend) ---
                    lane_len = traci.lane.getLength(lane_id)
                    for vid in current_vehs:
                        try:
                            speed = traci.vehicle.getSpeed(vid)
                            pos = traci.vehicle.getLanePosition(vid)
                            dist = lane_len - pos
                            
                            # Se velocidade alta (>36km/h) e na zona de perigo
                            if speed > 10.0 and 2.0 < dist < ((speed**2)/8.0):
                                target_jid = f"{edge_id}_{tls_id}@{XMPP_DOMAIN}"
                                msg = message.Message(to=target_jid)
                                msg.set_metadata("type", "force_extend")
                                await self.send(msg)
                                break # Basta um carro perigoso
                        except: pass
                    
                    # --- DETEÇÃO DE EMERGÊNCIA ---
                    has_emergency = False
                    for vid in current_vehs:
                        try:
                            # Verifica o tipo do veículo no SUMO
                            if traci.vehicle.getTypeID(vid) == "emergency":
                                has_emergency = True
                                # print(f"[ENV] 🚑 Emergência detetada em {edge_id}!")
                                break
                        except: pass

                    edge_stats[edge_id]["n"] += len(current_vehs)
                    edge_stats[edge_id]["wt"] += traci.lane.getWaitingTime(lane_id)

                    # Se houver UMA ambulância na lane, a edge inteira entra em modo emergência
                    if has_emergency:
                        edge_stats[edge_id]["emergency"] = True
                    # Atualizar memória para o próximo step
                    self.agent.last_step_vehicles[lane_id] = current_vehs
                    
                    # --- DADOS PARA O BROADCAST LENTO (Sync) ---
                    edge_stats[edge_id]["n"] += len(current_vehs)
                    edge_stats[edge_id]["wt"] += traci.lane.getWaitingTime(lane_id)
                    
                    for vid in current_vehs:
                        try:
                            dist = lane_len - traci.vehicle.getLanePosition(vid)
                            if dist < 150: 
                                edge_stats[edge_id]["p"] += (150-dist)/150.0
                        except: pass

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

                # 3. Aplicar Mudança
                state_list = list(current_str)
                changed = False
                for idx in my_indexes:
                    if idx < len(state_list):
                        if state_list[idx].lower() != desired_char.lower():
                            state_list[idx] = desired_char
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
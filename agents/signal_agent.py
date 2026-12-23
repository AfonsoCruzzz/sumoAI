# agents/signal_agent.py
import asyncio
import json
import time
from spade import agent, behaviour, message
from spade.template import Template
from config import XMPP_DOMAIN, MIN_GREEN_TIME

RESET = "\033[0m"
RED_TXT = "\033[91m"
GREEN_TXT = "\033[92m"
BOLD = "\033[1m"

STATE_RED = "RED"
STATE_GREEN = "GREEN"
STATE_YELLOW = "YELLOW"

class SignalAgent(agent.Agent):
    def __init__(self, jid, password, tls_id, edge_id, indexes, partner_jid, neighbors_jids, direction, turn_types, *args, **kwargs):
        super().__init__(jid, password, *args, **kwargs)
        self.turn_types = turn_types
        self.tls_id = tls_id
        self.edge_id = edge_id
        self.controlled_indexes = indexes
        self.partner_jid = partner_jid
        self.neighbors_jids = neighbors_jids
        self.orientation = "vertical" if direction in ["N", "S"] else "horizontal"

        self.state = STATE_RED
        # Scores "Stateless" (recalculados a cada instante)
        self.n = 0
        self.wt = 0.0
        self.p = 0.0
        
        self.start_time_green = 0
        self.must_stay_green_until = 0 
        self.partner_last_score = 0
        self.partner_score_time = 0
        self.last_green_enforce = 0

        # Apenas precisamos de saber se há emergência e a distância
        self.has_emergency = False
        self.emergency_dist = 0.0

    def update_n_decrement(self, count):
        self.n = max(0, self.n - count)

    def trigger_safety_extension(self):
        self.must_stay_green_until = time.time() + 2.0

    # ==========================================
    # LÓGICA DE NEGOCIAÇÃO SIMÉTRICA (P2P)
    # ==========================================
    async def run_auction_cycle(self, behaviour_ref):
        # 1. Recolher Score Próprio e do Parceiro
        my_local = self.calculate_local_score()
        partner_score = await self.get_partner_score(behaviour_ref)
        
        my_team_score = my_local + partner_score
        
        # Se a equipa tem 0 score, não vale a pena lutar.
        # EXCEÇÃO: Se já estou Verde, quero manter-me Verde até perder (hysteresis),
        # mas se estiver vazio, acabo por perder contra qualquer inimigo com 1 carro.
        if my_team_score <= 0 and self.state == STATE_RED: 
            return

        # 2. Desafiar Inimigos (Vizinhos)
        if not self.neighbors_jids:
            # Sem inimigos -> Ganho sempre
            await self.set_state_green(behaviour_ref)
            return

        cfp = message.Message()
        cfp.set_metadata("performative", "cfp")
        cfp.set_metadata("type", "traffic_auction")
        cfp.body = str(my_team_score)
        
        for n_jid in self.neighbors_jids:
            cfp.to = n_jid
            await behaviour_ref.send(cfp)

        # 3. Esperar Respostas
        enemy_scores = []
        end_time = time.time() + 0.25
        while time.time() < end_time:
            msg = await behaviour_ref.receive(timeout=0.05)
            if not msg: continue
            
            perf = msg.metadata.get("performative")
            if perf == "propose": 
                try: enemy_scores.append(float(msg.body))
                except: pass
            elif perf == "cfp":
                # Se receber um desafio durante o meu desafio, respondo logo
                await self.handle_cfp_request(behaviour_ref, msg)

        max_enemy = max(enemy_scores) if enemy_scores else 0
        self.last_enemy_score = max_enemy
        
        # 4. Decisão Soberana
        if my_team_score > max_enemy:
            # A minha equipa ganhou!
            # Eu mudo para Verde. (O meu parceiro fará a mesma conta e mudará também)
            # print(f"{GREEN_TXT}[{self.edge_id}] Venci ({my_team_score:.1f} vs {max_enemy:.1f}){RESET}")
            
            # Avisar inimigos que perderam
            for n_jid in self.neighbors_jids:
                rej = message.Message(to=n_jid)
                rej.set_metadata("performative", "reject-proposal")
                await behaviour_ref.send(rej)
            
            # Esperar buffer de segurança (para os outros ficarem vermelhos) se eu estava vermelho
            if self.state == STATE_RED:
                 await asyncio.sleep(2.0)

            await self.set_state_green(behaviour_ref)
        
        else:
            # A minha equipa perdeu.
            # print(f"[{self.edge_id}] Perdi ({my_team_score:.1f} vs {max_enemy:.1f})")
            pass # Fico quieto ou mudo para vermelho se receber reject depois

    async def handle_cfp_request(self, behaviour_ref, msg):
        my_local = self.calculate_local_score()
        partner_score = self.partner_last_score 
        total = my_local + partner_score
        
        # Bonus defensivo para evitar oscilação excessiva ("Flicker")
        if self.state in [STATE_GREEN, STATE_YELLOW] and total > 0: 
            total *= 1.1 
        
        reply = message.Message(to=str(msg.sender))
        reply.set_metadata("performative", "propose")
        reply.body = str(total)
        await behaviour_ref.send(reply)

    def calculate_local_score(self):
        if self.has_emergency:
            # PESO MASSIVO: 10.000 pontos.
            # + emergency_dist para desempatar (quem tiver viagem mais longa ganha)
            return 10000.0 + self.emergency_dist
        # Sem memória de scores passados. Usa o n atual.
        return (self.n * 5.0) + (pow(self.wt, 1.6) * 1.0) + (self.p * 10.0)

    # ==========================
    # GESTÃO DE ESTADOS
    # ==========================
    async def set_state_green(self, behaviour_ref):
        if self.state == STATE_GREEN: return
        self.state = STATE_GREEN
        self.start_time_green = time.time()
        await self.change_light("G", behaviour_ref)

    async def set_state_red(self, behaviour_ref):
        if self.state == STATE_RED: return
        # Proteção de segurança (carro rápido)
        if time.time() < self.must_stay_green_until: return 
        
        # Sequência Amarela
        self.state = STATE_YELLOW
        await self.change_light("y", behaviour_ref)
        await asyncio.sleep(2.0)
        
        self.state = STATE_RED
        await self.change_light("r", behaviour_ref)

    async def change_light(self, base_char, behaviour_ref):
        env_jid = f"env@{XMPP_DOMAIN}"
        msg = message.Message(to=env_jid)
        msg.set_metadata("performative", "request")
        msg.set_metadata("type", "set_light_state")
        
        final_state_map = {}
        
        if base_char == 'G':
            for idx in self.controlled_indexes:
                # Se ganhei o leilão com score de emergência -> Prioridade Total
                if self.has_emergency:
                    final_state_map[idx] = "G" # Ignora 'g', passa com tudo!
                else:
                    # Comportamento normal de cedência
                    t_type = self.turn_types.get(idx, "straight")
                    final_state_map[idx] = "g" if t_type == "left" else "G"
        else:
            for idx in self.controlled_indexes:
                final_state_map[idx] = base_char

        payload = {
            "tls_id": self.tls_id,
            "indexes": self.controlled_indexes,
            "state": base_char,
            "orientation": self.orientation,
            "complex_state": final_state_map # {0: 'G', 1: 'g'}
        }
        msg.body = json.dumps(payload)
        await behaviour_ref.send(msg)


    async def get_partner_score(self, behaviour_ref):
        # Cache curto (0.5s) para não spammar, mas garantir dados frescos
        if (time.time() - self.partner_score_time) < 0.5: 
            return self.partner_last_score
            
        if self.partner_jid:
            msg = message.Message(to=self.partner_jid)
            msg.set_metadata("type", "score_query")
            await behaviour_ref.send(msg)
            # Não bloqueia à espera da resposta para manter o ritmo, 
            # usa o último conhecido se não responder logo.
        return self.partner_last_score

    # ==========================
    # BEHAVIOURS
    # ==========================
    class NegotiationManager(behaviour.CyclicBehaviour):
        async def run(self):
            # CONSTANTE: Ocorre sempre a cada 0.5s
            await asyncio.sleep(0.5)
            
            try:
                # Watchdog para insistir no Verde (se o Env rejeitou antes)
                if self.agent.state == STATE_GREEN:
                    if (time.time() - self.agent.last_green_enforce) > 0.8:
                        await self.agent.change_light("G", self)
                        self.agent.last_green_enforce = time.time()
                
                # Executar Leilão (Independentemente de ser Red ou Green)
                # Mesmo que esteja Verde, recalculo para saber se devo continuar Verde
                # ou se perdi a vantagem.
                await self.agent.run_auction_cycle(self)
                
            except Exception as e:
                pass # print(f"NegErr: {e}")

    class CommunicationHandler(behaviour.CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=0.1)
            if not msg: return
            try:
                mtype = msg.metadata.get("type")
                perf = msg.metadata.get("performative")
                
                if mtype == "env_update":
                    try:
                        d = json.loads(msg.body)[self.agent.edge_id]
                        self.agent.n = d['n']
                        self.agent.wt = d['wt']
                        self.agent.p = d['p']
                        
                        # Ler flag de emergência
                        self.agent.has_emergency = d.get('emergency', False)
                        
                        if self.agent.has_emergency and self.agent.state == STATE_RED:
                             print(f"{RED_TXT}[{self.agent.edge_id}] 🚑 EMERGÊNCIA! A forçar prioridade máxima...{RESET}")
                    
                    except Exception as e:
                        pass

                elif mtype == "env_update":
                    # ... (Lógica normal de update) ...
                    # Nota: Removemos a lógica antiga de self.has_emergency se quisermos limpar código,
                    # ou deixamos como fallback. O Orchestrator é agora o soberano.
                    pass

                elif mtype == "car_passed":
                    try: self.agent.update_n_decrement(int(msg.body))
                    except: pass
                
                elif mtype == "force_extend":
                    self.agent.trigger_safety_extension()
                
                elif perf == "cfp":
                    await self.agent.handle_cfp_request(self, msg)
                
                elif perf == "reject-proposal":
                    # Fui derrotado por um vizinho
                    if self.agent.state == STATE_GREEN:
                         if time.time() > self.agent.must_stay_green_until:
                             if (time.time() - self.agent.start_time_green) > MIN_GREEN_TIME:
                                 await self.agent.set_state_red(self)
                
                elif mtype == "score_query":
                    reply = message.Message(to=str(msg.sender))
                    reply.set_metadata("type", "score_reply")
                    reply.body = str(self.agent.calculate_local_score())
                    await self.send(reply)
                
                elif mtype == "score_reply":
                    try: self.agent.partner_last_score = float(msg.body); self.agent.partner_score_time = time.time()
                    except: pass
                    
            except Exception as e: print(f"CommErr: {e}")

    class TelemetryBehaviour(behaviour.PeriodicBehaviour):
            async def run(self):
                # 1. Calcular o Score da Minha Equipa (Vencedora atual ou perdedora)
                my_score = self.agent.calculate_local_score() + self.agent.partner_last_score
                
                # 2. Estimar o Score da Equipa Adversária (Baseado no último leilão)
                # (Simplificação: usamos o maior valor que ouvimos no último leilão)
                enemy_score = 0
                # Precisamos de guardar o 'max_enemy' algures no run_auction_cycle, 
                # mas por agora vamos assumir que guardaste numa variavel self.agent.last_enemy_score
                if hasattr(self.agent, 'last_enemy_score'):
                    enemy_score = self.agent.last_enemy_score
                
                # 3. O GAP (A Diferença de Segurança)
                # Se Gap for pequeno (ex: 5), o risco de mudança é alto.
                # Se Gap for grande (ex: 1000), o estado é estável.
                gap = abs(my_score - enemy_score)
                
                # 4. Enviar para o Disruption Agent
                msg = message.Message(to=f"disruption@{XMPP_DOMAIN}")
                msg.set_metadata("type", "auction_telemetry")
                
                payload = {
                    "tls_id": self.agent.tls_id,
                    "gap": gap,
                    "my_state": self.agent.state, # RED ou GREEN
                    "controlled_edges": self.agent.controlled_indexes # Precisamos saber quais edges são afetadas
                }
                msg.body = json.dumps(payload)
                await self.send(msg)

    async def setup(self):
        self.add_behaviour(self.NegotiationManager())
        self.add_behaviour(self.CommunicationHandler())
        self.add_behaviour(self.TelemetryBehaviour(period=1.0))  # A cada 1 segundo
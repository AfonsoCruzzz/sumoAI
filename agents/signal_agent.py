# agents/signal_agent.py
import asyncio
import json
import time

from spade import agent, behaviour, message

from config import (
    AGING_BOOST_AFTER_S,
    AGING_WEIGHT,
    MAX_GREEN_TIME,
    MIN_GREEN_TIME,
    XMPP_DOMAIN,
    YELLOW_TIME,
)

RESET = "\033[0m"
RED_TXT = "\033[91m"

STATE_RED = "RED"
STATE_GREEN = "GREEN"
STATE_YELLOW = "YELLOW"


class SignalAgent(agent.Agent):
    def __init__(
        self,
        jid,
        password,
        tls_id,
        edge_id,
        indexes,
        partner_jid,
        neighbors_jids,
        direction,
        turn_types,
        downstream_jids=None,
        *args,
        **kwargs,
    ):
        super().__init__(jid, password, *args, **kwargs)
        self.turn_types = turn_types
        self.tls_id = tls_id
        self.edge_id = edge_id
        self.controlled_indexes = indexes
        self.partner_jid = partner_jid
        self.neighbors_jids = neighbors_jids
        self.downstream_jids = list(downstream_jids or [])
        self.orientation = "vertical" if direction in ["N", "S"] else "horizontal"

        self.state = STATE_RED
        self.n = 0
        self.wt = 0.0
        self.p = 0.0

        self.start_time_green = 0.0
        self.red_since = time.time()
        self.must_stay_green_until = 0.0
        self.partner_last_score = 0.0
        self.partner_score_time = 0.0
        self.last_green_enforce = 0.0
        self.last_enemy_score = 0.0

        # Emergência & Onda Verde
        self.has_emergency = False
        self.emergency_dist = 0.0
        self.green_wave_until = 0.0
        self.last_wave_sent = 0.0

    def update_n_decrement(self, count):
        self.n = max(0, self.n - count)

    def trigger_safety_extension(self):
        self.must_stay_green_until = time.time() + 2.0

    def calculate_local_score(self) -> float:
        now = time.time()
        if self.has_emergency:
            return 10000.0 + self.emergency_dist
        if now < self.green_wave_until:
            return 8500.0

        base = (self.n * 5.0) + (pow(max(0.0, self.wt), 1.6) * 1.0) + (self.p * 10.0)

        # Anti-starvation: se está vermelho há muito tempo com carros à espera, aplica aging boost
        if self.state == STATE_RED and self.n > 0:
            wait_red = now - self.red_since
            if wait_red > AGING_BOOST_AFTER_S:
                base += (wait_red - AGING_BOOST_AFTER_S) * AGING_WEIGHT

        # Limitar permanência em verde após MAX_GREEN_TIME se não houver emergência
        if self.state == STATE_GREEN and (now - self.start_time_green) > MAX_GREEN_TIME:
            base *= 0.5

        return base

    async def broadcast_green_wave(self, behaviour_ref):
        """Envia alerta proativo ('onda verde') aos semáforos a jusante da ambulância."""
        now = time.time()
        if not self.downstream_jids or (now - self.last_wave_sent) < 3.0:
            return
        self.last_wave_sent = now
        for djid in self.downstream_jids:
            alert = message.Message(to=djid)
            alert.set_metadata("performative", "inform")
            alert.set_metadata("type", "forward_alert")
            alert.body = json.dumps({
                "source_tls": self.tls_id,
                "source_edge": self.edge_id,
                "ttl_s": 8.0,
            })
            await behaviour_ref.send(alert)

    async def run_auction_cycle(self, behaviour_ref):
        my_local = self.calculate_local_score()
        partner_score = await self.get_partner_score(behaviour_ref)
        my_team_score = my_local + partner_score

        if my_team_score <= 0 and self.state == STATE_RED:
            return

        if not self.neighbors_jids:
            await self.set_state_green(behaviour_ref)
            return

        for n_jid in self.neighbors_jids:
            cfp = message.Message(to=n_jid)
            cfp.set_metadata("performative", "cfp")
            cfp.set_metadata("type", "traffic_auction")
            cfp.body = str(my_team_score)
            await behaviour_ref.send(cfp)

        enemy_scores = []
        end_time = time.time() + 0.25
        while time.time() < end_time:
            msg = await behaviour_ref.receive(timeout=0.05)
            if not msg:
                continue
            perf = msg.metadata.get("performative")
            if perf == "propose":
                try:
                    enemy_scores.append(float(msg.body))
                except ValueError:
                    pass
            elif perf == "cfp":
                await self.handle_cfp_request(behaviour_ref, msg)

        max_enemy = max(enemy_scores) if enemy_scores else 0.0
        self.last_enemy_score = max_enemy

        if my_team_score > max_enemy:
            for n_jid in self.neighbors_jids:
                rej = message.Message(to=n_jid)
                rej.set_metadata("performative", "reject-proposal")
                await behaviour_ref.send(rej)

            if self.state == STATE_RED:
                await asyncio.sleep(YELLOW_TIME)
            await self.set_state_green(behaviour_ref)

    async def handle_cfp_request(self, behaviour_ref, msg):
        total = self.calculate_local_score() + self.partner_last_score
        if self.state in (STATE_GREEN, STATE_YELLOW) and total > 0:
            total *= 1.1
        reply = message.Message(to=str(msg.sender))
        reply.set_metadata("performative", "propose")
        reply.body = str(total)
        await behaviour_ref.send(reply)

    async def set_state_green(self, behaviour_ref):
        if self.state == STATE_GREEN:
            return
        self.state = STATE_GREEN
        self.start_time_green = time.time()
        await self.change_light("G", behaviour_ref)

    async def set_state_red(self, behaviour_ref):
        if self.state == STATE_RED:
            return
        if time.time() < self.must_stay_green_until:
            return
        self.state = STATE_YELLOW
        await self.change_light("y", behaviour_ref)
        await asyncio.sleep(YELLOW_TIME)
        self.state = STATE_RED
        self.red_since = time.time()
        await self.change_light("r", behaviour_ref)

    async def change_light(self, base_char, behaviour_ref):
        env_jid = f"env@{XMPP_DOMAIN}"
        msg = message.Message(to=env_jid)
        msg.set_metadata("performative", "request")
        msg.set_metadata("type", "set_light_state")

        final_state_map = {}
        if base_char == "G":
            for idx in self.controlled_indexes:
                if self.has_emergency or time.time() < self.green_wave_until:
                    final_state_map[idx] = "G"
                else:
                    t_type = self.turn_types.get(idx, "straight")
                    final_state_map[idx] = "g" if t_type == "left" else "G"
        else:
            for idx in self.controlled_indexes:
                final_state_map[idx] = base_char

        msg.body = json.dumps({
            "tls_id": self.tls_id,
            "indexes": self.controlled_indexes,
            "state": base_char,
            "orientation": self.orientation,
            "complex_state": final_state_map,
        })
        await behaviour_ref.send(msg)

    async def get_partner_score(self, behaviour_ref):
        if (time.time() - self.partner_score_time) < 0.5:
            return self.partner_last_score
        if self.partner_jid:
            msg = message.Message(to=self.partner_jid)
            msg.set_metadata("type", "score_query")
            await behaviour_ref.send(msg)
        return self.partner_last_score

    class NegotiationManager(behaviour.CyclicBehaviour):
        async def run(self):
            await asyncio.sleep(0.5)
            try:
                if self.agent.state == STATE_GREEN:
                    if (time.time() - self.agent.last_green_enforce) > 0.8:
                        await self.agent.change_light("G", self)
                        self.agent.last_green_enforce = time.time()
                await self.agent.run_auction_cycle(self)
            except Exception as exc:
                print(f"[{self.agent.edge_id}] NegErr: {exc}")

    class CommunicationHandler(behaviour.CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=0.1)
            if not msg:
                return
            try:
                mtype = msg.metadata.get("type")
                perf = msg.metadata.get("performative")

                if mtype == "env_update":
                    d = json.loads(msg.body)[self.agent.edge_id]
                    self.agent.n = d["n"]
                    self.agent.wt = d["wt"]
                    self.agent.p = d["p"]
                    self.agent.has_emergency = bool(d.get("emergency", False))
                    self.agent.emergency_dist = (
                        float(d.get("emergency_dist", 0.0)) if self.agent.has_emergency else 0.0
                    )
                    if self.agent.has_emergency:
                        if self.agent.state == STATE_RED:
                            print(f"{RED_TXT}[{self.agent.edge_id}] 🚑 EMERGÊNCIA! Prioridade máxima...{RESET}")
                        await self.agent.broadcast_green_wave(self)

                elif mtype == "forward_alert":
                    payload = json.loads(msg.body)
                    ttl = float(payload.get("ttl_s", 8.0))
                    self.agent.green_wave_until = max(self.agent.green_wave_until, time.time() + ttl)

                elif mtype == "car_passed":
                    self.agent.update_n_decrement(int(msg.body))

                elif mtype == "force_extend":
                    self.agent.trigger_safety_extension()

                elif perf == "cfp":
                    await self.agent.handle_cfp_request(self, msg)

                elif perf == "reject-proposal":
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
                    self.agent.partner_last_score = float(msg.body)
                    self.agent.partner_score_time = time.time()
            except (KeyError, ValueError, json.JSONDecodeError) as exc:
                print(f"[{self.agent.edge_id}] CommErr: {exc}")

    class TelemetryBehaviour(behaviour.PeriodicBehaviour):
        async def run(self):
            my_score = self.agent.calculate_local_score() + self.agent.partner_last_score
            gap = abs(my_score - self.agent.last_enemy_score)
            msg = message.Message(to=f"disruption@{XMPP_DOMAIN}")
            msg.set_metadata("type", "auction_telemetry")
            msg.body = json.dumps({
                "tls_id": self.agent.tls_id,
                "edge_id": self.agent.edge_id,
                "gap": gap,
                "my_state": self.agent.state,
                "controlled_indexes": self.agent.controlled_indexes,
            })
            await self.send(msg)

    async def setup(self):
        self.add_behaviour(self.NegotiationManager())
        self.add_behaviour(self.CommunicationHandler())
        self.add_behaviour(self.TelemetryBehaviour(period=1.0))
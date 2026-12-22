# environment/environment_agent.py
import asyncio
import json
import os
import time

import traci
from loguru import logger
from spade import agent, behaviour, message
from spade.template import Template

from config import (
    SIM_MAX_STEPS,
    SIM_STEP_DELAY,
    SIM_TRACE_FILE,
    SUMO_BINARY,
    SUMO_CONFIG,
    TLS_IDS,
    XMPP_DOMAIN,
    resolve_sumo_binary,
)

# Pesos de prioridade por tipo de veículo
VEHICLE_PRIORITY_WEIGHTS = {
    "ambulance": 1000.0,
    "bus": 3.5,
    "car": 1.0,
}


class EnvironmentAgent(agent.Agent):
    """
    Interface com o ambiente SUMO.
    - ÚNICO agente a comunicar com o TraCI
    - Mapeia cada fase verde de cada semáforo às suas vias de entrada reais
    - Calcula procura/pressão ponderada por proximidade, tipo de veículo (ambulância/autocarro/carro)
      e tempo de espera
    - Envia métricas JSON ("env_update") aos TrafficLightAgents
    - Aplica comandos ("tls_command": hold_green / set_phase) de forma independente por semáforo
    """

    def __init__(self, jid: str, password: str, *args, **kwargs):
        super().__init__(jid, password, *args, **kwargs)
        self.sumocfg = SUMO_CONFIG
        self.tls_ids = TLS_IDS
        self._sumo_started = False
        self._pending_commands: list[dict] = []
        self._trace_fp = None
        self._tls_phase_lanes: dict[str, dict[int, set[str]]] = {}
        self._lane_lengths: dict[str, float] = {}
        self.step = 0

    def _open_trace(self):
        if SIM_TRACE_FILE:
            os.makedirs(os.path.dirname(os.path.abspath(SIM_TRACE_FILE)), exist_ok=True)
            self._trace_fp = open(SIM_TRACE_FILE, "w", encoding="utf-8")

    def _close_trace(self):
        if self._trace_fp:
            self._trace_fp.close()
            self._trace_fp = None

    def _index_tls_phases(self):
        """Mapeia, para cada TLS, quais fases verdes dão verde a que vias de entrada."""
        self._tls_phase_lanes.clear()
        for tls_id in self.tls_ids:
            links = traci.trafficlight.getControlledLinks(tls_id)
            logics = traci.trafficlight.getAllProgramLogics(tls_id)
            phase_map: dict[int, set[str]] = {}
            if logics:
                phases = logics[0].phases
                for p_idx, phase in enumerate(phases):
                    state = phase.state
                    # Ignorar fases amarelas ou todo-vermelho
                    if "y" in state or "Y" in state:
                        continue
                    if "G" not in state and "g" not in state:
                        continue
                    lanes_green: set[str] = set()
                    for link_idx, ch in enumerate(state):
                        if ch in ("G", "g") and link_idx < len(links):
                            for lnk in links[link_idx]:
                                if lnk:
                                    lanes_green.add(lnk[0])
                    if lanes_green:
                        phase_map[p_idx] = lanes_green
            self._tls_phase_lanes[tls_id] = phase_map

    def _get_lane_length(self, lane_id: str) -> float:
        if lane_id not in self._lane_lengths:
            self._lane_lengths[lane_id] = traci.lane.getLength(lane_id)
        return self._lane_lengths[lane_id]

    def _collect_tls_metrics(self, tls_id: str) -> dict:
        phase = traci.trafficlight.getPhase(tls_id)
        state = traci.trafficlight.getRedYellowGreenState(tls_id)
        is_yellow = ("y" in state) or ("Y" in state)
        links = traci.trafficlight.getControlledLinks(tls_id)
        lanes_in = sorted({lnk[0] for group in links for lnk in group if lnk})

        halting = 0
        waiting_time = 0.0
        vehicle_count = 0
        lane_scores: dict[str, float] = {}
        lane_counts: dict[str, int] = {}
        lane_emergency: dict[str, bool] = {}
        lane_buses: dict[str, int] = {}

        for lane in lanes_in:
            lane_len = self._get_lane_length(lane)
            vids = traci.lane.getLastStepVehicleIDs(lane)
            h = traci.lane.getLastStepHaltingNumber(lane)
            w = traci.lane.getWaitingTime(lane)
            halting += h
            waiting_time += w
            vehicle_count += len(vids)
            lane_counts[lane] = len(vids)

            score = 0.0
            has_emergency = False
            bus_count = 0
            for vid in vids:
                vtype = traci.vehicle.getTypeID(vid)
                pos = traci.vehicle.getLanePosition(vid)
                dist = max(0.0, lane_len - pos)
                # Quanto mais perto da linha de paragem, maior o peso
                prox = 1.0 + max(0.0, (65.0 - dist) / 25.0)
                base_w = VEHICLE_PRIORITY_WEIGHTS.get(vtype, 1.0)
                wait_bonus = min(traci.vehicle.getWaitingTime(vid) * 0.25, 10.0)
                score += base_w * prox + wait_bonus
                if vtype == "ambulance":
                    has_emergency = True
                elif vtype == "bus":
                    bus_count += 1

            lane_scores[lane] = round(score, 2)
            lane_emergency[lane] = has_emergency
            lane_buses[lane] = bus_count

        # Agregar por cada fase verde real do semáforo
        phase_map = self._tls_phase_lanes.get(tls_id, {})
        phase_scores: dict[str, float] = {}
        phase_vehicles: dict[str, int] = {}
        phase_emergency: dict[str, bool] = {}
        phase_buses: dict[str, int] = {}

        for p_idx, green_lanes in phase_map.items():
            key = str(p_idx)
            phase_scores[key] = round(sum(lane_scores.get(ln, 0.0) for ln in green_lanes), 2)
            phase_vehicles[key] = sum(lane_counts.get(ln, 0) for ln in green_lanes)
            phase_emergency[key] = any(lane_emergency.get(ln, False) for ln in green_lanes)
            phase_buses[key] = sum(lane_buses.get(ln, 0) for ln in green_lanes)

        return {
            "step": self.step,
            "tls_id": tls_id,
            "phase": phase,
            "state": state,
            "is_yellow": is_yellow,
            "halting": halting,
            "waiting_time": round(waiting_time, 2),
            "vehicle_count": vehicle_count,
            "green_phases": sorted(phase_map.keys()),
            "phase_scores": phase_scores,
            "phase_vehicles": phase_vehicles,
            "phase_emergency": phase_emergency,
            "phase_buses": phase_buses,
        }

    def _collect_vehicles_snapshot(self) -> list[dict]:
        vehicles = []
        for vid in traci.vehicle.getIDList():
            x, y = traci.vehicle.getPosition(vid)
            angle = traci.vehicle.getAngle(vid)
            speed = traci.vehicle.getSpeed(vid)
            vtype = traci.vehicle.getTypeID(vid)
            vehicles.append({
                "id": vid,
                "type": vtype,
                "x": round(x, 2),
                "y": round(y, 2),
                "angle": round(angle, 1),
                "speed": round(speed, 2),
            })
        return vehicles

    def _apply_pending_commands(self) -> list[dict]:
        applied = []
        while self._pending_commands:
            cmd = self._pending_commands.pop(0)
            tls_id = cmd.get("tls_id")
            action = cmd.get("action")
            if tls_id not in self.tls_ids:
                continue
            if action == "set_phase":
                phase = int(cmd["phase"])
                traci.trafficlight.setPhase(tls_id, phase)
                traci.trafficlight.setPhaseDuration(tls_id, float(cmd.get("duration", 6.0)))
                applied.append(cmd)
                logger.debug(f"[ENV] {tls_id}: set_phase={phase} ({cmd.get('reason', '')})")
            elif action == "hold_green":
                dur = float(cmd.get("duration", 6.0))
                traci.trafficlight.setPhaseDuration(tls_id, dur)
                applied.append(cmd)
                logger.debug(f"[ENV] {tls_id}: hold_green {dur}s ({cmd.get('reason', '')})")
        return applied

    class HandleTlsCommandsBehaviour(behaviour.CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=0.5)
            if not msg:
                return
            try:
                payload = json.loads(msg.body)
            except json.JSONDecodeError:
                logger.warning(f"[ENV] Comando inválido (não é JSON) de {msg.sender}: {msg.body}")
                return
            payload["sender"] = str(msg.sender)
            self.agent._pending_commands.append(payload)

    class RunSimulationBehaviour(behaviour.CyclicBehaviour):
        async def on_start(self):
            logger.info("[ENV] A iniciar SUMO...")
            if not os.path.exists(self.agent.sumocfg):
                raise FileNotFoundError(f"Não encontrei {self.agent.sumocfg}")

            sumo_bin = resolve_sumo_binary(SUMO_BINARY)
            logger.info(f"[ENV] Binário SUMO selecionado: {sumo_bin}")

            traci.start([
                sumo_bin,
                "-c", self.agent.sumocfg,
                "--start",
                "--quit-on-end",
                "--no-step-log",
            ])
            self.agent._sumo_started = True
            self.agent.step = 0
            self.agent._index_tls_phases()
            self.agent._open_trace()
            logger.info("[ENV] SUMO iniciado (fases verdes indexadas para os 12 semáforos).")

        async def run(self):
            if not self.agent._sumo_started:
                return

            applied_cmds = self.agent._apply_pending_commands()
            traci.simulationStep()
            self.agent.step += 1

            tls_snapshots = {}
            for tls_id in self.agent.tls_ids:
                metrics = self.agent._collect_tls_metrics(tls_id)
                tls_snapshots[tls_id] = metrics

                jid = f"{tls_id}@{XMPP_DOMAIN}"
                msg = message.Message(to=jid)
                msg.set_metadata("performative", "inform")
                msg.set_metadata("type", "env_update")
                msg.body = json.dumps(metrics)
                await self.send(msg)

            if self.agent._trace_fp:
                record = {
                    "step": self.agent.step,
                    "ts": round(time.time(), 3),
                    "expected_vehicles": traci.simulation.getMinExpectedNumber(),
                    "active_vehicles": len(traci.vehicle.getIDList()),
                    "tls": tls_snapshots,
                    "vehicles": self.agent._collect_vehicles_snapshot(),
                    "commands_applied": applied_cmds,
                }
                self.agent._trace_fp.write(json.dumps(record) + "\n")
                self.agent._trace_fp.flush()

            no_vehicles_left = (
                self.agent.step > 20 and traci.simulation.getMinExpectedNumber() <= 0
            )
            if self.agent.step >= SIM_MAX_STEPS or no_vehicles_left:
                reason = "sem veículos" if no_vehicles_left else "limite de steps atingido"
                logger.info(f"[ENV] A terminar simulação ({reason}, step={self.agent.step}).")
                traci.close()
                self.agent._sumo_started = False
                self.agent._close_trace()
                await self.agent.stop()
                return

            if SIM_STEP_DELAY > 0:
                await asyncio.sleep(SIM_STEP_DELAY)

        async def on_end(self):
            if self.agent._sumo_started:
                traci.close()
                self.agent._sumo_started = False
            self.agent._close_trace()
            logger.info("[ENV] Behaviour terminado.")

    async def setup(self):
        logger.info(f"EnvironmentAgent iniciado como {self.jid}.")

        cmd_template = Template()
        cmd_template.set_metadata("performative", "request")
        cmd_template.set_metadata("type", "tls_command")
        self.add_behaviour(self.HandleTlsCommandsBehaviour(), cmd_template)

        self.add_behaviour(self.RunSimulationBehaviour())

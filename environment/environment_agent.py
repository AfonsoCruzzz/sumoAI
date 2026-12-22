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


class EnvironmentAgent(agent.Agent):
    """
    Interface com o ambiente SUMO.
    - ÚNICO agente a comunicar com o TraCI
    - Faz simulationStep() com throttling configurável (SIM_STEP_DELAY)
    - Envia métricas reais em JSON ("env_update") aos TrafficLightAgents
    - Recebe comandos ("tls_command") dos TrafficLightAgents para alterar fases
    """

    def __init__(self, jid: str, password: str, *args, **kwargs):
        super().__init__(jid, password, *args, **kwargs)
        self.sumocfg = SUMO_CONFIG
        self.tls_ids = TLS_IDS
        self._sumo_started = False
        self._pending_commands: list[dict] = []
        self._trace_fp = None
        self.step = 0

    def _open_trace(self):
        if SIM_TRACE_FILE:
            os.makedirs(os.path.dirname(os.path.abspath(SIM_TRACE_FILE)), exist_ok=True)
            self._trace_fp = open(SIM_TRACE_FILE, "w", encoding="utf-8")

    def _close_trace(self):
        if self._trace_fp:
            self._trace_fp.close()
            self._trace_fp = None

    def _collect_tls_metrics(self, tls_id: str) -> dict:
        phase = traci.trafficlight.getPhase(tls_id)
        red_yellow_green = traci.trafficlight.getRedYellowGreenState(tls_id)
        links = traci.trafficlight.getControlledLinks(tls_id)
        lanes_in = sorted({lnk[0] for group in links for lnk in group if lnk})

        halting = 0
        waiting_time = 0.0
        vehicle_count = 0
        lane_stats = {}
        for lane in lanes_in:
            h = traci.lane.getLastStepHaltingNumber(lane)
            w = round(traci.lane.getWaitingTime(lane), 2)
            v = traci.lane.getLastStepVehicleNumber(lane)
            halting += h
            waiting_time += w
            vehicle_count += v
            lane_stats[lane] = {"halting": h, "waiting_time": w, "vehicles": v}

        return {
            "step": self.step,
            "tls_id": tls_id,
            "phase": phase,
            "state": red_yellow_green,
            "halting": halting,
            "waiting_time": round(waiting_time, 2),
            "vehicle_count": vehicle_count,
            "lanes": lane_stats,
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
            if action == "set_phase" and tls_id in self.tls_ids:
                phase = int(cmd["phase"])
                traci.trafficlight.setPhase(tls_id, phase)
                applied.append(cmd)
                logger.debug(f"[ENV] Aplicado set_phase={phase} em {tls_id}")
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
            self.agent._open_trace()
            logger.info("[ENV] SUMO iniciado.")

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
                self.agent.step > 10 and traci.simulation.getMinExpectedNumber() <= 0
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

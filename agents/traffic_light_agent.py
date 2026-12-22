# agents/traffic_light_agent.py
import asyncio
import json

from loguru import logger
from spade import agent, behaviour, message
from spade.template import Template

from config import XMPP_DOMAIN


class TrafficLightAgent(agent.Agent):
    """
    Agente de semáforo autónomo.
    Cada semáforo decide independentemente consoante a proximidade e prioridade dos veículos:
    1. Prioridade absoluta para ambulâncias em aproximação (EMERGENCY_PRIORITY).
    2. Mantém verde se a direção atual tem veículos e NÃO há tráfego na via cruzada (HOLD_GREEN_NO_CROSS).
    3. Muda imediatamente se a direção atual está vazia e outra direção tem veículos (SWITCH_EMPTY_CURRENT).
    4. Se ambas têm tráfego, favorece a fase com maior pressão ponderada (ambulância > autocarro > carro + proximidade).
    """

    def __init__(self, jid: str, password: str, tls_id: str, *args, **kwargs):
        super().__init__(jid, password, *args, **kwargs)
        self.tls_id = tls_id
        self.last_metrics: dict | None = None
        self.last_switch_step: int = -100
        self.min_green_steps: int = 4

    async def _send_tls_command(self, action: str, reason: str, phase: int | None = None, duration: float = 6.0):
        payload = {
            "tls_id": self.tls_id,
            "action": action,
            "reason": reason,
            "duration": duration,
        }
        if phase is not None:
            payload["phase"] = phase
        cmd = message.Message(to=f"env@{XMPP_DOMAIN}")
        cmd.set_metadata("performative", "request")
        cmd.set_metadata("type", "tls_command")
        cmd.body = json.dumps(payload)
        await self.send(cmd)

    # ----------------- Heartbeat -----------------
    class HeartbeatBehaviour(behaviour.CyclicBehaviour):
        async def run(self):
            logger.debug(f"[{self.agent.jid}] vivo, controla TLS '{self.agent.tls_id}'")
            await asyncio.sleep(10)

    # ----------------- Updates do ambiente (EnvironmentAgent) -----------------
    class EnvironmentUpdateBehaviour(behaviour.CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=1)
            if not msg:
                return

            try:
                metrics = json.loads(msg.body)
            except json.JSONDecodeError:
                logger.warning(f"[{self.agent.jid}] env_update inválido: {msg.body}")
                return

            self.agent.last_metrics = metrics
            step = metrics.get("step", 0)
            phase = metrics.get("phase", 0)
            is_yellow = metrics.get("is_yellow", False)
            green_phases = metrics.get("green_phases", [])
            phase_scores = metrics.get("phase_scores", {})
            phase_vehicles = metrics.get("phase_vehicles", {})
            phase_emergency = metrics.get("phase_emergency", {})

            if not green_phases or not phase_scores:
                return

            # Não interromper uma fase amarela de segurança
            if is_yellow:
                return

            cur_key = str(phase)
            cur_score = float(phase_scores.get(cur_key, 0.0))
            cur_veh = int(phase_vehicles.get(cur_key, 0))
            cur_emerg = bool(phase_emergency.get(cur_key, False))

            # Escolher a melhor fase verde segundo a pressão ponderada
            best_phase = max(green_phases, key=lambda p: float(phase_scores.get(str(p), 0.0)))
            best_key = str(best_phase)
            best_score = float(phase_scores.get(best_key, 0.0))
            best_veh = int(phase_vehicles.get(best_key, 0))
            best_emerg = bool(phase_emergency.get(best_key, False))

            other_veh = sum(int(v) for k, v in phase_vehicles.items() if k != cur_key)
            since_switch = step - self.agent.last_switch_step

            # 1) Ambulância em aproximação noutra direção -> abre verde imediato
            if best_emerg and not cur_emerg and best_phase != phase:
                self.agent.last_switch_step = step
                logger.info(f"[{self.agent.jid}] step={step} EMERGENCY_PRIORITY -> fase {best_phase}")
                await self.agent._send_tls_command(
                    "set_phase",
                    reason="EMERGENCY_PRIORITY",
                    phase=best_phase,
                    duration=8.0,
                )
                return

            # 2) Ambulância na direção atual -> segura verde
            if cur_emerg:
                await self.agent._send_tls_command(
                    "hold_green",
                    reason="HOLD_EMERGENCY",
                    duration=6.0,
                )
                return

            # 3) Direção atual tem veículos e NÃO há ninguém na via cruzada -> NUNCA parar à toa
            if cur_veh > 0 and other_veh == 0:
                await self.agent._send_tls_command(
                    "hold_green",
                    reason="HOLD_NO_CROSS_TRAFFIC",
                    duration=6.0,
                )
                return

            # 4) Direção atual vazia mas outra direção tem veículos -> muda logo
            if cur_veh == 0 and best_veh > 0 and best_phase != phase:
                self.agent.last_switch_step = step
                logger.info(f"[{self.agent.jid}] step={step} SWITCH_EMPTY_CURRENT -> fase {best_phase}")
                await self.agent._send_tls_command(
                    "set_phase",
                    reason="SWITCH_EMPTY_CURRENT",
                    phase=best_phase,
                    duration=6.0,
                )
                return

            # 5) Ambas têm tráfego -> troca se outra direção tiver pressão significativamente maior
            if (
                best_phase != phase
                and best_score > cur_score * 1.25
                and since_switch >= self.agent.min_green_steps
            ):
                self.agent.last_switch_step = step
                reason = "BUS_PRIORITY" if metrics.get("phase_buses", {}).get(best_key, 0) > 0 else "PRESSURE_SWITCH"
                logger.info(f"[{self.agent.jid}] step={step} {reason} -> fase {best_phase} ({best_score:.1f} vs {cur_score:.1f})")
                await self.agent._send_tls_command(
                    "set_phase",
                    reason=reason,
                    phase=best_phase,
                    duration=6.0,
                )

    # ----------------- Pedidos dos veículos (FIPA-style request) -----------------
    class HandleVehicleRequestsBehaviour(behaviour.CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=1)
            if not msg:
                return

            convo = msg.metadata.get("conversation-id", "")
            logger.info(f"[{self.agent.jid}] pedido de {msg.sender} ({convo}): {msg.body}")

            agree = message.Message(to=str(msg.sender))
            agree.set_metadata("performative", "agree")
            agree.set_metadata("conversation-id", convo)
            agree.body = json.dumps({
                "status": "received",
                "tls_id": self.agent.tls_id,
            })
            await self.send(agree)

            halting = (self.agent.last_metrics or {}).get("halting", 0)
            inform = message.Message(to=str(msg.sender))
            inform.set_metadata("performative", "inform")
            inform.set_metadata("conversation-id", convo)
            inform.body = json.dumps({
                "tls_id": self.agent.tls_id,
                "decision": "proceed" if halting < 3 else "wait",
                "halting": halting,
            })
            await self.send(inform)

    async def setup(self):
        logger.info(f"TrafficLightAgent para TLS '{self.tls_id}' iniciado como {self.jid}.")

        self.add_behaviour(self.HeartbeatBehaviour())

        env_template = Template()
        env_template.set_metadata("performative", "inform")
        env_template.set_metadata("type", "env_update")
        self.add_behaviour(self.EnvironmentUpdateBehaviour(), env_template)

        req_template = Template()
        req_template.set_metadata("performative", "request")
        self.add_behaviour(self.HandleVehicleRequestsBehaviour(), req_template)

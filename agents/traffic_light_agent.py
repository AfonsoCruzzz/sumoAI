# agents/traffic_light_agent.py
import asyncio
import json

from loguru import logger
from spade import agent, behaviour, message
from spade.template import Template

from config import XMPP_DOMAIN


class TrafficLightAgent(agent.Agent):
    """
    Agente de semáforo.
    - Recebe updates JSON do ambiente (EnvironmentAgent) com métricas reais
    - Recebe pedidos dos veículos (FIPA-style: performative=request)
    - Envia comandos simples (tls_command) ao EnvironmentAgent quando há fila significativa
    """

    def __init__(self, jid: str, password: str, tls_id: str, *args, **kwargs):
        super().__init__(jid, password, *args, **kwargs)
        self.tls_id = tls_id
        self.last_metrics: dict | None = None
        self.last_switch_step: int = -100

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
            halting = metrics.get("halting", 0)
            phase = metrics.get("phase", 0)
            state = metrics.get("state", "")

            if step % 10 == 0 or halting >= 2:
                logger.info(
                    f"[{self.agent.jid}] step={step} phase={phase} ({state}) "
                    f"halting={halting} vehicles={metrics.get('vehicle_count', 0)}"
                )

            # Estratégia adaptativa simples: se houver >= 2 carros parados e já passaram >= 8 steps,
            # solicita avanço para a próxima fase ao EnvironmentAgent.
            if halting >= 2 and (step - self.agent.last_switch_step) >= 8:
                next_phase = (phase + 1) % 4
                cmd = message.Message(to=f"env@{XMPP_DOMAIN}")
                cmd.set_metadata("performative", "request")
                cmd.set_metadata("type", "tls_command")
                cmd.body = json.dumps({
                    "tls_id": self.agent.tls_id,
                    "action": "set_phase",
                    "phase": next_phase,
                    "reason": f"halting={halting}",
                })
                self.agent.last_switch_step = step
                await self.send(cmd)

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

# agents/vehicle_agent.py
import asyncio
import json

from loguru import logger
from spade import agent, behaviour, message
from spade.template import Template

from config import XMPP_DOMAIN


class VehicleAgent(agent.Agent):
    """
    Agente de veículo.
    - Envia um pedido (performative=request) ao semáforo alvo
    - Espera respostas agree/inform filtradas corretamente via Template
    """

    def __init__(self, jid: str, password: str, target_tls_id: str, *args, **kwargs):
        super().__init__(jid, password, *args, **kwargs)
        self.target_tls_id = target_tls_id
        self.conversation_id = f"cross_{target_tls_id}_{jid.split('@')[0]}"

    class HeartbeatBehaviour(behaviour.CyclicBehaviour):
        async def run(self):
            logger.debug(f"[{self.agent.jid}] veículo ativo, alvo TLS '{self.agent.target_tls_id}'")
            await asyncio.sleep(15)

    class RequestGreenBehaviour(behaviour.CyclicBehaviour):
        async def on_start(self):
            await self._send_request()

        async def _send_request(self):
            tls_jid = f"{self.agent.target_tls_id}@{XMPP_DOMAIN}"
            msg = message.Message(to=tls_jid)
            msg.set_metadata("performative", "request")
            msg.set_metadata("conversation-id", self.agent.conversation_id)
            msg.body = json.dumps({"intent": "cross_intersection", "tls_id": self.agent.target_tls_id})
            logger.info(f"[{self.agent.jid}] a enviar pedido para {tls_jid}")
            await self.send(msg)

        async def run(self):
            resp = await self.receive(timeout=5)
            if resp:
                perf = resp.metadata.get("performative", "")
                logger.info(f"[{self.agent.jid}] resposta ({perf}) de {resp.sender}: {resp.body}")
            else:
                await asyncio.sleep(5)
                await self._send_request()

    async def setup(self):
        logger.info(f"VehicleAgent iniciado como {self.jid}, alvo TLS '{self.target_tls_id}'.")
        self.add_behaviour(self.HeartbeatBehaviour())

        # Template corretamente registada no add_behaviour (antes era criada e descartada em run())
        tpl = Template()
        tpl.set_metadata("conversation-id", self.conversation_id)
        self.add_behaviour(self.RequestGreenBehaviour(), tpl)

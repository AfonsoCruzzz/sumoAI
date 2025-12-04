# agents/vehicle_agent.py
import asyncio
from spade import agent, behaviour, message
from spade.template import Template
from config import XMPP_DOMAIN, TARGET_TLS_FOR_CARS


class VehicleAgent(agent.Agent):
    """
    Agente de veículo (exemplo simples).
    - Envia um pedido (performative=request) ao semáforo alvo
    - Espera respostas agree/inform.
    - No futuro, este agente vai receber perceções do EnvironmentAgent e
      decidir quando e para quem enviar pedidos.
    """

    def __init__(self, jid: str, password: str, target_tls_id: str, *args, **kwargs):
        super().__init__(jid, password, *args, **kwargs)
        self.target_tls_id = target_tls_id
        self.conversation_id = f"cross_{target_tls_id}"

    class HeartbeatBehaviour(behaviour.CyclicBehaviour):
        async def run(self):
            print(f"[{self.agent.jid}] veículo ativo, alvo TLS '{self.agent.target_tls_id}'")
            await asyncio.sleep(15)

    class RequestGreenBehaviour(behaviour.CyclicBehaviour):
        async def on_start(self):
            # Enviamos o primeiro pedido logo à partida
            await self._send_request()

        async def _send_request(self):
            tls_jid = f"{self.agent.target_tls_id}@{XMPP_DOMAIN}"
            msg = message.Message(to=tls_jid)
            msg.set_metadata("performative", "request")
            msg.set_metadata("conversation-id", self.agent.conversation_id)
            msg.body = "Quero passar no cruzamento (exemplo)."
            print(f"[{self.agent.jid}] a enviar pedido para {tls_jid}")
            await self.send(msg)

        async def run(self):
            # Esperar respostas do semáforo
            tpl = Template()
            tpl.set_metadata("conversation-id", self.agent.conversation_id)
            resp = await self.receive(timeout=5)
            if resp:
                perf = resp.metadata.get("performative", "")
                print(f"[{self.agent.jid}] resposta ({perf}) de {resp.sender}: {resp.body}")
            else:
                # Se ninguém respondeu, tenta de novo passado um tempo
                await asyncio.sleep(5)
                await self._send_request()

    async def setup(self):
        print(f"VehicleAgent iniciado como {self.jid}, alvo TLS '{self.target_tls_id}'.")
        self.add_behaviour(self.HeartbeatBehaviour())
        self.add_behaviour(self.RequestGreenBehaviour())

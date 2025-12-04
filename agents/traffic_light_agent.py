# agents/traffic_light_agent.py
import asyncio
from spade import agent, behaviour, message
from spade.template import Template


class TrafficLightAgent(agent.Agent):
    """
    Agente de semáforo.
    - Recebe "updates" do ambiente (EnvironmentAgent)
    - Recebe pedidos dos veículos (FIPA-style: performative=request)
    - Mais tarde vai decidir fases com base nessas infos.
    """

    def __init__(self, jid: str, password: str, tls_id: str, *args, **kwargs):
        super().__init__(jid, password, *args, **kwargs)
        self.tls_id = tls_id

    # ----------------- Heartbeat -----------------
    class HeartbeatBehaviour(behaviour.CyclicBehaviour):
        async def run(self):
            print(f"[{self.agent.jid}] vivo, controla TLS '{self.agent.tls_id}'")
            await asyncio.sleep(10)

    # ----------------- Updates do ambiente (EnvironmentAgent) -----------------
    class EnvironmentUpdateBehaviour(behaviour.CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=1)
            if msg:
                perf = msg.metadata.get("performative", "")
                if perf == "inform" and msg.metadata.get("type") == "env_update":
                    # Aqui no futuro podes guardar info do tráfego, filas, etc.
                    print(f"[{self.agent.jid}] update ambiente: {msg.body}")

    # ----------------- Pedidos dos veículos (FIPA-style request) -----------------
    class HandleVehicleRequestsBehaviour(behaviour.CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=1)
            if not msg:
                return

            perf = msg.metadata.get("performative", "")
            if perf != "request":
                return

            convo = msg.metadata.get("conversation-id", "")
            print(f"[{self.agent.jid}] pedido de {msg.sender} ({convo}): {msg.body}")

            # Exemplo: aceitar sempre o pedido
            agree = message.Message(to=str(msg.sender))
            agree.set_metadata("performative", "agree")
            agree.set_metadata("conversation-id", convo)
            agree.body = f"Pedido recebido pelo TLS {self.agent.tls_id}"
            await self.send(agree)

            # Depois de "decidir", informa o resultado
            inform = message.Message(to=str(msg.sender))
            inform.set_metadata("performative", "inform")
            inform.set_metadata("conversation-id", convo)
            inform.body = f"TLS {self.agent.tls_id} diz: podes passar (lógica simples)"
            await self.send(inform)

    async def setup(self):
        print(f"TrafficLightAgent para TLS '{self.tls_id}' iniciado como {self.jid}.")

        # Heartbeat
        self.add_behaviour(self.HeartbeatBehaviour())

        # Updates do ambiente: filtramos por type=env_update
        env_template = Template()
        env_template.set_metadata("performative", "inform")
        env_template.set_metadata("type", "env_update")
        self.add_behaviour(self.EnvironmentUpdateBehaviour(), env_template)

        # Pedidos dos veículos: filtramos por performative=request
        req_template = Template()
        req_template.set_metadata("performative", "request")
        self.add_behaviour(self.HandleVehicleRequestsBehaviour(), req_template)

# environment/environment_agent.py
import asyncio
import os
import shutil

import traci
from spade import agent, behaviour, message
from config import SUMO_CONFIG, TLS_IDS, XMPP_DOMAIN, SIM_MAX_STEPS

class EnvironmentAgent(agent.Agent):
    """
    Interface com o ambiente SUMO.
    - ÚNICO a falar com o TraCI
    - Faz simulationStep()
    - Envia "env_update" aos TrafficLightAgents (por enquanto info simples)
    - No futuro, também vai enviar perceções aos VehicleAgents e aplicar
      comandos vindos dos TLS.
    """

    def __init__(self, jid: str, password: str, *args, **kwargs):
        super().__init__(jid, password, *args, **kwargs)
        self.sumocfg = SUMO_CONFIG
        self.tls_ids = TLS_IDS
        self._sumo_started = False

    class RunSimulationBehaviour(behaviour.CyclicBehaviour):
        async def on_start(self):
            print("[ENV] A iniciar SUMO...")
            if not os.path.exists(self.agent.sumocfg):
                raise FileNotFoundError(f"Não encontrei {self.agent.sumocfg}")

            sumo_gui = shutil.which("sumo-gui") or shutil.which("sumo")
            if sumo_gui is None:
                raise RuntimeError("Não encontrei sumo-gui nem sumo no PATH.")

            traci.start([
                sumo_gui,
                "-c", self.agent.sumocfg,
                "--start",
                "--quit-on-end",
            ])
            self.agent._sumo_started = True
            self.step = 0
            print("[ENV] SUMO iniciado.")

        async def run(self):
            if not self.agent._sumo_started:
                return

            traci.simulationStep()
            self.step += 1

            # Exemplo: enviar um "env_update" simples a cada semáforo
            # com o número do step. Mais tarde aqui vais mandar métricas reais.
            for tls_id in self.agent.tls_ids:
                jid = f"{tls_id}@{XMPP_DOMAIN}"
                msg = message.Message(to=jid)
                msg.set_metadata("performative", "inform")
                msg.set_metadata("type", "env_update")
                msg.body = f"Step {self.step} no SUMO para TLS {tls_id}"
                await self.send(msg)

            # Parar quando já não há veículos ou após X steps
            if self.step >= SIM_MAX_STEPS:
                print("[ENV] Terminar simulação (sem veículos ou limite atingido).")
                traci.close()
                self.agent._sumo_started = False
                await self.agent.stop()

        async def on_end(self):
            if self.agent._sumo_started:
                traci.close()
                self.agent._sumo_started = False
            print("[ENV] Behaviour terminado.")

    async def setup(self):
        print(f"EnvironmentAgent iniciado como {self.jid}.")
        self.add_behaviour(self.RunSimulationBehaviour())

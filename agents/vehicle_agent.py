# agents/vehicle_agent.py
"""Agente de veículo desacoplado do TraCI.

A lógica GLOSA / Zona de Dilema corre como função pura (`compute_target_speed`)
e o envio de comandos de velocidade é feito via mensagem XMPP (`vehicle_command`)
para o EnvironmentAgent, que é o ÚNICO agente autorizado a tocar no TraCI.
"""
import asyncio
import json

from spade import agent, behaviour, message
from spade.template import Template

from config import XMPP_DOMAIN


def compute_target_speed(state: str, dist: float, current_speed: float) -> float:
    """Calcula velocidade alvo GLOSA / Zona de Dilema sem efeitos colaterais TraCI.

    Retorna `-1.0` para devolver o controlo total ao SUMO.
    """
    # 1. Zona de dilema: muito perto e amarelo -> manter velocidade para limpar cruzamento
    if state in ("y", "Y") and dist < 15.0:
        return -1.0

    # 2. GLOSA: vermelho/amarelo e longe (> 30m) -> reduzir suavemente para evitar travagem brusca
    if state in ("r", "R", "y", "Y") and dist > 30.0:
        target_speed = 6.0
        if current_speed > target_speed:
            return target_speed
        return -1.0

    return -1.0


class VehicleAgent(agent.Agent):
    def __init__(self, jid, password, veh_id, *args, **kwargs):
        super().__init__(jid, password, *args, **kwargs)
        self.veh_id = veh_id
        self.last_perception: dict | None = None
        self.last_target_speed: float = -1.0

    class PerceptionAndDrivingBehaviour(behaviour.CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=1.0)
            if not msg:
                return

            try:
                data = json.loads(msg.body)
            except (json.JSONDecodeError, TypeError):
                return

            self.agent.last_perception = data
            next_tls = data.get("next_tls")
            current_speed = float(data.get("speed", 0.0))

            if not next_tls:
                desired = -1.0
            else:
                desired = compute_target_speed(
                    state=str(next_tls.get("state", "G")),
                    dist=float(next_tls.get("dist", 999.0)),
                    current_speed=current_speed,
                )

            if desired != self.agent.last_target_speed:
                self.agent.last_target_speed = desired
                cmd = message.Message(to=f"env@{XMPP_DOMAIN}")
                cmd.set_metadata("performative", "request")
                cmd.set_metadata("type", "vehicle_command")
                cmd.body = json.dumps({
                    "veh_id": self.agent.veh_id,
                    "action": "set_speed",
                    "speed": desired,
                })
                await self.send(cmd)

    async def setup(self):
        tpl = Template()
        tpl.set_metadata("type", "vehicle_perception")
        self.add_behaviour(self.PerceptionAndDrivingBehaviour(), tpl)


class EmergencyVehicleAgent(VehicleAgent):
    """Agente específico para veículos de emergência (ambulâncias)."""

    async def setup(self):
        await super().setup()
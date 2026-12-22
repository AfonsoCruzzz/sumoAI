# agents/vehicle_agent.py
"""Agente de veículo desacoplado do TraCI.

A lógica GLOSA / Zona de Dilema corre como função pura (`compute_target_speed`)
e o envio de comandos de velocidade suave (`slow_down`) é feito via XMPP
(`vehicle_command`) para o EnvironmentAgent, que é o ÚNICO agente autorizado a tocar no TraCI.
"""
import json

from spade import agent, behaviour, message
from spade.template import Template

from config import COMFORT_DECEL, SLOWDOWN_DURATION_S, XMPP_DOMAIN


def compute_stopping_distance(speed: float, comfort_decel: float = COMFORT_DECEL) -> float:
    """Distância de paragem confortável d = v² / (2 * a_conforto), mínimo 15m."""
    v = max(0.0, float(speed))
    a = max(0.5, float(comfort_decel))
    return max(15.0, (v * v) / (2.0 * a))


def compute_target_speed(
    state: str,
    dist: float,
    current_speed: float,
    comfort_decel: float = COMFORT_DECEL,
) -> float:
    """Calcula velocidade alvo GLOSA / Zona de Dilema física sem travagens bruscas.

    Retorna `-1.0` para devolver o controlo total ao SUMO.
    """
    stopping_dist = compute_stopping_distance(current_speed, comfort_decel)

    # 1. Zona de dilema física: se já não dá para parar confortavelmente em amarelo,
    #    mantém velocidade controlada pelo SUMO para limpar o cruzamento em segurança.
    if state in ("y", "Y") and dist < stopping_dist:
        return -1.0

    # 2. GLOSA progressivo: desaceleração em rampa suave ao aproximar de vermelho/amarelo
    if state in ("r", "R", "y", "Y") and dist > stopping_dist:
        if dist > 55.0:
            target = 8.0
        else:
            # Rampa linear entre 4.5 m/s (perto) e 8.0 m/s (55m)
            ratio = (dist - stopping_dist) / max(1.0, 55.0 - stopping_dist)
            target = 4.5 + max(0.0, min(1.0, ratio)) * 3.5

        if current_speed > target + 0.3:
            return round(target, 2)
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
                if desired < 0:
                    payload = {
                        "veh_id": self.agent.veh_id,
                        "action": "set_speed",
                        "speed": -1.0,
                    }
                else:
                    # slowDown evita cortes bruscos de velocidade no SUMO
                    payload = {
                        "veh_id": self.agent.veh_id,
                        "action": "slow_down",
                        "speed": desired,
                        "duration": SLOWDOWN_DURATION_S,
                    }
                cmd.body = json.dumps(payload)
                await self.send(cmd)

    async def setup(self):
        tpl = Template()
        tpl.set_metadata("type", "vehicle_perception")
        self.add_behaviour(self.PerceptionAndDrivingBehaviour(), tpl)


class EmergencyVehicleAgent(VehicleAgent):
    """Agente específico para veículos de emergência (ambulâncias)."""

    async def setup(self):
        await super().setup()
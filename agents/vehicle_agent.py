import asyncio
import traci
from spade import agent, behaviour


class VehicleAgent(agent.Agent):
    def __init__(self, jid, password, veh_id, *args, **kwargs):
        super().__init__(jid, password, *args, **kwargs)
        self.veh_id = veh_id

    class SmartDrivingBehaviour(behaviour.CyclicBehaviour):
        async def run(self):
            await asyncio.sleep(0.5)

            try:
                # Defensivo: veículo pode ter saído do mapa entre ciclos
                if self.agent.veh_id not in traci.vehicle.getIDList():
                    self.kill()
                    return

                next_tls = traci.vehicle.getNextTLS(self.agent.veh_id)
                if not next_tls:
                    traci.vehicle.setSpeed(self.agent.veh_id, -1)
                    return

                tls_id, tls_index, dist, state = next_tls[0]
                current_speed = traci.vehicle.getSpeed(self.agent.veh_id)

                # --- LÓGICA ANTI-TRAVAGEM BRUSCA ---
                # 1. ZONA DE DILEMA (muito perto e amarelo)
                # Mantém velocidade controlada pelo SUMO (-1) para limpar o cruzamento.
                if state in ("y", "Y") and dist < 15.0:
                    traci.vehicle.setSpeed(self.agent.veh_id, -1)

                # 2. GLOSA (Green Light Optimal Speed Advisory)
                # Se está vermelho/amarelo e ainda estamos longe (> 30m),
                # reduz suavemente para 6.0 m/s (~21.6 km/h) para evitar travagem brusca.
                elif state in ("r", "R", "y", "Y") and dist > 30.0:
                    target_speed = 6.0
                    if current_speed > target_speed:
                        traci.vehicle.setSpeed(self.agent.veh_id, target_speed)
                    else:
                        traci.vehicle.setSpeed(self.agent.veh_id, -1)

                else:
                    traci.vehicle.setSpeed(self.agent.veh_id, -1)

            except traci.TraCIException:
                # Veículo desapareceu ou estado TraCI indisponível neste ciclo
                self.kill()
                return
            except Exception as exc:
                print(f"[{self.agent.veh_id}] Erro em SmartDrivingBehaviour: {exc}")

    async def setup(self):
        print(f"VehicleAgent {self.veh_id} iniciado.")
        self.add_behaviour(self.SmartDrivingBehaviour())


class EmergencyVehicleAgent(VehicleAgent):
    """
    Agente específico para veículos de emergência.
    Herda de VehicleAgent, mas tem identidade própria.
    """
    async def setup(self):
        await super().setup()
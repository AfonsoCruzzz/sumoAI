import asyncio
import traci
from spade import agent, behaviour
from config import XMPP_DOMAIN

class VehicleAgent(agent.Agent):
    def __init__(self, jid, password, veh_id, *args, **kwargs):
        super().__init__(jid, password, *args, **kwargs)
        self.veh_id = veh_id

    class SmartDrivingBehaviour(behaviour.CyclicBehaviour):
        async def run(self):
            await asyncio.sleep(0.5)
            
            try:
                # Defensive: vehicle may have been removed between cycles
                if self.agent.veh_id not in traci.vehicle.getIDList():
                    self.kill()
                    return

                try:
                    next_tls = traci.vehicle.getNextTLS(self.agent.veh_id)
                except traci.TraCIException:
                    return 

                if not next_tls:
                    traci.vehicle.setSpeed(self.agent.veh_id, -1)
                    return

                tls_id, tls_index, dist, state = next_tls[0]
                # Re-check presence immediately before further traci calls
                if self.agent.veh_id not in traci.vehicle.getIDList():
                    self.kill()
                    return
                try:
                    current_speed = traci.vehicle.getSpeed(self.agent.veh_id)
                except Exception:
                    # Vehicle gone — stop agent gracefully
                    self.kill()
                    return
                try:
                    traci.vehicle.setSpeed(self.agent.veh_id, -1)
                except Exception:
                    # Ignore setSpeed failures if vehicle disappeared
                    pass

                # --- LÓGICA ANTI-TRAVAGEM BRUSCA ---

                # 1. ZONA DE DILEMA (Muito perto e Amarelo)
                # Se estamos a menos de 15m e fica amarelo, é perigoso travar.
                # Mantemos a velocidade máxima (-1) para "limpar" o cruzamento.
                    if state in ['y', 'Y'] and dist < 15:
                        try:
                            traci.vehicle.setSpeed(self.agent.veh_id, -1)
                        except Exception:
                            self.kill(); return
                    # print(f"[{self.agent.veh_id}] Zona de Dilema (Amarelo a {dist:.1f}m) -> PASSAR!")

                # 2. GLOSA (Green Light Optimal Speed Advisory) - Antecipação
                # Se está Vermelho ou Amarelo e estamos longe (> 30m),
                # começamos a reduzir suavemente para 15-20 km/h (4-6 m/s)
                # para evitar chegar lá a fundo e ter de travar forte.
                    elif state in ['r', 'R', 'y', 'Y'] and dist > 30:
                        target_speed = 6.0 
                        if current_speed > target_speed:
                            try:
                                traci.vehicle.setSpeed(self.agent.veh_id, target_speed)
                            except Exception:
                                self.kill(); return

                else:
                    try:
                        traci.vehicle.setSpeed(self.agent.veh_id, -1)
                    except Exception:
                        self.kill(); return

            except Exception as e:
                pass

    async def setup(self):
        print(f"VehicleAgent {self.veh_id} iniciado.")
        self.add_behaviour(self.SmartDrivingBehaviour())

# --- NOVA CLASSE ---
class EmergencyVehicleAgent(VehicleAgent):
    """
    Agente específico para veículos de emergência.
    Herda de VehicleAgent, mas tem identidade própria.
    """
    async def setup(self):
        # Podes adicionar comportamentos específicos de ambulância aqui no futuro
        # (ex: comunicar com hospitais, sirenes, etc.)
        # print(f"🚑 Agente Ambulância {self.veh_id} INICIADO!")
        await super().setup()
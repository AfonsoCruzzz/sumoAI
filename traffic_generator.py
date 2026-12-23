import random
import traci
from config import VEH_PER_HOUR, PEAK_INTERVAL, PEAK_DURATION, PEAK_FACTOR, EMERGENCY_PROB

# Cores para destaque
YELLOW_BG = '\033[43m\033[30m'
RED_BG = '\033[41m\033[37m'
RESET = '\033[0m'

class TrafficGenerator:
    def __init__(self, sources, sinks, forbidden_pairs):
        self.sources = sources
        self.sinks = sinks
        self.forbidden_pairs = forbidden_pairs
        self.step_count = 0
        
        # Taxas
        self.base_rate = VEH_PER_HOUR / 3600.0
        self.peak_rate = self.base_rate * PEAK_FACTOR
        self.current_rate = self.base_rate
        
        # Gestão de Tempo
        self.is_peak = False
        self.next_switch_step = PEAK_INTERVAL 
        
        # --- NOVA LÓGICA: SACO DE SPAWN ---
        # Serve para garantir que rodamos todas as entradas uniformemente
        self.spawn_bag = [] 
        
        print(f"[GEN] Generator Ready. Normal: {self.base_rate:.2f}/s | Peak: {self.peak_rate:.2f}/s")

    def step(self):
        self.step_count += 1
        
        if self.step_count >= self.next_switch_step:
            self.toggle_mode()

        # Spawn logic
        if self.step_count == 1 or random.random() < self.current_rate:
            self.spawn_car()

    def toggle_mode(self):
        if not self.is_peak:
            self.is_peak = True
            self.current_rate = self.peak_rate
            self.next_switch_step = self.step_count + PEAK_DURATION
            print(f"\n{RED_BG}!!! PICO INICIADO ({PEAK_DURATION}s) - Taxa: {self.peak_rate:.2f}/s !!!{RESET}\n")
        else:
            self.is_peak = False
            self.current_rate = self.base_rate
            self.next_switch_step = self.step_count + PEAK_INTERVAL
            print(f"\n{YELLOW_BG}--- Fim de Pico ({PEAK_INTERVAL}s) ---{RESET}\n")

    def _get_next_source(self):
        """ 
        Retorna a próxima origem de forma justa (Round-Robin Aleatório).
        Se o saco estiver vazio, enche de novo e baralha.
        """
        if not self.sources: return None
        
        if not self.spawn_bag:
            # Encher o saco com todas as sources disponíveis
            self.spawn_bag = list(self.sources)
            # Baralhar para não ser sempre a mesma ordem
            random.shuffle(self.spawn_bag)
            
        return self.spawn_bag.pop()

    def spawn_car(self):
        if not self.sources or not self.sinks: return

        # 1. Escolher Origem (Usando o método justo)
        src = self._get_next_source()
        if not src: return

        # 2. Escolher Destino (Respeitando proibidos)
        blacklist = self.forbidden_pairs.get(src, [])
        valid_sinks = [s for s in self.sinks if s not in blacklist]
        
        if not valid_sinks: return

        dst = random.choice(valid_sinks)
        veh_id = f"veh_{self.step_count}"
        route_id = f"route_{veh_id}"
        
        # Decisão Emergência
        is_emergency = random.random() < EMERGENCY_PROB
        v_type = "emergency" if is_emergency else "car"
        
        try:
            traci.route.add(route_id, [src])
            traci.vehicle.add(veh_id, routeID=route_id, typeID=v_type)
            traci.vehicle.changeTarget(veh_id, dst)
            
            prefix = "🚑 AMBULÂNCIA" if is_emergency else "+ Carro"
            
            if not self.is_peak or is_emergency:
                print(f"[GEN] {prefix} {veh_id}: {src} -> {dst}")
                
        except traci.TraCIException:
            # Se falhar (ex: estrada cheia), não faz mal. 
            # Como usámos o .pop(), esta estrada perdeu a vez neste ciclo.
            # Isso ajuda a não entupir ainda mais uma estrada que já está cheia.
            pass
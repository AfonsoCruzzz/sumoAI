# config.py

XMPP_DOMAIN = "localhost"
AGENT_PASSWORD = "1234"   # dev only

# Ficheiros do SUMO
NET_FILE = "sumo_files/net.net.xml"
SUMO_CONFIG = "sumo_files/grid4x4.sumocfg"
ROUTES_FILE = "sumo_files/routes_auto.rou.xml"

# Simulação
SIM_MAX_STEPS = 5000      # nº máximo de steps
STEP_SLEEP = 1.0          # segundos reais entre steps (1.0 ≈ tempo real)

# Parâmetros dos semáforos
MIN_GREEN_TIME = 3.0      # O semáforo deve ficar verde pelo menos 3s
MAX_GREEN_TIME = 20.0     # Se houver trânsito contínuo, cede a vez ao fim de 20s
YELLOW_TIME = 2.0         # Tempo de amarelo (gerido pelo SUMO, mas considerado na lógica)

# TLS default para os veículos (por agora, usado quando criamos VehicleAgents)
DEFAULT_TARGET_TLS = "n11"

# Parâmetros de geração de rotas
ROUTE_GEN_END_TIME = 3600     # carros até ao segundo 3600 da simulação
ROUTE_GEN_SEED = 42           # para resultados reprodutíveis
VEH_PER_HOUR = 5000            # densidade aproximada (podes ajustar)

# --- NOVOS PARÂMETROS DE PICO ---
PEAK_INTERVAL = 60            # Segundos de intervalo entre picos (Cooldown)
PEAK_DURATION = 20            # Duração da hora de pico
PEAK_FACTOR = 5.0             # Multiplicador de tráfego (5x mais carros!)

# --- NOVO: EMERGÊNCIA ---
EMERGENCY_PROB = 0.05  # 5% dos carros são ambulâncias

SCENARIO = 3
# config.py
import os
import shutil

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.getenv("OUTPUT_DIR", os.path.join(BASE_DIR, "outputs"))

XMPP_DOMAIN = os.getenv("XMPP_DOMAIN", "localhost")
XMPP_PORT = int(os.getenv("XMPP_PORT", "5222"))
AGENT_PASSWORD = os.getenv("AGENT_PASSWORD", "1234")  # dev only

# Ficheiros do SUMO (caminhos absolutos relativos à raiz do projeto)
NET_FILE = os.getenv("NET_FILE", os.path.join(BASE_DIR, "sumo_files", "net.net.xml"))
SUMO_CONFIG = os.getenv("SUMO_CONFIG", os.path.join(BASE_DIR, "sumo_files", "grid4x4.sumocfg"))
ROUTES_FILE = os.getenv("ROUTES_FILE", os.path.join(BASE_DIR, "sumo_files", "routes_auto.rou.xml"))
SUMO_BINARY = os.getenv("SUMO_BINARY", "sumo-gui")

# Ficheiros de saída (fora da raiz, ignorados no git)
GLOBAL_CSV = os.path.join(OUTPUT_DIR, "global_metrics.csv")
TRIPS_CSV = os.path.join(OUTPUT_DIR, "completed_trips.csv")
EMERGENCY_CSV = os.path.join(OUTPUT_DIR, "emergency_trips.csv")
DISRUPTION_CSV = os.path.join(OUTPUT_DIR, "disruption_stats.csv")
DISRUPTION_LOG = os.path.join(OUTPUT_DIR, "disruption_events.log")
MODEL_FILE = os.getenv("MODEL_FILE", os.path.join(OUTPUT_DIR, "traffic_brain.joblib"))
TRACE_FILE = os.getenv("SIM_TRACE_FILE", os.path.join(OUTPUT_DIR, "sim_trace.jsonl"))
SAFETY_CSV = os.path.join(OUTPUT_DIR, "safety_events.csv")

# Simulação
SIM_MAX_STEPS = int(os.getenv("SIM_MAX_STEPS", "5000"))
STEP_SLEEP = float(os.getenv("STEP_SLEEP", "1.0"))

# Segurança / Conforto (deteção e prevenção de travagens bruscas e colisões)
HARSH_BRAKE_THRESHOLD = float(os.getenv("HARSH_BRAKE_THRESHOLD", "-4.0"))  # m/s²
COMFORT_DECEL = float(os.getenv("COMFORT_DECEL", "3.0"))  # m/s² (para zona de dilema física)
SLOWDOWN_DURATION_S = float(os.getenv("SLOWDOWN_DURATION_S", "2.5"))  # rampa suave GLOSA

# Parâmetros dos semáforos
MIN_GREEN_TIME = float(os.getenv("MIN_GREEN_TIME", "3.0"))
MAX_GREEN_TIME = float(os.getenv("MAX_GREEN_TIME", "20.0"))
YELLOW_TIME = float(os.getenv("YELLOW_TIME", "2.0"))
AGING_BOOST_AFTER_S = float(os.getenv("AGING_BOOST_AFTER_S", "12.0"))
AGING_WEIGHT = float(os.getenv("AGING_WEIGHT", "18.0"))

# TLS default para veículos
DEFAULT_TARGET_TLS = os.getenv("DEFAULT_TARGET_TLS", "n11")

# Parâmetros de geração de rotas
ROUTE_GEN_END_TIME = int(os.getenv("ROUTE_GEN_END_TIME", "3600"))
ROUTE_GEN_SEED = int(os.getenv("ROUTE_GEN_SEED", "42"))
VEH_PER_HOUR = int(os.getenv("VEH_PER_HOUR", "5000"))

# Parâmetros de pico
PEAK_INTERVAL = int(os.getenv("PEAK_INTERVAL", "60"))
PEAK_DURATION = int(os.getenv("PEAK_DURATION", "20"))
PEAK_FACTOR = float(os.getenv("PEAK_FACTOR", "5.0"))

# Emergência
EMERGENCY_PROB = float(os.getenv("EMERGENCY_PROB", "0.05"))

# Cenário: 1 = fixo, 2 = leilões P2P, 3 = leilões P2P + DisruptionAgent ML + Onda Verde
SCENARIO = int(os.getenv("SCENARIO", "3"))


def ensure_output_dir() -> str:
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    return OUTPUT_DIR


def resolve_sumo_binary(preferred: str | None = None) -> str:
    target = preferred or SUMO_BINARY
    if target == "sumo-gui" and os.name == "posix" and not os.environ.get("DISPLAY"):
        headless = shutil.which("sumo")
        if headless:
            return headless
    binary = shutil.which(target) or shutil.which("sumo") or shutil.which("sumo-gui")
    if not binary:
        raise RuntimeError(
            f"Não encontrei '{target}', 'sumo' nem 'sumo-gui' no PATH."
        )
    return binary
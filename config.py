# config.py
import os
import shutil

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# IDs de todos os nós que são semáforos no grid 4x4
TLS_IDS = [
    "n01", "n02",
    "n10", "n11", "n12", "n13",
    "n20", "n21", "n22", "n23",
    "n31", "n32",
]

XMPP_DOMAIN = os.getenv("XMPP_DOMAIN", "localhost")
XMPP_PORT = int(os.getenv("XMPP_PORT", "5222"))
AGENT_PASSWORD = os.getenv("AGENT_PASSWORD", "1234")  # dev only

SUMO_CONFIG = os.getenv(
    "SUMO_CONFIG",
    os.path.join(BASE_DIR, "sumo_files", "grid4x4.sumocfg"),
)
SUMO_BINARY = os.getenv("SUMO_BINARY", "sumo-gui")  # ou "sumo" para modo headless

VEHICLE_IDS = ["car1"]
TARGET_TLS_FOR_CARS = os.getenv("TARGET_TLS_FOR_CARS", "n11")

SIM_MAX_STEPS = int(os.getenv("SIM_MAX_STEPS", "1000"))
SIM_STEP_DELAY = float(os.getenv("SIM_STEP_DELAY", "0.1"))  # segundos entre steps
SIM_TRACE_FILE = os.getenv("SIM_TRACE_FILE", "")  # opcional: grava trace JSONL da simulação


def resolve_sumo_binary(preferred: str | None = None) -> str:
    """Resolve o binário SUMO respeitando SUMO_BINARY e fazendo fallback em headless."""
    target = preferred or SUMO_BINARY
    binary_path = shutil.which(target)

    # Em Linux sem DISPLAY, sumo-gui falha ao arrancar; faz fallback para sumo
    if target == "sumo-gui" and os.name == "posix" and not os.environ.get("DISPLAY"):
        headless = shutil.which("sumo")
        if headless:
            return headless

    if binary_path:
        return binary_path

    # Fallback genérico caso o preferido não esteja no PATH
    fallback = shutil.which("sumo") or shutil.which("sumo-gui")
    if fallback:
        return fallback

    raise RuntimeError(
        f"Não encontrei '{target}', 'sumo' nem 'sumo-gui' no PATH. "
        "Garante que o pacote eclipse-sumo está instalado."
    )
# config.py

# IDs de todos os nós que são semáforos no teu grid
TLS_IDS = [
    "n01", "n02",
    "n10", "n11", "n12", "n13",
    "n20", "n21", "n22", "n23",
    "n31", "n32",
]

XMPP_DOMAIN = "localhost"
AGENT_PASSWORD = "1234"  # dev only

SUMO_CONFIG = "sumo_files/grid4x4.sumocfg"
SUMO_BINARY = "sumo-gui"  # ou "sumo" se não quiseres GUI

VEHICLE_IDS = ["car1"]
TARGET_TLS_FOR_CARS = "n11" 

SIM_MAX_STEPS = 1000
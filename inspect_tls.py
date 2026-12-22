# inspect_tls.py
import os

import traci  # vem do pacote eclipse-sumo
from loguru import logger

from config import SUMO_BINARY, SUMO_CONFIG, resolve_sumo_binary


def main():
    sumo_bin = resolve_sumo_binary(SUMO_BINARY)
    config_file = SUMO_CONFIG

    if not os.path.exists(config_file):
        raise FileNotFoundError(
            f"Não encontrei {config_file}. "
            "Garante que o ficheiro .sumocfg existe ou define SUMO_CONFIG."
        )

    logger.info(f"Usar SUMO em: {sumo_bin}")
    logger.info(f"Configuração: {config_file}")

    traci.start([
        sumo_bin,
        "-c", config_file,
        "--start",
        "--quit-on-end",
        "--no-step-log",
    ])

    try:
        tls_ids = traci.trafficlight.getIDList()
        logger.info(f"Semáforos encontrados ({len(tls_ids)}): {', '.join(tls_ids)}")

        logger.info("Lanes controladas por cada semáforo:")
        for tls_id in tls_ids:
            links = traci.trafficlight.getControlledLinks(tls_id)
            lanes_in = sorted({lnk[0] for group in links for lnk in group if lnk})
            logger.info(f"  {tls_id}: {', '.join(lanes_in)}")

        for _ in range(50):
            traci.simulationStep()
    finally:
        traci.close()


if __name__ == "__main__":
    main()

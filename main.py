# main.py
import asyncio
import socket
import sys

from loguru import logger

from agents.vehicle_agent import VehicleAgent
from config import (
    AGENT_PASSWORD,
    TARGET_TLS_FOR_CARS,
    VEHICLE_IDS,
    XMPP_DOMAIN,
    XMPP_PORT,
)
from environment.environment_agent import EnvironmentAgent
from run_traffic_agents import start_all_traffic_lights, stop_all


def _check_xmpp_server(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


async def main():
    if not _check_xmpp_server(XMPP_DOMAIN, XMPP_PORT):
        logger.error(
            f"Não foi possível ligar ao servidor XMPP em {XMPP_DOMAIN}:{XMPP_PORT}. "
            "Arranca primeiro o servidor (ex.: `pyjabber --database_in_memory --host localhost`)."
        )
        sys.exit(1)

    traffic_agents = []
    vehicle_agents = []
    env_agent = None

    try:
        # 1) Semáforos
        traffic_agents = await start_all_traffic_lights()

        # 2) Ambiente (SUMO)
        env_jid = f"env@{XMPP_DOMAIN}"
        env_agent = EnvironmentAgent(env_jid, AGENT_PASSWORD)
        await env_agent.start(auto_register=True)

        # 3) Veículos
        for vid in VEHICLE_IDS:
            jid = f"{vid}@{XMPP_DOMAIN}"
            v = VehicleAgent(jid, AGENT_PASSWORD, TARGET_TLS_FOR_CARS)
            await v.start(auto_register=True)
            vehicle_agents.append(v)

        logger.info("Sistema iniciado. Ctrl+C para terminar.")

        while env_agent.is_alive():
            await asyncio.sleep(1)
    except KeyboardInterrupt:
        logger.info("Interrupção manual, a terminar...")
    finally:
        if env_agent and env_agent.is_alive():
            await env_agent.stop()
        await stop_all(traffic_agents)
        for v in vehicle_agents:
            if v.is_alive():
                await v.stop()


if __name__ == "__main__":
    asyncio.run(main())

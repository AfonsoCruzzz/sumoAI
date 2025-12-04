# main.py
import asyncio

from config import XMPP_DOMAIN, AGENT_PASSWORD, VEHICLE_IDS, TARGET_TLS_FOR_CARS
from run_traffic_agents import start_all_traffic_lights, stop_all
from environment.environment_agent import EnvironmentAgent
from agents.vehicle_agent import VehicleAgent


async def main():
    # 1) Semáforos
    traffic_agents = await start_all_traffic_lights()

    # 2) Ambiente (SUMO)
    env_jid = f"env@{XMPP_DOMAIN}"
    env_agent = EnvironmentAgent(env_jid, AGENT_PASSWORD)
    await env_agent.start(auto_register=True)

    # 3) Veículos (exemplo)
    vehicle_agents = []
    for vid in VEHICLE_IDS:
        jid = f"{vid}@{XMPP_DOMAIN}"
        v = VehicleAgent(jid, AGENT_PASSWORD, TARGET_TLS_FOR_CARS)
        await v.start(auto_register=True)
        vehicle_agents.append(v)

    print("Sistema iniciado. Ctrl+C para terminar.")

    try:
        while env_agent.is_alive():
            await asyncio.sleep(1)
    except KeyboardInterrupt:
        print("Interrupção manual, a terminar...")
    finally:
        if env_agent.is_alive():
            await env_agent.stop()
        await stop_all(traffic_agents)
        for v in vehicle_agents:
            if v.is_alive():
                await v.stop()


if __name__ == "__main__":
    asyncio.run(main())

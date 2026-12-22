# run_traffic_agents.py
import asyncio

from loguru import logger

from agents.traffic_light_agent import TrafficLightAgent
from config import AGENT_PASSWORD, TLS_IDS, XMPP_DOMAIN


async def start_all_traffic_lights():
    agents = []

    for tls_id in TLS_IDS:
        jid = f"{tls_id}@{XMPP_DOMAIN}"
        ag = TrafficLightAgent(jid, AGENT_PASSWORD, tls_id)
        await ag.start(auto_register=True)
        agents.append(ag)

    logger.info(f"{len(agents)} agentes de semáforo iniciados.")
    return agents


async def stop_all(agents):
    for ag in agents:
        if ag.is_alive():
            await ag.stop()


# Demo opcional
if __name__ == "__main__":
    async def _demo():
        agents = await start_all_traffic_lights()
        try:
            while any(a.is_alive() for a in agents):
                await asyncio.sleep(1)
        except KeyboardInterrupt:
            pass
        finally:
            await stop_all(agents)

    asyncio.run(_demo())

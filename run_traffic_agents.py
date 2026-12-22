# run_traffic_agents.py
import asyncio
from agents.signal_agent import TrafficLightAgent
from config import XMPP_DOMAIN, AGENT_PASSWORD


async def start_all_traffic_lights(tls_ids):
    agents = []

    for tls_id in tls_ids:
        jid = f"{tls_id}@{XMPP_DOMAIN}"
        ag = TrafficLightAgent(jid, AGENT_PASSWORD, tls_id)
        await ag.start(auto_register=True)
        agents.append(ag)
    
    print(f"{len(agents)} agentes de semáforo iniciados.")
    return agents

    

async def stop_all(agents):
    for ag in agents:
        await ag.stop()


if __name__ == "__main__":
    async def _demo():
        # demo estático – só para testes rápidos
        tls_ids = ["n01", "n02", "n10"]
        agents = await start_all_traffic_lights(tls_ids)
        try:
            while any(a.is_alive() for a in agents):
                await asyncio.sleep(1)
        except KeyboardInterrupt:
            pass
        finally:
            await stop_all(agents)

    asyncio.run(_demo())

# main.py
import asyncio
import socket
import sys

import traci

from agents.disruption_agent import DisruptionAgent
from agents.signal_agent import SignalAgent
from config import (
    AGENT_PASSWORD,
    NET_FILE,
    SCENARIO,
    SUMO_CONFIG,
    XMPP_DOMAIN,
    XMPP_PORT,
    ensure_output_dir,
)
from environment.environment_agent import EnvironmentAgent
from sumo_utils import analyze_intersection_topology, get_network_boundaries
from traffic_generator import TrafficGenerator


def _check_xmpp_server(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _build_downstream_map(tls_ids) -> dict[str, list[str]]:
    """Mapeia cada edge de entrada num TLS para os JIDs das arestas de saída controladas por outro TLS."""
    edge_to_tls: dict[str, list[str]] = {}
    out_edges_by_tls_edge: dict[tuple[str, str], set[str]] = {}

    for tls_id in tls_ids:
        links = traci.trafficlight.getControlledLinks(tls_id)
        for lg in links:
            if not lg:
                continue
            in_edge = traci.lane.getEdgeID(lg[0][0])
            out_edge = traci.lane.getEdgeID(lg[0][1])
            edge_to_tls.setdefault(in_edge, [])
            if tls_id not in edge_to_tls[in_edge]:
                edge_to_tls[in_edge].append(tls_id)
            out_edges_by_tls_edge.setdefault((tls_id, in_edge), set()).add(out_edge)

    downstream_jids: dict[str, list[str]] = {}
    for (tls_id, in_edge), out_edges in out_edges_by_tls_edge.items():
        targets = []
        for oe in out_edges:
            for next_tls in edge_to_tls.get(oe, []):
                if next_tls != tls_id:
                    targets.append(f"{oe}_{next_tls}@{XMPP_DOMAIN}")
        downstream_jids[f"{in_edge}_{tls_id}"] = sorted(set(targets))
    return downstream_jids


async def main():
    ensure_output_dir()
    if not _check_xmpp_server(XMPP_DOMAIN, XMPP_PORT):
        print(
            f"[ERRO] Servidor XMPP inacessível em {XMPP_DOMAIN}:{XMPP_PORT}. "
            "Arranca primeiro: pyjabber --database_in_memory --host localhost"
        )
        sys.exit(1)

    print(f"\n=== A INICIAR SIMULAÇÃO DE TRÁFEGO (CENÁRIO {SCENARIO}) ===\n")

    sources, sinks, forbidden_pairs = get_network_boundaries(NET_FILE)
    protected_edges = set(sources + sinks)
    tg = TrafficGenerator(sources, sinks, forbidden_pairs)

    traci.start(["sumo", "-c", SUMO_CONFIG, "--no-step-log"])
    try:
        tls_ids = list(traci.trafficlight.getIDList())
        downstream_map = _build_downstream_map(tls_ids)
        signal_agents_config = []
        tls_edge_map = {}

        for tls_id in tls_ids:
            topology = analyze_intersection_topology(tls_id)
            tls_edge_map[tls_id] = list(topology.keys())

            if SCENARIO >= 2:
                for edge_id, data in topology.items():
                    key = f"{edge_id}_{tls_id}"
                    signal_agents_config.append({
                        "jid": f"{key}@{XMPP_DOMAIN}",
                        "tls_id": tls_id,
                        "edge_id": edge_id,
                        "indexes": data["indexes"],
                        "partner_jid": (
                            f"{data['partner']}_{tls_id}@{XMPP_DOMAIN}"
                            if data["partner"] else None
                        ),
                        "neighbors_jids": [
                            f"{n}_{tls_id}@{XMPP_DOMAIN}" for n in data["neighbors"]
                        ],
                        "downstream_jids": downstream_map.get(key, []),
                        "direction": data["direction"],
                        "turn_types": data["turn_types"],
                    })
    finally:
        traci.close()

    signal_agents = []
    disruption_agent = None
    env_agent = None

    try:
        if SCENARIO == 3:
            disruption_agent = DisruptionAgent(
                f"disruption@{XMPP_DOMAIN}",
                AGENT_PASSWORD,
                protected_edges=protected_edges,
                tls_edge_map=tls_edge_map,
            )
            await disruption_agent.start(auto_register=True)
            await asyncio.wait_for(disruption_agent.ready_event.wait(), timeout=10.0)
            print("   -> DisruptionAgent pronto (handshake concluído).")

        if SCENARIO >= 2:
            for conf in signal_agents_config:
                ag = SignalAgent(
                    conf["jid"],
                    AGENT_PASSWORD,
                    tls_id=conf["tls_id"],
                    edge_id=conf["edge_id"],
                    indexes=conf["indexes"],
                    partner_jid=conf["partner_jid"],
                    neighbors_jids=conf["neighbors_jids"],
                    downstream_jids=conf["downstream_jids"],
                    direction=conf["direction"],
                    turn_types=conf["turn_types"],
                )
                await ag.start(auto_register=True)
                signal_agents.append(ag)

        env_agent = EnvironmentAgent(
            f"env@{XMPP_DOMAIN}", AGENT_PASSWORD, tls_ids, traffic_generator=tg
        )
        await env_agent.start(auto_register=True)

        print("\n-> Simulação a decorrer... (Ctrl+C para parar)")
        while env_agent.is_alive():
            await asyncio.sleep(1)
            if disruption_agent and not disruption_agent.is_alive():
                print("AVISO: DisruptionAgent terminou inesperadamente!")
    except KeyboardInterrupt:
        print("\nInterrupção manual detetada.")
    finally:
        if env_agent and env_agent.is_alive():
            await env_agent.stop()
        if disruption_agent and disruption_agent.is_alive():
            await disruption_agent.stop()
        for ag in signal_agents:
            if ag.is_alive():
                await ag.stop()
        print("=== CONCLUÍDO. ===")


if __name__ == "__main__":
    asyncio.run(main())
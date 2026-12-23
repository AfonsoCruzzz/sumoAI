import time
import asyncio
import traci
import os
from spade import wait_until_finished

# --- IMPORTAR CONFIGURAÇÕES ---
from config import (
    NET_FILE, SUMO_CONFIG, XMPP_DOMAIN, AGENT_PASSWORD, 
    ROUTE_GEN_END_TIME, ROUTE_GEN_SEED, SCENARIO
)

# --- IMPORTAR UTILITÁRIOS ---
from sumo_utils import get_network_boundaries, analyze_intersection_topology
from traffic_generator import TrafficGenerator

# --- IMPORTAR AGENTES ---
from environment.environment_agent import EnvironmentAgent
from agents.signal_agent import SignalAgent
from agents.disruption_agent import DisruptionAgent

async def main():
    print(f"\n=== A INICIAR SIMULAÇÃO DE TRÁFEGO (CENÁRIO {SCENARIO}) ===\n")

    # ------------------------------------------------------------------
    # 1. ANÁLISE ESTÁTICA DA REDE (Sem abrir o SUMO GUI ainda)
    # ------------------------------------------------------------------
    print(f"-> [1/4] A detetar fronteiras da rede em: {NET_FILE}")
    sources, sinks, forbidden_pairs = get_network_boundaries(NET_FILE)
    
    # Criar conjunto de arestas protegidas (Onde nascem/morrem carros)
    # O DisruptionAgent NUNCA pode bloquear estas estradas.
    protected_edges = set(sources + sinks)
    print(f"   * {len(protected_edges)} arestas marcadas como protegidas.")

    # Inicializar o Gerador de Tráfego
    tg = TrafficGenerator(sources, sinks, forbidden_pairs)

    # ------------------------------------------------------------------
    # 2. BOOTSTRAP SUMO & ANÁLISE DE TOPOLOGIA (Pre-Run)
    # ------------------------------------------------------------------
    print("-> [2/4] A analisar topologia dos cruzamentos (Bootstrap)...")
    
    # Iniciamos o SUMO brevemente apenas para ler a API e configurar os agentes
    # Usamos 'sumo' (sem GUI) para ser rápido.
    traci.start(["sumo", "-c", SUMO_CONFIG])
    
    tls_ids = traci.trafficlight.getIDList()
    
    # Estruturas para guardar configurações dos agentes
    signal_agents_config = []
    tls_edge_map = {} # Mapa: { tls_id: [edge_A, edge_B...] } para o DisruptionAgent

    for tls_id in tls_ids:
        # Analisa quem são os vizinhos, as entradas, saídas e tipos de viragem
        topology = analyze_intersection_topology(tls_id)
        
        # Guardar dados para o DisruptionAgent (Saber que edges têm semáforos)
        controlled_edges = list(topology.keys())
        tls_edge_map[tls_id] = controlled_edges

        # Preparar configuração para criar o SignalAgent depois
        # (Só criamos se o Cenário for >= 2)
        if SCENARIO >= 2:
            for edge_id, data in topology.items():
                signal_agents_config.append({
                    "jid": f"{edge_id}_{tls_id}@{XMPP_DOMAIN}",
                    "tls_id": tls_id,
                    "edge_id": edge_id,
                    "indexes": data["indexes"],
                    "partner_jid": f"{data['partner']}_{tls_id}@{XMPP_DOMAIN}" if data['partner'] else None,
                    "neighbors_jids": [f"{n}_{tls_id}@{XMPP_DOMAIN}" for n in data["neighbors"]],
                    "direction": data["direction"],
                    "turn_types": data["turn_types"]
                })

    # Fechar esta instância preliminar do SUMO
    traci.close()
    print("   * Topologia mapeada. SUMO fechado temporariamente.")

    # ------------------------------------------------------------------
    # 3. INICIALIZAÇÃO DE AGENTES (ORDEM CRÍTICA PARA EVITAR ERROS)
    # ------------------------------------------------------------------
    print("-> [3/4] A iniciar Agentes SPADE...")
    
    signal_agents = []
    disruption_agent = None

    # --- PASSO 1: O CHEFE (DISRUPTION) ENTRA PRIMEIRO ---
    if SCENARIO == 3:
        print("   * A iniciar Agente de Gestão de Disrupção (ML)...")
        disruption_jid = f"disruption@{XMPP_DOMAIN}"
        disruption_agent = DisruptionAgent(
            disruption_jid, 
            AGENT_PASSWORD, 
            protected_edges=protected_edges, 
            tls_edge_map=tls_edge_map
        )
        await disruption_agent.start(auto_register=True)
        
        # --- A CURA PARA O ERRO ---
        # Esperar 5 segundos REAIS para garantir que o SPADE registou 
        # o UniversalHandler antes de qualquer outra pessoa falar.
        print("   ... a aguardar 5s para inicialização completa do ML ...")
        await asyncio.sleep(5.0) 
        print("   -> Disruption Agent PRONTO e à escuta.")

    # --- PASSO 2: AGENTES DE SEMÁFOROS (Sinais) ---
    if SCENARIO >= 2:
        print(f"   * A criar {len(signal_agents_config)} Agentes de Semáforo Inteligente...")
        for conf in signal_agents_config:
            ag = SignalAgent(
                conf["jid"], 
                AGENT_PASSWORD,
                tls_id=conf["tls_id"],
                edge_id=conf["edge_id"],
                indexes=conf["indexes"],
                partner_jid=conf["partner_jid"],
                neighbors_jids=conf["neighbors_jids"],
                direction=conf["direction"],
                turn_types=conf["turn_types"]
            )
            await ag.start(auto_register=True)
            signal_agents.append(ag)
        
        # Pequena pausa para os sinais se ligarem ao XMPP
        await asyncio.sleep(2.0)
    else:
        print("   * [CENÁRIO 1] A usar Semáforos Fixos (Lógica nativa do SUMO).")

    # --- PASSO 3: AMBIENTE (Environment) ---
    # O EnvironmentAgent é quem reabre o SUMO com GUI e corre a simulação
    print("   * A iniciar Agente de Ambiente (Sensor & Metrics)...")
    env_jid = f"env@{XMPP_DOMAIN}"
    env_agent = EnvironmentAgent(env_jid, AGENT_PASSWORD, tls_ids, traffic_generator=tg)
    await env_agent.start(auto_register=True)

    # ------------------------------------------------------------------
    # 4. EXECUÇÃO E MONITORIZAÇÃO
    # ------------------------------------------------------------------
    print("\n-> [4/4] SIMULAÇÃO A DECORRER... (Ctrl+C para parar)")
    
    try:
        # Loop principal: Mantém o script vivo enquanto o Environment estiver a correr
        while env_agent.is_alive():
            await asyncio.sleep(1)
            
            # Verificar se os agentes críticos ainda estão vivos
            if disruption_agent and not disruption_agent.is_alive():
                print("AVISO: DisruptionAgent morreu inesperadamente!")
                
    except KeyboardInterrupt:
        print("\n\n!!! INTERRUPÇÃO DO UTILIZADOR DETETADA !!!")
    finally:
        print("\n=== A ENCERRAR SISTEMA ===")
        
        # 1. Parar Ambiente (Fecha SUMO e grava CSVs finais)
        if env_agent:
            print("-> A parar Environment...")
            await env_agent.stop()
        
        # 2. Parar Disruption Agent (Grava modelo ML e Logs)
        if disruption_agent:
            print("-> A parar Disruption Agent (A guardar cérebro ML)...")
            await disruption_agent.stop()
            
        # 3. Parar Agentes de Sinal
        if signal_agents:
            print(f"-> A parar {len(signal_agents)} Agentes de Sinal...")
            for ag in signal_agents:
                await ag.stop()

        print("=== CONCLUÍDO. VERIFICA OS FICHEIROS CSV/LOGS. ===")

if __name__ == "__main__":
    asyncio.run(main())
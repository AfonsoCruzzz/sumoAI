import traci
import os
import sys

# Ajusta para o teu config
SUMO_CONFIG = "sumo_files/grid4x4.sumocfg" 


def check_topology():
    # Inicia o SUMO sem GUI para ser rápido
    traci.start(["sumo", "-c", SUMO_CONFIG])
    
    tls_ids = traci.trafficlight.getIDList()
    print(f"\nDetectados {len(tls_ids)} semáforos.")

    # Vamos analisar apenas um cruzamento padrão (ex: n11 ou n12)
    target_tls = "n11" 
    if target_tls in tls_ids:
        print(f"\n=== ANÁLISE DE TOPOLOGIA: {target_tls} ===")
        
        # getControlledLinks retorna: [ [ (lane, via, index), ... ], ... ]
        # É uma lista de listas. O índice da lista exterior é o índice da luz (0, 1, 2...)
        links = traci.trafficlight.getControlledLinks(target_tls)
        
        for signal_index, link_list in enumerate(links):
            if not link_list:
                print(f"Index {signal_index}: Sem conexões")
                continue
                
            # Pegamos na primeira conexão controlada por este índice
            incoming_lane = link_list[0][0]
            incoming_edge = traci.lane.getEdgeID(incoming_lane)
            
            # Tentar descobrir para onde vai (via de saída)
            outgoing_lane = link_list[0][1]
            outgoing_edge = traci.lane.getEdgeID(outgoing_lane)
            
            print(f"Luz Index {signal_index} controla: Entrada '{incoming_edge}' -> Saída '{outgoing_edge}'")
            
    traci.close()

if __name__ == "__main__":
    check_topology()
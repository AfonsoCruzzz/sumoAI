# sumo_utils.py
import traci
import math
import sumolib
import os

# Cores
GREEN = '\033[92m'
BLUE = '\033[94m'
RED = '\033[91m'
RESET = '\033[0m'

def get_network_boundaries(net_file):
    abs_path = os.path.abspath(net_file)
    print(f"-> A ler rede: {net_file}")
    
    if not os.path.exists(net_file):
        print(f"{RED}ERRO FATAL: Ficheiro não encontrado!{RESET}")
        return [], [], {}

    try:
        net = sumolib.net.readNet(net_file)
    except Exception as e:
        print(f"{RED}ERRO no sumolib: {e}{RESET}")
        return [], [], {}

    sources = set()
    sinks = set()
    
    # Tolerância aumentada para garantir que apanha as pontas
    epsilon = 15.0 

    # Limites Geométricos
    all_nodes = net.getNodes()
    if all_nodes:
        x_coords = [n.getCoord()[0] for n in all_nodes]
        y_coords = [n.getCoord()[1] for n in all_nodes]
        min_x, max_x = min(x_coords), max(x_coords)
        min_y, max_y = min(y_coords), max(y_coords)
    else:
        min_x = max_x = min_y = max_y = 0

    for edge in net.getEdges():
        eid = edge.getID()
        if eid.startswith(":"): continue
        
        from_node = edge.getFromNode()
        to_node = edge.getToNode()
        
        # --- LÓGICA 1: GEOMETRIA (Bounding Box) ---
        x1, y1 = from_node.getCoord()
        x2, y2 = to_node.getCoord()
        
        is_geo_source = (abs(x1 - min_x) < epsilon or abs(x1 - max_x) < epsilon or
                         abs(y1 - min_y) < epsilon or abs(y1 - max_y) < epsilon)
                         
        is_geo_sink = (abs(x2 - min_x) < epsilon or abs(x2 - max_x) < epsilon or
                       abs(y2 - min_y) < epsilon or abs(y2 - max_y) < epsilon)

        # --- LÓGICA 2: TOPOLOGIA INTELIGENTE (Ignora U-Turns) ---
        
        # Verificar SOURCE
        incoming_edges = [e for e in from_node.getIncoming() if not e.getID().startswith(":")]
        
        # Se não tiver entradas, é Source garantido
        if len(incoming_edges) == 0:
            is_topo_source = True
        else:
            # Se tiver entradas, verificamos se são apenas "retornos" (U-turns)
            # Um retorno é quando a aresta que entra vem do nó para onde eu vou (loop de 2 nós)
            # Ou mais simples: verifica se a incoming edge é a oposta desta.
            is_topo_source = True
            for inc in incoming_edges:
                # Se a estrada que entra em mim NÃO vem do meu nó de destino, 
                # então é tráfego real (interno). Se vem do meu destino, é só um U-turn na ponta.
                if inc.getFromNode() != to_node:
                    is_topo_source = False
                    break
        
        # Verificar SINK
        outgoing_edges = [e for e in to_node.getOutgoing() if not e.getID().startswith(":")]
        if len(outgoing_edges) == 0:
            is_topo_sink = True
        else:
            is_topo_sink = True
            for out in outgoing_edges:
                # Se a estrada para onde vou não vai para o meu nó de origem
                if out.getToNode() != from_node:
                    is_topo_sink = False
                    break

        # --- COMBINAÇÃO FINAL ---
        # Aceitamos se for geometricamente na borda OU topologicamente válido
        if is_geo_source or is_topo_source:
            sources.add(eid)
        
        if is_geo_sink or is_topo_sink:
            sinks.add(eid)

    # Fallback para mapas fechados
    if len(sources) == 0:
        print(f"{RED}[AVISO] Nenhuma entrada detetada. A usar fallback.{RESET}")
        all_edges = [e for e in net.getEdges() if not e.getID().startswith(":")]
        if all_edges:
            all_edges.sort(key=lambda e: e.getFromNode().getCoord()[0])
            candidates = all_edges[:2] + all_edges[-2:]
            for e in candidates: sources.add(e.getID()); sinks.add(e.getID())

    # --- LISTA NEGRA DE PARES PROIBIDOS ---
    forbidden_pairs = {}
    final_sources = sorted(list(sources)) # Sorted para consistência
    final_sinks = sorted(list(sinks))
    edge_obj_map = {e.getID(): e for e in net.getEdges()}

    for src_id in final_sources:
        if src_id not in edge_obj_map: continue
        src_pos = edge_obj_map[src_id].getFromNode().getCoord()
        
        forbidden = []
        for snk_id in final_sinks:
            if snk_id not in edge_obj_map: continue
            snk_pos = edge_obj_map[snk_id].getToNode().getCoord()
            
            # Distância
            dist = math.sqrt((src_pos[0]-snk_pos[0])**2 + (src_pos[1]-snk_pos[1])**2)
            
            # Se a distância for pequena, é o mesmo portão
            if dist < 30.0: 
                forbidden.append(snk_id)
        
        if forbidden:
            forbidden_pairs[src_id] = forbidden

    print(f"   [RESULTADO] Sources: {len(final_sources)} edges encontrados.")
    # Debug: mostrar se encontrou os problemáticos
    if "-E3" in final_sources: print(f"   {GREEN}Sucesso: -E3 detetado.{RESET}")
    else: print(f"   {RED}Aviso: -E3 ainda em falta.{RESET}")
    
    if "-E5" in final_sources: print(f"   {GREEN}Sucesso: -E5 detetado.{RESET}")
    else: print(f"   {RED}Aviso: -E5 ainda em falta.{RESET}")

    return final_sources, final_sinks, forbidden_pairs

# ... (Manter restantes funções get_direction... get_turn_type... analyze_intersection... IGUAIS) ...
# CÓPIA RÁPIDA DAS FUNÇÕES AUXILIARES PARA NÃO QUEBRAR O COPY-PASTE:
def get_direction_from_coords(x1, y1, x2, y2):
    dx = x2 - x1; dy = y2 - y1
    angle_rad = math.atan2(dx, dy)
    angle_deg = math.degrees(angle_rad)
    if angle_deg < 0: angle_deg += 360
    if 315 <= angle_deg or angle_deg < 45: return "S" 
    elif 45 <= angle_deg < 135: return "W" 
    elif 135 <= angle_deg < 225: return "N" 
    elif 225 <= angle_deg < 315: return "E" 
    return "Unknown"

def get_opposites(direction):
    pairs = {"N": "S", "S": "N", "E": "W", "W": "E"}
    return pairs.get(direction, None)

def get_turn_type(shape_in, shape_out):
    xi1, yi1 = shape_in[-2]; xi2, yi2 = shape_in[-1]
    angle_in = math.atan2(yi2 - yi1, xi2 - xi1)
    xo1, yo1 = shape_out[0]; xo2, yo2 = shape_out[1]
    angle_out = math.atan2(yo2 - yo1, xo2 - xo1)
    diff = math.degrees(angle_out - angle_in)
    while diff <= -180: diff += 360
    while diff > 180: diff -= 360
    if -45 <= diff <= 45: return "straight"
    elif 45 < diff < 135: return "left"
    elif -135 < diff < -45: return "right"
    else: return "turn_around"

def analyze_intersection_topology(tls_id):
    try: junction_pos = traci.junction.getPosition(tls_id)
    except: junction_pos = (0,0) 
    links = traci.trafficlight.getControlledLinks(tls_id)
    edge_data = {} 
    print(f"\n{BLUE}--- Analisando Topologia: {tls_id} ---{RESET}")
    for signal_idx, link_list in enumerate(links):
        if not link_list: continue
        incoming_lane = link_list[0][0]
        outgoing_lane = link_list[0][1]
        edge_id = traci.lane.getEdgeID(incoming_lane)
        shape_in = traci.lane.getShape(incoming_lane)
        shape_out = traci.lane.getShape(outgoing_lane)
        turn_type = get_turn_type(shape_in, shape_out)
        if edge_id not in edge_data:
            start_x, start_y = shape_in[0]; end_x, end_y = shape_in[-1]
            direction = get_direction_from_coords(start_x, start_y, end_x, end_y)
            edge_data[edge_id] = { "indexes": [], "direction": direction, "turn_types": {} }
            print(f"   Edge {edge_id}: Vindo de {RED}{direction}{RESET}")
        edge_data[edge_id]["indexes"].append(signal_idx)
        edge_data[edge_id]["turn_types"][signal_idx] = turn_type
    topology = {}
    all_edges = list(edge_data.keys())
    for edge_id, data in edge_data.items():
        topology[edge_id] = {
            "indexes": sorted(data["indexes"]),
            "direction": data["direction"],
            "turn_types": data["turn_types"],
            "partner": None, "neighbors": []
        }
    for edge_id, data in topology.items():
        target_partner = get_opposites(data["direction"])
        for potential in all_edges:
            if potential == edge_id: continue
            if topology[potential]["direction"] == target_partner:
                topology[edge_id]["partner"] = potential
            else:
                topology[edge_id]["neighbors"].append(potential)
    return topology
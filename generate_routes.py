# generate_routes.py
import random
import os
import traci
import sumolib  # Biblioteca auxiliar do SUMO para ler redes sem abrir GUI
from config import NET_FILE, ROUTES_FILE, ROUTE_GEN_END_TIME, VEH_PER_HOUR

def generate_dynamic_routes():
    print(f"-> A ler rede: {NET_FILE}...")
    net = sumolib.net.readNet(NET_FILE)
    
    # 1. Encontrar as arestas de "Borda" (Sources e Sinks)
    # Uma aresta é "Source" se começa num nó que não tem outras entradas
    # Uma aresta é "Sink" se acaba num nó que não tem outras saídas
    
    sources = []
    sinks = []
    
    for edge in net.getEdges():
        # Ignorar arestas internas de cruzamentos (começam por :)
        if edge.getID().startswith(":"): continue
        
        from_node = edge.getFromNode()
        to_node = edge.getToNode()
        
        # Lógica para detetar pontas:
        # Se o nó de origem tem apenas 1 aresta a sair (esta) e 1 a entrar (o sentido oposto), é uma ponta.
        # Simplificação: Vamos assumir que as tuas novas estradas nas pontas são as únicas entradas/saídas.
        
        # Verifica se é uma aresta de entrada (Source)
        # Se o nó de origem não tem incoming edges (ou só tem a de retorno), é uma entrada do mapa
        if len(from_node.getIncoming()) <= 1: 
            sources.append(edge.getID())
            
        # Verifica se é uma aresta de saída (Sink)
        if len(to_node.getOutgoing()) <= 1:
            sinks.append(edge.getID())

    print(f"   Detetadas {len(sources)} arestas de Entrada (Sources).")
    print(f"   Detetadas {len(sinks)} arestas de Saída (Sinks).")
    
    if not sources or not sinks:
        print("ERRO: Não foram detetadas arestas de borda. Verifique o mapa.")
        return

    # 2. Gerar Viagens
    print(f"-> A gerar rotas para {ROUTE_GEN_END_TIME} segundos...")
    
    with open(ROUTES_FILE, "w") as f:
        f.write('<routes>\n')
        f.write('    <vType id="car" accel="2.6" decel="4.5" sigma="0.5" length="5" minGap="2.5" maxSpeed="15.0" guiShape="passenger"/>\n')
        f.write('    <vType id="emergency" accel="3.0" decel="4.5" length="6" minGap="2.5" maxSpeed="20.0" guiShape="emergency" color="255,0,0"/>\n')
        
        # Calcular intervalo médio entre carros baseada na densidade desejada
        # VEH_PER_HOUR = 300 -> 3600 / 300 = 1 carro a cada 12s (em média, no total do sistema)
        # Vamos distribuir isto pelas várias entradas.
        
        total_veh = int((VEH_PER_HOUR / 3600) * ROUTE_GEN_END_TIME)
        
        for i in range(total_veh):
            # Tempo aleatório
            depart_time = random.uniform(0, ROUTE_GEN_END_TIME)
            depart_time = round(depart_time, 1)
            
            # Escolher origem e destino diferentes
            src = random.choice(sources)
            dst = random.choice(sinks)
            
            # Evitar rotas U-turn imediatas na mesma ponta (opcional, mas bom)
            while dst == src.replace("-", "") or src == dst.replace("-", ""):
                dst = random.choice(sinks)
            
            veh_id = f"veh_{i}"
            
            # 5% de probabilidade de ser emergência (para testares isso depois)
            vtype = "emergency" if random.random() < 0.05 else "car"
            
            f.write(f'    <trip id="{veh_id}" type="{vtype}" depart="{depart_time}" from="{src}" to="{dst}" />\n')
            
        f.write('</routes>\n')
    
    print(f"-> Ficheiro '{ROUTES_FILE}' gerado com sucesso.")

if __name__ == "__main__":
    generate_dynamic_routes()
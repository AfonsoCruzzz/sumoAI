# generate_routes.py
"""Gera rotas aleatórias e realistas para o grid 4x4 com estradas de entrada/saída.

Inclui:
- carros ligeiros (`car`)
- autocarros (`bus`)
- ambulâncias de emergência (`ambulance`, com prioridade)

Todos os veículos nascem em estradas externas (`in_*`) e saem por estradas externas (`out_*`),
com origens e destinos variados em todas as direções (incluindo curvas).
"""
import argparse
import os
import random

import sumolib


def generate_routes(
    net_path: str,
    out_path: str,
    num_vehicles: int = 80,
    end_time: int = 180,
    seed: int = 42,
):
    rng = random.Random(seed)
    net = sumolib.net.readNet(net_path)

    in_edges = [e for e in net.getEdges() if e.getID().startswith("in_")]
    out_edges = [e for e in net.getEdges() if e.getID().startswith("out_")]

    if not in_edges or not out_edges:
        raise RuntimeError("A rede não tem estradas externas 'in_*' e 'out_*'.")

    # Não fazer U-turn imediato pela mesma ligação (ex.: in_n1 -> out_n1)
    def same_side(e_in, e_out):
        return e_in.getID().replace("in_", "") == e_out.getID().replace("out_", "")

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<routes xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xsi:noNamespaceSchemaLocation="http://sumo.dlr.de/xsd/routes_file.xsd">',
        '    <vType id="car" accel="2.6" decel="4.5" sigma="0.4" length="4.5" '
        'minGap="2.5" maxSpeed="13.9" color="1,0.75,0.2"/>',
        '    <vType id="bus" accel="1.8" decel="3.5" sigma="0.3" length="10.0" '
        'minGap="3.0" maxSpeed="11.1" vClass="bus" color="0.2,0.7,1"/>',
        '    <vType id="ambulance" accel="3.4" decel="5.0" sigma="0.2" length="5.5" '
        'minGap="2.0" maxSpeed="16.5" vClass="emergency" guiShape="emergency" color="1,0.2,0.2"/>',
        "",
    ]

    depart_times = sorted(rng.uniform(0, end_time) for _ in range(num_vehicles))
    counts = {"car": 0, "bus": 0, "ambulance": 0}

    for i, depart in enumerate(depart_times):
        r = rng.random()
        if r < 0.12:
            vtype = "ambulance"
        elif r < 0.28:
            vtype = "bus"
        else:
            vtype = "car"

        # Tentar encontrar uma rota válida com pelo menos 2 estradas interiores
        route_edges = None
        for _ in range(15):
            e_in = rng.choice(in_edges)
            candidates = [e for e in out_edges if not same_side(e_in, e)]
            e_out = rng.choice(candidates)
            path, _ = net.getShortestPath(e_in, e_out)
            if path and len(path) >= 4:
                route_edges = [e.getID() for e in path]
                break

        if not route_edges:
            continue

        counts[vtype] += 1
        vid = f"{vtype}_{i}"
        lines.append(
            f'    <vehicle id="{vid}" type="{vtype}" depart="{depart:.1f}" '
            f'departLane="best" departSpeed="max">'
        )
        lines.append(f'        <route edges="{" ".join(route_edges)}"/>')
        lines.append("    </vehicle>")

    lines.append("</routes>\n")

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    print(
        f"Gerado {out_path} com {sum(counts.values())} veículos "
        f"(cars={counts['car']}, buses={counts['bus']}, ambulances={counts['ambulance']}, seed={seed})."
    )


if __name__ == "__main__":
    base = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(description="Gerar rotas aleatórias SUMO para sumoAI.")
    parser.add_argument("--net", default=os.path.join(base, "sumo_files", "net.net.xml"))
    parser.add_argument("--out", default=os.path.join(base, "sumo_files", "grid4x4.rou.xml"))
    parser.add_argument("--vehicles", type=int, default=80)
    parser.add_argument("--end", type=int, default=180)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    generate_routes(args.net, args.out, args.vehicles, args.end, args.seed)

import os
import shutil

import traci  # vem do pacote eclipse-sumo

def main():
    # 1. Descobrir o binário do SUMO GUI
    sumo_gui = shutil.which("sumo-gui")
    if sumo_gui is None:
        # fallback: sumo normal (sem GUI)
        sumo_gui = shutil.which("sumo")
    if sumo_gui is None:
        raise RuntimeError(
            "Não encontrei nem 'sumo-gui' nem 'sumo' no PATH.\n"
            "Garante que o SUMO está instalado e o ~/.local/bin está no PATH."
        )

    # 2. Caminho para o ficheiro de configuração (relativo a este ficheiro)
    base_dir = os.path.dirname(os.path.abspath(__file__))
    config_file = os.path.join(base_dir, "sumo_files", "grid4x4.sumocfg")

    if not os.path.exists(config_file):
        raise FileNotFoundError(
            f"Não encontrei {config_file}. "
            "Corre este script na pasta onde está o .sumocfg "
            "ou ajusta o caminho no código."
        )

    print(f"Usar SUMO em: {sumo_gui}")
    print(f"Configuração: {config_file}")

    # 3. Arrancar o SUMO com TraCI
    traci.start([
        sumo_gui,
        "-c", config_file,
        "--start",
        "--quit-on-end"
    ])

    # 4. Ler IDs de todos os semáforos
    tls_ids = traci.trafficlight.getIDList()
    print("\nSemáforos encontrados (tlsID):")
    for tls_id in tls_ids:
        print("  ", tls_id)

    # 5. Lanes controladas por cada semáforo
    print("\nLanes controladas por cada semáforo:")
    for tls_id in tls_ids:
        links = traci.trafficlight.getControlledLinks(tls_id)
        lanes_in = sorted({l[0] for group in links for l in group})
        print(f"  {tls_id}:")
        for lane in lanes_in:
            print(f"    - {lane}")

    # 6. Avançar alguns steps (para não fechar logo)
    for step in range(50):
        traci.simulationStep()

    traci.close()

if __name__ == "__main__":
    main()

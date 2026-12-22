# sumoAI

Simulação multi-agente de controlo de tráfego com **SPADE** (XMPP) e **Eclipse SUMO** (TraCI) num grid 4×4 com 12 semáforos.

## Arquitetura

- **`EnvironmentAgent`** (`environment/environment_agent.py`): único agente que comunica com o TraCI. Avança a simulação, envia métricas reais em JSON (`env_update`) para cada semáforo e aplica comandos de mudança de fase (`tls_command`).
- **`TrafficLightAgent`** (`agents/traffic_light_agent.py`): recebe métricas JSON do ambiente, responde a pedidos FIPA-style de veículos e solicita mudanças de fase ao `EnvironmentAgent` quando há fila (`halting >= 2`).
- **`VehicleAgent`** (`agents/vehicle_agent.py`): envia pedidos de passagem a um semáforo alvo e processa respostas filtradas via `Template`.

## Instalação

```bash
python -m venv .venv
source .venv/bin/activate  # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Como executar

1. **Arrancar o servidor XMPP local** (embutido via `pyjabber`, já instalado com o `spade`):

```bash
pyjabber --database_in_memory --host localhost --client_port 5222
```

2. **Num segundo terminal, arrancar a simulação:**

```bash
# Modo gráfico (Windows / Linux com DISPLAY)
python main.py

# Modo headless (sem GUI) e com registo de trace em JSONL
SUMO_BINARY=sumo SIM_MAX_STEPS=120 SIM_STEP_DELAY=0.05 SIM_TRACE_FILE=sim_trace.jsonl python main.py
```

3. **Inspecionar os semáforos e vias do grid:**

```bash
python inspect_tls.py
```

## Variáveis de ambiente

| Variável | Por omissão | Descrição |
|---|---|---|
| `XMPP_DOMAIN` | `localhost` | Domínio/host do servidor XMPP |
| `XMPP_PORT` | `5222` | Porta do cliente XMPP |
| `AGENT_PASSWORD` | `1234` | Password dos agentes (apenas dev) |
| `SUMO_BINARY` | `sumo-gui` | `sumo-gui` ou `sumo` (faz fallback automático para `sumo` em Linux sem `DISPLAY`) |
| `SUMO_CONFIG` | `sumo_files/grid4x4.sumocfg` | Caminho para o ficheiro `.sumocfg` |
| `SIM_MAX_STEPS` | `1000` | Número máximo de steps |
| `SIM_STEP_DELAY` | `0.1` | Pausa em segundos entre steps |
| `SIM_TRACE_FILE` | *(vazio)* | Se definido, grava um ficheiro JSONL com o estado de cada step |

## Regenerar a rede SUMO

```bash
netconvert -c sumo_files/grid4x4.netccfg
```

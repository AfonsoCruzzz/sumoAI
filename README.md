# sumoAI — Sistema Multi-Agente de Controlo de Tráfego

Projeto desenvolvido no âmbito de uma unidade curricular de **Inteligência Artificial**, que implementa um sistema multi-agente para gestão dinâmica de tráfego urbano integrando **SPADE** (agentes sobre XMPP), **Eclipse SUMO** (simulação microscópica via TraCI) e **Machine Learning** (`scikit-learn`).

> Nota: esta branch (`main`) contém a versão apresentada para avaliação na cadeira de IA. A evolução posterior (correções, testes, treino com *early stopping* e dashboard em Docker) encontra-se na branch **`melhorias`**.

---

## Arquitetura e Funcionalidades

- **Semáforos Inteligentes P2P (`agents/signal_agent.py`)**
  - Cada aresta de entrada controlada por semáforo tem um `SignalAgent` próprio.
  - Os cruzamentos negociam prioridade entre si através de leilões estilo **FIPA** (`cfp` → `propose` → `reject-proposal`).
  - Coordenação com a direção oposta (`partner_jid`), buffer de segurança amarelo e prioridade máxima para **ambulâncias** (`emergency`).
- **Gestão de Disrupções com ML (`agents/disruption_agent.py`)**
  - Utiliza aprendizagem online com `SGDRegressor` (persistido em `traffic_brain.pkl`).
  - Recebe atualizações do ambiente e telemetria de volatilidade dos leilões para ajustar custos virtuais das vias e redirecionar veículos em caso de congestionamento elevado.
- **Agentes de Veículo (`agents/vehicle_agent.py`)**
  - `VehicleAgent` e `EmergencyVehicleAgent` com lógica de **Zona de Dilema** (amarelo próximo) e **GLOSA** (*Green Light Optimal Speed Advisory*).
- **Ambiente SUMO & Camada de Segurança (`environment/environment_agent.py`)**
  - Gere o ciclo de simulação via TraCI, cria/remove agentes de veículo dinamicamente, difunde perceções dos sensores e aplica uma *safety layer stateless* para evitar aberturas conflitantes.
  - Exporta métricas para CSV: `global_metrics.csv`, `completed_trips.csv`, `emergency_trips.csv` e `disruption_stats.csv`.
- **Auto-descoberta de Topologia (`sumo_utils.py`)**
  - Deteta automaticamente fronteiras da rede (`sources`, `sinks`), pares proibidos, parceiros e vizinhos de cada cruzamento sem *hardcoding*.
- **Geração Dinâmica de Tráfego (`traffic_generator.py`)**
  - Distribuição equilibrada por *Round-Robin* aleatório (`spawn_bag`), simulação de **horas de ponta** (`PEAK_FACTOR`, `PEAK_INTERVAL`, `PEAK_DURATION`) e injeção probabilística de ambulâncias (`EMERGENCY_PROB`).
- **Análise e Gráficos (`dados/`)**
  - Scripts de apoio (`velocidadeM.py`, `sustentabilidade.py`, `bigodes.py`) e CSVs/gráficos gerados das execuções de avaliação (velocidade média, duração das viagens e CO₂ acumulado).

---

## Estrutura do Projeto

```text
sumoAI/
├── agents/
│   ├── signal_agent.py        # Agentes de semáforo (leilões P2P e prioridade)
│   ├── vehicle_agent.py       # VehicleAgent e EmergencyVehicleAgent
│   └── disruption_agent.py    # Gestão de disrupções e modelo ML (SGDRegressor)
├── environment/
│   └── environment_agent.py   # Interface SUMO/TraCI, safety layer e logs CSV
├── sumo_files/                # Rede grid 4×4 e configuração do SUMO
├── dados/                     # Resultados CSV, gráficos e scripts de análise
├── config.py                  # Parâmetros da simulação, tráfego e cenários
├── main.py                    # Ponto de entrada (Cenários 1, 2 e 3)
├── sumo_utils.py              # Deteção automática de fronteiras e topologia
├── traffic_generator.py       # Gerador dinâmico de veículos e horas de ponta
├── generate_routes.py         # Utilitário de geração de rotas
├── run_traffic_agents.py      # Arranque auxiliar dos agentes de semáforo
├── debug_topology.py          # Script de diagnóstico da topologia
├── inspect_tls.py             # Inspeção de semáforos e vias controladas
├── traffic_brain.pkl          # Modelo ML guardado
└── requirements.txt           # Dependências Python
```

---

## Cenários de Simulação

Definidos pela variável `SCENARIO` em `config.py`:

| Cenário | Descrição |
|---|---|
| `1` | **Baseline**: semáforos fixos (lógica nativa do SUMO) |
| `2` | **Multi-Agente**: leilões P2P entre `SignalAgent`s |
| `3` | **Completo**: leilões P2P + `DisruptionAgent` (ML e redirecionamento) |

---

## Como Executar

### 1. Instalar dependências
```bash
python -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install numpy scikit-learn   # necessário para o DisruptionAgent (Cenário 3)
```

### 2. Arrancar o servidor XMPP local
O projeto utiliza **XMPP** (não é XAMPP/MySQL). O servidor `pyjabber` já vem incluído como dependência do `spade`.

Num primeiro terminal:
```bash
pyjabber --database_in_memory --host localhost --client_port 5222
```

### 3. Executar a simulação
Num segundo terminal:
```bash
python main.py
```

Para inspecionar os semáforos da rede:
```bash
python inspect_tls.py
```

---

## Autor

Desenvolvido por **Afonso Cruz** — [@AfonsoCruzzz](https://github.com/AfonsoCruzzz)

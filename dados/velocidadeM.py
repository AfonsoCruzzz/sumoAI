import pandas as pd
import seaborn as sns
import matplotlib.pyplot as plt

# 1. Carregar dados (assumindo que corres o script dentro da pasta 'dados')
# Se der erro de ficheiro não encontrado, verifica se estás na pasta certa no terminal
try:
    cols = ["Step", "Total_Cars", "Avg_Speed_m_s", "Total_Waiting_Time", "Total_CO2_mg", "Halting_Vehicles"]
    # Tenta ler assumindo que tem cabeçalho
    df_global2 = pd.read_csv('global_metrics5.csv')
    df_global3 = pd.read_csv('global_metrics11.csv')
except FileNotFoundError:
    print("ERRO: Não encontrei os ficheiros csv. Verifica se estás na pasta 'dados'.")
    exit()

# 2. Calcular a Média Móvel (Suavização) ANTES de cortar
# Isto evita que o gráfico fique muito "tremido"
df_global2['Speed_Smooth'] = df_global2['Avg_Speed_m_s'].rolling(window=10, min_periods=1).mean()
df_global3['Speed_Smooth'] = df_global3['Avg_Speed_m_s'].rolling(window=10, min_periods=1).mean()

# --- CORREÇÃO DO ERRO ---
# Descobrir qual é o tamanho mínimo entre os dois
min_len = min(len(df_global2), len(df_global3))

# Cortar ambos os dataframes para terem exatamente o mesmo tamanho
df2_cut = df_global2.iloc[:min_len].reset_index(drop=True)
df3_cut = df_global3.iloc[:min_len].reset_index(drop=True)

# 3. Configurar Gráfico
sns.set_theme(style="darkgrid")
plt.figure(figsize=(14, 7))

# 4. Plotar usando os dados CORTADOS (df2_cut e df3_cut)
plt.plot(df2_cut['Step'], df2_cut['Speed_Smooth'], label='Sem ML', color='grey', linestyle='--', linewidth=2)
plt.plot(df3_cut['Step'], df3_cut['Speed_Smooth'], label='Com ML (Otimizado)', color='green', linewidth=2.5)

# 5. Preencher a área de ganho (Agora já não dá erro porque têm o mesmo tamanho)
plt.fill_between(
    df3_cut['Step'], 
    df3_cut['Speed_Smooth'], 
    df2_cut['Speed_Smooth'], 
    where=(df3_cut['Speed_Smooth'] > df2_cut['Speed_Smooth']),
    interpolate=True, 
    color='green', 
    alpha=0.1, 
    label='Ganho de Performance'
)

# 6. Personalização
plt.title('Evolução da Velocidade Média da Rede (m/s)', fontsize=16, fontweight='bold')
plt.xlabel('Tempo de Simulação (Steps)', fontsize=12)
plt.ylabel('Velocidade Média (m/s)', fontsize=12)
plt.legend(loc='upper left')

plt.tight_layout()
plt.savefig('grafico_velocidade_global.png', dpi=300)
print("Gráfico 'grafico_velocidade_global.png' criado com sucesso!")
plt.show()
import pandas as pd
import matplotlib.pyplot as plt
import seaborn as sns

# Carregar dados (usando a mesma lógica de tratamento de erro do header)
cols = ["Step", "Total_Cars", "Avg_Speed_m_s", "Total_Waiting_Time", "Total_CO2_mg", "Halting_Vehicles"]
try:
    df2 = pd.read_csv('global_metrics5.csv', header=0, names=cols)
    df3 = pd.read_csv('global_metrics11.csv', header=0, names=cols)
except:
    df2 = pd.read_csv('global_metrics5.csv')
    df3 = pd.read_csv('global_metrics11.csv')

# Calcular CO2 Acumulado (Soma progressiva ao longo do tempo)
# Dividimos por 1.000.000 para ter valores em Kg ou g mais legíveis, em vez de mg
df2['CO2_Cumulative'] = df2['Total_CO2_mg'].cumsum() / 1_000_000
df3['CO2_Cumulative'] = df3['Total_CO2_mg'].cumsum() / 1_000_000

# Criar gráfico
plt.figure(figsize=(10, 6))
sns.set_theme(style="white")

plt.plot(df2['Step'], df2['CO2_Cumulative'], label='Sem ML', color='#e74c3c', linewidth=2)
plt.plot(df3['Step'], df3['CO2_Cumulative'], label='Com ML', color='#27ae60', linewidth=2)

plt.title('Pegada Ecológica Acumulada (CO2)', fontsize=16)
plt.xlabel('Steps', fontsize=12)
plt.ylabel('Emissões Acumuladas (kg)', fontsize=12)
plt.legend()
plt.grid(True, linestyle=':', alpha=0.6)

plt.tight_layout()
plt.savefig('grafico_co2_acumulado.png', dpi=300)
plt.show()

# Cálculo final de poupança
total_co2_2 = df2['CO2_Cumulative'].iloc[-1]
total_co2_3 = df3['CO2_Cumulative'].iloc[-1]
poupanca = ((total_co2_2 - total_co2_3) / total_co2_2) * 100
print(f"O sistema com ML reduziu as emissões em {poupanca:.2f}%")
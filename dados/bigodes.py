import pandas as pd
import seaborn as sns
import matplotlib.pyplot as plt

# 1. Carregar os dados
# Certifica-te que os ficheiros estão na pasta 'dados' ou ajusta o caminho
df2 = pd.read_csv('completed_trips5.csv') # Cenário Sem ML
df3 = pd.read_csv('completed_trips11.csv') # Cenário Com ML

# 2. Processar os dados
# Adicionar coluna para identificar o cenário
df2['Cenario'] = 'Sem ML (Cenário 2)'
df3['Cenario'] = 'Com ML (Cenário 3)'

# Filtrar apenas os últimos 200 registos de cada um (para ignorar o warmup)
df2_final = df2.tail(400)
df3_final = df3.tail(400)

# Juntar tudo num único DataFrame
df_all = pd.concat([df2_final, df3_final])

# 3. Configurar o estilo "Fixe"
sns.set_theme(style="whitegrid")
plt.figure(figsize=(12, 6))

# 4. Criar o Gráfico (Boxplot)
# x = Cenario, y = Duração, hue = Tipo de Veículo (para separar ambulâncias)
ax = sns.boxplot(
    data=df_all, 
    x='Cenario', 
    y='Duration_s', 
    hue='Type',
    palette={"car": "#3498db", "emergency": "#e74c3c"}, # Azul para carros, Vermelho para ambulância
    showfliers=False # Opcional: esconde outliers extremos para ficar mais limpo
)

# Adicionar também os pontos individuais (stripplot) para ver a densidade
sns.stripplot(
    data=df_all, 
    x='Cenario', 
    y='Duration_s', 
    hue='Type', 
    dodge=True, 
    alpha=0.4, 
    color='black',
    ax=ax,
    legend=False
)

# 5. Personalizar Textos
plt.title('Impacto do ML no Tempo de Viagem (Últimas 200 Viagens)', fontsize=16, fontweight='bold')
plt.ylabel('Duração da Viagem (segundos)', fontsize=12)
plt.xlabel('Cenário de Simulação', fontsize=12)
plt.legend(title='Tipo de Veículo', loc='upper right')

# Guardar e Mostrar
plt.tight_layout()
plt.savefig('grafico_duracao_viagens.png', dpi=300)
plt.show()

print("Média de Duração (Sem ML):", df2_final.groupby('Type')['Duration_s'].mean())
print("Média de Duração (Com ML):", df3_final.groupby('Type')['Duration_s'].mean())
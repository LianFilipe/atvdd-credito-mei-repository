# Passo a passo: rodar e testar a pipeline

Todos os comandos são executados no **Windows**, na **raiz do repositório**
(a pasta que contém `README.md`). Em cada passo há a saída esperada para conferir.

---

## Passo 0. Pré-requisitos (uma vez só)

| Ferramenta | Como conferir | Onde instalar |
|---|---|---|
| Python 3.10+ | `python --version` | https://www.python.org (marque **Add python.exe to PATH**) |
| Terraform 1.6+ | `terraform -version` | https://developer.hashicorp.com/terraform/install |
| Git | `git --version` | https://git-scm.com |

No console da Aiven, confira que o serviço **pg-1366b989** está como **Running**.

---

## Passo 1. Criar o `.env` (credenciais locais)

```cmd
copy .env.example .env
notepad .env
```

Preencha **só** estes dois campos e salve:

```
TF_VAR_aiven_api_token=<token gerado em Aiven > User > Tokens>
PGPASSWORD=<senha do avnadmin, em Aiven > pg-1366b989 > Overview>
```

O `.env` está no `.gitignore` e **nunca** vai para o GitHub. Confira com `git status`: ele não pode aparecer.

---

## Passo 2. Teste completo em um comando

```cmd
powershell -ExecutionPolicy Bypass -File scripts\testar_pipeline.ps1
```

Saída esperada (resumida):

```
==== [1/7] Verificando Python ====
  OK  Python 3.12.x

==== [2/7] Instalando dependencias (requirements.txt) ====
  OK  openpyxl, psycopg e python-dotenv instalados

==== [3/7] Lendo credenciais do arquivo .env (os valores nao sao exibidos) ====
  OK  Conexao com o banco configurada (host: pg-1366b989-ucsal-bigdata2.h.aivencloud.com)
  OK  Token da Aiven encontrado

==== [4/7] Dados brutos e tratamento ====
  !!  Modo rapido: usando os CSVs ja tratados (rode com -Completo para refazer o tratamento)
  OK  dim_regiao.csv : 5 registros
  OK  dim_uf.csv : 27 registros
  OK  fato_credito_mei_anual.csv : 162 registros

==== [5/7] Carga no PostgreSQL da Aiven (carregar_postgres.py) ====
dim_regiao=5; dim_uf=27; fato_credito_mei_anual=162; com_dado_bcb=162
  OK  Carga concluida (idempotente: rodar de novo nao duplica dados)

==== [6/7] Validacao no banco (sql\consultas_validacao.sql) ====
Conectado: defaultdb | tamanho do banco: 8 MB
Servidor:  PostgreSQL 18.x

[1] Contagem física de linhas nas tabelas.  (3 linhas)
  tabela                 | quantidade
  -----------------------+-----------
  dim_regiao             | 5
  dim_uf                 | 27
  fato_credito_mei_anual | 162

[2] Cobertura por ano: ...  (6 linhas)
  ano  | ufs_no_recorte | ufs_com_dado_bcb | ufs_sem_linha_bcb
  2020 | 27             | 27               | 0
  ...
[3] Indicadores para comparação regional.  (30 linhas)
  2020 | Nordeste     | 290712028.78   | 56524887  | 5.1431
  ...
  OK  Consultas de validacao executadas

==== [7/7] Infraestrutura como codigo (Terraform) ====
Success! The configuration is valid.
  OK  Configuracao Terraform valida
  (saída do terraform plan, ver Passo 4)

==== Pipeline testada com sucesso ====
```

Se alguma etapa mostrar **XX** em vermelho, o script para ali e a mensagem diz o que corrigir.

---

## Passo 3. (Opcional) Refazer o tratamento a partir das fontes oficiais

Baixa ~1 GB do Banco Central e a planilha do IBGE para `data\bruta\` e reprocessa:

```cmd
powershell -ExecutionPolicy Bypass -File scripts\testar_pipeline.ps1 -Completo
```

Na etapa 4 aparecem, além dos downloads:

```
{
  "dim_regiao": 5,
  "dim_uf": 27,
  "fato_credito_mei_anual": 162,
  "fato_com_dado_bcb": 162,
  "fato_sem_linha_bcb": 0,
  "fato_com_contagem_de_operacoes_indisponivel": 162
}
Linhas BCB por ano: {"2020": 814, "2021": 815, "2022": 861, "2023": 772, "2024": 725, "2025": 646}
```

Dica para a apresentação: baixe as fontes **antes** (o download é a parte lenta). Na hora,
o `-Completo` só reprocessa, porque o download pula arquivos que já existem.

---

## Passo 4. Terraform (infraestrutura como código)

O script já roda `init`, `validate` e `plan`. Para fazer o import manualmente:

```cmd
cd infra
set TF_VAR_aiven_api_token=SEU_TOKEN
terraform plan
```

| Resultado do `plan` | O que fazer |
|---|---|
| `Plan: 1 to import, 0 to add, 0 to change, 0 to destroy.` | Rode `terraform apply`, digite `yes`, e depois `terraform plan` de novo: deve dar **No changes** |
| `~ plan = "X" -> "developer-1"` (1 to change) | **Não aplique.** Troque o `default` de `plan` em `infra\variables.tf` para o valor `"X"` mostrado e rode o `plan` de novo |
| `403 ... ProjectServicePlanSpecsGet` | Falta permissão no projeto: peça ao dono do projeto Aiven para mudar seu papel para **Admin** |
| Qualquer `destroy` ou `replace` | **Pare.** Não aplique |

`terraform plan` só lê; nada é alterado na Aiven.

---

## Passo 5. Subir para o GitHub

```cmd
cd ..
git add .
git status
```

Confira que **não** aparecem `.env`, `terraform.tfstate` nem `data/bruta/`. Então:

```cmd
git commit -m "feat: scripts de tratamento, carga e validacao; README completo"
git push
```

---

## Roteiro sugerido para a apresentação ao vivo

1. Mostrar o README no GitHub (fluxo, fontes, modelagem com o diagrama).
2. Rodar `scripts\testar_pipeline.ps1` e comentar cada etapa numerada.
3. Abrir o DBeaver e rodar `SELECT * FROM vw_credito_mei_indicadores WHERE uf = 'BA';`.
4. Mostrar `infra\main.tf` e o resultado do `terraform plan`.
5. Mostrar o `.gitignore` e o `.env.example` (segurança: nenhum segredo no repositório).

---

## Passo 6. Dashboard (interface para a apresentação)

```cmd
python dashboard\server.py
```

O terminal mostra `Dashboard rodando em http://127.0.0.1:8050` e o navegador abre sozinho.
Deixe essa janela aberta enquanto usa o dashboard (`Ctrl+C` encerra).

1. Aba **Pipeline**: clique em **Executar** no passo **Indicadores sociais** (só na primeira vez; baixa a planilha do IBGE se ela não estiver em `data\bruta`). Deve terminar com `fato_indicadores_sociais_uf_anual=162; vw_credito_social=162` e o selo **Indicadores sociais** fica verde.
2. Clique em **▶ Executar todos os passos**: roda carregar → indicadores sociais → validar, com a saída aparecendo ao vivo.
3. Aba **Análise do crédito**: escolha o ano; os cartões, a “Leitura rápida” e os gráficos mudam.
4. Aba **Indicadores sociais**: escolha o indicador (eixo X) e a métrica (eixo Y). O quadro “Força da relação” mostra a correlação; marque “excluir o Nordeste” para ver se ela se mantém sem o efeito regional.

Se a página ficar em “Carregando dashboard...”, falta internet (React e Chart.js vêm de CDN).
Se aparecer “Não foi possível ler o banco”, confira o `PGPASSWORD` no `.env`.

---

## Passo 7. Leitura rápida por IA (opcional)

1. Crie uma chave gratuita do Groq em https://console.groq.com/keys (sem cartão).
2. No `.env`, preencha (sem aspas):
   ```
   AI_API_KEY=SUA_CHAVE_GROQ
   AI_BASE_URL=https://api.groq.com/openai/v1
   AI_MODEL=openai/gpt-oss-120b
   ```
   Para usar DeepSeek grátis via OpenRouter, troque por uma chave de https://openrouter.ai/keys e:
   ```
   AI_BASE_URL=https://openrouter.ai/api/v1
   AI_MODEL=deepseek/deepseek-v4-flash:free
   ```
3. No dashboard, o selo **IA** fica verde. Na aba **Análise do crédito**, clique em **Analisar com IA**.
   Em poucos segundos aparece “Leitura rápida (IA)”; **Ver leitura automática** volta ao texto padrão.

Se aparecer “IA indisponível: ...”, a mensagem diz o motivo (chave inválida, limite gratuito atingido,
modelo indisponível) e o dashboard continua com a leitura automática. Não precisa reiniciar o servidor
depois de editar o `.env`.

---

## Passo 8. Análise social (ODS 5 e 18)

1. No dashboard, aba **Pipeline**, clique em **Executar** no passo **Indicadores ODS 5 e 18**.
   Ele baixa sozinho os dados do IBGE (precisa de internet; leva alguns segundos). A saída mostra
   as variáveis encontradas, a conferência com a taxa publicada pelo IBGE e um resumo do Brasil por ano:
   ```
   Conferência: taxa de informalidade recalculada confere com a publicada pelo IBGE.
   Brasil 2024 (2024T4): informalidade total ...% | mulheres ...% | homens ...% | brancos ...% | pretos ou pardos ...%
   ...
   fato_trabalho_ods_uf_anual=162; vw_ods_credito=162
   ```
2. O selo **ODS 5 e 18** fica verde. Abra a aba **Análise social (ODS 5 e 18)** e escolha o ano.

Se der erro ao acessar o IBGE, rode no terminal para ver o que a API retornou:
```cmd
python scripts\preparar_indicadores_ods.py --diagnostico
```
e me mande a saída.

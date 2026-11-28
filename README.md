# Crédito MEI por UF — Big Data e Analytics

**Disciplina:** Big Data e Analytics
**Instituição:** UCSAL
**Integrantes:** Lian Santana, Tauan Gramacho e Vitor Senhorinho

**Objetivo do projeto:** analisar a evolução do crédito concedido a Microempreendedores Individuais (MEI) nas unidades federativas do Brasil entre 2020 e 2025, relacionando volume de crédito, inadimplência e população.

---

## Sumário

1. [Visão geral do fluxo](#1-visão-geral-do-fluxo)
2. [Dados utilizados](#2-dados-utilizados)
3. [Tratamento realizado](#3-tratamento-realizado)
4. [Modelagem](#4-modelagem)
5. [Infraestrutura](#5-infraestrutura)
6. [Segurança das informações](#6-segurança-das-informações)
7. [Execução](#7-execução)
8. [Estrutura do repositório](#8-estrutura-do-repositório)
9. [Dashboard](#9-dashboard)
10. [Análise social: ODS 5 e ODS 18](#10-análise-social-ods-5-e-ods-18)

---

## 1. Visão geral do fluxo

```
Dados públicos (BCB + IBGE)
        ↓
Download das fontes oficiais           → scripts/baixar_fontes.ps1
        ↓
Tratamento e agregação (ETL)           → scripts/preparar_base.py
        ↓
Modelagem dimensional (esquema estrela) → sql/schema.sql
        ↓
Carga no PostgreSQL na nuvem (Aiven)   → scripts/carregar_postgres.py
                                         (infra descrita em infra/ com Terraform)
        ↓
View analítica com indicadores         → vw_credito_mei_indicadores
        ↓
Validação da carga                     → sql/consultas_validacao.sql (scripts/validar_banco.py)
        ↓
Indicadores sociais (IBGE sexo/idade)  → scripts/preparar_indicadores_sociais.py
        ↓
Indicadores ODS 5 e 18 (PNAD Contínua) → scripts/preparar_indicadores_ods.py
        ↓
Dashboard (execução + análise)         → dashboard/
```

---

## 2. Dados utilizados

### Fonte dos dados

| Fonte | Conteúdo | Uso no projeto |
|---|---|---|
| **Banco Central do Brasil (BCB)** — [SCR.data, versão 2](https://dadosabertos.bcb.gov.br/pt_BR/dataset/scr_data) ([metodologia](https://www.bcb.gov.br/pda/desig/metodologia_versao2.pdf)) | Carteira de crédito do Sistema de Informações de Crédito, por UF, cliente, ocupação e modalidade | Carteira ativa, inadimplência, ativo problemático |
| **IBGE** — [Projeções da População, revisão 2024](https://www.ibge.gov.br/estatisticas/sociais/populacao/9109-projecao-da-populacao.html) ([planilha usada](https://ftp.ibge.gov.br/Projecao_da_Populacao/Projecao_da_Populacao_2024/projecoes_2024_tab1_idade_simples.xlsx)) | População projetada por idade simples, sexo e UF | Denominador dos indicadores (crédito por habitante) e indicadores sociais por sexo e faixa etária |

**Filtros aplicados no SCR.data:** `cliente = PF`, `cnae_ocupacao = MEI` e `submodalidade = Microcrédito`, apenas no arquivo de **dezembro** de cada ano (`https://www.bcb.gov.br/pda/desig/scrdata_{ANO}.zip`).

**Unidade dos valores:** reais (R$). A população é a soma das idades para `sexo = Ambos`, por UF e ano.

A identificação exata das fontes (URLs e hash SHA-256 de cada arquivo baixado) está registrada em [`data/tratada/metadata.json`](data/tratada/metadata.json).


### Recorte utilizado

- **Período:** 2020 a 2025 (6 anos)
- **Abrangência:** 27 unidades federativas
- **Granularidade final:** 1 registro por UF por ano
- **Data-base:** 31 de dezembro de cada ano (a carteira é um estoque: usa-se a fotografia de fim de ano, sem somar meses). A população do IBGE tem referência em 1º de julho; a diferença é assumida e documentada nos metadados.

### Características relevantes da base

- A base original do BCB é composta por microdados de grande volume; a versão final ocupa **cerca de 8 MB** no banco, muito abaixo do limite de 1 GB definido como premissa na AI 2.
- **Todos os 162 registros possuem dados do BCB** (nenhuma UF/ano sem informação).
- **O número de operações está indisponível em 100% dos registros.** No SCR.data, quantidades pequenas são publicadas com um código negativo de indisponibilidade (sigilo). Como em cada soma estadual há pelo menos uma linha com esse código, não é possível obter o total exato; o script não converte o código em quantidade nem o soma como número negativo. A coluna foi mantida, com uma flag explicando a ausência, para preservar a estrutura da fonte e deixar explícito que o dado falta na origem e não foi perdido no tratamento.
- Há forte concentração da carteira na Região Nordeste (cerca de 74% do total no período). O recorte é especificamente a submodalidade **Microcrédito**, modalidade historicamente concentrada no Nordeste por programas de microcrédito produtivo orientado de bancos públicos regionais.
- **Limites de interpretação:** a carteira é saldo em 31/12, não número de MEIs atendidos nem contratos novos no ano; o crédito por habitante usa a população total da UF, não o total de MEIs.

---

## 3. Tratamento realizado

O tratamento é feito em Python pelo script [`scripts/preparar_base.py`](scripts/preparar_base.py), que lê os arquivos baixados em `data/bruta/` e grava os CSVs finais em `data/tratada/`. Os arquivos brutos (cerca de 1 GB) **não são versionados**: são baixados por [`scripts/baixar_fontes.ps1`](scripts/baixar_fontes.ps1).

Etapas do script:

1. Abre cada `scrdata_{ANO}.zip` e lê **somente** o CSV de dezembro (`scrdata_{ANO}12.csv`), em streaming, sem descompactar o arquivo inteiro.
2. Confere se todas as colunas esperadas existem; se faltar alguma, a execução para com erro.
3. Filtra `cliente = PF`, ocupação `MEI` e submodalidade `Microcrédito` (comparação sem acento e sem diferenciar maiúsculas).
4. Converte valores monetários com vírgula decimal (`1.000,50`) para decimal exato (`1000.50`).
5. Converte contagens negativas ou vazias de operações em nulo e marca a flag de indisponibilidade.
6. Agrega por UF e ano, somando os valores monetários.
7. Lê a planilha do IBGE e soma as idades para `sexo = Ambos`, por UF e ano; valida que existem 27 × 6 combinações e nenhuma população não positiva.
8. Gera `dim_regiao.csv`, `dim_uf.csv`, `fato_credito_mei_anual.csv` e `metadata.json` (com hash SHA-256 das fontes, filtros, contagens e decisões).

### Principais problemas identificados

- Volume dos microdados incompatível com o limite de armazenamento do banco (1 GB).
- Valores monetários em formato texto na origem, exigindo conversão para tipo numérico exato.
- Ausência do número de operações na fonte.
- Necessidade de cruzar bases de órgãos diferentes (BCB e IBGE) por uma chave comum.

### Decisões e transformações

| Decisão | Transformação | Justificativa |
|---|---|---|
| **Agregação prévia** | Microdados resumidos para 1 linha por UF por ano | Reduz o volume a 162 registros (~8 MB) e atende à granularidade necessária para a análise |
| **Recorte temporal** | Apenas 2020–2025, arquivo de dezembro | Seis anos completos e comparáveis do SCR.data v2; usar um único mês por ano evita somar estoques mensais e reduz o volume processado |
| **Data-base anual** | Padronizada como 31/12 de cada ano | Representa a posição da carteira no fechamento do ano |
| **Chave por código IBGE** | UFs identificadas pelo código IBGE (ex.: 29 = BA) | Permite o cruzamento direto entre BCB e IBGE sem depender de nomes |
| **Tipagem monetária** | Valores convertidos para `numeric(20,2)` | Decimal exato, sem erros de arredondamento de ponto flutuante |
| **Tratamento de ausentes** | `numero_operacoes` mantido como nulo + flag `numero_operacoes_indisponivel` | Não inventar nem descartar dados; deixar a ausência explícita |
| **Filtro PF + MEI + Microcrédito** | Só linhas desse recorte são agregadas | Foca o objetivo do projeto (crédito ao MEI) e reduz drasticamente o volume |
| **Ausência de linha do BCB** | UF/ano sem dado ficaria com `tem_dado_bcb = false` e valores nulos | Ausência não é convertida em zero (no recorte atual, nenhuma UF/ano ficou sem dado) |
| **Validações no banco** | Restrições `CHECK` (ver seção 4) | Garantem a qualidade dos dados mesmo em cargas futuras |

### Versões da base

- **Versão original:** arquivos oficiais do BCB e do IBGE baixados para `data/bruta/` por `scripts/baixar_fontes.ps1` (não versionados pelo tamanho, ~1 GB). URLs e hashes em `data/tratada/metadata.json`.
- **Versão tratada:** `data/tratada/` (um CSV por tabela, idêntico ao conteúdo carregado no banco)

---

## 4. Modelagem

### Estratégia

Foi adotado um **modelo dimensional em esquema estrela** (na forma de floco de neve, pois a dimensão de UF se relaciona com a de região). A escolha se justifica porque:

- os dados são **analíticos** (medidas numéricas observadas ao longo do tempo e do território), o caso de uso típico do modelo dimensional;
- separar dimensões evita repetir nomes de estados e regiões em todas as linhas da fato;
- facilita agregações por região, UF e ano nas próximas fases do projeto.

Os indicadores derivados ficam em uma **view**, e não em colunas gravadas, para não duplicar dados e sempre refletir o conteúdo atual da tabela fato.

### Diagrama

```mermaid
erDiagram
    dim_regiao ||--o{ dim_uf : "contém"
    dim_uf ||--o{ fato_credito_mei_anual : "possui"

    dim_regiao {
        smallint id_regiao PK
        varchar nome "único"
    }
    dim_uf {
        smallint codigo_ibge PK
        char sigla "único"
        varchar nome
        smallint id_regiao FK
    }
    fato_credito_mei_anual {
        smallint codigo_uf PK,FK
        smallint ano PK
        date data_base
        boolean tem_dado_bcb
        bigint numero_operacoes
        boolean numero_operacoes_indisponivel
        numeric carteira_ativa
        numeric carteira_inadimplencia
        numeric ativo_problematico
        bigint populacao_ibge
    }
```

### Tabelas, campos e tipos

**`dim_regiao`** — 5 registros

| Campo | Tipo | Descrição |
|---|---|---|
| `id_regiao` | smallint (PK) | Identificador da região |
| `nome` | varchar(20), único | Nome da região |

**`dim_uf`** — 27 registros

| Campo | Tipo | Descrição |
|---|---|---|
| `codigo_ibge` | smallint (PK) | Código IBGE da UF |
| `sigla` | char(2), único | Sigla da UF |
| `nome` | varchar(40) | Nome da UF |
| `id_regiao` | smallint (FK → dim_regiao) | Região da UF |

**`fato_credito_mei_anual`** — 162 registros (27 UFs × 6 anos)

| Campo | Tipo | Descrição |
|---|---|---|
| `codigo_uf` | smallint (PK, FK → dim_uf) | UF do registro |
| `ano` | smallint (PK) | Ano de referência (2020–2025) |
| `data_base` | date | Data-base do dado (31/12 do ano) |
| `tem_dado_bcb` | boolean | Indica se havia dado do BCB para a UF/ano |
| `numero_operacoes` | bigint, aceita nulo | Quantidade de operações |
| `numero_operacoes_indisponivel` | boolean | Indica ausência da contagem na fonte |
| `carteira_ativa` | numeric(20,2) | Saldo da carteira de crédito ativa |
| `carteira_inadimplencia` | numeric(20,2) | Saldo em inadimplência |
| `ativo_problematico` | numeric(20,2) | Saldo de ativos problemáticos |
| `populacao_ibge` | bigint | População estimada da UF no ano |

**`vw_credito_mei_indicadores`** (view) — junta as três tabelas e calcula:

| Indicador | Fórmula |
|---|---|
| `credito_por_habitante` | `carteira_ativa / populacao_ibge` |
| `taxa_inadimplencia_percentual` | `100 × carteira_inadimplencia / carteira_ativa` |

`NULLIF` é usado nas divisões para evitar erro de divisão por zero.

### Relacionamentos

- `dim_uf.id_regiao` → `dim_regiao.id_regiao` (N:1)
- `fato_credito_mei_anual.codigo_uf` → `dim_uf.codigo_ibge` (N:1)

As chaves estrangeiras usam `ON DELETE RESTRICT` (impede apagar uma UF ou região que tenha dados associados) e `ON UPDATE CASCADE`.

### Regras de qualidade no banco

- **Chave primária composta** `(codigo_uf, ano)`: impede registro duplicado da mesma UF no mesmo ano.
- **Ano** restrito ao intervalo 2020–2025.
- **`data_base`** obrigatoriamente igual a 31/12 do ano.
- Se `numero_operacoes_indisponivel` for verdadeiro, `numero_operacoes` deve ser nulo.
- Valores monetários e contagens não podem ser negativos.
- População deve ser maior que zero (é usada como divisor).
- Índice em `ano` para acelerar consultas filtradas por período.

O script completo de criação está em [`sql/schema.sql`](sql/schema.sql).

### Extensão: indicadores sociais

Para relacionar o crédito com o perfil da população, o modelo ganhou mais uma tabela fato com o mesmo grão (UF × ano), definida em [`sql/schema_indicadores_sociais.sql`](sql/schema_indicadores_sociais.sql):

| Objeto | Conteúdo |
|---|---|
| `fato_indicadores_sociais_uf_anual` (162 registros) | Contagens da população por sexo (`populacao_mulheres`, `populacao_homens`) e faixa etária (`populacao_0_14`, `populacao_15_64`, `populacao_65_mais`, `populacao_60_mais`), com PK `(codigo_uf, ano)` e FK para `dim_uf` |
| `vw_credito_social` (view) | Junta a `vw_credito_mei_indicadores` com os indicadores: `pct_mulheres`, `pct_0_14`, `pct_60_mais`, `razao_dependencia` (dependentes por 100 pessoas de 15–64 anos) e `indice_envelhecimento` (pessoas 60+ por 100 de 0–14 anos) |

A fonte é a mesma planilha do IBGE já usada na tabela fato; o script confere que a população total é **idêntica** à de `fato_credito_mei_anual` em todas as 162 UF/ano. O SCR.data não informa o sexo do tomador de crédito, por isso os indicadores descrevem a **população da UF**, não os clientes.

### Quantidade de dados armazenados

| Objeto | Registros |
|---|---|
| `dim_regiao` | 5 |
| `dim_uf` | 27 |
| `fato_credito_mei_anual` | 162 |
| **Tamanho total do banco** | **~8 MB** |

---

## 5. Infraestrutura

### Serviços utilizados

| Item | Valor |
|---|---|
| Plataforma | **Aiven** (banco de dados gerenciado) |
| Serviço | PostgreSQL 18.7 |
| Projeto Aiven | `ucsal-bigdata2` |
| Nome do serviço | `pg-1366b989` |
| Provedor / região | DigitalOcean — Nova York (`do-nyc`) |
| Plano | Developer tier (1 nó, 1 CPU, 1 GB de RAM, 8 GB de armazenamento) |

### Infraestrutura como código (Terraform)

A infraestrutura está descrita na pasta [`infra/`](infra/):

| Arquivo | Conteúdo |
|---|---|
| `versions.tf` | Versão do Terraform e do provider `aiven/aiven` |
| `providers.tf` | Configuração do provider (token lido de variável de ambiente) |
| `variables.tf` | Projeto, serviço, região e plano |
| `main.tf` | Recurso `aiven_pg` que representa o banco |
| `outputs.tf` | Host, porta e usuário (sem a senha) |
| `terraform.tfvars.example` | Modelo de arquivo de variáveis, sem valores reais |

O serviço foi criado inicialmente pelo console da Aiven. Para que ele passasse a ser gerenciado como código **sem ser recriado e sem perda dos dados**, foi usado o bloco `import` do Terraform, que associa o recurso existente ao código. Após o import, `terraform plan` deve retornar **"No changes"**, comprovando que o código representa fielmente a infraestrutura real.

O recurso possui `prevent_destroy = true`, que impede a exclusão acidental do banco por um `terraform destroy`.

### Tecnologias empregadas

- PostgreSQL 18.7
- Terraform (provider `aiven/aiven` 4.x)
- Python 3 (`openpyxl` para a planilha do IBGE, `psycopg` para o PostgreSQL, `python-dotenv` para ler o `.env`)
- PowerShell (download das fontes e script de teste da pipeline)
- Dashboard: servidor em Python (biblioteca padrão) e interface em React 18 + Chart.js, carregados por CDN (sem etapa de build)
- Git / GitHub

---

## 6. Segurança das informações

Nenhuma credencial (senha do banco, token da API da Aiven) está versionada neste repositório. A estratégia adotada:

| Segredo | Onde fica | Como é usado |
|---|---|---|
| Token da API da Aiven | Variável de ambiente `TF_VAR_aiven_api_token` | Lido pelo Terraform em `providers.tf` |
| Senha do banco | Variável `PGPASSWORD` (ou `DATABASE_URL`) no arquivo `.env` local | Lida pelos scripts de carga e validação via `python-dotenv` |

Medidas complementares:

- **`.gitignore`** bloqueia `.env`, `*.tfvars` e `*.tfstate`. O arquivo de estado do Terraform (`terraform.tfstate`) **contém a senha do banco em texto puro** e por isso nunca é versionado.
- **Arquivos de exemplo** (`.env.example`, `terraform.tfvars.example`) mostram quais variáveis são necessárias, sem os valores reais.
- O token é marcado como `sensitive` no Terraform, para não aparecer nos logs.
- Os outputs do Terraform expõem apenas host, porta e usuário, nunca a senha.
- A conexão com o banco exige **SSL** (`sslmode=require`).
- **Rotação de credenciais:** tokens e senhas que circularam durante o desenvolvimento são revogados ou trocados no console da Aiven.
- Os scripts nunca imprimem a senha; o script de teste mostra apenas se as variáveis estão definidas.

---

## 7. Execução

### Ferramentas e dependências

- [Git](https://git-scm.com/)
- [Terraform](https://developer.hashicorp.com/terraform/install) 1.6 ou superior
- Cliente PostgreSQL (DBeaver, pgAdmin ou `psql`)
- Python 3.10 ou superior e as bibliotecas de [`requirements.txt`](requirements.txt)
- PowerShell (já vem no Windows)
- Conta na Aiven com acesso ao projeto `ucsal-bigdata2` e um token de API

### Configuração das credenciais

```bash
cp .env.example .env
# edite o .env e preencha TF_VAR_aiven_api_token e PGPASSWORD
```

Para carregar as variáveis no terminal:

```bash
# Linux / Mac
export $(grep -v '^#' .env | xargs)
```

```powershell
# Windows (PowerShell)
Get-Content .env | Where-Object { $_ -and $_ -notmatch '^#' } | ForEach-Object {
    $k, $v = $_ -split '=', 2; Set-Item -Path "env:$k" -Value $v
}
```

### Sequência de execução

**1. Infraestrutura**

```bash
cd infra
terraform init      # baixa o provider da Aiven
terraform plan      # deve indicar apenas o import do serviço existente
terraform apply     # associa o banco existente ao código
terraform plan      # deve retornar "No changes"
```

**2. Download das fontes** (opcional, ~1 GB; só necessário para refazer o tratamento)

```powershell
.\scripts\baixar_fontes.ps1
```

**3. Tratamento**

```powershell
python -m pip install -r requirements.txt
python scripts\preparar_base.py
```

**4. Carga no banco** (cria o schema de `sql/schema.sql`, se não existir, e insere os dados)

```powershell
python scripts\carregar_postgres.py
```

Saída esperada: `dim_regiao=5; dim_uf=27; fato_credito_mei_anual=162; com_dado_bcb=162`. A carga é idempotente (`IF NOT EXISTS` e `ON CONFLICT ... DO UPDATE`): pode ser executada várias vezes sem duplicar dados.

**5. Validação**

```powershell
python scripts\validar_banco.py
```

Executa as consultas de [`sql/consultas_validacao.sql`](sql/consultas_validacao.sql): contagens por tabela, cobertura por ano, indicadores por região e contagens indisponíveis.

**6. Indicadores sociais** (opcional, alimenta a aba de correlação do dashboard)

```powershell
python scripts\preparar_indicadores_sociais.py
```

Saída esperada: `fato_indicadores_sociais_uf_anual=162; vw_credito_social=162`.

### Teste completo em um comando

Guia detalhado, com a saída esperada de cada etapa: [`docs/PASSO_A_PASSO.md`](docs/PASSO_A_PASSO.md).

```powershell
powershell -ExecutionPolicy Bypass -File scripts\testar_pipeline.ps1            # usa os CSVs já tratados
powershell -ExecutionPolicy Bypass -File scripts\testar_pipeline.ps1 -Completo  # baixa as fontes e refaz tudo
```

O script verifica o Python, instala as dependências, lê o `.env`, executa tratamento (no modo `-Completo`), carga, validação e `terraform validate`/`plan` (somente leitura), mostrando cada etapa numerada.


## 8. Estrutura do repositório

```
.
├── README.md                 Documentação do projeto
├── .gitignore                Arquivos que não devem ser versionados (segredos, state)
├── .env.example              Modelo das variáveis de ambiente
├── .env (NÃO SOBE PARA O REPOSITORIO POR QUESTÕES DE SEGURANÇA)
├── data/
│   ├── bruta/                Fontes oficiais baixadas (não versionado, ~1 GB)
│   └── tratada/              Base tratada (um CSV por tabela) e metadata.json
├── dashboard/
│   ├── server.py             Servidor local (executa os passos e entrega os dados)
│   └── static/               Interface React (index.html + app.jsx)
├── docs/
│   └── PASSO_A_PASSO.md      Guia para rodar e testar a pipeline
├── requirements.txt          Dependências Python
├── scripts/
│   ├── baixar_fontes.ps1     Download das fontes do BCB e do IBGE
│   ├── preparar_base.py      Tratamento: filtros, conversões e agregação
│   ├── carregar_postgres.py  Criação do schema e carga idempotente
│   ├── preparar_indicadores_sociais.py  Indicadores por sexo e idade (IBGE)
│   ├── preparar_indicadores_ods.py      Informalidade por sexo e cor ou raça (PNAD Contínua)
│   ├── validar_banco.py      Executa as consultas de validação
│   └── testar_pipeline.ps1   Teste ponta a ponta da pipeline
├── sql/
│   ├── schema.sql            Criação de tabelas, chaves, índice e view
│   ├── schema_indicadores_sociais.sql  Tabela e view de indicadores sociais
│   ├── schema_ods.sql        Tabela e view de mercado de trabalho (ODS 5 e 18)
│   └── consultas_validacao.sql  Consultas de conferência da carga
└── infra/                    Terraform da infraestrutura na Aiven
    ├── versions.tf
    ├── providers.tf
    ├── variables.tf
    ├── main.tf
    ├── outputs.tf
    ├── .terraform.lock.hcl   Versão fixada do provider
    └── terraform.tfvars.example
```

---

## 9. Dashboard

Interface local para executar a pipeline e analisar os resultados.

```powershell
python dashboard\server.py
```

O navegador abre em `http://127.0.0.1:8050` (é preciso internet para carregar React e Chart.js por CDN). O servidor escuta apenas na própria máquina, lê as credenciais do `.env` e só executa os comandos fixos da pipeline.

| Aba | Conteúdo |
|---|---|
| **Pipeline** | Um botão por passo (baixar, tratar, carregar, indicadores sociais, validar, Terraform), botão **Executar todos** e a saída dos scripts em tempo real |
| **Análise do crédito** | Indicadores do ano, leitura rápida dos resultados (automática ou por IA), evolução nacional, carteira × população por região, crédito por habitante e inadimplência por região, ranking das UFs |
| **Análise social (ODS 5 e 18)** | Microcrédito × informalidade (dispersão e microcrédito por trabalhador informal); ODS 5: informalidade e desocupação de mulheres × homens por região e no tempo; ODS 18: pretos ou pardos × brancos; correlações entre desigualdade e microcrédito por UF |
| **Indicadores sociais** | Dispersão entre um indicador social (% mulheres, % idosos, % jovens, dependência, envelhecimento) e o crédito ou a inadimplência, com correlação de Pearson e Spearman, matriz de correlação e perfil por região |

### Leitura rápida por IA (opcional)

Na aba **Análise do crédito**, o botão **Analisar com IA** envia um **resumo agregado** do ano escolhido (série nacional, regiões, UFs extremas e correlações sociais; nenhum dado pessoal) para um modelo de linguagem, que devolve a leitura em tópicos. O botão **Ver leitura automática** volta para o texto calculado por regras fixas, que também é usado sempre que a IA não estiver configurada ou falhar.

- A chamada é feita pelo `server.py` (a chave nunca vai para o navegador) a qualquer API compatível com o formato OpenAI (`/chat/completions`).
- Configuração no `.env`: `AI_API_KEY`, `AI_BASE_URL` e `AI_MODEL`. Padrão: **Groq** com `openai/gpt-oss-120b` (plano gratuito). Alternativa: **OpenRouter** com `deepseek/deepseek-v4-flash:free`.
- O prompt instrui o modelo a usar só os números enviados e a lembrar que correlação não é causalidade; mesmo assim, o texto deve ser conferido com os gráficos.

---

## 10. Análise social: ODS 5 e ODS 18

Relaciona o microcrédito MEI com a **informalidade** no mercado de trabalho, aberta por **sexo** (ODS 5, igualdade de gênero) e por **cor ou raça** (ODS 18, igualdade étnico-racial, objetivo voluntário adotado pelo Brasil).

### Fonte

IBGE, **PNAD Contínua trimestral**, via API pública do SIDRA, por UF, no **4º trimestre** de 2020 a 2025 (mesma data-base de 31/12 da carteira de crédito):

| Tabela SIDRA | Conteúdo | Uso |
|---|---|---|
| [4093](https://sidra.ibge.gov.br/tabela/4093) | Força de trabalho, ocupados, desocupados e informais, por sexo | ODS 5 |
| [6402](https://sidra.ibge.gov.br/tabela/6402) | As mesmas contagens, por cor ou raça | ODS 18 |
| [6403](https://sidra.ibge.gov.br/tabela/6403) | População por cor ou raça | % de pretos e pardos na população |

O script `scripts/preparar_indicadores_ods.py` encontra as variáveis e categorias pelo nome nos metadados da API (`--diagnostico` mostra o que foi encontrado), soma **pretos + pardos** a partir das contagens, **recalcula as taxas** e confere a taxa de informalidade total com a publicada pelo IBGE em cada UF. Resultado em `data/tratada/indicadores_ods_uf_ano.csv` e no banco:

| Objeto | Conteúdo |
|---|---|
| `fato_trabalho_ods_uf_anual` (162 registros) | Contagens em mil pessoas (força de trabalho, ocupados, desocupados, informais) para total, homens, mulheres, brancos e pretos ou pardos, e população total e preta ou parda |
| `vw_ods_credito` (view) | Junta o crédito por UF/ano com as taxas de informalidade e desocupação de cada grupo, `pct_mulheres_entre_informais`, `pct_preta_parda_entre_informais`, `pct_preta_parda_populacao` e `credito_por_informal` (carteira ÷ trabalhadores informais) |

### Por que informalidade

Para o IBGE, são informais os empregados sem carteira, os trabalhadores domésticos sem carteira, os empregadores e trabalhadores por conta própria **sem CNPJ** e os trabalhadores familiares auxiliares. O trabalhador por conta própria sem CNPJ é o público potencial do MEI e do microcrédito; a taxa de informalidade de um grupo é a **chance** de uma pessoa ocupada desse grupo estar nessa situação.

### Limites

- Não há dado público do sexo ou da cor ou raça de quem tomou o microcrédito. As correlações comparam **27 estados** e não permitem concluir que mulheres ou pessoas negras acessam mais ou menos crédito (falácia ecológica).
- A PNAD Contínua é amostral; grupos pequenos em UFs pequenas têm maior margem de erro.


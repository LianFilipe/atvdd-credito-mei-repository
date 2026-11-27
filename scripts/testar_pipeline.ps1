# =====================================================================
# Teste ponta a ponta da pipeline
#
# Uso (na raiz do repositorio):
#   powershell -ExecutionPolicy Bypass -File scripts\testar_pipeline.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\testar_pipeline.ps1 -Completo
#
# Sem -Completo: usa os CSVs ja tratados em data\tratada (rapido).
# Com  -Completo: baixa as fontes oficiais (~1 GB) e refaz o tratamento.
# =====================================================================
param(
    [switch]$Completo,
    [switch]$SemTerraform
)

$ErrorActionPreference = 'Stop'
$Raiz = Resolve-Path (Join-Path $PSScriptRoot '..')
Set-Location $Raiz
$Total = 7

function Etapa($n, $texto) {
    Write-Host ""
    Write-Host "==== [$n/$Total] $texto ====" -ForegroundColor Cyan
}
function Ok($texto)    { Write-Host "  OK  $texto" -ForegroundColor Green }
function Aviso($texto) { Write-Host "  !!  $texto" -ForegroundColor Yellow }
function Falha($texto) {
    Write-Host "  XX  $texto" -ForegroundColor Red
    exit 1
}
function Rodar($comando, $argumentos) {
    & $comando @argumentos
    if ($LASTEXITCODE -ne 0) { Falha "Comando falhou: $comando $($argumentos -join ' ')" }
}

# ---------------------------------------------------------------------
Etapa 1 "Verificando Python"
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { Falha "Python nao encontrado. Instale em https://www.python.org (marque 'Add to PATH')." }
Ok (& python --version)

# ---------------------------------------------------------------------
Etapa 2 "Instalando dependencias (requirements.txt)"
Rodar python @('-m', 'pip', 'install', '-q', '-r', 'requirements.txt')
Ok "openpyxl, psycopg e python-dotenv instalados"

# ---------------------------------------------------------------------
Etapa 3 "Lendo credenciais do arquivo .env (os valores nao sao exibidos)"
if (-not (Test-Path '.env')) { Falha "Arquivo .env nao existe. Copie .env.example para .env e preencha." }
foreach ($linha in Get-Content '.env') {
    if ($linha -match '^\s*#' -or $linha -notmatch '=') { continue }
    $chave, $valor = $linha -split '=', 2
    $chave = $chave.Trim(); $valor = $valor.Trim()
    if ($valor) { Set-Item -Path "env:$chave" -Value $valor }
}
if (-not $env:DATABASE_URL -and -not ($env:PGHOST -and $env:PGPASSWORD)) {
    Falha "Preencha PGPASSWORD (ou DATABASE_URL) no .env."
}
Ok "Conexao com o banco configurada (host: $env:PGHOST)"
if ($env:TF_VAR_aiven_api_token) { Ok "Token da Aiven encontrado" } else { Aviso "TF_VAR_aiven_api_token vazio: a etapa do Terraform sera pulada" }

# ---------------------------------------------------------------------
Etapa 4 "Dados brutos e tratamento"
if ($Completo) {
    Write-Host "  Baixando fontes oficiais (BCB + IBGE). Pode demorar varios minutos..."
    & (Join-Path $PSScriptRoot 'baixar_fontes.ps1')
    Write-Host "  Executando o tratamento (preparar_base.py)..."
    Rodar python @('scripts\preparar_base.py')
    Ok "Base tratada gerada a partir das fontes oficiais"
} else {
    Aviso "Modo rapido: usando os CSVs ja tratados (rode com -Completo para refazer o tratamento)"
}
foreach ($arquivo in 'dim_regiao.csv', 'dim_uf.csv', 'fato_credito_mei_anual.csv') {
    $caminho = Join-Path 'data\tratada' $arquivo
    if (-not (Test-Path $caminho)) { Falha "Arquivo ausente: $caminho" }
    $linhas = (Get-Content $caminho | Measure-Object -Line).Lines - 1
    Ok "$arquivo : $linhas registros"
}

# ---------------------------------------------------------------------
Etapa 5 "Carga no PostgreSQL da Aiven (carregar_postgres.py)"
Rodar python @('scripts\carregar_postgres.py')
Ok "Carga concluida (idempotente: rodar de novo nao duplica dados)"

# ---------------------------------------------------------------------
Etapa 6 "Validacao no banco (sql\consultas_validacao.sql)"
Rodar python @('scripts\validar_banco.py')
Ok "Consultas de validacao executadas"

# ---------------------------------------------------------------------
Etapa 7 "Infraestrutura como codigo (Terraform)"
$tf = Get-Command terraform -ErrorAction SilentlyContinue
if ($SemTerraform) {
    Aviso "Pulado (-SemTerraform)"
} elseif (-not $tf) {
    Aviso "Terraform nao instalado: etapa pulada"
} else {
    Push-Location infra
    try {
        Rodar terraform @('init', '-input=false', '-no-color')
        Rodar terraform @('validate', '-no-color')
        Ok "Configuracao Terraform valida"
        if ($env:TF_VAR_aiven_api_token) {
            # plan apenas LE a Aiven; nada e criado, alterado ou apagado
            & terraform plan -input=false -no-color
            if ($LASTEXITCODE -ne 0) { Aviso "terraform plan retornou erro (veja a mensagem acima)" }
            else { Ok "terraform plan executado (somente leitura)" }
        }
    } finally {
        Pop-Location
    }
}

Write-Host ""
Write-Host "==== Pipeline testada com sucesso ====" -ForegroundColor Green

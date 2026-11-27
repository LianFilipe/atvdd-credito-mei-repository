param(
    [string]$Destino = (Join-Path $PSScriptRoot '..\data\bruta')
)

$ErrorActionPreference = 'Stop'
$Destino = [System.IO.Path]::GetFullPath($Destino)
New-Item -ItemType Directory -Force -Path $Destino | Out-Null

function Save-SourceFile {
    param(
        [string]$Url,
        [string]$Path
    )

    if (Test-Path -LiteralPath $Path) {
        $existing = Get-Item -LiteralPath $Path
        if ($existing.Length -gt 0) {
            Write-Output "Já existe: $($existing.Name)"
            return
        }
    }

    $partialPath = "$Path.download"
    Invoke-WebRequest -Uri $Url -OutFile $partialPath -TimeoutSec 600
    Move-Item -LiteralPath $partialPath -Destination $Path -Force
    $downloaded = Get-Item -LiteralPath $Path
    Write-Output "Baixado: $($downloaded.Name) ($($downloaded.Length) bytes)"
}

foreach ($year in 2020..2025) {
    $file = "scrdata_$year.zip"
    $url = "https://www.bcb.gov.br/pda/desig/$file"
    Save-SourceFile -Url $url -Path (Join-Path $Destino $file)
}

$populationFile = 'projecoes_2024_tab1_idade_simples.xlsx'
$populationUrl = "https://ftp.ibge.gov.br/Projecao_da_Populacao/Projecao_da_Populacao_2024/$populationFile"
Save-SourceFile -Url $populationUrl -Path (Join-Path $Destino $populationFile)

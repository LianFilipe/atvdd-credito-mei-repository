from __future__ import annotations

import argparse
import csv
import hashlib
import json
import unicodedata
import zipfile
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from openpyxl import load_workbook


YEARS = range(2020, 2026)
PROJECT_ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = PROJECT_ROOT / "data" / "bruta"
OUTPUT_DIR = PROJECT_ROOT / "data" / "tratada"
POPULATION_FILE = "projecoes_2024_tab1_idade_simples.xlsx"

REGIONS = [
    (1, "Norte"),
    (2, "Nordeste"),
    (3, "Centro-Oeste"),
    (4, "Sudeste"),
    (5, "Sul"),
]

UFS = [
    (11, "RO", "Rondônia", 1),
    (12, "AC", "Acre", 1),
    (13, "AM", "Amazonas", 1),
    (14, "RR", "Roraima", 1),
    (15, "PA", "Pará", 1),
    (16, "AP", "Amapá", 1),
    (17, "TO", "Tocantins", 1),
    (21, "MA", "Maranhão", 2),
    (22, "PI", "Piauí", 2),
    (23, "CE", "Ceará", 2),
    (24, "RN", "Rio Grande do Norte", 2),
    (25, "PB", "Paraíba", 2),
    (26, "PE", "Pernambuco", 2),
    (27, "AL", "Alagoas", 2),
    (28, "SE", "Sergipe", 2),
    (29, "BA", "Bahia", 2),
    (31, "MG", "Minas Gerais", 4),
    (32, "ES", "Espírito Santo", 4),
    (33, "RJ", "Rio de Janeiro", 4),
    (35, "SP", "São Paulo", 4),
    (41, "PR", "Paraná", 5),
    (42, "SC", "Santa Catarina", 5),
    (43, "RS", "Rio Grande do Sul", 5),
    (50, "MS", "Mato Grosso do Sul", 3),
    (51, "MT", "Mato Grosso", 3),
    (52, "GO", "Goiás", 3),
    (53, "DF", "Distrito Federal", 3),
]

UF_BY_SIGLA = {sigla: (codigo, nome, id_regiao) for codigo, sigla, nome, id_regiao in UFS}
UF_BY_CODE = {codigo: (sigla, nome, id_regiao) for codigo, sigla, nome, id_regiao in UFS}
REGION_NAME = dict(REGIONS)
BCB_FIELDS = {
    "numero_operacoes": "numero_de_operacoes",
    "carteira_ativa": "carteira_ativa",
    "carteira_inadimplencia": "carteira_inadimplencia",
    "ativo_problematico": "ativo_problematico",
}


def normalize(value: str | None) -> str:
    text = unicodedata.normalize("NFKD", value or "")
    return "".join(character for character in text if not unicodedata.combining(character)).strip().casefold()


def parse_decimal(value: str | None) -> Decimal | None:
    text = (value or "").strip()
    if not text:
        return None
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def parse_operation_count(value: str | None) -> int | None:
    text = (value or "").strip()
    if not text or text.startswith("-") or not text.isdigit():
        return None
    return int(text)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_population(path: Path) -> dict[tuple[int, int], int]:
    workbook = load_workbook(path, read_only=True, data_only=True)
    sheet = workbook.active
    population: dict[tuple[int, int], int] = defaultdict(int)

    # O arquivo tem uma linha por idade, sexo e UF; somamos as idades para "Ambos".
    for row in sheet.iter_rows(min_row=7, values_only=True):
        if len(row) < 31 or row[1] != "Ambos":
            continue
        try:
            code = int(row[2])
        except (TypeError, ValueError):
            continue
        if code not in UF_BY_CODE:
            continue
        for year in YEARS:
            value = row[5 + year - 2000]
            if value is not None:
                population[(code, year)] += int(value)

    workbook.close()
    expected = len(UFS) * len(YEARS)
    if len(population) != expected:
        raise ValueError(f"A fonte do IBGE gerou {len(population)} combinações UF/ano; esperadas: {expected}.")
    if any(value <= 0 for value in population.values()):
        raise ValueError("A fonte do IBGE contém população vazia ou não positiva.")
    return dict(population)


def aggregate_bcb(path: Path, year: int) -> tuple[dict[tuple[str, int], dict[str, Any]], int]:
    expected_name = f"scrdata_{year}12.csv".casefold()
    with zipfile.ZipFile(path) as archive:
        matches = [name for name in archive.namelist() if Path(name).name.casefold() == expected_name]
        if len(matches) != 1:
            raise ValueError(f"Esperado um arquivo {expected_name} em {path.name}; encontrados: {len(matches)}.")

        aggregate: dict[tuple[str, int], dict[str, Any]] = {}
        source_row_count = 0
        with archive.open(matches[0]) as binary_stream:
            import io

            text_stream = io.TextIOWrapper(binary_stream, encoding="utf-8-sig", newline="")
            reader = csv.DictReader(text_stream, delimiter=";")
            required_columns = {
                "data_base", "uf", "cliente", "cnae_ocupacao", "submodalidade",
                "numero_de_operacoes", "carteira_ativa", "carteira_inadimplencia", "ativo_problematico",
            }
            missing = required_columns - set(reader.fieldnames or [])
            if missing:
                raise ValueError(f"Colunas ausentes em {matches[0]}: {', '.join(sorted(missing))}.")

            for row in reader:
                if row["cliente"].strip() != "PF":
                    continue
                if normalize(row["cnae_ocupacao"]) != "mei":
                    continue
                if normalize(row["submodalidade"]) != "microcredito":
                    continue
                sigla = row["uf"].strip().upper()
                if sigla not in UF_BY_SIGLA:
                    continue
                if not row["data_base"].startswith(f"{year}-12-"):
                    continue

                key = (sigla, year)
                target = aggregate.setdefault(
                    key,
                    {
                        "source_rows": 0,
                        "numero_operacoes_total": 0,
                        "numero_operacoes_indisponivel": False,
                        "carteira_ativa_total": Decimal("0"),
                        "carteira_ativa_incompleta": False,
                        "carteira_inadimplencia_total": Decimal("0"),
                        "carteira_inadimplencia_incompleta": False,
                        "ativo_problematico_total": Decimal("0"),
                        "ativo_problematico_incompleta": False,
                    },
                )
                target["source_rows"] += 1
                source_row_count += 1

                operation_count = parse_operation_count(row["numero_de_operacoes"])
                if operation_count is None:
                    target["numero_operacoes_indisponivel"] = True
                else:
                    target["numero_operacoes_total"] += operation_count

                for output_name, source_name in (
                    ("carteira_ativa", "carteira_ativa"),
                    ("carteira_inadimplencia", "carteira_inadimplencia"),
                    ("ativo_problematico", "ativo_problematico"),
                ):
                    value = parse_decimal(row[source_name])
                    if value is None:
                        target[f"{output_name}_incompleta"] = True
                    else:
                        target[f"{output_name}_total"] += value

    if source_row_count == 0:
        raise ValueError(f"Nenhuma linha PF/MEI/Microcrédito encontrada para {year}.")
    return aggregate, source_row_count


def format_decimal(value: Decimal | None) -> str:
    if value is None:
        return ""
    return format(value.quantize(Decimal("0.01")), "f")


def write_csv(path: Path, headers: list[str], rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=headers, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Gera tabelas tratadas para a atividade 3.")
    parser.add_argument("--brutos", type=Path, default=RAW_DIR, help="Pasta com os ZIPs do BCB e a planilha do IBGE.")
    parser.add_argument("--saida", type=Path, default=OUTPUT_DIR, help="Pasta em que os CSVs tratados serão gravados.")
    args = parser.parse_args()

    raw_dir = args.brutos.resolve()
    output_dir = args.saida.resolve()
    population_path = raw_dir / POPULATION_FILE
    missing_sources = [str(raw_dir / f"scrdata_{year}.zip") for year in YEARS if not (raw_dir / f"scrdata_{year}.zip").is_file()]
    if not population_path.is_file():
        missing_sources.append(str(population_path))
    if missing_sources:
        raise SystemExit(
            "Fontes ausentes. Execute scripts/baixar_fontes.ps1 ou informe os arquivos em --brutos:\n"
            + "\n".join(missing_sources)
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    population = load_population(population_path)
    bcb_aggregates: dict[tuple[str, int], dict[str, Any]] = {}
    source_rows_by_year: dict[str, int] = {}
    bcb_hashes: dict[str, str] = {}

    for year in YEARS:
        archive_path = raw_dir / f"scrdata_{year}.zip"
        year_aggregate, source_row_count = aggregate_bcb(archive_path, year)
        bcb_aggregates.update(year_aggregate)
        source_rows_by_year[str(year)] = source_row_count
        bcb_hashes[archive_path.name] = sha256(archive_path)

    region_rows = [{"id_regiao": key, "nome": name} for key, name in REGIONS]
    uf_rows = [
        {
            "codigo_ibge": code,
            "sigla": sigla,
            "nome": name,
            "id_regiao": region_id,
            "regiao": REGION_NAME[region_id],
        }
        for code, sigla, name, region_id in UFS
    ]

    fact_rows: list[dict[str, Any]] = []
    for year in YEARS:
        for code, sigla, _name, _region_id in UFS:
            source = bcb_aggregates.get((sigla, year))
            if source is None:
                fact_rows.append(
                    {
                        "codigo_uf": code,
                        "ano": year,
                        "data_base": f"{year}-12-31",
                        "tem_dado_bcb": "false",
                        "numero_operacoes": "",
                        "numero_operacoes_indisponivel": "false",
                        "carteira_ativa": "",
                        "carteira_inadimplencia": "",
                        "ativo_problematico": "",
                        "populacao_ibge": population[(code, year)],
                    }
                )
                continue

            fact_rows.append(
                {
                    "codigo_uf": code,
                    "ano": year,
                    "data_base": f"{year}-12-31",
                    "tem_dado_bcb": "true",
                    "numero_operacoes": "" if source["numero_operacoes_indisponivel"] else source["numero_operacoes_total"],
                    "numero_operacoes_indisponivel": str(source["numero_operacoes_indisponivel"]).lower(),
                    "carteira_ativa": "" if source["carteira_ativa_incompleta"] else format_decimal(source["carteira_ativa_total"]),
                    "carteira_inadimplencia": "" if source["carteira_inadimplencia_incompleta"] else format_decimal(source["carteira_inadimplencia_total"]),
                    "ativo_problematico": "" if source["ativo_problematico_incompleta"] else format_decimal(source["ativo_problematico_total"]),
                    "populacao_ibge": population[(code, year)],
                }
            )

    write_csv(output_dir / "dim_regiao.csv", ["id_regiao", "nome"], region_rows)
    write_csv(output_dir / "dim_uf.csv", ["codigo_ibge", "sigla", "nome", "id_regiao", "regiao"], uf_rows)
    write_csv(
        output_dir / "fato_credito_mei_anual.csv",
        [
            "codigo_uf", "ano", "data_base", "tem_dado_bcb", "numero_operacoes",
            "numero_operacoes_indisponivel", "carteira_ativa", "carteira_inadimplencia",
            "ativo_problematico", "populacao_ibge",
        ],
        fact_rows,
    )

    bcb_records = [row for row in fact_rows if row["tem_dado_bcb"] == "true"]
    metadata = {
        "data_referencia_da_extracao": date.today().isoformat(),
        "periodo": [min(YEARS), max(YEARS)],
        "granularidade": "uma linha por UF e ano; crédito referente a 31 de dezembro",
        "recorte_bcb": {
            "cliente": "PF",
            "natureza_ocupacao": "MEI",
            "submodalidade": "Microcrédito",
            "filtro_temporal": "arquivo de dezembro de cada ano, 2020-2025",
            "linhas_fonte_agregadas_por_uf_ano": source_rows_by_year,
            "linhas_uf_ano_com_dado_bcb": len(bcb_records),
        },
        "quantidades_preparadas": {
            "dim_regiao": len(region_rows),
            "dim_uf": len(uf_rows),
            "fato_credito_mei_anual": len(fact_rows),
            "fato_com_dado_bcb": len(bcb_records),
            "fato_sem_linha_bcb": len(fact_rows) - len(bcb_records),
            "fato_com_contagem_de_operacoes_indisponivel": sum(row["numero_operacoes_indisponivel"] == "true" for row in fact_rows),
        },
        "fontes": {
            "bcb_scr_data_v2": {
                "url_base": "https://www.bcb.gov.br/pda/desig/scrdata_{ANO}.zip",
                "sha256_dos_arquivos": bcb_hashes,
            },
            "ibge_projecoes_revisao_2024": {
                "url": "https://ftp.ibge.gov.br/Projecao_da_Populacao/Projecao_da_Populacao_2024/projecoes_2024_tab1_idade_simples.xlsx",
                "sha256": sha256(population_path),
                "tratamento": "soma das idades para sexo Ambos por UF e ano",
            },
        },
        "decisoes": [
            "Valores financeiros do BCB com vírgula decimal convertidos para NUMERIC com ponto decimal.",
            "Contagens de operações negativas ou vazias convertidas para NULL e sinalizadas.",
            "Ausência de linha do BCB mantida como dado indisponível; não convertida para zero.",
            "Indicadores por habitante e percentual de inadimplência calculados na view SQL.",
        ],
        "limites_de_interpretacao": [
            "A carteira representa saldo em 31 de dezembro, não número de clientes nem contratos novos no ano.",
            "Credito por habitante usa a população total da UF, não o total de MEIs.",
        ],
    }
    (output_dir / "metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(json.dumps(metadata["quantidades_preparadas"], ensure_ascii=False, indent=2))
    print("Linhas BCB por ano:", json.dumps(source_rows_by_year, ensure_ascii=False))
    print("Saída:", output_dir)


if __name__ == "__main__":
    main()

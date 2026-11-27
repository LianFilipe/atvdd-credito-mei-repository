"""Gera e carrega indicadores demográficos por UF e ano (sexo e faixas etárias).

Fonte: a mesma planilha do IBGE usada em preparar_base.py
(Projeções da População, revisão 2024, por idade simples e sexo).

Uso:
    python scripts/preparar_indicadores_sociais.py            # gera o CSV e carrega no banco
    python scripts/preparar_indicadores_sociais.py --sem-carga # só gera o CSV

Se a planilha não estiver em data/bruta/, ela é baixada (poucos MB).
Se não houver internet mas o CSV já existir em data/tratada/, ele é carregado mesmo assim.
"""
from __future__ import annotations

import argparse
import csv
import os
import re
import unicodedata
import urllib.request
from collections import defaultdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = PROJECT_ROOT / "data" / "bruta"
OUTPUT_DIR = PROJECT_ROOT / "data" / "tratada"
POPULATION_FILE = "projecoes_2024_tab1_idade_simples.xlsx"
POPULATION_URL = (
    "https://ftp.ibge.gov.br/Projecao_da_Populacao/Projecao_da_Populacao_2024/" + POPULATION_FILE
)
OUTPUT_FILE = OUTPUT_DIR / "indicadores_sociais_uf_ano.csv"
FACT_FILE = OUTPUT_DIR / "fato_credito_mei_anual.csv"
SCHEMA_FILE = PROJECT_ROOT / "sql" / "schema_indicadores_sociais.sql"
YEARS = range(2020, 2026)
UF_CODES = {11, 12, 13, 14, 15, 16, 17, 21, 22, 23, 24, 25, 26, 27, 28, 29,
            31, 32, 33, 35, 41, 42, 43, 50, 51, 52, 53}
COLUMNS = [
    "codigo_uf", "ano", "populacao_total", "populacao_mulheres", "populacao_homens",
    "populacao_0_14", "populacao_15_64", "populacao_65_mais", "populacao_60_mais",
]


def normalize(value) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    return "".join(c for c in text if not unicodedata.combining(c)).strip().casefold()


def parse_sex(value) -> str | None:
    text = normalize(value)
    if text.startswith("ambos"):
        return "ambos"
    if text.startswith(("homem", "homens", "masc")):
        return "homens"
    if text.startswith(("mulher", "mulheres", "fem")):
        return "mulheres"
    return None


def parse_age(value) -> int | None:
    """Aceita 0, '0', '90+', '90 ou mais'."""
    if isinstance(value, (int, float)):
        return int(value)
    match = re.match(r"\s*(\d+)", str(value or ""))
    return int(match.group(1)) if match else None


def ensure_population_file() -> Path | None:
    path = RAW_DIR / POPULATION_FILE
    if path.is_file() and path.stat().st_size > 0:
        return path
    print(f"Planilha do IBGE não encontrada em {path}; baixando de {POPULATION_URL} ...")
    try:
        RAW_DIR.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(POPULATION_URL, timeout=300) as response, path.open("wb") as target:
            target.write(response.read())
        print(f"Baixado: {path.name} ({path.stat().st_size} bytes)")
        return path
    except Exception as error:  # sem internet, bloqueio etc.
        print(f"Não foi possível baixar a planilha: {error}")
        if path.exists() and path.stat().st_size == 0:
            path.unlink()
        return None


def build_indicators(path: Path) -> list[dict]:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    sheet = workbook.active
    # totals[(uf, ano)][chave] = soma
    totals: dict[tuple[int, int], dict[str, int]] = defaultdict(lambda: defaultdict(int))
    unparsed_ages = []

    # Mesmo layout lido por preparar_base.py: col 0 = idade, col 1 = sexo,
    # col 2 = código da UF, col 5 em diante = anos a partir de 2000.
    for row in sheet.iter_rows(min_row=7, values_only=True):
        if len(row) < 31:
            continue
        sex = parse_sex(row[1])
        try:
            code = int(row[2])
        except (TypeError, ValueError):
            continue
        if sex is None or code not in UF_CODES:
            continue
        age = parse_age(row[0])
        if age is None:
            unparsed_ages.append(row[0])
            continue
        for year in YEARS:
            value = row[5 + year - 2000]
            if value is None:
                continue
            value = int(value)
            target = totals[(code, year)]
            if sex == "ambos":
                target["populacao_total"] += value
                if age <= 14:
                    target["populacao_0_14"] += value
                elif age <= 64:
                    target["populacao_15_64"] += value
                else:
                    target["populacao_65_mais"] += value
                if age >= 60:
                    target["populacao_60_mais"] += value
            else:
                target[f"populacao_{sex}"] += value
    workbook.close()

    if unparsed_ages:
        amostra = ", ".join(repr(a) for a in unparsed_ages[:5])
        raise ValueError(f"{len(unparsed_ages)} linhas com idade não reconhecida (ex.: {amostra}).")

    expected = len(UF_CODES) * len(YEARS)
    if len(totals) != expected:
        raise ValueError(f"A planilha gerou {len(totals)} combinações UF/ano; esperadas: {expected}.")

    rows = []
    for (code, year), t in sorted(totals.items(), key=lambda item: (item[0][1], item[0][0])):
        total = t["populacao_total"]
        sexes = t["populacao_mulheres"] + t["populacao_homens"]
        if total <= 0 or abs(sexes - total) > total * 0.005:
            raise ValueError(f"UF {code}/{year}: homens + mulheres ({sexes}) não confere com o total ({total}).")
        rows.append({"codigo_uf": code, "ano": year, **{k: t[k] for k in COLUMNS[2:]}})
    return rows


def check_against_fact(rows: list[dict]) -> None:
    """A população total deve ser exatamente a mesma já usada na tabela fato."""
    if not FACT_FILE.is_file():
        return
    with FACT_FILE.open(encoding="utf-8-sig", newline="") as source:
        fact = {(int(r["codigo_uf"]), int(r["ano"])): int(r["populacao_ibge"]) for r in csv.DictReader(source)}
    divergent = [(r["codigo_uf"], r["ano"]) for r in rows if fact.get((r["codigo_uf"], r["ano"])) != r["populacao_total"]]
    if divergent:
        raise ValueError(f"População diferente da tabela fato em {len(divergent)} UF/ano (ex.: {divergent[:3]}).")
    print("Conferência: população total igual à da tabela fato em todas as 162 UF/ano.")


def write_csv(rows: list[dict]) -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    with OUTPUT_FILE.open("w", encoding="utf-8", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(f"Gerado: {OUTPUT_FILE.relative_to(PROJECT_ROOT)} ({len(rows)} linhas)")


def read_csv() -> list[dict]:
    with OUTPUT_FILE.open(encoding="utf-8-sig", newline="") as source:
        return [{k: int(v) for k, v in row.items()} for row in csv.DictReader(source)]


def load_database(rows: list[dict]) -> None:
    import psycopg
    from dotenv import load_dotenv

    load_dotenv(PROJECT_ROOT / ".env")
    database_url = os.getenv("DATABASE_URL", "")
    if not database_url and not (os.getenv("PGHOST") and os.getenv("PGPASSWORD")):
        raise SystemExit("Defina DATABASE_URL ou PGHOST/PGPASSWORD no arquivo .env local antes de executar a carga.")

    schema = SCHEMA_FILE.read_text(encoding="utf-8")
    placeholders = ", ".join(["%s"] * len(COLUMNS))
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in COLUMNS[2:])
    with psycopg.connect(database_url) as connection:
        with connection.cursor() as cursor:
            for statement in schema.split(";"):
                if statement.strip():
                    cursor.execute(statement)
            cursor.executemany(
                f"INSERT INTO fato_indicadores_sociais_uf_anual ({', '.join(COLUMNS)}) "
                f"VALUES ({placeholders}) ON CONFLICT (codigo_uf, ano) DO UPDATE SET {updates}",
                [tuple(row[c] for c in COLUMNS) for row in rows],
            )
        with connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM fato_indicadores_sociais_uf_anual")
            loaded = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM vw_credito_social")
            joined = cursor.fetchone()[0]
    print(f"fato_indicadores_sociais_uf_anual={loaded}; vw_credito_social={joined}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sem-carga", action="store_true", help="Só gera o CSV, sem gravar no banco.")
    args = parser.parse_args()

    path = ensure_population_file()
    if path is not None:
        rows = build_indicators(path)
        check_against_fact(rows)
        write_csv(rows)
    elif OUTPUT_FILE.is_file():
        print(f"Usando o CSV já existente: {OUTPUT_FILE.relative_to(PROJECT_ROOT)}")
        rows = read_csv()
    else:
        raise SystemExit("Sem a planilha do IBGE e sem CSV gerado anteriormente. Verifique a conexão com a internet.")

    if not args.sem_carga:
        load_database(rows)


if __name__ == "__main__":
    main()

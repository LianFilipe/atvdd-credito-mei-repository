from __future__ import annotations

import csv
import os
from datetime import date
from decimal import Decimal
from pathlib import Path

import psycopg
from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data" / "tratada"
SCHEMA_FILE = PROJECT_ROOT / "sql" / "schema.sql"


def as_bool(value: str) -> bool:
    return value.strip().casefold() == "true"


def as_int(value: str) -> int | None:
    return int(value) if value.strip() else None


def as_decimal(value: str) -> Decimal | None:
    return Decimal(value) if value.strip() else None


def load_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def main() -> None:
    load_dotenv(PROJECT_ROOT / ".env")
    # Aceita DATABASE_URL ou as variáveis padrão do PostgreSQL (PGHOST, PGPASSWORD...).
    database_url = os.getenv("DATABASE_URL", "")
    if not database_url and not (os.getenv("PGHOST") and os.getenv("PGPASSWORD")):
        raise SystemExit("Defina DATABASE_URL ou PGHOST/PGPASSWORD no arquivo .env local antes de executar a carga.")

    regions = load_rows(DATA_DIR / "dim_regiao.csv")
    ufs = load_rows(DATA_DIR / "dim_uf.csv")
    facts = load_rows(DATA_DIR / "fato_credito_mei_anual.csv")
    schema = SCHEMA_FILE.read_text(encoding="utf-8")

    with psycopg.connect(database_url) as connection:
        with connection.cursor() as cursor:
            for statement in schema.split(";"):
                if statement.strip():
                    cursor.execute(statement)

            cursor.executemany(
                """
                INSERT INTO dim_regiao (id_regiao, nome)
                VALUES (%s, %s)
                ON CONFLICT (id_regiao) DO UPDATE SET nome = EXCLUDED.nome
                """,
                [(int(row["id_regiao"]), row["nome"]) for row in regions],
            )

            cursor.executemany(
                """
                INSERT INTO dim_uf (codigo_ibge, sigla, nome, id_regiao)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (codigo_ibge) DO UPDATE
                SET sigla = EXCLUDED.sigla, nome = EXCLUDED.nome, id_regiao = EXCLUDED.id_regiao
                """,
                [
                    (int(row["codigo_ibge"]), row["sigla"], row["nome"], int(row["id_regiao"]))
                    for row in ufs
                ],
            )

            cursor.executemany(
                """
                INSERT INTO fato_credito_mei_anual (
                    codigo_uf, ano, data_base, tem_dado_bcb, numero_operacoes,
                    numero_operacoes_indisponivel, carteira_ativa, carteira_inadimplencia,
                    ativo_problematico, populacao_ibge
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (codigo_uf, ano) DO UPDATE SET
                    data_base = EXCLUDED.data_base,
                    tem_dado_bcb = EXCLUDED.tem_dado_bcb,
                    numero_operacoes = EXCLUDED.numero_operacoes,
                    numero_operacoes_indisponivel = EXCLUDED.numero_operacoes_indisponivel,
                    carteira_ativa = EXCLUDED.carteira_ativa,
                    carteira_inadimplencia = EXCLUDED.carteira_inadimplencia,
                    ativo_problematico = EXCLUDED.ativo_problematico,
                    populacao_ibge = EXCLUDED.populacao_ibge
                """,
                [
                    (
                        int(row["codigo_uf"]),
                        int(row["ano"]),
                        date.fromisoformat(row["data_base"]),
                        as_bool(row["tem_dado_bcb"]),
                        as_int(row["numero_operacoes"]),
                        as_bool(row["numero_operacoes_indisponivel"]),
                        as_decimal(row["carteira_ativa"]),
                        as_decimal(row["carteira_inadimplencia"]),
                        as_decimal(row["ativo_problematico"]),
                        int(row["populacao_ibge"]),
                    )
                    for row in facts
                ],
            )

        with connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM dim_regiao")
            regions_count = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM dim_uf")
            ufs_count = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM fato_credito_mei_anual")
            facts_count = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM fato_credito_mei_anual WHERE tem_dado_bcb")
            facts_with_bcb = cursor.fetchone()[0]

    print(f"dim_regiao={regions_count}; dim_uf={ufs_count}; fato_credito_mei_anual={facts_count}; com_dado_bcb={facts_with_bcb}")


if __name__ == "__main__":
    main()

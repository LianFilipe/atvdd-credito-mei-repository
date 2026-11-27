"""Executa sql/consultas_validacao.sql no banco e imprime cada resultado como tabela.

Uso:  python scripts/validar_banco.py
Lê a conexão do arquivo .env (DATABASE_URL ou PGHOST/PGPORT/PGUSER/PGPASSWORD...).
"""
from __future__ import annotations

import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
VALIDATION_FILE = PROJECT_ROOT / "sql" / "consultas_validacao.sql"


def split_queries(sql: str) -> list[tuple[str, str]]:
    """Separa o arquivo em (título, consulta), usando o comentário acima de cada consulta como título."""
    queries = []
    for block in sql.split(";"):
        lines = [line for line in block.strip().splitlines() if line.strip()]
        if not lines:
            continue
        title = " ".join(l.strip("- ").strip() for l in lines if l.strip().startswith("--")) or "Consulta"
        body = "\n".join(l for l in lines if not l.strip().startswith("--"))
        if body.strip():
            queries.append((title, body))
    return queries


def print_table(headers: list[str], rows: list[tuple]) -> None:
    text_rows = [["" if v is None else str(v) for v in row] for row in rows]
    widths = [max([len(h)] + [len(r[i]) for r in text_rows]) for i, h in enumerate(headers)]
    print("  " + " | ".join(h.ljust(w) for h, w in zip(headers, widths)))
    print("  " + "-+-".join("-" * w for w in widths))
    for r in text_rows:
        print("  " + " | ".join(v.ljust(w) for v, w in zip(r, widths)))


def main() -> None:
    load_dotenv(PROJECT_ROOT / ".env")
    database_url = os.getenv("DATABASE_URL", "")
    if not database_url and not (os.getenv("PGHOST") and os.getenv("PGPASSWORD")):
        raise SystemExit("Defina DATABASE_URL ou PGHOST/PGPASSWORD no arquivo .env local.")

    with psycopg.connect(database_url) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT version(), current_database(), pg_size_pretty(pg_database_size(current_database()))")
        version, database, size = cursor.fetchone()
        print(f"Conectado: {database} | tamanho do banco: {size}")
        print(f"Servidor:  {version.split(',')[0]}\n")

        for number, (title, query) in enumerate(split_queries(VALIDATION_FILE.read_text(encoding="utf-8")), 1):
            cursor.execute(query)
            rows = cursor.fetchall()
            print(f"[{number}] {title}  ({len(rows)} linhas)")
            print_table([c.name for c in cursor.description], rows[:15])
            if len(rows) > 15:
                print(f"  ... mais {len(rows) - 15} linhas")
            print()


if __name__ == "__main__":
    main()

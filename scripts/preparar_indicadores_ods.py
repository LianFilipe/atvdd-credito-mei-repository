"""Indicadores para ODS 5 (igualdade de gênero) e ODS 18 (igualdade étnico-racial).

Baixa da API pública do IBGE (SIDRA, PNAD Contínua trimestral), por UF e para o
4º trimestre de 2020 a 2025 (mesma data-base de 31/12 do crédito):
  - tabela 4093: força de trabalho, ocupados, desocupados e informais, POR SEXO
  - tabela 6402: as mesmas contagens, POR COR OU RAÇA
  - tabela 6403: população, POR COR OU RAÇA

As taxas são recalculadas a partir das contagens, o que permite juntar
"preta" e "parda" (grupo preta ou parda) de forma correta.

Uso:
    python scripts/preparar_indicadores_ods.py               # baixa, gera CSV e carrega no banco
    python scripts/preparar_indicadores_ods.py --sem-carga   # só gera o CSV
    python scripts/preparar_indicadores_ods.py --diagnostico # mostra variáveis/categorias encontradas e sai

Sem internet, se o CSV já existir em data/tratada/, ele é carregado mesmo assim.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import time
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_FILE = PROJECT_ROOT / "data" / "tratada" / "indicadores_ods_uf_ano.csv"
SCHEMA_FILE = PROJECT_ROOT / "sql" / "schema_ods.sql"
API = os.getenv("IBGE_API_URL", "https://servicodados.ibge.gov.br/api/v3/agregados").rstrip("/")
YEARS = range(2020, 2026)
UF_CODES = {11, 12, 13, 14, 15, 16, 17, 21, 22, 23, 24, 25, 26, 27, 28, 29,
            31, 32, 33, 35, 41, 42, 43, 50, 51, 52, 53}

TAB_SEXO, TAB_COR, TAB_POP_COR = 4093, 6402, 6403
GRUPOS = ["total", "homens", "mulheres", "branca", "preta_parda"]
MEDIDAS = ["forca", "ocupados", "desocupados", "informais"]
COLUMNS = (["codigo_uf", "ano", "trimestre_referencia"]
           + [f"{m}_mil_{g}" for g in GRUPOS for m in MEDIDAS]
           + ["populacao_mil_total", "populacao_mil_preta_parda"])


# ---------------------------------------------------------------------
# Acesso à API do IBGE
# ---------------------------------------------------------------------
def norm(text) -> str:
    text = unicodedata.normalize("NFKD", str(text or ""))
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).casefold().split())


def get_json(path: str):
    url = f"{API}/{path}"
    last_error = None
    for attempt in range(3):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "credito-mei-ods"})
            with urllib.request.urlopen(request, timeout=180) as response:
                return json.loads(response.read().decode("utf-8"))
        except Exception as error:  # rede instável: tenta de novo
            last_error = error
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"Falha ao acessar {url}: {last_error}")


def escolher_variaveis(meta: dict) -> dict[str, int]:
    """Encontra as variáveis de contagem pelo nome (os códigos não precisam ser fixados no código)."""
    candidatas = {m: [] for m in MEDIDAS + ["taxa_informalidade"]}
    for var in meta.get("variaveis", []):
        nome = norm(var["nome"])
        if nome.startswith("taxa de informalidade"):
            candidatas["taxa_informalidade"].append(var)
            continue
        if not nome.startswith("pessoas") or any(p in nome for p in ("percentual", "distribuicao", "coeficiente")):
            continue
        if "informalidade" in nome:
            candidatas["informais"].append(var)
        elif "desocupad" in nome:
            candidatas["desocupados"].append(var)
        elif "fora da forca" in nome:
            continue
        elif "ocupad" in nome:
            candidatas["ocupados"].append(var)
        elif "na forca de trabalho" in nome:
            candidatas["forca"].append(var)
    escolhidas = {}
    for medida, lista in candidatas.items():
        if lista:
            escolhidas[medida] = min(lista, key=lambda v: len(v["nome"]))  # nome mais simples
        elif medida != "taxa_informalidade":
            nomes = "\n  ".join(v["nome"] for v in meta.get("variaveis", []))
            raise RuntimeError(f"Tabela {meta.get('id')}: variável de '{medida}' não encontrada. Variáveis:\n  {nomes}")
    return {m: int(v["id"]) for m, v in escolhidas.items()} | {"_nomes": {m: v["nome"] for m, v in escolhidas.items()}}


def escolher_categorias(meta: dict, palavra: str) -> tuple[int, dict[str, int]]:
    for classe in meta.get("classificacoes", []):
        if palavra in norm(classe["nome"]):
            return int(classe["id"]), {norm(c["nome"]): int(c["id"]) for c in classe["categorias"]}
    raise RuntimeError(f"Tabela {meta.get('id')}: classificação '{palavra}' não encontrada.")


def periodos_4tri(tabela: int) -> dict[int, str]:
    disponiveis = {str(p["id"]) for p in get_json(f"{tabela}/periodos")}
    escolhidos = {}
    for ano in YEARS:
        candidatos = [f"{ano}0{t}" for t in (4, 3, 2, 1)]
        escolhido = next((c for c in candidatos if c in disponiveis), None)
        if escolhido is None:
            raise RuntimeError(f"Tabela {tabela}: nenhum trimestre de {ano} disponível.")
        if not escolhido.endswith("04"):
            print(f"Aviso: tabela {tabela} ainda sem 4º trimestre de {ano}; usando {escolhido}.")
        escolhidos[ano] = escolhido
    return escolhidos


def valor(texto):
    try:
        return float(str(texto).replace(",", "."))
    except (TypeError, ValueError):
        return None  # "...", "-", "X" = sem dado ou sigilo


def baixar(tabela: int, periodos: dict[int, str], variaveis: list[int], classe: int, categorias: list[int]) -> dict:
    """Retorna {(id_variavel, id_categoria, codigo_uf, periodo): valor}.

    Faz uma consulta por variável e por categoria (consultas pequenas são mais estáveis na API)
    e avisa, com o endereço usado, quando alguma volta vazia.
    """
    dados = {}
    for vid in variaveis:
        for cat in categorias:
            caminho = (f"{tabela}/periodos/{'|'.join(periodos.values())}/variaveis/{vid}"
                       f"?localidades=N3[all]&classificacao={classe}[{cat}]")
            resposta = get_json(urllib.parse.quote(caminho, safe="/?=&[],|"))
            if not isinstance(resposta, list):
                print(f"Aviso: resposta inesperada em {API}/{caminho}: {str(resposta)[:300]}")
                continue
            antes = sum(1 for v in dados.values() if v is not None)
            for item in resposta:
                for resultado in item.get("resultados", []):
                    # categoria da classificação pedida (a tabela pode ter outras classificações)
                    categoria = cat
                    for c in resultado.get("classificacoes", []):
                        if str(c.get("id")) == str(classe) and c.get("categoria"):
                            categoria = int(next(iter(c["categoria"])))
                    for serie in resultado.get("series", []):
                        uf = int(serie["localidade"]["id"])
                        for periodo, texto in serie["serie"].items():
                            dados[(vid, categoria, uf, str(periodo))] = valor(texto)
            if sum(1 for v in dados.values() if v is not None) == antes:
                print(f"Aviso: consulta sem valores numéricos: {API}/{caminho}")
                print(f"       início da resposta: {json.dumps(resposta, ensure_ascii=False)[:400]}")
    return dados


# ---------------------------------------------------------------------
# Montagem da base
# ---------------------------------------------------------------------
def montar(diagnostico: bool = False) -> list[dict]:
    meta_sexo, meta_cor, meta_pop = (get_json(f"{t}/metadados") for t in (TAB_SEXO, TAB_COR, TAB_POP_COR))
    var_sexo, var_cor = escolher_variaveis(meta_sexo), escolher_variaveis(meta_cor)
    cls_sexo, cat_sexo = escolher_categorias(meta_sexo, "sexo")
    cls_cor, cat_cor = escolher_categorias(meta_cor, "cor ou raca")
    cls_pop, cat_pop = escolher_categorias(meta_pop, "cor ou raca")
    var_pop = next(int(v["id"]) for v in meta_pop["variaveis"] if norm(v["nome"]).startswith("populacao"))

    grupos_sexo = {"total": [cat_sexo["total"]], "homens": [cat_sexo["homens"]], "mulheres": [cat_sexo["mulheres"]]}
    if "preta ou parda" in cat_cor:
        pretas_pardas = [cat_cor["preta ou parda"]]
    else:
        pretas_pardas = [cat_cor["preta"], cat_cor["parda"]]
    grupos_cor = {"branca": [cat_cor["branca"]], "preta_parda": pretas_pardas}
    pop_pp = [cat_pop["preta ou parda"]] if "preta ou parda" in cat_pop else [cat_pop["preta"], cat_pop["parda"]]

    print(f"Tabela {TAB_SEXO} (sexo): variáveis {json.dumps(var_sexo['_nomes'], ensure_ascii=False)}")
    print(f"Tabela {TAB_COR} (cor ou raça): variáveis {json.dumps(var_cor['_nomes'], ensure_ascii=False)}")
    print(f"Categorias de sexo: {grupos_sexo} | cor ou raça: {grupos_cor} | população preta/parda: {pop_pp}")
    if diagnostico:
        periodo = periodos_4tri(TAB_SEXO)[2024]
        caminho = (f"{TAB_SEXO}/periodos/{periodo}/variaveis/{var_sexo['ocupados']}"
                   f"?localidades=N3[all]&classificacao={cls_sexo}[{cat_sexo['total']}]")
        print(f"Teste de consulta: {API}/{caminho}")
        print("Resposta:", json.dumps(get_json(urllib.parse.quote(caminho, safe="/?=&[],|")), ensure_ascii=False)[:1500])
        raise SystemExit(0)

    per_sexo, per_cor, per_pop = periodos_4tri(TAB_SEXO), periodos_4tri(TAB_COR), periodos_4tri(TAB_POP_COR)
    ids_sexo = [var_sexo[m] for m in MEDIDAS] + ([var_sexo["taxa_informalidade"]] if "taxa_informalidade" in var_sexo else [])
    d_sexo = baixar(TAB_SEXO, per_sexo, ids_sexo, cls_sexo, sum(grupos_sexo.values(), []))
    d_cor = baixar(TAB_COR, per_cor, [var_cor[m] for m in MEDIDAS], cls_cor, sum(grupos_cor.values(), []))
    d_pop = baixar(TAB_POP_COR, per_pop, [var_pop], cls_pop, [cat_pop["total"]] + pop_pp)

    def soma(dados, vid, cats, uf, periodo):
        valores = [dados.get((vid, c, uf, periodo)) for c in cats]
        return None if any(v is None for v in valores) else round(sum(valores), 3)

    linhas, faltando, divergencias = [], 0, []
    for ano in YEARS:
        for uf in sorted(UF_CODES):
            linha = {"codigo_uf": uf, "ano": ano, "trimestre_referencia": f"{per_sexo[ano][:4]}T{int(per_sexo[ano][4:])}"}
            for g, cats in grupos_sexo.items():
                for m in MEDIDAS:
                    linha[f"{m}_mil_{g}"] = soma(d_sexo, var_sexo[m], cats, uf, per_sexo[ano])
            for g, cats in grupos_cor.items():
                for m in MEDIDAS:
                    linha[f"{m}_mil_{g}"] = soma(d_cor, var_cor[m], cats, uf, per_cor[ano])
            linha["populacao_mil_total"] = soma(d_pop, var_pop, [cat_pop["total"]], uf, per_pop[ano])
            linha["populacao_mil_preta_parda"] = soma(d_pop, var_pop, pop_pp, uf, per_pop[ano])
            faltando += sum(1 for c in COLUMNS[3:] if linha[c] is None)
            # conferência: taxa recalculada x taxa publicada pelo IBGE (total da UF)
            publicada = d_sexo.get((var_sexo.get("taxa_informalidade"), cat_sexo["total"], uf, per_sexo[ano]))
            if publicada is not None and linha["ocupados_mil_total"] and linha["informais_mil_total"] is not None:
                calculada = 100 * linha["informais_mil_total"] / linha["ocupados_mil_total"]
                if abs(calculada - publicada) > 1.0:
                    divergencias.append((uf, ano, round(calculada, 1), publicada))
            linhas.append(linha)

    # quantos valores vieram para cada medida/grupo
    vazias = []
    for g in GRUPOS:
        for m in MEDIDAS:
            preenchidos = sum(1 for l in linhas if l[f"{m}_mil_{g}"] is not None)
            if preenchidos == 0:
                vazias.append(f"{m}_{g}")
    if vazias:
        raise RuntimeError("Sem valores do IBGE para: " + ", ".join(vazias)
                           + ". Veja os avisos acima (endereço consultado e resposta) e envie a saída.")
    if len(linhas) != len(UF_CODES) * len(YEARS):
        raise RuntimeError(f"Esperadas {len(UF_CODES) * len(YEARS)} linhas; obtidas {len(linhas)}.")
    if divergencias:
        raise RuntimeError(f"Taxa de informalidade recalculada diverge da publicada (ex.: {divergencias[:3]}).")
    if faltando:
        print(f"Aviso: {faltando} valores sem dado no IBGE (sigilo ou amostra insuficiente); ficam nulos.")
    print("Conferência: taxa de informalidade recalculada confere com a publicada pelo IBGE.")

    # resumo Brasil (soma das UFs), para conferência com as divulgações do IBGE
    for ano in YEARS:
        ls = [l for l in linhas if l["ano"] == ano]
        def taxa(g):
            pares = [l for l in ls if l[f"informais_mil_{g}"] is not None and l[f"ocupados_mil_{g}"]]
            den = sum(l[f"ocupados_mil_{g}"] for l in pares)
            return f"{100 * sum(l[f'informais_mil_{g}'] for l in pares) / den:.1f}%" if den else "sem dado"
        print(f"Brasil {ano} ({ls[0]['trimestre_referencia']}): informalidade total {taxa('total')} | "
              f"mulheres {taxa('mulheres')} | homens {taxa('homens')} | "
              f"brancos {taxa('branca')} | pretos ou pardos {taxa('preta_parda')}")
    return linhas


def write_csv(linhas: list[dict]) -> None:
    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT_FILE.open("w", encoding="utf-8", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(linhas)
    print(f"Gerado: {OUTPUT_FILE.relative_to(PROJECT_ROOT)} ({len(linhas)} linhas)")


def read_csv() -> list[dict]:
    with OUTPUT_FILE.open(encoding="utf-8-sig", newline="") as source:
        return [{k: (v if k == "trimestre_referencia" else (None if v == "" else float(v))) for k, v in r.items()}
                for r in csv.DictReader(source)]


def load_database(linhas: list[dict]) -> None:
    import psycopg
    from dotenv import load_dotenv

    load_dotenv(PROJECT_ROOT / ".env", override=True, encoding="utf-8-sig")
    database_url = os.getenv("DATABASE_URL", "")
    if not database_url and not (os.getenv("PGHOST") and os.getenv("PGPASSWORD")):
        raise SystemExit("Defina DATABASE_URL ou PGHOST/PGPASSWORD no arquivo .env local antes de executar a carga.")

    placeholders = ", ".join(["%s"] * len(COLUMNS))
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in COLUMNS[2:])
    with psycopg.connect(database_url) as connection:
        with connection.cursor() as cursor:
            for statement in SCHEMA_FILE.read_text(encoding="utf-8").split(";"):
                if statement.strip():
                    cursor.execute(statement)
            cursor.executemany(
                f"INSERT INTO fato_trabalho_ods_uf_anual ({', '.join(COLUMNS)}) VALUES ({placeholders}) "
                f"ON CONFLICT (codigo_uf, ano) DO UPDATE SET {updates}",
                [tuple(int(l[c]) if c in ("codigo_uf", "ano") else l[c] for c in COLUMNS) for l in linhas],
            )
        with connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM fato_trabalho_ods_uf_anual")
            carregadas = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM vw_ods_credito")
            juntas = cursor.fetchone()[0]
    print(f"fato_trabalho_ods_uf_anual={carregadas}; vw_ods_credito={juntas}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sem-carga", action="store_true", help="Só gera o CSV, sem gravar no banco.")
    parser.add_argument("--diagnostico", action="store_true", help="Mostra o que foi encontrado na API e sai.")
    args = parser.parse_args()

    try:
        linhas = montar(args.diagnostico)
        write_csv(linhas)
    except RuntimeError as error:
        if args.diagnostico or not OUTPUT_FILE.is_file():
            raise SystemExit(f"Erro ao obter dados do IBGE: {error}")
        print(f"Não foi possível atualizar pelo IBGE ({error}). Usando o CSV já existente.")
        linhas = read_csv()

    if not args.sem_carga:
        load_database(linhas)


if __name__ == "__main__":
    main()

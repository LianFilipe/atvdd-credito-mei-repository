"""Servidor local do dashboard da pipeline.

Uso (na raiz do repositório):
    python dashboard/server.py
e abra http://127.0.0.1:8050 no navegador.

Usa só a biblioteca padrão do Python + as dependências do requirements.txt.
Escuta apenas em 127.0.0.1 (não fica acessível na rede) e só executa os
comandos fixos da lista STEPS abaixo.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from datetime import date, datetime
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = Path(__file__).resolve().parent / "static"
HOST, PORT = "127.0.0.1", int(os.getenv("DASHBOARD_PORT", "8050"))

ENV_FILE = PROJECT_ROOT / ".env"


def carregar_env() -> None:
    """Lê o .env como o testar_pipeline.ps1: ignora BOM, espaços e aspas, e substitui valores antigos."""
    load_dotenv(ENV_FILE, override=True, encoding="utf-8-sig")
    for chave in ("TF_VAR_aiven_api_token", "PGPASSWORD", "PGHOST", "DATABASE_URL"):
        if os.environ.get(chave) is not None:
            os.environ[chave] = os.environ[chave].strip().strip('"').strip("'")


carregar_env()
PY = sys.executable


def powershell() -> str:
    return shutil.which("powershell") or shutil.which("pwsh") or "powershell"


# ---------------------------------------------------------------------
# Passos da pipeline (ordem de execução do "Executar todos")
# ---------------------------------------------------------------------
STEPS = [
    {
        "id": "baixar",
        "titulo": "Baixar fontes oficiais",
        "descricao": "Baixa os arquivos do SCR.data (Banco Central, ~1 GB) e a planilha de população do IBGE para data/bruta.",
        "lento": True,
        "comandos": [[powershell(), "-ExecutionPolicy", "Bypass", "-File", "scripts/baixar_fontes.ps1"]],
    },
    {
        "id": "tratar",
        "titulo": "Tratar e agregar",
        "descricao": "Filtra PF + MEI + Microcrédito em dezembro, converte valores e agrega por UF e ano, gerando os CSVs tratados.",
        "lento": True,
        "comandos": [[PY, "scripts/preparar_base.py"]],
    },
    {
        "id": "carregar",
        "titulo": "Carregar no PostgreSQL",
        "descricao": "Cria as tabelas (se não existirem) e grava os CSVs no banco da Aiven sem duplicar dados.",
        "lento": False,
        "comandos": [[PY, "scripts/carregar_postgres.py"]],
    },
    {
        "id": "social",
        "titulo": "Indicadores sociais",
        "descricao": "Calcula % de mulheres, faixas etárias e dependência por UF (IBGE) e grava no banco para correlação.",
        "lento": False,
        "comandos": [[PY, "scripts/preparar_indicadores_sociais.py"]],
    },
    {
        "id": "ods",
        "titulo": "Indicadores ODS 5 e 18",
        "descricao": "Baixa do IBGE (PNAD Contínua) informalidade e desocupação por sexo e cor ou raça em cada UF e grava no banco.",
        "lento": False,
        "comandos": [[PY, "scripts/preparar_indicadores_ods.py"]],
    },
    {
        "id": "validar",
        "titulo": "Validar a carga",
        "descricao": "Executa as consultas de conferência: contagens, cobertura por ano e indicadores por região.",
        "lento": False,
        "comandos": [[PY, "scripts/validar_banco.py"]],
    },
    {
        "id": "terraform",
        "titulo": "Terraform (plan)",
        "descricao": "Valida o código da infraestrutura e compara com o banco real na Aiven. Somente leitura.",
        "lento": False,
        "cwd": "infra",
        "comandos": [
            ["terraform", "init", "-input=false", "-no-color"],
            ["terraform", "validate", "-no-color"],
            ["terraform", "plan", "-input=false", "-no-color"],
        ],
    },
]
STEP_BY_ID = {s["id"]: s for s in STEPS}

# ---------------------------------------------------------------------
# Execução em segundo plano (um job por vez)
# ---------------------------------------------------------------------
JOBS: dict[str, dict] = {}
RUN_LOCK = threading.Lock()


def run_job(job: dict) -> None:
    carregar_env()  # relê o .env a cada execução (não precisa reiniciar o servidor)
    if not os.getenv("TF_VAR_aiven_api_token") and any(p["id"] == "terraform" for p in job["passos"]):
        job["log"].append(f"Aviso: TF_VAR_aiven_api_token não encontrado em {ENV_FILE}")
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
    try:
        for step_state in job["passos"]:
            step = STEP_BY_ID[step_state["id"]]
            step_state["status"] = "executando"
            step_state["inicio"] = time.time()
            job["log"].append(f"\n▶ {step['titulo']}")
            ok = True
            for command in step["comandos"]:
                job["log"].append("$ " + " ".join(Path(c).name if i == 0 else c for i, c in enumerate(command)))
                try:
                    process = subprocess.Popen(
                        command, cwd=PROJECT_ROOT / step.get("cwd", "."), env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        text=True, encoding="utf-8", errors="replace",
                    )
                except FileNotFoundError:
                    job["log"].append(f"Comando não encontrado: {command[0]} (está instalado e no PATH?)")
                    ok = False
                    break
                for line in process.stdout:
                    job["log"].append(line.rstrip("\n"))
                if process.wait() != 0:
                    job["log"].append(f"✖ Falhou com código {process.returncode}")
                    ok = False
                    break
            step_state["duracao"] = round(time.time() - step_state["inicio"], 1)
            step_state["status"] = "ok" if ok else "erro"
            job["log"].append(f"{'✔' if ok else '✖'} {step['titulo']} ({step_state['duracao']} s)")
            if not ok:
                for rest in job["passos"]:
                    if rest["status"] == "pendente":
                        rest["status"] = "pulado"
                job["status"] = "erro"
                return
        job["status"] = "ok"
    finally:
        job["fim"] = time.time()
        RUN_LOCK.release()


def start_job(step_ids: list[str]) -> dict:
    if not RUN_LOCK.acquire(blocking=False):
        raise RuntimeError("Já existe uma execução em andamento.")
    job = {
        "id": uuid.uuid4().hex[:8],
        "status": "executando",
        "inicio": time.time(),
        "passos": [{"id": s, "status": "pendente"} for s in step_ids],
        "log": [],
    }
    JOBS[job["id"]] = job
    threading.Thread(target=run_job, args=(job,), daemon=True).start()
    return job


# ---------------------------------------------------------------------
# Banco de dados
# ---------------------------------------------------------------------
def query(sql: str) -> list[dict]:
    import psycopg

    with psycopg.connect(os.getenv("DATABASE_URL", ""), connect_timeout=10) as connection:
        with connection.cursor() as cursor:
            cursor.execute(sql)
            names = [c.name for c in cursor.description]
            return [dict(zip(names, row)) for row in cursor.fetchall()]


def table_exists(name: str) -> bool:
    return bool(query(f"SELECT to_regclass('public.{name}') IS NOT NULL AS existe")[0]["existe"] in (True, "t", "true"))


def json_default(value):
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value)


# ---------------------------------------------------------------------
# Leitura por IA (API compatível com OpenAI: Groq, OpenRouter/DeepSeek...)
# ---------------------------------------------------------------------
AI_PROMPT = (
    "Você é analista de dados de crédito. Escreva em português do Brasil uma leitura rápida, "
    "com 5 a 7 tópicos curtos (cada um começando com '- '), sobre os dados agregados abaixo: "
    "microcrédito a MEI (pessoa física) por UF, saldo da carteira em 31/12, fonte BCB SCR.data, "
    "e população do IBGE. Regras: use SOMENTE os números fornecidos, sem inventar dados; "
    "cite valores concretos; destaque padrões regionais, evolução no tempo e inadimplência; "
    "se houver dados de mercado de trabalho, relacione-os às ODS 5 (igualdade de gênero) e 18 (igualdade "
    "étnico-racial), lembrando que não há dado de crédito por sexo ou cor ou raça do tomador; "
    "se houver correlações com indicadores sociais, interprete-as lembrando que correlação não é "
    "causalidade e que n = 27 UFs; termine com um tópico de limitação ou cuidado na interpretação. "
    "Não use títulos nem tabelas."
)


def _pearson(xs, ys):
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    return round(sxy / (sxx * syy) ** 0.5, 2) if sxx and syy else None


def resumo_para_ia(ano: int) -> dict:
    """Resume os dados do banco (agregados, sem dados pessoais) para enviar à IA."""
    linhas = query("SELECT uf, regiao, ano, carteira_ativa, carteira_inadimplencia, populacao_ibge, "
                   "credito_por_habitante, taxa_inadimplencia_percentual FROM vw_credito_mei_indicadores")
    for l in linhas:
        for k in ("carteira_ativa", "carteira_inadimplencia", "credito_por_habitante", "taxa_inadimplencia_percentual"):
            l[k] = float(l[k] or 0)
        l["ano"], l["populacao_ibge"] = int(l["ano"]), int(l["populacao_ibge"])
    anos = sorted({l["ano"] for l in linhas})
    if ano not in anos:
        ano = anos[-1]

    def agrega(ls):
        cart = sum(l["carteira_ativa"] for l in ls)
        inad = sum(l["carteira_inadimplencia"] for l in ls)
        pop = sum(l["populacao_ibge"] for l in ls)
        return cart, inad, pop

    nacional = []
    for a in anos:
        cart, inad, _ = agrega([l for l in linhas if l["ano"] == a])
        nacional.append({"ano": a, "carteira_R$_milhoes": round(cart / 1e6, 1), "inadimplencia_%": round(100 * inad / cart, 2)})
    doano = [l for l in linhas if l["ano"] == ano]
    cart_br, _, pop_br = agrega(doano)
    regioes = []
    for r in ("Norte", "Nordeste", "Centro-Oeste", "Sudeste", "Sul"):
        cart, inad, pop = agrega([l for l in doano if l["regiao"] == r])
        regioes.append({"regiao": r, "%_da_carteira": round(100 * cart / cart_br, 1), "%_da_populacao": round(100 * pop / pop_br, 1),
                        "credito_por_habitante_R$": round(cart / pop, 2), "inadimplencia_%": round(100 * inad / cart, 2) if cart else None})
    por_hab = sorted(doano, key=lambda l: l["credito_por_habitante"], reverse=True)
    por_taxa = sorted(doano, key=lambda l: l["taxa_inadimplencia_percentual"], reverse=True)
    base = {l["uf"]: l["carteira_ativa"] for l in linhas if l["ano"] == anos[0]}
    variacao = sorted(((l["uf"], round(100 * (l["carteira_ativa"] / base[l["uf"]] - 1), 1)) for l in doano if base.get(l["uf"])),
                      key=lambda x: x[1], reverse=True)
    resumo = {
        "ano_de_referencia": ano,
        "serie_nacional": nacional,
        "regioes_no_ano": regioes,
        "maior_credito_por_habitante": [(l["uf"], round(l["credito_por_habitante"], 2)) for l in por_hab[:5]],
        "menor_credito_por_habitante": [(l["uf"], round(l["credito_por_habitante"], 2)) for l in por_hab[-3:]],
        "maior_inadimplencia_%": [(l["uf"], round(l["taxa_inadimplencia_percentual"], 2)) for l in por_taxa[:3]],
        "menor_inadimplencia_%": [(l["uf"], round(l["taxa_inadimplencia_percentual"], 2)) for l in por_taxa[-3:]],
        f"variacao_carteira_%_{anos[0]}_a_{ano}": {"maiores": variacao[:3], "menores": variacao[-3:]},
    }
    if table_exists("vw_credito_social"):
        social = [l for l in query(f"SELECT * FROM vw_credito_social WHERE ano = {int(ano)}")]
        indicadores = ("pct_mulheres", "pct_60_mais", "pct_0_14", "razao_dependencia", "indice_envelhecimento")
        resumo["correlacao_pearson_entre_UFs"] = {
            ind: {m: _pearson([float(l[ind]) for l in social], [float(l[m]) for l in social])
                  for m in ("credito_por_habitante", "taxa_inadimplencia_percentual")}
            for ind in indicadores
        }
    if table_exists("vw_ods_credito"):
        ods = query(f"SELECT * FROM vw_ods_credito WHERE ano = {int(ano)}")

        def taxa(numerador, denominador):
            pares = [(l[numerador], l[denominador]) for l in ods if l[numerador] is not None and l[denominador] is not None]
            den = sum(float(d) for _, d in pares)
            return round(100 * sum(float(n) for n, _ in pares) / den, 1) if den else None

        resumo["mercado_de_trabalho_PNAD_4o_trimestre_Brasil"] = {
            "informalidade_%": {g: taxa(f"informais_mil_{g}", f"ocupados_mil_{g}")
                                for g in ("total", "mulheres", "homens", "branca", "preta_parda")},
            "desocupacao_%": {g: taxa(f"desocupados_mil_{g}", f"forca_mil_{g}")
                              for g in ("mulheres", "homens", "branca", "preta_parda")},
            "correlacao_pearson_entre_UFs_com_credito_por_habitante": {
                ind: _pearson([float(l[ind]) for l in ods if l[ind] is not None],
                              [float(l["credito_por_habitante"]) for l in ods if l[ind] is not None])
                for ind in ("taxa_informalidade_total", "pct_preta_parda_populacao")
            },
        }
    return resumo


def leitura_ia(ano: int) -> dict:
    chave = os.getenv("AI_API_KEY", "").strip()
    if not chave:
        raise ValueError("Configure AI_API_KEY no arquivo .env (veja .env.example).")
    base_url = os.getenv("AI_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")
    modelo = os.getenv("AI_MODEL", "openai/gpt-oss-120b")
    resumo = resumo_para_ia(ano)
    corpo = {
        "model": modelo,
        "temperature": 0.3,
        "messages": [
            {"role": "system", "content": AI_PROMPT},
            {"role": "user", "content": json.dumps(resumo, ensure_ascii=False)},
        ],
    }
    pedido = urllib.request.Request(
        f"{base_url}/chat/completions", data=json.dumps(corpo).encode("utf-8"), method="POST",
        headers={"Authorization": f"Bearer {chave}", "Content-Type": "application/json",
                 "User-Agent": "credito-mei-dashboard", "X-Title": "Credito MEI Dashboard"},
    )
    try:
        with urllib.request.urlopen(pedido, timeout=90) as resposta:
            dados = json.loads(resposta.read().decode("utf-8"))
    except urllib.error.HTTPError as erro:
        detalhe = erro.read().decode("utf-8", "replace")[:300]
        raise ValueError(f"A API de IA respondeu {erro.code}: {detalhe}") from None
    except urllib.error.URLError as erro:
        raise ValueError(f"Não foi possível acessar a API de IA: {erro.reason}") from None
    texto = (dados.get("choices") or [{}])[0].get("message", {}).get("content") or ""
    if not texto.strip():
        raise ValueError("A API de IA não retornou texto.")
    return {"texto": texto.strip(), "modelo": modelo, "provedor": base_url.split("/")[2], "ano": resumo["ano_de_referencia"]}


# ---------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------
CONTENT_TYPES = {".html": "text/html; charset=utf-8", ".jsx": "text/babel; charset=utf-8",
                 ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # silencia o log padrão a cada requisição
        pass

    def send_json(self, payload, status=200):
        body = json.dumps(payload, default=json_default, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length) or b"{}")

    def do_GET(self):
        path = self.path.split("?")[0]
        try:
            if path == "/api/passos":
                return self.send_json([{k: s[k] for k in ("id", "titulo", "descricao", "lento")} for s in STEPS])
            if path.startswith("/api/jobs/"):
                job = JOBS.get(path.rsplit("/", 1)[-1])
                return self.send_json(job) if job else self.send_json({"erro": "job não encontrado"}, 404)
            if path == "/api/status":
                carregar_env()
                status = {"ia": bool(os.getenv("AI_API_KEY", "").strip()), "banco": False, "social": False, "terraform": bool(shutil.which("terraform")),
                          "token": bool(os.getenv("TF_VAR_aiven_api_token")), "host": os.getenv("PGHOST", "")}
                try:
                    status["banco"] = table_exists("vw_credito_mei_indicadores")
                    status["social"] = status["banco"] and table_exists("vw_credito_social")
                    status["ods"] = status["banco"] and table_exists("vw_ods_credito")
                except Exception as error:
                    status["erro_banco"] = str(error).splitlines()[0]
                return self.send_json(status)
            if path == "/api/dados/credito":
                return self.send_json(query(
                    "SELECT codigo_uf, uf, nome_uf, regiao, ano, carteira_ativa, carteira_inadimplencia, "
                    "ativo_problematico, populacao_ibge, credito_por_habitante, taxa_inadimplencia_percentual "
                    "FROM vw_credito_mei_indicadores ORDER BY ano, uf"))
            if path == "/api/dados/ods":
                if not table_exists("vw_ods_credito"):
                    return self.send_json({"disponivel": False, "linhas": []})
                return self.send_json({"disponivel": True, "linhas": query("SELECT * FROM vw_ods_credito ORDER BY ano, uf")})
            if path == "/api/dados/social":
                if not table_exists("vw_credito_social"):
                    return self.send_json({"disponivel": False, "linhas": []})
                return self.send_json({"disponivel": True, "linhas": query(
                    "SELECT * FROM vw_credito_social ORDER BY ano, uf")})
            # arquivos estáticos
            file = STATIC_DIR / ("index.html" if path == "/" else path.lstrip("/"))
            if file.resolve().parent == STATIC_DIR.resolve() and file.is_file():
                body = file.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", CONTENT_TYPES.get(file.suffix, "application/octet-stream"))
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return self.wfile.write(body)
            self.send_json({"erro": "não encontrado"}, 404)
        except Exception as error:
            self.send_json({"erro": str(error).splitlines()[0] if str(error) else repr(error)}, 500)

    def do_POST(self):
        path = self.path.split("?")[0]
        try:
            if path.startswith("/api/executar/"):
                step_id = path.rsplit("/", 1)[-1]
                if step_id not in STEP_BY_ID:
                    return self.send_json({"erro": "passo desconhecido"}, 404)
                return self.send_json(start_job([step_id]))
            if path == "/api/ia/leitura":
                carregar_env()
                try:
                    return self.send_json(leitura_ia(int(self.read_json().get("ano") or 0)))
                except ValueError as error:
                    return self.send_json({"erro": str(error)}, 400)
            if path == "/api/executar-todos":
                options = self.read_json()
                ids = [s["id"] for s in STEPS
                       if (options.get("completo") or not s["lento"])
                       and (options.get("terraform") or s["id"] != "terraform")]
                return self.send_json(start_job(ids))
            self.send_json({"erro": "não encontrado"}, 404)
        except RuntimeError as error:
            self.send_json({"erro": str(error)}, 409)
        except Exception as error:
            self.send_json({"erro": str(error).splitlines()[0] if str(error) else repr(error)}, 500)


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    url = f"http://{HOST}:{PORT}"
    print(f"Dashboard rodando em {url}  (Ctrl+C para encerrar)")
    if "--sem-navegador" not in sys.argv:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nEncerrado.")


if __name__ == "__main__":
    main()

// Dashboard da pipeline de crédito MEI (React 18 + Chart.js, sem etapa de build).
// O JSX é convertido no próprio navegador pelo Babel; os dados vêm de dashboard/server.py.
const { useState, useEffect, useMemo, useRef, useCallback } = React;

// ---------------------------------------------------------------------
// Utilidades
// ---------------------------------------------------------------------
const REGIOES = ["Norte", "Nordeste", "Centro-Oeste", "Sudeste", "Sul"];
const COR_REGIAO = {
  "Norte": "#2a9d8f", "Nordeste": "#e76f51", "Centro-Oeste": "#d4a017",
  "Sudeste": "#3a5a80", "Sul": "#8e6cc2",
};
const num = (v) => (v === null || v === undefined || v === "" ? null : Number(v));
const fmt = (v, d = 1) => (v === null || Number.isNaN(v) ? "–" :
  v.toLocaleString("pt-BR", { minimumFractionDigits: d, maximumFractionDigits: d }));
const fmtMi = (v) => (v === null ? "–" : `R$ ${fmt(v / 1e6, 1)} mi`);
const fmtPct = (v, d = 1) => (v === null ? "–" : `${fmt(v, d)}%`);
const sum = (arr, f) => arr.reduce((acc, x) => acc + (f(x) || 0), 0);

async function api(path, options) {
  const res = await fetch(path, options);
  const data = await res.json();
  if (!res.ok) throw new Error(data.erro || `HTTP ${res.status}`);
  return data;
}

function pearson(xs, ys) {
  const n = xs.length;
  if (n < 3) return null;
  const mx = sum(xs, (x) => x) / n, my = sum(ys, (y) => y) / n;
  let sxy = 0, sxx = 0, syy = 0;
  for (let i = 0; i < n; i++) {
    sxy += (xs[i] - mx) * (ys[i] - my);
    sxx += (xs[i] - mx) ** 2;
    syy += (ys[i] - my) ** 2;
  }
  return sxx && syy ? sxy / Math.sqrt(sxx * syy) : null;
}

function ranks(values) {
  const order = values.map((v, i) => [v, i]).sort((a, b) => a[0] - b[0]);
  const r = new Array(values.length);
  for (let i = 0; i < order.length;) {
    let j = i;
    while (j + 1 < order.length && order[j + 1][0] === order[i][0]) j++;
    const avg = (i + j) / 2 + 1;
    for (let k = i; k <= j; k++) r[order[k][1]] = avg;
    i = j + 1;
  }
  return r;
}
const spearman = (xs, ys) => pearson(ranks(xs), ranks(ys));

function interpretar(r) {
  if (r === null) return "sem dados suficientes";
  const a = Math.abs(r);
  const forca = a < 0.3 ? "fraca" : a < 0.6 ? "moderada" : "forte";
  return a < 0.1 ? "praticamente nenhuma relação linear" : `correlação ${forca} ${r > 0 ? "positiva" : "negativa"}`;
}

function regressao(xs, ys) {
  const n = xs.length;
  const mx = sum(xs, (x) => x) / n, my = sum(ys, (y) => y) / n;
  let sxy = 0, sxx = 0;
  for (let i = 0; i < n; i++) { sxy += (xs[i] - mx) * (ys[i] - my); sxx += (xs[i] - mx) ** 2; }
  const b = sxx ? sxy / sxx : 0;
  return { a: my - b * mx, b };
}

// Agrega linhas UF/ano por uma chave (ano ou ano+região)
function agregar(linhas, chave) {
  const grupos = new Map();
  for (const l of linhas) {
    const k = chave(l);
    if (!grupos.has(k)) grupos.set(k, []);
    grupos.get(k).push(l);
  }
  return [...grupos.entries()].map(([k, ls]) => {
    const carteira = sum(ls, (l) => num(l.carteira_ativa));
    const inad = sum(ls, (l) => num(l.carteira_inadimplencia));
    const pop = sum(ls, (l) => num(l.populacao_ibge));
    return { chave: k, carteira, inad, pop, porHab: pop ? carteira / pop : null, taxa: carteira ? (100 * inad) / carteira : null };
  });
}

// ---------------------------------------------------------------------
// Gráfico (Chart.js) como componente React
// ---------------------------------------------------------------------
Chart.defaults.font.family = '"Segoe UI", system-ui, sans-serif';
Chart.defaults.color = "#5d6676";
Chart.defaults.borderColor = "#e9ecf0";
Chart.defaults.plugins.legend.labels.boxWidth = 12;

function ChartBox({ config, height = 300 }) {
  const canvas = useRef(null);
  useEffect(() => {
    const chart = new Chart(canvas.current, {
      ...config,
      options: { responsive: true, maintainAspectRatio: false, ...config.options },
    });
    return () => chart.destroy();
  }, [config]);
  return <div style={{ position: "relative", height }}><canvas ref={canvas} /></div>;
}

// ---------------------------------------------------------------------
// Aba 1: Pipeline
// ---------------------------------------------------------------------
function PipelineTab({ onFinish }) {
  const [passos, setPassos] = useState([]);
  const [job, setJob] = useState(null);
  const [ultimo, setUltimo] = useState({});
  const [completo, setCompleto] = useState(false);
  const [terraform, setTerraform] = useState(false);
  const [erro, setErro] = useState("");
  const consoleRef = useRef(null);
  const rodando = job && job.status === "executando";

  useEffect(() => { api("/api/passos").then(setPassos).catch((e) => setErro(e.message)); }, []);

  useEffect(() => {
    if (!rodando) return;
    const timer = setInterval(async () => {
      try {
        const atual = await api(`/api/jobs/${job.id}`);
        setJob(atual);
        setUltimo((u) => {
          const novo = { ...u };
          atual.passos.forEach((p) => { if (p.status !== "pendente") novo[p.id] = p; });
          return novo;
        });
        if (atual.status !== "executando") onFinish();
      } catch (e) { setErro(e.message); }
    }, 700);
    return () => clearInterval(timer);
  }, [rodando, job && job.id]);

  useEffect(() => {
    if (consoleRef.current) consoleRef.current.scrollTop = consoleRef.current.scrollHeight;
  }, [job && job.log.length]);

  const iniciar = async (caminho, corpo) => {
    setErro("");
    try {
      const novo = await api(caminho, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo || {}) });
      setJob(novo);
    } catch (e) { setErro(e.message); }
  };

  const rotulo = { ok: "concluído", erro: "falhou", executando: "executando...", pulado: "pulado", pendente: "na fila" };
  // estado do passo: o do job atual (se fizer parte dele) ou o da última execução
  const estado = (id) => (job && job.passos.find((x) => x.id === id)) || ultimo[id];

  return (
    <>
      <div className="card">
        <h2>Executar a pipeline completa</h2>
        <p className="hint">Roda os passos em ordem e para no primeiro erro. Sem as opções abaixo, usa os CSVs já tratados (leva segundos).</p>
        <div className="runall">
          <button className="btn primary" disabled={rodando} onClick={() => iniciar("/api/executar-todos", { completo, terraform })}>
            {rodando ? "Executando..." : "▶ Executar todos os passos"}
          </button>
          <label><input type="checkbox" checked={completo} onChange={(e) => setCompleto(e.target.checked)} /> incluir download e tratamento (lento, ~1 GB)</label>
          <label><input type="checkbox" checked={terraform} onChange={(e) => setTerraform(e.target.checked)} /> incluir Terraform</label>
        </div>
        {erro && <p className="hint down" style={{ marginTop: 10 }}>{erro}</p>}
      </div>

      <div className="section-title">Passos, um a um</div>
      <div className="grid g3">
        {passos.map((p, i) => {
          const st = estado(p.id);
          return (
            <div className="card step" key={p.id}>
              <div className="head"><span className="num">{i + 1}</span><h3>{p.titulo}</h3></div>
              <p>{p.descricao}</p>
              <div className="foot">
                <button className="btn" disabled={rodando} onClick={() => iniciar(`/api/executar/${p.id}`)}>Executar</button>
                {p.lento && <span className="pill lento">lento</span>}
                {st && <span className={`pill ${st.status}`}>{rotulo[st.status]}{st.duracao !== undefined ? ` · ${st.duracao}s` : ""}</span>}
              </div>
            </div>
          );
        })}
      </div>

      <div className="section-title">Saída da execução</div>
      <div className="card">
        <pre className="console" ref={consoleRef}>
          {job ? job.log.join("\n") : "Clique em um botão acima para executar. A saída dos scripts aparece aqui em tempo real."}
        </pre>
        {job && job.status !== "executando" && (
          <p className={`hint ${job.status === "ok" ? "up" : "down"}`} style={{ margin: "10px 0 0" }}>
            {job.status === "ok" ? "✔ Execução concluída com sucesso. Os gráficos foram atualizados." : "✖ A execução parou com erro. Veja a mensagem acima."}
          </p>
        )}
      </div>
    </>
  );
}

// ---------------------------------------------------------------------
// Aba 2: Análise do crédito
// ---------------------------------------------------------------------
function AnaliseTab({ credito }) {
  if (!credito.length) return <div className="card empty">Sem dados. Execute o passo “Carregar no PostgreSQL” na aba Pipeline.</div>;
  return <AnaliseConteudo credito={credito} />;
}

// Texto da IA: uma linha por tópico, com **negrito** simples
function TextoIA({ texto }) {
  const linhas = texto.split("\n").map((l) => l.replace(/^\s*([-*•]|\d+[.)])\s*/, "").trim()).filter(Boolean);
  return (
    <ul className="insights">
      {linhas.map((l, i) => <li key={i}>{l.split(/\*\*(.+?)\*\*/g).map((parte, j) => (j % 2 ? <b key={j}>{parte}</b> : parte))}</li>)}
    </ul>
  );
}

function AnaliseConteudo({ credito }) {
  const anos = useMemo(() => [...new Set(credito.map((l) => l.ano))].sort(), [credito]);
  const [ano, setAno] = useState(null);
  const anoSel = ano || anos[anos.length - 1];
  const [modo, setModo] = useState("auto");          // "auto" = regras fixas | "ia" = texto da IA
  const [ia, setIa] = useState({ carregando: false, texto: "", erro: "", modelo: "" });
  useEffect(() => { setModo("auto"); setIa({ carregando: false, texto: "", erro: "", modelo: "" }); }, [anoSel]);

  const pedirIA = async () => {
    setModo("ia");
    setIa({ carregando: true, texto: "", erro: "", modelo: "" });
    try {
      const r = await api("/api/ia/leitura", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ano: anoSel }) });
      setIa({ carregando: false, texto: r.texto, erro: "", modelo: `${r.modelo} via ${r.provedor}` });
    } catch (e) {
      setModo("auto");
      setIa({ carregando: false, texto: "", erro: e.message, modelo: "" });
    }
  };

  const nacional = useMemo(() => agregar(credito, (l) => l.ano).sort((a, b) => a.chave - b.chave), [credito]);
  const porRegiao = useMemo(() => agregar(credito, (l) => `${l.ano}|${l.regiao}`), [credito]);
  const reg = (a, r) => porRegiao.find((x) => x.chave === `${a}|${r}`) || {};

  const atual = nacional.find((n) => n.chave === anoSel);
  const anterior = nacional.find((n) => n.chave === anoSel - 1);
  const primeiro = nacional[0];
  const doAno = credito.filter((l) => l.ano === anoSel);
  const ranking = [...doAno].sort((a, b) => num(b.credito_por_habitante) - num(a.credito_por_habitante));
  const porTaxa = [...doAno].sort((a, b) => num(b.taxa_inadimplencia_percentual) - num(a.taxa_inadimplencia_percentual));
  const ne = reg(anoSel, "Nordeste");
  const picoTaxa = [...nacional].sort((a, b) => b.taxa - a.taxa)[0];
  const variacao = (atual.carteira / primeiro.carteira - 1) * 100;
  const varAno = anterior ? (atual.carteira / anterior.carteira - 1) * 100 : null;

  const graficos = useMemo(() => ({
    evolucao: {
      type: "bar",
      data: {
        labels: nacional.map((n) => n.chave),
        datasets: [
          { type: "bar", label: "Carteira ativa (R$ mi)", data: nacional.map((n) => n.carteira / 1e6), backgroundColor: "#9db8ec", yAxisID: "y" },
          { type: "line", label: "Inadimplência (%)", data: nacional.map((n) => n.taxa), borderColor: "#b42318", backgroundColor: "#b42318", yAxisID: "y1", tension: 0.3 },
        ],
      },
      options: { scales: { y: { title: { display: true, text: "R$ milhões" } }, y1: { position: "right", grid: { drawOnChartArea: false }, title: { display: true, text: "% da carteira" } } } },
    },
    porHab: {
      type: "line",
      data: { labels: anos, datasets: REGIOES.map((r) => ({ label: r, data: anos.map((a) => reg(a, r).porHab), borderColor: COR_REGIAO[r], backgroundColor: COR_REGIAO[r], tension: 0.3 })) },
      options: { scales: { y: { title: { display: true, text: "R$ por habitante" } } } },
    },
    taxaRegiao: {
      type: "line",
      data: { labels: anos, datasets: REGIOES.map((r) => ({ label: r, data: anos.map((a) => reg(a, r).taxa), borderColor: COR_REGIAO[r], backgroundColor: COR_REGIAO[r], tension: 0.3 })) },
      options: { scales: { y: { title: { display: true, text: "% da carteira inadimplente" } } } },
    },
    participacao: {
      type: "bar",
      data: {
        labels: REGIOES,
        datasets: [
          { label: "% da carteira", data: REGIOES.map((r) => (100 * reg(anoSel, r).carteira) / atual.carteira), backgroundColor: REGIOES.map((r) => COR_REGIAO[r]) },
          { label: "% da população", data: REGIOES.map((r) => (100 * reg(anoSel, r).pop) / atual.pop), backgroundColor: "#cfd5de" },
        ],
      },
      options: { scales: { y: { title: { display: true, text: "%" } } } },
    },
    ranking: {
      type: "bar",
      data: { labels: ranking.map((l) => l.uf), datasets: [{ label: "Crédito por habitante (R$)", data: ranking.map((l) => num(l.credito_por_habitante)), backgroundColor: ranking.map((l) => COR_REGIAO[l.regiao]) }] },
      options: { plugins: { legend: { display: false }, tooltip: { callbacks: { title: (it) => `${ranking[it[0].dataIndex].nome_uf} (${ranking[it[0].dataIndex].regiao})` } } } },
    },
  }), [credito, anoSel]);

  return (
    <>
      <div className="controls" style={{ marginBottom: 14 }}>
        <label>Ano de referência
          <select value={anoSel} onChange={(e) => setAno(Number(e.target.value))}>{anos.map((a) => <option key={a}>{a}</option>)}</select>
        </label>
      </div>

      <div className="grid g5">
        <div className="card kpi"><div className="label">Carteira ativa ({anoSel})</div><div className="value">{fmtMi(atual.carteira)}</div>
          <div className={`delta ${varAno > 0 ? "up" : "down"}`}>{varAno === null ? "primeiro ano da série" : `${varAno > 0 ? "▲" : "▼"} ${fmtPct(Math.abs(varAno))} vs ${anoSel - 1}`}</div></div>
        <div className="card kpi"><div className="label">Inadimplência nacional</div><div className="value">{fmtPct(atual.taxa, 2)}</div><div className="delta">da carteira ativa</div></div>
        <div className="card kpi"><div className="label">Crédito por habitante</div><div className="value">R$ {fmt(atual.porHab, 2)}</div><div className="delta">média Brasil</div></div>
        <div className="card kpi"><div className="label">Maior crédito/hab.</div><div className="value">{ranking[0].uf}</div><div className="delta">R$ {fmt(num(ranking[0].credito_por_habitante), 2)} por habitante</div></div>
        <div className="card kpi"><div className="label">Participação do Nordeste</div><div className="value">{fmtPct((100 * ne.carteira) / atual.carteira, 0)}</div><div className="delta">com {fmtPct((100 * ne.pop) / atual.pop, 0)} da população</div></div>
      </div>

      <div className="card" style={{ marginTop: 14 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap", marginBottom: 8 }}>
          <h2 style={{ margin: 0 }}>Leitura rápida {modo === "ia" ? "(IA)" : "(automática)"}</h2>
          <span style={{ marginLeft: "auto", display: "flex", gap: 8 }}>
            {modo === "ia" && <button className="btn" onClick={() => setModo("auto")}>Ver leitura automática</button>}
            <button className="btn primary" disabled={ia.carregando} onClick={pedirIA}>{ia.carregando ? "Analisando..." : "Analisar com IA"}</button>
          </span>
        </div>
        {ia.erro && <p className="hint down">IA indisponível: {ia.erro} Mostrando a leitura automática.</p>}
        {modo === "ia" && ia.carregando && <p className="hint">Enviando o resumo dos dados de {anoSel} para a IA...</p>}
        {modo === "ia" && ia.texto && (<>
          <TextoIA texto={ia.texto} />
          <p className="hint" style={{ margin: "8px 0 0" }}>Gerado por {ia.modelo} a partir de dados agregados do banco. Confira os números com os gráficos abaixo.</p>
        </>)}
        {modo === "auto" && <ul className="insights">
          <li>A carteira de microcrédito para MEI {variacao >= 0 ? "cresceu" : "caiu"} <b>{fmtPct(Math.abs(variacao))}</b> entre {primeiro.chave} e {anoSel} ({fmtMi(primeiro.carteira)} → {fmtMi(atual.carteira)}).</li>
          <li>Em {anoSel}, o Nordeste concentra <b>{fmtPct((100 * ne.carteira) / atual.carteira, 0)}</b> da carteira tendo {fmtPct((100 * ne.pop) / atual.pop, 0)} da população: o microcrédito é fortemente regionalizado.</li>
          <li>O pico de inadimplência da série foi em <b>{picoTaxa.chave}</b> ({fmtPct(picoTaxa.taxa, 2)} da carteira).</li>
          <li>Em {anoSel}, a maior taxa de inadimplência é de <b>{porTaxa[0].nome_uf}</b> ({fmtPct(num(porTaxa[0].taxa_inadimplencia_percentual), 2)}) e a menor, de <b>{porTaxa[porTaxa.length - 1].nome_uf}</b> ({fmtPct(num(porTaxa[porTaxa.length - 1].taxa_inadimplencia_percentual), 2)}).</li>
        </ul>}
      </div>

      <div className="grid g2" style={{ marginTop: 14 }}>
        <div className="card"><h2>Evolução nacional</h2><p className="hint">Saldo da carteira em 31/12 (barras) e % inadimplente (linha).</p><ChartBox config={graficos.evolucao} /></div>
        <div className="card"><h2>Carteira x população por região ({anoSel})</h2><p className="hint">Quando a barra colorida supera a cinza, a região tem mais crédito do que seu peso populacional.</p><ChartBox config={graficos.participacao} /></div>
        <div className="card"><h2>Crédito por habitante, por região</h2><p className="hint">Carteira ativa dividida pela população (R$).</p><ChartBox config={graficos.porHab} /></div>
        <div className="card"><h2>Inadimplência por região</h2><p className="hint">% da carteira ativa em atraso.</p><ChartBox config={graficos.taxaRegiao} /></div>
      </div>
      <div className="card" style={{ marginTop: 14 }}>
        <h2>Ranking das UFs: crédito por habitante ({anoSel})</h2>
        <p className="hint">Cores por região: {REGIOES.map((r) => <span key={r} style={{ marginRight: 10 }}><span className="dot" style={{ background: COR_REGIAO[r] }} />{r}</span>)}</p>
        <ChartBox config={graficos.ranking} height={320} />
      </div>
    </>
  );
}

// ---------------------------------------------------------------------
// Aba 3: Indicadores sociais e correlação
// ---------------------------------------------------------------------
const INDICADORES = {
  pct_mulheres: { nome: "% de mulheres na população", un: "%" },
  pct_60_mais: { nome: "% de idosos (60+)", un: "%" },
  pct_0_14: { nome: "% de jovens (0–14)", un: "%" },
  razao_dependencia: { nome: "Razão de dependência", un: "por 100" },
  indice_envelhecimento: { nome: "Índice de envelhecimento", un: "idosos/100 jovens" },
};
const METRICAS = {
  credito_por_habitante: { nome: "Crédito MEI por habitante (R$)" },
  taxa_inadimplencia_percentual: { nome: "Taxa de inadimplência (%)" },
};

function SocialTab({ social, onRun }) {
  if (!social.disponivel || !social.linhas.length) {
    return (
      <div className="card empty">
        <h2>Indicadores sociais ainda não carregados</h2>
        <p>Execute o passo <b>“Indicadores sociais”</b>: ele usa a planilha do IBGE (população por sexo e idade) e grava os indicadores no banco.</p>
        <button className="btn primary" onClick={onRun}>Ir para a aba Pipeline</button>
      </div>
    );
  }
  return <SocialConteudo social={social} />;
}

function SocialConteudo({ social }) {
  const anos = useMemo(() => [...new Set(social.linhas.map((l) => l.ano))].sort(), [social]);
  const [ano, setAno] = useState(null);
  const [x, setX] = useState("pct_mulheres");
  const [y, setY] = useState("credito_por_habitante");
  const [semNE, setSemNE] = useState(false);
  const anoSel = ano || anos[anos.length - 1];

  const base = social.linhas.filter((l) => l.ano === anoSel && (!semNE || l.regiao !== "Nordeste"));
  const xs = base.map((l) => num(l[x])), ys = base.map((l) => num(l[y]));
  const r = pearson(xs, ys), rho = spearman(xs, ys);
  const { a, b } = regressao(xs, ys);
  const minX = Math.min(...xs), maxX = Math.max(...xs);

  const dispersao = useMemo(() => ({
    type: "scatter",
    data: {
      datasets: [
        ...REGIOES.map((reg) => ({
          label: reg, backgroundColor: COR_REGIAO[reg], pointRadius: 6, pointHoverRadius: 8,
          data: base.filter((l) => l.regiao === reg).map((l) => ({ x: num(l[x]), y: num(l[y]), uf: l.nome_uf })),
        })),
        { type: "line", label: "Tendência linear", data: [{ x: minX, y: a + b * minX }, { x: maxX, y: a + b * maxX }],
          borderColor: "#5d6676", borderDash: [6, 4], pointRadius: 0, borderWidth: 1.5 },
      ],
    },
    options: {
      scales: { x: { title: { display: true, text: INDICADORES[x].nome } }, y: { title: { display: true, text: METRICAS[y].nome } } },
      plugins: { tooltip: { callbacks: { label: (c) => c.raw.uf ? `${c.raw.uf}: ${fmt(c.raw.x, 2)} | ${fmt(c.raw.y, 2)}` : "" } } },
    },
  }), [social, anoSel, x, y, semNE]);

  const matriz = Object.keys(INDICADORES).map((ind) => ({
    ind, valores: Object.keys(METRICAS).map((m) => pearson(base.map((l) => num(l[ind])), base.map((l) => num(l[m])))),
  }));
  const corCelula = (v) => v === null ? "transparent" : v > 0 ? `rgba(31,95,214,${Math.abs(v) * 0.55})` : `rgba(180,35,24,${Math.abs(v) * 0.55})`;

  const regioes = REGIOES.map((reg) => {
    const ls = social.linhas.filter((l) => l.ano === anoSel && l.regiao === reg);
    const pop = sum(ls, (l) => num(l.populacao_total));
    const media = (campo) => sum(ls, (l) => num(l[campo]) * num(l.populacao_total)) / pop;
    const carteira = sum(ls, (l) => num(l.carteira_ativa));
    // taxa da região = inadimplência total / carteira total (média ponderada pela carteira)
    const taxa = sum(ls, (l) => num(l.taxa_inadimplencia_percentual) * num(l.carteira_ativa)) / carteira;
    return { reg, mulheres: media("pct_mulheres"), idosos: media("pct_60_mais"), dep: media("razao_dependencia"),
             porHab: carteira / pop, taxa };
  });

  return (
    <>
      <div className="controls" style={{ marginBottom: 14 }}>
        <label>Ano<select value={anoSel} onChange={(e) => setAno(Number(e.target.value))}>{anos.map((v) => <option key={v}>{v}</option>)}</select></label>
        <label>Indicador social (eixo X)<select value={x} onChange={(e) => setX(e.target.value)}>{Object.entries(INDICADORES).map(([k, v]) => <option key={k} value={k}>{v.nome}</option>)}</select></label>
        <label>Métrica de crédito (eixo Y)<select value={y} onChange={(e) => setY(e.target.value)}>{Object.entries(METRICAS).map(([k, v]) => <option key={k} value={k}>{v.nome}</option>)}</select></label>
        <label style={{ flexDirection: "row", alignItems: "center", gap: 6 }}><input type="checkbox" checked={semNE} onChange={(e) => setSemNE(e.target.checked)} /> excluir o Nordeste (testar efeito regional)</label>
      </div>

      <div className="grid" style={{ gridTemplateColumns: "minmax(0,2.2fr) minmax(0,1fr)" }}>
        <div className="card"><h2>{INDICADORES[x].nome} × {METRICAS[y].nome}</h2><p className="hint">Cada ponto é uma UF em {anoSel}; cor = região. Passe o mouse para ver o estado.</p><ChartBox config={dispersao} height={380} /></div>
        <div className="card">
          <h2>Força da relação</h2>
          <p className="hint">{base.length} UFs em {anoSel}</p>
          <div className="label hint" style={{ margin: 0 }}>Pearson (r)</div><div className="stat">{fmt(r, 2)}</div>
          <div className="label hint" style={{ margin: "8px 0 0" }}>Spearman (ρ, por postos)</div><div className="stat">{fmt(rho, 2)}</div>
          <p style={{ marginTop: 12 }}>Leitura: <b>{interpretar(r)}</b>{Math.abs(r - rho) > 0.25 ? "; a diferença entre r e ρ indica que poucos estados extremos influenciam o resultado." : "."}</p>
          <div className="note">Correlação não é causalidade. Com 27 UFs, a região costuma explicar mais do que o indicador: marque “excluir o Nordeste” para ver se a relação se mantém.</div>
        </div>
      </div>

      <div className="grid g2" style={{ marginTop: 14 }}>
        <div className="card">
          <h2>Matriz de correlação (Pearson, {anoSel})</h2>
          <p className="hint">Azul = relação positiva, vermelho = negativa; quanto mais forte a cor, mais forte a relação.</p>
          <table>
            <thead><tr><th>Indicador social</th>{Object.values(METRICAS).map((m) => <th key={m.nome} className="num-cell">{m.nome}</th>)}</tr></thead>
            <tbody>{matriz.map((linha) => (
              <tr key={linha.ind}><td>{INDICADORES[linha.ind].nome}</td>
                {linha.valores.map((v, i) => <td key={i} className="num-cell" style={{ background: corCelula(v) }}>{fmt(v, 2)}</td>)}</tr>
            ))}</tbody>
          </table>
        </div>
        <div className="card">
          <h2>Perfil por região ({anoSel})</h2>
          <p className="hint">Médias ponderadas pela população de cada UF.</p>
          <table>
            <thead><tr><th>Região</th><th className="num-cell">% mulheres</th><th className="num-cell">% 60+</th><th className="num-cell">Dependência</th><th className="num-cell">Crédito/hab.</th><th className="num-cell">Inadimpl.</th></tr></thead>
            <tbody>{regioes.map((g) => (
              <tr key={g.reg}><td><span className="dot" style={{ background: COR_REGIAO[g.reg] }} />{g.reg}</td>
                <td className="num-cell">{fmt(g.mulheres, 1)}</td><td className="num-cell">{fmt(g.idosos, 1)}</td><td className="num-cell">{fmt(g.dep, 1)}</td>
                <td className="num-cell">R$ {fmt(g.porHab, 2)}</td><td className="num-cell">{fmtPct(g.taxa, 2)}</td></tr>
            ))}</tbody>
          </table>
        </div>
      </div>
      <p className="hint" style={{ marginTop: 12 }}>Fonte dos indicadores: IBGE, Projeções da População (revisão 2024), por sexo e idade. O SCR.data não informa o sexo do tomador; os indicadores descrevem a população da UF, não os clientes de crédito.</p>
    </>
  );
}

// ---------------------------------------------------------------------
// Aba 4: Análise social (ODS 5 e ODS 18)
// ---------------------------------------------------------------------
// Taxa de um grupo a partir das contagens (soma das UFs): informais/ocupados ou desocupados/força
const taxaGrupo = (ls, num_, den) => {
  const validas = ls.filter((l) => num(l[num_]) !== null && num(l[den]) !== null);
  const d = sum(validas, (l) => num(l[den]));
  return d ? (100 * sum(validas, (l) => num(l[num_]))) / d : null;
};
const infl = (ls, g) => taxaGrupo(ls, `informais_mil_${g}`, `ocupados_mil_${g}`);
const deso = (ls, g) => taxaGrupo(ls, `desocupados_mil_${g}`, `forca_mil_${g}`);

// Dispersão por UF com correlação e linha de tendência
function DispersaoUF({ linhas, x, y, nomeX, nomeY, altura = 320 }) {
  const pontos = linhas.filter((l) => x(l) !== null && num(l[y]) !== null && !Number.isNaN(x(l)));
  const xs = pontos.map(x), ys = pontos.map((l) => num(l[y]));
  const r = pearson(xs, ys), rho = spearman(xs, ys);
  const config = useMemo(() => {
    const { a, b } = regressao(xs, ys);
    const minX = Math.min(...xs), maxX = Math.max(...xs);
    return {
      type: "scatter",
      data: {
        datasets: [
          ...REGIOES.map((reg) => ({
            label: reg, backgroundColor: COR_REGIAO[reg], pointRadius: 6, pointHoverRadius: 8,
            data: pontos.filter((l) => l.regiao === reg).map((l) => ({ x: x(l), y: num(l[y]), uf: l.nome_uf })),
          })),
          { type: "line", label: "Tendência", data: [{ x: minX, y: a + b * minX }, { x: maxX, y: a + b * maxX }],
            borderColor: "#5d6676", borderDash: [6, 4], pointRadius: 0, borderWidth: 1.5 },
        ],
      },
      options: {
        scales: { x: { title: { display: true, text: nomeX } }, y: { title: { display: true, text: nomeY } } },
        plugins: { tooltip: { callbacks: { label: (c) => (c.raw.uf ? `${c.raw.uf}: ${fmt(c.raw.x, 1)} | ${fmt(c.raw.y, 2)}` : "") } } },
      },
    };
  }, [linhas, nomeX, nomeY]);
  return (
    <>
      <ChartBox config={config} height={altura} />
      <p className="hint" style={{ margin: "8px 0 0" }}>
        Pearson r = <b>{fmt(r, 2)}</b> · Spearman ρ = <b>{fmt(rho, 2)}</b> · {pontos.length} UFs → {interpretar(r)}
        {r !== null && rho !== null && Math.abs(r - rho) > 0.25 ? " (puxada por poucos estados extremos)" : ""}.
      </p>
    </>
  );
}

function OdsTab({ ods, onRun }) {
  if (!ods.disponivel || !ods.linhas.length) {
    return (
      <div className="card empty">
        <h2>Indicadores das ODS 5 e 18 ainda não carregados</h2>
        <p>Execute o passo <b>“Indicadores ODS 5 e 18”</b>: ele baixa do IBGE (PNAD Contínua) a informalidade e a desocupação por sexo e por cor ou raça em cada UF.</p>
        <button className="btn primary" onClick={onRun}>Ir para a aba Pipeline</button>
      </div>
    );
  }
  return <OdsConteudo linhas={ods.linhas} />;
}

function OdsConteudo({ linhas }) {
  const anos = useMemo(() => [...new Set(linhas.map((l) => l.ano))].sort(), [linhas]);
  const [ano, setAno] = useState(null);
  const anoSel = ano || anos[anos.length - 1];
  const doAno = linhas.filter((l) => l.ano === anoSel);
  const porAno = (a) => linhas.filter((l) => l.ano === a);
  const porRegiao = (r) => doAno.filter((l) => l.regiao === r);
  const tri = doAno[0] ? doAno[0].trimestre_referencia : "";

  // Brasil no ano (soma das UFs)
  const carteira = sum(doAno, (l) => num(l.carteira_ativa));
  const informais = sum(doAno, (l) => num(l.informais_mil_total)) * 1000;
  const infTot = infl(doAno, "total"), infM = infl(doAno, "mulheres"), infH = infl(doAno, "homens");
  const infB = infl(doAno, "branca"), infPP = infl(doAno, "preta_parda");
  const desM = deso(doAno, "mulheres"), desH = deso(doAno, "homens"), desB = deso(doAno, "branca"), desPP = deso(doAno, "preta_parda");
  const pctMulInf = (100 * sum(doAno, (l) => num(l.informais_mil_mulheres))) / sum(doAno, (l) => num(l.informais_mil_total));
  const pctPPInf = (100 * sum(doAno, (l) => num(l.informais_mil_preta_parda))) / sum(doAno, (l) => num(l.informais_mil_total));
  const pctPPPop = (100 * sum(doAno, (l) => num(l.populacao_mil_preta_parda))) / sum(doAno, (l) => num(l.populacao_mil_total));
  const rankingInformal = [...doAno].filter((l) => num(l.credito_por_informal) !== null)
    .sort((a, b) => num(b.credito_por_informal) - num(a.credito_por_informal));

  const graficos = useMemo(() => {
    const linhaTempo = (series) => ({
      type: "line",
      data: { labels: anos, datasets: series.map(([rotulo, f, cor, tracejado]) => ({
        label: rotulo, data: anos.map((a) => f(porAno(a))), borderColor: cor, backgroundColor: cor, tension: 0.3, borderDash: tracejado ? [6, 4] : [] })) },
      options: { scales: { y: { title: { display: true, text: "%" } } } },
    });
    const barrasRegiao = (series) => ({
      type: "bar",
      data: { labels: REGIOES, datasets: series.map(([rotulo, f, cor]) => ({ label: rotulo, data: REGIOES.map((r) => f(porRegiao(r))), backgroundColor: cor })) },
      options: { scales: { y: { title: { display: true, text: "% dos ocupados na informalidade" } } } },
    });
    return {
      ranking: {
        type: "bar",
        data: { labels: rankingInformal.map((l) => l.uf), datasets: [{ label: "Microcrédito por trabalhador informal (R$)", data: rankingInformal.map((l) => num(l.credito_por_informal)), backgroundColor: rankingInformal.map((l) => COR_REGIAO[l.regiao]) }] },
        options: { plugins: { legend: { display: false } } },
      },
      generoRegiao: barrasRegiao([["Mulheres", (ls) => infl(ls, "mulheres"), "#b0418f"], ["Homens", (ls) => infl(ls, "homens"), "#3a5a80"]]),
      generoTempo: linhaTempo([
        ["Informalidade – mulheres", (ls) => infl(ls, "mulheres"), "#b0418f"], ["Informalidade – homens", (ls) => infl(ls, "homens"), "#3a5a80"],
        ["Desocupação – mulheres", (ls) => deso(ls, "mulheres"), "#b0418f", true], ["Desocupação – homens", (ls) => deso(ls, "homens"), "#3a5a80", true]]),
      racaRegiao: barrasRegiao([["Pretos ou pardos", (ls) => infl(ls, "preta_parda"), "#8a5a2b"], ["Brancos", (ls) => infl(ls, "branca"), "#c9b79c"]]),
      racaTempo: linhaTempo([
        ["Informalidade – pretos ou pardos", (ls) => infl(ls, "preta_parda"), "#8a5a2b"], ["Informalidade – brancos", (ls) => infl(ls, "branca"), "#b39b74"],
        ["Desocupação – pretos ou pardos", (ls) => deso(ls, "preta_parda"), "#8a5a2b", true], ["Desocupação – brancos", (ls) => deso(ls, "branca"), "#b39b74", true]]),
    };
  }, [linhas, anoSel]);

  const kpi = (rotulo, valor, detalhe) => (
    <div className="card kpi"><div className="label">{rotulo}</div><div className="value">{valor}</div><div className="delta">{detalhe}</div></div>
  );
  const gapGenero = (l) => num(l.taxa_informalidade_mulheres) - num(l.taxa_informalidade_homens);
  const gapRaca = (l) => num(l.taxa_informalidade_preta_parda) - num(l.taxa_informalidade_branca);

  return (
    <>
      <div className="controls" style={{ marginBottom: 14 }}>
        <label>Ano<select value={anoSel} onChange={(e) => setAno(Number(e.target.value))}>{anos.map((a) => <option key={a}>{a}</option>)}</select></label>
        <p className="hint" style={{ margin: 0 }}>Mercado de trabalho: IBGE, PNAD Contínua, {tri} · Crédito: BCB SCR.data, 31/12/{anoSel}</p>
      </div>

      <div className="note" style={{ marginBottom: 14 }}>
        <b>Como ler esta aba.</b> A <b>taxa de informalidade</b> é a chance de uma pessoa ocupada estar sem carteira ou trabalhando por conta própria sem CNPJ, que é o
        público potencial do MEI e do microcrédito. Não existe dado público de quem pegou o microcrédito por sexo ou cor ou raça: as comparações são <b>entre estados</b>
        e não entre pessoas (risco de falácia ecológica).
      </div>

      <div className="section-title">Microcrédito e informalidade</div>
      <div className="grid g5">
        {kpi(`Informalidade (Brasil, ${anoSel})`, fmtPct(infTot), "dos ocupados")}
        {kpi("Trabalhadores informais", `${fmt(informais / 1e6, 1)} mi`, "público potencial")}
        {kpi("Microcrédito por informal", `R$ ${fmt(carteira / informais, 2)}`, "carteira MEI ÷ informais")}
        {kpi("Maior crédito por informal", rankingInformal[0] ? rankingInformal[0].uf : "–", rankingInformal[0] ? `R$ ${fmt(num(rankingInformal[0].credito_por_informal), 2)}` : "")}
        {kpi("Menor crédito por informal", rankingInformal.length ? rankingInformal[rankingInformal.length - 1].uf : "–", rankingInformal.length ? `R$ ${fmt(num(rankingInformal[rankingInformal.length - 1].credito_por_informal), 2)}` : "")}
      </div>
      <div className="grid g2" style={{ marginTop: 14 }}>
        <div className="card"><h2>Informalidade × microcrédito por habitante</h2><p className="hint">Estados com mais informalidade recebem mais ou menos microcrédito?</p>
          <DispersaoUF linhas={doAno} x={(l) => num(l.taxa_informalidade_total)} y="credito_por_habitante" nomeX="Taxa de informalidade (%)" nomeY="Microcrédito por habitante (R$)" /></div>
        <div className="card"><h2>Microcrédito por trabalhador informal ({anoSel})</h2><p className="hint">Quanto da carteira chega, em média, a cada trabalhador informal do estado.</p>
          <ChartBox config={graficos.ranking} height={348} /></div>
      </div>

      <div className="section-title">ODS 5 · Igualdade de gênero</div>
      <div className="grid g5">
        {kpi("Informalidade – mulheres", fmtPct(infM), `homens: ${fmtPct(infH)}`)}
        {kpi("Razão mulheres ÷ homens", fmt(infM / infH, 2), "chance relativa de informalidade")}
        {kpi("Desocupação – mulheres", fmtPct(desM), `homens: ${fmtPct(desH)}`)}
        {kpi("Mulheres entre os informais", fmtPct(pctMulInf, 0), "do público potencial")}
        {kpi("Diferença (p.p.)", fmt(infM - infH, 1), "informalidade M − H")}
      </div>
      <div className="grid g3" style={{ marginTop: 14 }}>
        <div className="card"><h2>Informalidade por sexo e região ({anoSel})</h2><ChartBox config={graficos.generoRegiao} /></div>
        <div className="card"><h2>Evolução no Brasil</h2><p className="hint">Linha cheia: informalidade · tracejada: desocupação.</p><ChartBox config={graficos.generoTempo} height={278} /></div>
        <div className="card"><h2>Desigualdade de gênero × microcrédito</h2>
          <DispersaoUF linhas={doAno} x={gapGenero} y="credito_por_habitante" nomeX="Informalidade mulheres − homens (p.p.)" nomeY="Microcrédito por habitante (R$)" altura={278} /></div>
      </div>

      <div className="section-title">ODS 18 · Igualdade étnico-racial</div>
      <div className="grid g5">
        {kpi("Informalidade – pretos ou pardos", fmtPct(infPP), `brancos: ${fmtPct(infB)}`)}
        {kpi("Razão pretos/pardos ÷ brancos", fmt(infPP / infB, 2), "chance relativa de informalidade")}
        {kpi("Desocupação – pretos ou pardos", fmtPct(desPP), `brancos: ${fmtPct(desB)}`)}
        {kpi("Pretos/pardos entre os informais", fmtPct(pctPPInf, 0), `na população: ${fmtPct(pctPPPop, 0)}`)}
        {kpi("Diferença (p.p.)", fmt(infPP - infB, 1), "informalidade PP − brancos")}
      </div>
      <div className="grid g2" style={{ marginTop: 14 }}>
        <div className="card"><h2>Informalidade por cor ou raça e região ({anoSel})</h2><ChartBox config={graficos.racaRegiao} /></div>
        <div className="card"><h2>Evolução no Brasil</h2><p className="hint">Linha cheia: informalidade · tracejada: desocupação.</p><ChartBox config={graficos.racaTempo} /></div>
        <div className="card"><h2>% de pretos e pardos na população × microcrédito</h2>
          <DispersaoUF linhas={doAno} x={(l) => num(l.pct_preta_parda_populacao)} y="credito_por_habitante" nomeX="Pretos ou pardos na população (%)" nomeY="Microcrédito por habitante (R$)" /></div>
        <div className="card"><h2>Desigualdade racial × microcrédito</h2>
          <DispersaoUF linhas={doAno} x={gapRaca} y="credito_por_habitante" nomeX="Informalidade pretos/pardos − brancos (p.p.)" nomeY="Microcrédito por habitante (R$)" /></div>
      </div>

      <div className="card" style={{ marginTop: 14 }}>
        <h2>Leitura ({anoSel})</h2>
        <ul className="insights">
          <li><b>ODS 5:</b> uma mulher ocupada tem {fmt(infM / infH, 2)} vez a chance de um homem de estar na informalidade ({fmtPct(infM)} contra {fmtPct(infH)}); as mulheres são {fmtPct(pctMulInf, 0)} do público potencial do microcrédito.</li>
          <li><b>ODS 18:</b> pretos ou pardos ocupados têm {fmt(infPP / infB, 2)} vez a chance de brancos de estar na informalidade ({fmtPct(infPP)} contra {fmtPct(infB)}) e são {fmtPct(pctPPInf, 0)} dos informais, acima do seu peso na população ({fmtPct(pctPPPop, 0)}).</li>
          <li><b>Microcrédito:</b> em média, a carteira MEI equivale a R$ {fmt(carteira / informais, 2)} por trabalhador informal no Brasil, com grande variação entre estados (de {rankingInformal.length ? rankingInformal[rankingInformal.length - 1].uf : "–"} a {rankingInformal[0] ? rankingInformal[0].uf : "–"}).</li>
          <li><b>Cuidado:</b> as correlações acima comparam 27 estados; elas mostram se o microcrédito acompanha onde a informalidade e a desigualdade são maiores, mas não dizem se mulheres ou pessoas negras acessam mais ou menos crédito.</li>
        </ul>
      </div>
    </>
  );
}

// ---------------------------------------------------------------------
// App
// ---------------------------------------------------------------------
function App() {
  const [aba, setAba] = useState("pipeline");
  const [status, setStatus] = useState(null);
  const [credito, setCredito] = useState([]);
  const [social, setSocial] = useState({ disponivel: false, linhas: [] });
  const [ods, setOds] = useState({ disponivel: false, linhas: [] });
  const [erroDados, setErroDados] = useState("");

  const atualizar = useCallback(async () => {
    try {
      const st = await api("/api/status");
      setStatus(st);
      if (st.banco) {
        const comAno = (linhas) => linhas.map((l) => ({ ...l, ano: Number(l.ano) }));
        setCredito(comAno(await api("/api/dados/credito")));
        const soc = await api("/api/dados/social");
        setSocial({ ...soc, linhas: comAno(soc.linhas) });
        const od = await api("/api/dados/ods");
        setOds({ ...od, linhas: comAno(od.linhas) });
        setErroDados("");
      } else {
        setErroDados(st.erro_banco || "Tabelas ainda não existem no banco.");
      }
    } catch (e) { setErroDados(e.message); }
  }, []);

  useEffect(() => { atualizar(); }, [atualizar]);

  const badge = (on, texto) => <span className={`badge ${on ? "on" : "off"}`}>{on ? "●" : "○"} {texto}</span>;

  return (
    <>
      <header>
        <div className="wrap">
          <div className="top">
            <div>
              <h1>Microcrédito MEI por UF · 2020–2025</h1>
              <div className="sub">BCB SCR.data + IBGE · PostgreSQL na Aiven {status && status.host ? `(${status.host.split(".")[0]})` : ""}</div>
            </div>
            {status && (
              <div className="badges">
                {badge(status.banco, "Banco")}
                {badge(status.social, "Indicadores sociais")}
                {badge(status.ods, "ODS 5 e 18")}
                {badge(status.terraform, "Terraform")}
                {badge(status.token, "Token Aiven")}
                {badge(status.ia, "IA")}
              </div>
            )}
          </div>
          <nav>
            {[["pipeline", "Pipeline"], ["analise", "Análise do crédito"], ["social", "Indicadores sociais"], ["ods", "Análise social (ODS 5 e 18)"]].map(([id, nome]) => (
              <button key={id} className={aba === id ? "active" : ""} onClick={() => setAba(id)}>{nome}</button>
            ))}
          </nav>
        </div>
      </header>
      <main className="wrap">
        {erroDados && aba !== "pipeline" && <div className="note" style={{ marginBottom: 14 }}>Não foi possível ler o banco: {erroDados}</div>}
        {/* a aba Pipeline fica sempre montada (só escondida) para não perder o log e o status ao trocar de aba */}
        <div style={{ display: aba === "pipeline" ? "block" : "none" }}><PipelineTab onFinish={atualizar} /></div>
        {aba === "analise" && <AnaliseTab credito={credito} />}
        {aba === "social" && <SocialTab social={social} onRun={() => setAba("pipeline")} />}
        {aba === "ods" && <OdsTab ods={ods} onRun={() => setAba("pipeline")} />}
      </main>
    </>
  );
}

ReactDOM.createRoot(document.getElementById("root")).render(<App />);

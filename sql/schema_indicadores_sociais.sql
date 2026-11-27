-- =====================================================================
-- schema_indicadores_sociais.sql
-- Extensão do modelo: indicadores demográficos por UF e ano (IBGE)
--
-- Fonte: IBGE, Projeções da População, revisão 2024 (mesma planilha
-- usada para a população da tabela fato), aberta por sexo e idade.
-- Guarda apenas contagens: os percentuais ficam na view, como na
-- vw_credito_mei_indicadores.
-- Depende de: dim_uf e vw_credito_mei_indicadores (sql/schema.sql).
-- =====================================================================

CREATE TABLE IF NOT EXISTS fato_indicadores_sociais_uf_anual (
    codigo_uf           smallint NOT NULL,
    ano                 smallint NOT NULL,
    populacao_total     bigint   NOT NULL,
    populacao_mulheres  bigint   NOT NULL,
    populacao_homens    bigint   NOT NULL,
    populacao_0_14      bigint   NOT NULL,
    populacao_15_64     bigint   NOT NULL,
    populacao_65_mais   bigint   NOT NULL,
    populacao_60_mais   bigint   NOT NULL,

    CONSTRAINT fato_indicadores_sociais_pkey PRIMARY KEY (codigo_uf, ano),
    CONSTRAINT fato_indicadores_sociais_codigo_uf_fkey
        FOREIGN KEY (codigo_uf) REFERENCES dim_uf (codigo_ibge)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT fato_indicadores_sociais_ano_check CHECK (ano BETWEEN 2020 AND 2025),
    CONSTRAINT fato_indicadores_sociais_positivos_check CHECK (
        populacao_total > 0 AND populacao_mulheres >= 0 AND populacao_homens >= 0
        AND populacao_0_14 >= 0 AND populacao_15_64 > 0 AND populacao_65_mais >= 0
        AND populacao_60_mais >= populacao_65_mais
    )
);

-- View que junta crédito e indicadores sociais (1 linha por UF/ano)
CREATE OR REPLACE VIEW vw_credito_social AS
SELECT
    c.codigo_uf,
    c.uf,
    c.nome_uf,
    c.regiao,
    c.ano,
    c.carteira_ativa,
    c.credito_por_habitante,
    c.taxa_inadimplencia_percentual,
    s.populacao_total,
    round(100 * s.populacao_mulheres::numeric / s.populacao_total, 4) AS pct_mulheres,
    round(100 * s.populacao_0_14::numeric    / s.populacao_total, 4) AS pct_0_14,
    round(100 * s.populacao_60_mais::numeric / s.populacao_total, 4) AS pct_60_mais,
    -- dependentes (0-14 e 65+) por 100 pessoas em idade ativa (15-64)
    round(100 * (s.populacao_0_14 + s.populacao_65_mais)::numeric / s.populacao_15_64, 4) AS razao_dependencia,
    -- idosos (60+) para cada 100 jovens (0-14)
    round(100 * s.populacao_60_mais::numeric / NULLIF(s.populacao_0_14, 0), 4) AS indice_envelhecimento
FROM vw_credito_mei_indicadores c
JOIN fato_indicadores_sociais_uf_anual s
  ON s.codigo_uf = c.codigo_uf AND s.ano = c.ano;

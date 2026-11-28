-- =====================================================================
-- schema_ods.sql
-- Mercado de trabalho por sexo e cor ou raça, por UF e ano (ODS 5 e ODS 18)
--
-- Fonte: IBGE, PNAD Contínua trimestral (SIDRA, tabelas 4093, 6402 e 6403),
-- 4º trimestre de cada ano. Contagens em mil pessoas. As taxas são
-- calculadas na view a partir das contagens.
-- Grupos: total, homens, mulheres, branca, preta_parda (pretos + pardos).
-- Depende de: dim_uf e vw_credito_mei_indicadores (sql/schema.sql).
-- =====================================================================

CREATE TABLE IF NOT EXISTS fato_trabalho_ods_uf_anual (
    codigo_uf                   smallint      NOT NULL,
    ano                         smallint      NOT NULL,
    trimestre_referencia        character(6)  NOT NULL,
    forca_mil_total             numeric(12,3),
    ocupados_mil_total          numeric(12,3),
    desocupados_mil_total       numeric(12,3),
    informais_mil_total         numeric(12,3),
    forca_mil_homens            numeric(12,3),
    ocupados_mil_homens         numeric(12,3),
    desocupados_mil_homens      numeric(12,3),
    informais_mil_homens        numeric(12,3),
    forca_mil_mulheres          numeric(12,3),
    ocupados_mil_mulheres       numeric(12,3),
    desocupados_mil_mulheres    numeric(12,3),
    informais_mil_mulheres      numeric(12,3),
    forca_mil_branca            numeric(12,3),
    ocupados_mil_branca         numeric(12,3),
    desocupados_mil_branca      numeric(12,3),
    informais_mil_branca        numeric(12,3),
    forca_mil_preta_parda       numeric(12,3),
    ocupados_mil_preta_parda    numeric(12,3),
    desocupados_mil_preta_parda numeric(12,3),
    informais_mil_preta_parda   numeric(12,3),
    populacao_mil_total         numeric(12,3),
    populacao_mil_preta_parda   numeric(12,3),

    CONSTRAINT fato_trabalho_ods_pkey PRIMARY KEY (codigo_uf, ano),
    CONSTRAINT fato_trabalho_ods_codigo_uf_fkey
        FOREIGN KEY (codigo_uf) REFERENCES dim_uf (codigo_ibge)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT fato_trabalho_ods_ano_check CHECK (ano BETWEEN 2020 AND 2025)
);

-- Crédito + indicadores de trabalho por sexo e cor ou raça (1 linha por UF/ano)
CREATE OR REPLACE VIEW vw_ods_credito AS
SELECT
    c.codigo_uf, c.uf, c.nome_uf, c.regiao, c.ano,
    c.carteira_ativa, c.populacao_ibge, c.credito_por_habitante, c.taxa_inadimplencia_percentual,
    t.trimestre_referencia,
    t.ocupados_mil_total, t.informais_mil_total, t.forca_mil_total, t.desocupados_mil_total,
    t.ocupados_mil_homens, t.informais_mil_homens, t.forca_mil_homens, t.desocupados_mil_homens,
    t.ocupados_mil_mulheres, t.informais_mil_mulheres, t.forca_mil_mulheres, t.desocupados_mil_mulheres,
    t.ocupados_mil_branca, t.informais_mil_branca, t.forca_mil_branca, t.desocupados_mil_branca,
    t.ocupados_mil_preta_parda, t.informais_mil_preta_parda, t.forca_mil_preta_parda, t.desocupados_mil_preta_parda,
    t.populacao_mil_total, t.populacao_mil_preta_parda,
    -- chance de um ocupado do grupo estar na informalidade (%)
    round(100 * t.informais_mil_total       / NULLIF(t.ocupados_mil_total, 0), 2)       AS taxa_informalidade_total,
    round(100 * t.informais_mil_homens      / NULLIF(t.ocupados_mil_homens, 0), 2)      AS taxa_informalidade_homens,
    round(100 * t.informais_mil_mulheres    / NULLIF(t.ocupados_mil_mulheres, 0), 2)    AS taxa_informalidade_mulheres,
    round(100 * t.informais_mil_branca      / NULLIF(t.ocupados_mil_branca, 0), 2)      AS taxa_informalidade_branca,
    round(100 * t.informais_mil_preta_parda / NULLIF(t.ocupados_mil_preta_parda, 0), 2) AS taxa_informalidade_preta_parda,
    -- taxa de desocupação (%)
    round(100 * t.desocupados_mil_total       / NULLIF(t.forca_mil_total, 0), 2)       AS taxa_desocupacao_total,
    round(100 * t.desocupados_mil_homens      / NULLIF(t.forca_mil_homens, 0), 2)      AS taxa_desocupacao_homens,
    round(100 * t.desocupados_mil_mulheres    / NULLIF(t.forca_mil_mulheres, 0), 2)    AS taxa_desocupacao_mulheres,
    round(100 * t.desocupados_mil_branca      / NULLIF(t.forca_mil_branca, 0), 2)      AS taxa_desocupacao_branca,
    round(100 * t.desocupados_mil_preta_parda / NULLIF(t.forca_mil_preta_parda, 0), 2) AS taxa_desocupacao_preta_parda,
    -- composição do público potencial do microcrédito (trabalhadores informais)
    round(100 * t.informais_mil_mulheres    / NULLIF(t.informais_mil_total, 0), 2) AS pct_mulheres_entre_informais,
    round(100 * t.informais_mil_preta_parda / NULLIF(t.informais_mil_total, 0), 2) AS pct_preta_parda_entre_informais,
    round(100 * t.populacao_mil_preta_parda / NULLIF(t.populacao_mil_total, 0), 2) AS pct_preta_parda_populacao,
    -- microcrédito (R$) por trabalhador informal
    round(c.carteira_ativa / NULLIF(t.informais_mil_total * 1000, 0), 2) AS credito_por_informal
FROM vw_credito_mei_indicadores c
JOIN fato_trabalho_ods_uf_anual t
  ON t.codigo_uf = c.codigo_uf AND t.ano = c.ano;

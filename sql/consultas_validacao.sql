-- Contagem física de linhas nas tabelas.
SELECT 'dim_regiao' AS tabela, COUNT(*) AS quantidade FROM dim_regiao
UNION ALL
SELECT 'dim_uf', COUNT(*) FROM dim_uf
UNION ALL
SELECT 'fato_credito_mei_anual', COUNT(*) FROM fato_credito_mei_anual;

-- Cobertura por ano: total de UFs, UFs com registro BCB e UFs sem linha BCB.
SELECT
    ano,
    COUNT(*) AS ufs_no_recorte,
    COUNT(*) FILTER (WHERE tem_dado_bcb) AS ufs_com_dado_bcb,
    COUNT(*) FILTER (WHERE NOT tem_dado_bcb) AS ufs_sem_linha_bcb
FROM fato_credito_mei_anual
GROUP BY ano
ORDER BY ano;

-- Indicadores para comparação regional.
SELECT ano, regiao,
       SUM(carteira_ativa) AS carteira_ativa,
       SUM(populacao_ibge) AS populacao,
       ROUND(SUM(carteira_ativa) / NULLIF(SUM(populacao_ibge), 0), 4) AS credito_por_habitante
FROM vw_credito_mei_indicadores
WHERE tem_dado_bcb
GROUP BY ano, regiao
ORDER BY ano, regiao;

-- Inspeciona contagens de operações que não puderam ser somadas com exatidão.
SELECT ano, COUNT(*) AS ufs_com_contagem_indisponivel
FROM fato_credito_mei_anual
WHERE numero_operacoes_indisponivel
GROUP BY ano
ORDER BY ano;

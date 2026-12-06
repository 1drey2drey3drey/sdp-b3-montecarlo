"""Consolidação exata e associativa dos lotes de simulação Monte Carlo.

Este módulo vive dentro de servico-entrada para manter independência total
de empacotamento em relação a servico-trabalho (R1).
"""

from __future__ import annotations

import math
from typing import Any

HIST_MIN = -1.0
HIST_STEP = 0.001


def _bin_para_retorno(bin_idx: int) -> float:
    """Retorna o ponto médio de retorno associado ao índice do histograma."""
    return HIST_MIN + (bin_idx + 0.5) * HIST_STEP


def consolidar_lotes(lotes: list[dict[str, Any]], valor_inicial: float) -> dict[str, Any]:
    """Agrega as métricas de todos os lotes recebidos (exatamente uma vez cada)."""
    if not lotes:
        raise ValueError("Nenhum lote disponível para consolidação.")

    n_total = 0
    soma_valor = 0.0
    soma_quadrados = 0.0
    soma_dd = 0.0
    prejuizo = 0
    min_valor = math.inf
    max_valor = -math.inf
    histograma_global: dict[int, int] = {}

    for item in lotes:
        m = item["metricas"] if "metricas" in item else item
        n_total += int(m["n_cenarios"])
        soma_valor += float(m["soma_valor_final"])
        soma_quadrados += float(m["soma_quadrados_valor_final"])
        soma_dd += float(m["soma_max_drawdown"])
        prejuizo += int(m["contagem_prejuizo"])
        min_valor = min(min_valor, float(m["min_valor_final"]))
        max_valor = max(max_valor, float(m["max_valor_final"]))
        for bin_str, qtd in m["histograma_retornos"].items():
            idx = int(bin_str)
            histograma_global[idx] = histograma_global.get(idx, 0) + int(qtd)

    if n_total <= 0:
        raise ValueError("Total de cenários inválido na consolidação.")

    media_final = soma_valor / n_total
    variancia = max(0.0, (soma_quadrados / n_total) - (media_final * media_final))
    desvio_padrao = math.sqrt(variancia)
    retorno_medio_pct = ((media_final - valor_inicial) / valor_inicial) * 100.0
    prob_prejuizo_pct = (prejuizo / n_total) * 100.0
    drawdown_medio_pct = (soma_dd / n_total) * 100.0

    # Ordena histograma global para calcular VaR 95%, VaR 99% e CVaR 95%
    bins_ordenados = sorted(histograma_global.items())
    alvo_p01 = max(1, int(math.ceil(0.01 * n_total)))
    alvo_p05 = max(1, int(math.ceil(0.05 * n_total)))

    acumulado = 0
    retorno_p01: float | None = None
    retorno_p05: float | None = None
    soma_retorno_cauda_05 = 0.0
    contagem_cauda_05 = 0

    for bin_idx, qtd in bins_ordenados:
        r_bin = _bin_para_retorno(bin_idx)

        if contagem_cauda_05 < alvo_p05:
            pegar = min(qtd, alvo_p05 - contagem_cauda_05)
            soma_retorno_cauda_05 += r_bin * pegar
            contagem_cauda_05 += pegar

        acumulado += qtd
        if retorno_p01 is None and acumulado >= alvo_p01:
            retorno_p01 = r_bin
        if retorno_p05 is None and acumulado >= alvo_p05:
            retorno_p05 = r_bin

    retorno_p01 = retorno_p01 if retorno_p01 is not None else -1.0
    retorno_p05 = retorno_p05 if retorno_p05 is not None else -1.0
    retorno_cvar_95 = soma_retorno_cauda_05 / max(1, contagem_cauda_05)

    var_95_pct = max(0.0, -retorno_p05 * 100.0)
    var_99_pct = max(0.0, -retorno_p01 * 100.0)
    cvar_95_pct = max(0.0, -retorno_cvar_95 * 100.0)

    return {
        "cenarios_simulados": n_total,
        "lotes_consolidados": len(lotes),
        "valor_inicial_reais": round(valor_inicial, 2),
        "valor_medio_final_reais": round(media_final, 2),
        "desvio_padrao_reais": round(desvio_padrao, 2),
        "retorno_medio_pct": round(retorno_medio_pct, 2),
        "perda_maxima_esperada_var95_pct": round(var_95_pct, 2),
        "perda_maxima_esperada_var95_reais": round(valor_inicial * var_95_pct / 100.0, 2),
        "perda_maxima_esperada_var99_pct": round(var_99_pct, 2),
        "perda_maxima_esperada_var99_reais": round(valor_inicial * var_99_pct / 100.0, 2),
        "perda_media_cauda_cvar95_pct": round(cvar_95_pct, 2),
        "perda_media_cauda_cvar95_reais": round(valor_inicial * cvar_95_pct / 100.0, 2),
        "percentil_05_reais": round(valor_inicial * (1.0 + retorno_p05), 2),
        "percentil_01_reais": round(valor_inicial * (1.0 + retorno_p01), 2),
        "pior_cenario_reais": round(min_valor, 2),
        "melhor_cenario_reais": round(max_valor, 2),
        "probabilidade_prejuizo_pct": round(prob_prejuizo_pct, 2),
        "drawdown_maximo_medio_pct": round(drawdown_medio_pct, 2),
    }

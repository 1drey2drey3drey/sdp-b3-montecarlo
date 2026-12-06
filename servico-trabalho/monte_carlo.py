"""Núcleo paralelo de simulação de investimentos via Método de Monte Carlo.

Modela os ativos da B3 por Movimento Browniano Geométrico correlacionado
(decomposição de Cholesky sobre retornos logarítmicos históricos diários),
executando sub-lotes de cenários em paralelo via ProcessPoolExecutor.
"""

from __future__ import annotations

import csv
import hashlib
import io
import math
import os
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

# Evita disputa de threads BLAS dentro de ProcessPoolExecutor (essencial na t3.micro)
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

import numpy as np

# Parâmetros do histograma fino de retornos finais (precisão de 0,1% = 0,001)
HIST_MIN = -1.0
HIST_MAX = 5.0
HIST_STEP = 0.001
HIST_NUM_BINS = int(round((HIST_MAX - HIST_MIN) / HIST_STEP))
CHUNK_CENARIOS = 2_500


def carregar_cotacoes_csv(conteudo_ou_caminho: str | Path) -> dict[str, list[float]]:
    """Carrega séries de preços de fechamento da B3 a partir de caminho ou texto CSV."""
    if isinstance(conteudo_ou_caminho, Path) or (
        isinstance(conteudo_ou_caminho, str)
        and "\n" not in conteudo_ou_caminho
        and Path(conteudo_ou_caminho).exists()
    ):
        texto = Path(conteudo_ou_caminho).read_text(encoding="utf-8")
    else:
        texto = str(conteudo_ou_caminho)

    leitor = csv.DictReader(io.StringIO(texto))
    if not leitor.fieldnames:
        raise ValueError("CSV de cotações B3 vazio ou inválido.")

    ativos = [col for col in leitor.fieldnames if col != "data"]
    series: dict[str, list[float]] = {ativo: [] for ativo in ativos}
    for linha in leitor:
        for ativo in ativos:
            series[ativo].append(float(linha[ativo]))
    return series


def calcular_parametros_historicos(
    series: dict[str, list[float]], ativos_ordenados: list[str]
) -> tuple[np.ndarray, np.ndarray]:
    """Calcula vetor de drift diário e fator de Cholesky da covariância histórica."""
    faltantes = [a for a in ativos_ordenados if a not in series]
    if faltantes:
        raise ValueError(f"Ativos não encontrados nas cotações B3: {faltantes}")

    precos = np.column_stack([np.asarray(series[a], dtype=np.float64) for a in ativos_ordenados])
    if precos.shape[0] < 30:
        raise ValueError("Série histórica insuficiente (mínimo de 30 pregões).")

    retornos_log = np.diff(np.log(precos), axis=0)
    medias = np.mean(retornos_log, axis=0)
    cov = np.cov(retornos_log, rowvar=False)
    if cov.ndim == 0:
        cov = np.array([[float(cov)]], dtype=np.float64)

    # Regularização mínima para garantir matriz definida positiva
    eps = 1e-10
    cholesky = np.linalg.cholesky(cov + np.eye(cov.shape[0]) * eps)
    variancias = np.diag(cov)
    drift = medias - 0.5 * variancias
    return drift, cholesky


def _seed_deterministica(simulacao_id: str, lote_id: int, sublote_id: int) -> int:
    """Deriva semente determinística de 64 bits para garantir idempotência numérica."""
    digest = hashlib.sha256(f"{simulacao_id}:{lote_id}:{sublote_id}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")


def _executar_sublote(args: tuple[Any, ...]) -> dict[str, Any]:
    """Executa um sub-lote de cenários em processo separado com baixa memória."""
    (
        n_cenarios,
        dias_uteis,
        valor_inicial,
        pesos,
        drift,
        cholesky,
        seed,
    ) = args

    rng = np.random.default_rng(seed)
    n_ativos = len(pesos)
    cholesky_t = cholesky.T

    soma_valor = 0.0
    soma_quadrados = 0.0
    soma_max_drawdown = 0.0
    contagem_prejuizo = 0
    min_valor = math.inf
    max_valor = -math.inf
    hist_counts = np.zeros(HIST_NUM_BINS, dtype=np.int64)

    restantes = n_cenarios
    while restantes > 0:
        atual = min(CHUNK_CENARIOS, restantes)
        log_precos = np.zeros((atual, n_ativos), dtype=np.float64)
        pico = np.full(atual, valor_inicial, dtype=np.float64)
        max_dd = np.zeros(atual, dtype=np.float64)

        for _ in range(dias_uteis):
            z = rng.standard_normal((atual, n_ativos))
            log_precos += drift + (z @ cholesky_t)
            valores_dia = valor_inicial * (np.exp(log_precos) @ pesos)
            np.maximum(pico, valores_dia, out=pico)
            dd_dia = (pico - valores_dia) / pico
            np.maximum(max_dd, dd_dia, out=max_dd)

        valores_finais = valor_inicial * (np.exp(log_precos) @ pesos)
        retornos_finais = (valores_finais - valor_inicial) / valor_inicial

        soma_valor += float(np.sum(valores_finais))
        soma_quadrados += float(np.sum(valores_finais * valores_finais))
        soma_max_drawdown += float(np.sum(max_dd))
        contagem_prejuizo += int(np.sum(valores_finais < valor_inicial))
        min_valor = min(min_valor, float(np.min(valores_finais)))
        max_valor = max(max_valor, float(np.max(valores_finais)))

        indices = np.floor((retornos_finais - HIST_MIN) / HIST_STEP).astype(np.int64)
        np.clip(indices, 0, HIST_NUM_BINS - 1, out=indices)
        hist_counts += np.bincount(indices, minlength=HIST_NUM_BINS)

        restantes -= atual

    bins_nao_nulos = np.nonzero(hist_counts)[0]
    histograma_esparso = {str(int(idx)): int(hist_counts[idx]) for idx in bins_nao_nulos}

    return {
        "n_cenarios": n_cenarios,
        "soma_valor_final": soma_valor,
        "soma_quadrados_valor_final": soma_quadrados,
        "soma_max_drawdown": soma_max_drawdown,
        "contagem_prejuizo": contagem_prejuizo,
        "min_valor_final": min_valor,
        "max_valor_final": max_valor,
        "histograma_retornos": histograma_esparso,
    }


def _mesclar_parciais(parciais: list[dict[str, Any]]) -> dict[str, Any]:
    """Combina de forma exata, associativa e comutativa vários sub-lotes."""
    n_total = 0
    soma_valor = 0.0
    soma_quadrados = 0.0
    soma_dd = 0.0
    prejuizo = 0
    min_valor = math.inf
    max_valor = -math.inf
    histograma: dict[str, int] = {}

    for p in parciais:
        n_total += int(p["n_cenarios"])
        soma_valor += float(p["soma_valor_final"])
        soma_quadrados += float(p["soma_quadrados_valor_final"])
        soma_dd += float(p["soma_max_drawdown"])
        prejuizo += int(p["contagem_prejuizo"])
        min_valor = min(min_valor, float(p["min_valor_final"]))
        max_valor = max(max_valor, float(p["max_valor_final"]))
        for bin_str, qtd in p["histograma_retornos"].items():
            histograma[bin_str] = histograma.get(bin_str, 0) + int(qtd)

    return {
        "n_cenarios": n_total,
        "soma_valor_final": soma_valor,
        "soma_quadrados_valor_final": soma_quadrados,
        "soma_max_drawdown": soma_dd,
        "contagem_prejuizo": prejuizo,
        "min_valor_final": min_valor,
        "max_valor_final": max_valor,
        "histograma_retornos": histograma,
    }


def simular_lote_paralelo(
    simulacao_id: str,
    lote_id: int,
    carteira: dict[str, float],
    valor_inicial: float,
    cenarios_no_lote: int,
    series_b3: dict[str, list[float]],
    dias_uteis: int = 252,
    max_workers: int | None = None,
) -> dict[str, Any]:
    """Executa um lote de cenários Monte Carlo em paralelo usando múltiplos processos."""
    inicio = time.perf_counter()

    ativos_ordenados = sorted(carteira.keys())
    pesos_brutos = np.asarray([float(carteira[a]) for a in ativos_ordenados], dtype=np.float64)
    soma_pesos = float(np.sum(pesos_brutos))
    if soma_pesos <= 0:
        raise ValueError("A soma dos pesos da carteira deve ser maior que zero.")
    pesos = pesos_brutos / soma_pesos

    drift, cholesky = calcular_parametros_historicos(series_b3, ativos_ordenados)

    n_processos = max_workers or max(2, os.cpu_count() or 2)
    n_sublotes = max(n_processos, min(4, cenarios_no_lote))
    base = cenarios_no_lote // n_sublotes
    resto = cenarios_no_lote % n_sublotes

    tarefas = []
    for sub_idx in range(n_sublotes):
        qtd = base + (1 if sub_idx < resto else 0)
        if qtd <= 0:
            continue
        seed = _seed_deterministica(simulacao_id, lote_id, sub_idx)
        tarefas.append((qtd, dias_uteis, float(valor_inicial), pesos, drift, cholesky, seed))

    if n_processos == 1 or len(tarefas) == 1:
        parciais = [_executar_sublote(t) for t in tarefas]
    else:
        with ProcessPoolExecutor(max_workers=n_processos) as pool:
            parciais = list(pool.map(_executar_sublote, tarefas))

    agregado = _mesclar_parciais(parciais)
    duracao_s = round(time.perf_counter() - inicio, 3)
    agregado["duracao_segundos"] = duracao_s
    agregado["processos_utilizados"] = n_processos
    return agregado

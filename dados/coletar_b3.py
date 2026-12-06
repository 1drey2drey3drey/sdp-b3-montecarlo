"""Coleta cotações históricas públicas diárias de ações da B3 (1 ano de pregões).

Usa os dados públicos de fechamento ajustado da B3 (tickers .SA via Yahoo Finance)
e salva em formato tabular CSV (data, PETR4, VALE3, ...) para uso offline e upload no S3.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

ATIVOS_B3 = [
    "PETR4",
    "VALE3",
    "ITUB4",
    "BBDC4",
    "BBAS3",
    "ABEV3",
    "WEGE3",
    "B3SA3",
]

SAIDA_CSV = Path(__file__).resolve().parent / "b3_cotacoes.csv"


def buscar_serie_yahoo(ticker: str, periodo: str = "1y") -> dict[str, float]:
    """Busca fechamentos diários públicos para um ativo da B3 (sufixo .SA)."""
    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}.SA"
        f"?range={periodo}&interval=1d"
    )
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (CESUPA-SDP-Projeto-Academico/1.0)",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        payload = json.loads(resp.read().decode("utf-8"))

    resultado = payload["chart"]["result"][0]
    timestamps = resultado["timestamp"]
    quote = resultado["indicators"]["quote"][0]
    adj = resultado["indicators"].get("adjclose", [{}])[0].get("adjclose")
    fechamentos = adj if adj else quote["close"]

    serie: dict[str, float] = {}
    for ts, preco in zip(timestamps, fechamentos):
        if preco is None or preco <= 0:
            continue
        data_str = dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).strftime("%Y-%m-%d")
        serie[data_str] = round(float(preco), 4)
    return serie


def coletar_e_salvar(saida: Path = SAIDA_CSV) -> None:
    series: dict[str, dict[str, float]] = {}
    for ativo in ATIVOS_B3:
        print(f"Coletando cotações históricas da B3 para {ativo}...")
        series[ativo] = buscar_serie_yahoo(ativo, periodo="1y")
        print(f"  -> {len(series[ativo])} pregões coletados.")

    datas_comuns = sorted(set.intersection(*(set(s.keys()) for s in series.values())))
    if len(datas_comuns) < 100:
        raise RuntimeError(
            f"Poucos pregões comuns encontrados ({len(datas_comuns)}). Verifique a coleta."
        )

    saida.parent.mkdir(parents=True, exist_ok=True)
    with saida.open("w", newline="", encoding="utf-8") as arq:
        writer = csv.writer(arq)
        writer.writerow(["data", *ATIVOS_B3])
        for data in datas_comuns:
            writer.writerow([data, *[f"{series[a][data]:.4f}" for a in ATIVOS_B3]])

    print(f"Arquivo salvo em {saida} com {len(datas_comuns)} pregões ({datas_comuns[0]} a {datas_comuns[-1]}).")


if __name__ == "__main__":
    try:
        coletar_e_salvar()
    except (urllib.error.URLError, RuntimeError, KeyError) as exc:
        print(f"Erro ao coletar dados da B3: {exc}", file=sys.stderr)
        sys.exit(1)

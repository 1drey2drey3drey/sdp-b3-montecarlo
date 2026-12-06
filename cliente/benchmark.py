"""Benchmark automatizado da carga mínima (1.000.000 cenários) para o requisito R2.

Permite medir e registrar o tempo com 1 instância de trabalho vs 2 instâncias de trabalho.
"""

from __future__ import annotations

import argparse
import time
import uuid

from cli import (
    CARTEIRA_PADRAO,
    acompanhar_simulacao,
    agora_hora,
    formatar_duracao,
    imprimir_resultado,
    requisicao_com_retry,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark R2 (1 instância vs 2 instâncias).")
    parser.add_argument("--url", required=True, help="URL base do ALB")
    parser.add_argument("--rotulo", required=True, help="Ex.: '1 instancia' ou '2 instancias'")
    parser.add_argument("--cenarios", type=int, default=1_000_000)
    parser.add_argument("--lotes", type=int, default=20)
    args = parser.parse_args()

    base_url = args.url.rstrip("/")
    chave = str(uuid.uuid4())
    payload = {
        "nome_carteira": f"Benchmark R2 - {args.rotulo}",
        "carteira": CARTEIRA_PADRAO,
        "valor_inicial": 100_000.0,
        "cenarios": args.cenarios,
        "num_lotes": args.lotes,
        "dias_uteis": 252,
    }

    print(f"[{agora_hora()}] Iniciando benchmark '{args.rotulo}' ({args.cenarios:,} cenários, {args.lotes} lotes)...")
    t0 = time.perf_counter()
    resp = requisicao_com_retry(
        "POST",
        f"{base_url}/simulacoes",
        json_body=payload,
        headers={"Idempotency-Key": chave},
    )
    resp.raise_for_status()
    sim_id = resp.json()["simulacao"]["simulacao_id"]

    final, _, _ = acompanhar_simulacao(base_url, sim_id, intervalo=1.5)
    total_s = time.perf_counter() - t0
    imprimir_resultado(final)

    print("\nRESUMO PARA A SEÇÃO 6 DO DOCUMENTO DE ARQUITETURA (R2):")
    print(f"  Cenário:               {args.rotulo}")
    print(f"  Carga:                 {args.cenarios:,} cenários ({args.lotes} lotes)")
    print(f"  Tempo total medido:    {formatar_duracao(total_s)}")
    print(f"  Instâncias usadas:     {list(final.get('lotes_por_instancia', {}).keys())}")


if __name__ == "__main__":
    main()

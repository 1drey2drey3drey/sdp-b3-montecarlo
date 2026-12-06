"""Cliente CLI para envio de pedidos, demonstração de idempotência, dados e teste de falha.

Implementa explicitamente os requisitos de R3:
- Prazo de espera (timeout=5s) em toda chamada remota
- Limite de 4 tentativas com espera exponencial crescente (0,5 s; 1 s; 2 s; 4 s)
- Cabeçalho Idempotency-Key (UUID v4 gerado uma vez por pedido)
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import threading
import time
import uuid
from typing import Any

import requests

TIMEOUT_PADRAO_S = 5.0
MAX_TENTATIVAS = 4

CARTEIRA_PADRAO = {
    "PETR4": 0.25,
    "VALE3": 0.25,
    "ITUB4": 0.20,
    "WEGE3": 0.15,
    "BBAS3": 0.15,
}


def agora_hora() -> str:
    return dt.datetime.now().strftime("%H:%M:%S")


def formatar_duracao(segundos: float) -> str:
    total = int(round(segundos))
    minutos, segs = divmod(total, 60)
    if minutos > 0:
        return f"{minutos} min {segs:02d} s ({segundos:.1f} s)"
    return f"{segundos:.1f} s"


def requisicao_com_retry(
    metodo: str,
    url: str,
    *,
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = TIMEOUT_PADRAO_S,
    max_tentativas: int = MAX_TENTATIVAS,
) -> requests.Response:
    """Executa chamada HTTP remota com timeout e backoff exponencial (0,5; 1; 2; 4 s)."""
    ultimo_erro: Exception | None = None
    for tentativa in range(max_tentativas):
        try:
            resp = requests.request(
                metodo,
                url,
                json=json_body,
                headers=headers,
                timeout=timeout,
            )
            if resp.status_code in (408, 429) or resp.status_code >= 500:
                resp.raise_for_status()
            return resp
        except requests.RequestException as exc:
            ultimo_erro = exc
            espera = 0.5 * (2**tentativa)  # 0,5 s; 1 s; 2 s; 4 s
            sufixo = f" Nova tentativa em {espera:.1f} s..." if tentativa < max_tentativas - 1 else ""
            print(
                f"[{agora_hora()}] Tentativa {tentativa + 1}/{max_tentativas} falhou ({exc}).{sufixo}",
                file=sys.stderr,
            )
            if tentativa < max_tentativas - 1:
                time.sleep(espera)

    raise RuntimeError(f"Serviço indisponível após {max_tentativas} tentativas: {ultimo_erro}")


def parsear_carteira(texto: str | None) -> dict[str, float]:
    if not texto:
        return dict(CARTEIRA_PADRAO)
    if texto.strip().startswith("{"):
        return json.loads(texto)
    carteira: dict[str, float] = {}
    for par in texto.split(","):
        ativo, peso = par.split("=")
        carteira[ativo.strip().upper()] = float(peso.strip())
    return carteira


def imprimir_resultado(sim: dict[str, Any]) -> None:
    res = sim.get("resultado")
    if not res:
        print("Simulação ainda sem resultado consolidado.")
        return

    print("\n" + "=" * 68)
    print(f"RESULTADO CONSOLIDADO — Simulação {sim['simulacao_id']}")
    print("=" * 68)
    print(f"Carteira:                    {sim.get('nome_carteira')} {sim.get('carteira')}")
    print(f"Cenários simulados:          {res['cenarios_simulados']:,} ({res['lotes_consolidados']} lotes)")
    print(f"Valor inicial:               R$ {res['valor_inicial_reais']:,.2f}")
    print(f"Valor médio final (1 ano):   R$ {res['valor_medio_final_reais']:,.2f} ({res['retorno_medio_pct']:+.2f}%)")
    print(
        f"Perda máxima esp. (VaR 95%): R$ {res['perda_maxima_esperada_var95_reais']:,.2f} "
        f"({res['perda_maxima_esperada_var95_pct']:.2f}%)"
    )
    print(
        f"Perda máxima esp. (VaR 99%): R$ {res['perda_maxima_esperada_var99_reais']:,.2f} "
        f"({res['perda_maxima_esperada_var99_pct']:.2f}%)"
    )
    print(
        f"Perda média cauda (CVaR 95%):R$ {res['perda_media_cauda_cvar95_reais']:,.2f} "
        f"({res['perda_media_cauda_cvar95_pct']:.2f}%)"
    )
    print(f"Pior cenário absoluto:       R$ {res['pior_cenario_reais']:,.2f}")
    print(f"Melhor cenário absoluto:     R$ {res['melhor_cenario_reais']:,.2f}")
    print(f"Probabilidade de prejuízo:   {res['probabilidade_prejuizo_pct']:.2f}%")
    print(f"Drawdown máximo médio:       {res['drawdown_maximo_medio_pct']:.2f}%")
    print(f"Modelo de leitura usado:     {sim.get('modelo_consistencia')}")
    print("Lotes processados por instância:")
    for inst, lotes in sim.get("lotes_por_instancia", {}).items():
        print(f"  - {inst}: {len(lotes)} lotes -> {lotes}")
    print("=" * 68)


def acompanhar_simulacao(
    base_url: str,
    simulacao_id: str,
    intervalo: float = 2.0,
    modo_falha: bool = False,
) -> tuple[dict[str, Any], float | None, str | None]:
    """Monitora progresso ao vivo e opcionalmente registra o horário da falha via ENTER."""
    marca_falha: dict[str, Any] = {"ts": None, "hora": None}
    stop_event = threading.Event()

    if modo_falha:
        print(
            "\n>>> MODO TESTE DE FALHA ATIVO: pressione ENTER no momento exato em que "
            "encerrar a instância worker para registrar o Horário da Falha.\n"
        )

        def _aguardar_enter() -> None:
            try:
                input()
                if not stop_event.is_set() and marca_falha["ts"] is None:
                    marca_falha["ts"] = time.perf_counter()
                    marca_falha["hora"] = agora_hora()
                    print(f"\n*** [{marca_falha['hora']}] HORÁRIO DA FALHA REGISTRADO! ***\n")
            except EOFError:
                pass

        t = threading.Thread(target=_aguardar_enter, daemon=True)
        t.start()

    ultimo_lote_visto = -1
    sugestao_exibida = False

    while True:
        resp = requisicao_com_retry("GET", f"{base_url}/simulacoes/{simulacao_id}")
        resp.raise_for_status()
        sim = resp.json()

        concluidos = int(sim.get("lotes_concluidos", 0))
        total = int(sim.get("total_lotes", 0))
        status = sim.get("status")
        por_inst = sim.get("lotes_por_instancia", {})

        if concluidos != ultimo_lote_visto or status == "CONCLUIDO":
            cheios = int(round((concluidos / max(1, total)) * 20))
            barra = "#" * cheios + "-" * (20 - cheios)
            resumo_inst = ", ".join(f"{k}: {len(v)} lotes" for k, v in por_inst.items()) or "aguardando workers..."
            print(f"[{agora_hora()}] [{barra}] {concluidos:2d}/{total} ({status}) | {resumo_inst}")
            ultimo_lote_visto = concluidos

            if modo_falha and not sugestao_exibida and por_inst:
                primeiro_rotulo = next(iter(por_inst.keys()))
                id_instancia = primeiro_rotulo.split(" ")[0]
                if id_instancia.startswith("i-"):
                    print(
                        f"    Dica para encerrar ao vivo: "
                        f"aws ec2 terminate-instances --instance-ids {id_instancia}"
                    )
                    sugestao_exibida = True

        if status == "CONCLUIDO":
            stop_event.set()
            return sim, marca_falha["ts"], marca_falha["hora"]

        time.sleep(intervalo)


def cmd_saude(args: argparse.Namespace) -> None:
    base_url = args.url.rstrip("/")
    for i in range(1, args.vezes + 1):
        t0 = time.perf_counter()
        resp = requisicao_com_retry("GET", f"{base_url}/saude")
        dt_ms = (time.perf_counter() - t0) * 1000
        print(f"[{i}/{args.vezes}] HTTP {resp.status_code} ({dt_ms:.0f} ms) -> {resp.json()}")


def cmd_enviar(args: argparse.Namespace) -> None:
    base_url = args.url.rstrip("/")
    chave = args.chave or str(uuid.uuid4())
    payload = {
        "nome_carteira": args.nome,
        "carteira": parsear_carteira(args.carteira),
        "valor_inicial": args.valor,
        "cenarios": args.cenarios,
        "num_lotes": args.lotes,
        "dias_uteis": args.dias,
    }

    hora_envio = agora_hora()
    t_inicio = time.perf_counter()
    resp = requisicao_com_retry(
        "POST",
        f"{base_url}/simulacoes",
        json_body=payload,
        headers={"Idempotency-Key": chave},
    )
    latencia_ms = (time.perf_counter() - t_inicio) * 1000
    resp.raise_for_status()
    dados = resp.json()
    sim = dados["simulacao"]

    print(
        f"[{hora_envio}] POST /simulacoes -> HTTP {resp.status_code} em {latencia_ms:.0f} ms | "
        f"duplicado={dados['duplicado']} | Idempotency-Key={chave}"
    )
    print(f"Simulação ID: {sim['simulacao_id']} | Entrada: {dados['instancia_atendimento']}")

    if args.aguardar:
        final, _, _ = acompanhar_simulacao(base_url, sim["simulacao_id"], intervalo=args.intervalo)
        duracao_total = time.perf_counter() - t_inicio
        imprimir_resultado(final)
        print(f"Tempo total ponta a ponta: {formatar_duracao(duracao_total)}")


def cmd_testar_idempotencia(args: argparse.Namespace) -> None:
    """Demonstra ao vivo a mesma requisição enviada duas vezes sem efeito duplicado (R3)."""
    base_url = args.url.rstrip("/")
    chave = str(uuid.uuid4())
    payload = {
        "nome_carteira": "Teste Idempotencia Ao Vivo",
        "carteira": parsear_carteira(args.carteira),
        "valor_inicial": 100_000.0,
        "cenarios": args.cenarios,
        "num_lotes": args.lotes,
        "dias_uteis": 252,
    }

    print(f"Chave de idempotência gerada uma única vez: {chave}\n")

    print("1) Enviando requisição original (POST /simulacoes)...")
    r1 = requisicao_com_retry(
        "POST",
        f"{base_url}/simulacoes",
        json_body=payload,
        headers={"Idempotency-Key": chave},
    )
    r1.raise_for_status()
    d1 = r1.json()
    print(
        f"   -> HTTP {r1.status_code} | duplicado={d1['duplicado']} | "
        f"simulacao_id={d1['simulacao']['simulacao_id']} | entrada={d1['instancia_atendimento']}"
    )

    print("\n2) Repetindo EXATAMENTE a mesma requisição com a mesma Idempotency-Key...")
    r2 = requisicao_com_retry(
        "POST",
        f"{base_url}/simulacoes",
        json_body=payload,
        headers={"Idempotency-Key": chave},
    )
    r2.raise_for_status()
    d2 = r2.json()
    print(
        f"   -> HTTP {r2.status_code} | duplicado={d2['duplicado']} | "
        f"simulacao_id={d2['simulacao']['simulacao_id']} | entrada={d2['instancia_atendimento']}"
    )

    mesmo_id = d1["simulacao"]["simulacao_id"] == d2["simulacao"]["simulacao_id"]
    print(f"\nVerificação: mesmo simulacao_id={mesmo_id}, 1ª=HTTP {r1.status_code}, 2ª=HTTP {r2.status_code}")

    if args.aguardar:
        final, _, _ = acompanhar_simulacao(base_url, d1["simulacao"]["simulacao_id"])
        imprimir_resultado(final)


def cmd_teste_falha(args: argparse.Namespace) -> None:
    """Executa o protocolo oficial do teste de falha (Seção 6 e Slide 19)."""
    base_url = args.url.rstrip("/")
    chave = str(uuid.uuid4())
    payload = {
        "nome_carteira": "Teste de Falha Ao Vivo",
        "carteira": parsear_carteira(args.carteira),
        "valor_inicial": 100_000.0,
        "cenarios": args.cenarios,
        "num_lotes": args.lotes,
        "dias_uteis": 252,
    }

    hora_envio = agora_hora()
    t_envio = time.perf_counter()
    resp = requisicao_com_retry(
        "POST",
        f"{base_url}/simulacoes",
        json_body=payload,
        headers={"Idempotency-Key": chave},
    )
    resp.raise_for_status()
    sim = resp.json()["simulacao"]
    print(f"[{hora_envio}] Pedido enviado: simulacao_id={sim['simulacao_id']} ({args.cenarios:,} cenários, {args.lotes} lotes)")

    final, t_falha, hora_falha = acompanhar_simulacao(
        base_url,
        sim["simulacao_id"],
        intervalo=2.0,
        modo_falha=True,
    )
    t_fim = time.perf_counter()
    hora_fim = agora_hora()

    imprimir_resultado(final)

    print("\nREGISTRO OFICIAL DO TESTE DE FALHA (Slide 19):")
    print(f"  Horário do envio:     {hora_envio}")
    print(f"  Horário da falha:     {hora_falha or '(não marcado com ENTER)'}")
    print(f"  Horário da conclusão: {hora_fim}")
    print(f"  Tempo total do pedido: {formatar_duracao(t_fim - t_envio)}")
    if t_falha is not None:
        print(f"  Tempo de recuperação: {formatar_duracao(t_fim - t_falha)}")


def cmd_consultar(args: argparse.Namespace) -> None:
    base_url = args.url.rstrip("/")
    resp = requisicao_com_retry("GET", f"{base_url}/simulacoes/{args.simulacao_id}")
    resp.raise_for_status()
    sim = resp.json()
    print(json.dumps(sim, indent=2, ensure_ascii=False))
    if sim.get("status") == "CONCLUIDO":
        imprimir_resultado(sim)


def cmd_ranking(args: argparse.Namespace) -> None:
    base_url = args.url.rstrip("/")
    resp = requisicao_com_retry("GET", f"{base_url}/ranking?limite={args.limite}")
    resp.raise_for_status()
    dados = resp.json()
    print(f"Modelo de consistência: {dados['modelo_consistencia']}")
    print(f"Instância de atendimento: {dados.get('instancia_atendimento')}")
    print("-" * 76)
    if not dados["ranking"]:
        print("(Nenhuma simulação concluída no ranking ainda.)")
        return
    for pos, item in enumerate(dados["ranking"], start=1):
        print(
            f"{pos:2d}. {item['nome_carteira']:<26} | VaR95={item['perda_maxima_esperada_var95_pct']:5.2f}% "
            f"(R$ {item['perda_maxima_esperada_var95_reais']:>10,.2f}) | "
            f"Retorno={item['retorno_medio_pct']:+6.2f}% | ID={item['simulacao_id'][:8]}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="CLI do sistema distribuído de simulação B3.")
    sub = parser.add_subparsers(dest="comando", required=True)

    p_saude = sub.add_parser("saude", help="Verifica saúde e balanceamento no ALB")
    p_saude.add_argument("--url", required=True, help="URL base do ALB (ex.: http://meu-alb.us-east-1.elb.amazonaws.com)")
    p_saude.add_argument("--vezes", type=int, default=4)
    p_saude.set_defaults(func=cmd_saude)

    p_env = sub.add_parser("enviar", help="Envia nova simulação com Idempotency-Key")
    p_env.add_argument("--url", required=True)
    p_env.add_argument("--nome", default="Carteira B3 Blue Chips")
    p_env.add_argument("--carteira", default=None, help="Ex.: PETR4=0.4,VALE3=0.3,ITUB4=0.3")
    p_env.add_argument("--valor", type=float, default=100_000.0)
    p_env.add_argument("--cenarios", type=int, default=1_000_000)
    p_env.add_argument("--lotes", type=int, default=20)
    p_env.add_argument("--dias", type=int, default=252)
    p_env.add_argument("--chave", default=None, help="Idempotency-Key manual (opcional)")
    p_env.add_argument("--aguardar", action="store_true")
    p_env.add_argument("--intervalo", type=float, default=2.0)
    p_env.set_defaults(func=cmd_enviar)

    p_idem = sub.add_parser("testar-idempotencia", help="Envia a mesma requisição 2x com mesma Idempotency-Key")
    p_idem.add_argument("--url", required=True)
    p_idem.add_argument("--carteira", default=None)
    p_idem.add_argument("--cenarios", type=int, default=200_000)
    p_idem.add_argument("--lotes", type=int, default=10)
    p_idem.add_argument("--aguardar", action="store_true")
    p_idem.set_defaults(func=cmd_testar_idempotencia)

    p_falha = sub.add_parser("teste-falha", help="Executa pedido de 1M cenários com cronômetro de falha ao vivo")
    p_falha.add_argument("--url", required=True)
    p_falha.add_argument("--carteira", default=None)
    p_falha.add_argument("--cenarios", type=int, default=1_000_000)
    p_falha.add_argument("--lotes", type=int, default=20)
    p_falha.set_defaults(func=cmd_teste_falha)

    p_cons = sub.add_parser("consultar", help="Consulta status/resultado forte (primário DynamoDB)")
    p_cons.add_argument("--url", required=True)
    p_cons.add_argument("simulacao_id")
    p_cons.set_defaults(func=cmd_consultar)

    p_rank = sub.add_parser("ranking", help="Consulta ranking das carteiras (GSI eventual)")
    p_rank.add_argument("--url", required=True)
    p_rank.add_argument("--limite", type=int, default=10)
    p_rank.set_defaults(func=cmd_ranking)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()

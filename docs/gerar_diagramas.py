"""Gera diagramas visuais em alta resolução (300 DPI) para o PDF e estudo visual da equipe.

Saídas:
- docs/diagrama-arquitetura.png (Seção 2 do Documento de Arquitetura e Parte 2 da Apresentação)
- docs/diagrama-fluxo-falha.png (Linha do tempo de falha R5 + mapa visual de consistência R4)
"""

from __future__ import annotations

from pathlib import Path

import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

DOCS_DIR = Path(__file__).resolve().parent

# Paleta editorial limpa (inspirada no material da disciplina)
COR_BG = "#FAF8F4"
COR_NAVY = "#1B2A4A"
COR_NAVY_CLARO = "#2C4270"
COR_TERRA = "#B84A27"
COR_AZUL_SUAVE = "#EBF1F8"
COR_TERRA_SUAVE = "#FDF1EC"
COR_VERDE = "#1F6E43"
COR_VERDE_SUAVE = "#EBF7F0"
COR_AMARELO = "#9A6700"
COR_AMARELO_SUAVE = "#FFF8E1"
COR_CINZA = "#4A5568"
COR_BORDA = "#CBD5E1"
COR_BRANCO = "#FFFFFF"


def _caixa(
    ax: plt.Axes,
    x: float,
    y: float,
    w: float,
    h: float,
    titulo: str,
    subtitulo: str = "",
    *,
    cor_fundo: str = COR_BRANCO,
    cor_borda: str = COR_NAVY,
    cor_titulo: str = COR_NAVY,
    cor_sub: str = COR_CINZA,
    lw: float = 1.6,
    estilo_borda: str = "solid",
    tam_titulo: float = 9.5,
    tam_sub: float = 7.6,
    zorder: int = 3,
) -> None:
    patch = FancyBboxPatch(
        (x, y),
        w,
        h,
        boxstyle="round,pad=0.06,rounding_size=0.14",
        facecolor=cor_fundo,
        edgecolor=cor_borda,
        linewidth=lw,
        linestyle=estilo_borda,
        zorder=zorder,
    )
    ax.add_patch(patch)
    if subtitulo:
        ax.text(
            x + w / 2,
            y + h * 0.65,
            titulo,
            ha="center",
            va="center",
            fontsize=tam_titulo,
            fontweight="bold",
            color=cor_titulo,
            zorder=zorder + 1,
        )
        ax.text(
            x + w / 2,
            y + h * 0.28,
            subtitulo,
            ha="center",
            va="center",
            fontsize=tam_sub,
            color=cor_sub,
            linespacing=1.25,
            zorder=zorder + 1,
        )
    else:
        ax.text(
            x + w / 2,
            y + h / 2,
            titulo,
            ha="center",
            va="center",
            fontsize=tam_titulo,
            fontweight="bold",
            color=cor_titulo,
            zorder=zorder + 1,
        )


def _seta(
    ax: plt.Axes,
    p1: tuple[float, float],
    p2: tuple[float, float],
    *,
    cor: str = COR_NAVY,
    lw: float = 1.5,
    estilo: str = "solid",
    rad: float = 0.0,
    zorder: int = 4,
) -> None:
    arr = FancyArrowPatch(
        p1,
        p2,
        arrowstyle="-|>,head_length=6,head_width=3.5",
        connectionstyle=f"arc3,rad={rad}",
        color=cor,
        linewidth=lw,
        linestyle=estilo,
        zorder=zorder,
    )
    ax.add_patch(arr)


def _rotulo(
    ax: plt.Axes,
    x: float,
    y: float,
    texto: str,
    *,
    cor: str = COR_NAVY,
    fundo: str = COR_BG,
    tam: float = 7.2,
    negrito: bool = False,
) -> None:
    ax.text(
        x,
        y,
        texto,
        ha="center",
        va="center",
        fontsize=tam,
        fontweight="bold" if negrito else "normal",
        color=cor,
        bbox={"boxstyle": "round,pad=0.22", "facecolor": fundo, "edgecolor": "none", "alpha": 0.94},
        zorder=6,
    )


def gerar_diagrama_arquitetura(saida: Path) -> None:
    fig, ax = plt.subplots(figsize=(16, 9.2), dpi=300)
    fig.patch.set_facecolor(COR_BG)
    ax.set_facecolor(COR_BG)
    ax.set_xlim(0, 16)
    ax.set_ylim(0, 9.2)
    ax.axis("off")

    # Cabeçalho
    ax.text(
        0.4,
        8.82,
        "ARQUITETURA NA AWS (us-east-1) · TEMA D — SIMULAÇÃO DE INVESTIMENTOS B3 (MONTE CARLO)",
        fontsize=12.5,
        fontweight="bold",
        color=COR_NAVY,
    )
    ax.text(
        0.4,
        8.48,
        "Padrão: Serviço de Entrada (ALB) + Fila SQS + Trabalhadores em Paralelo | Posse exclusiva de dados (R1) | Multi-AZ (R4/R5) | IaC AWS CLI + LabInstanceProfile (R6/R8)",
        fontsize=8.3,
        color=COR_CINZA,
    )

    # Moldura AWS Cloud us-east-1
    aws_box = FancyBboxPatch(
        (2.45, 0.45),
        13.25,
        7.8,
        boxstyle="round,pad=0.06,rounding_size=0.18",
        facecolor="#FFFFFF",
        edgecolor=COR_NAVY,
        linewidth=1.5,
        zorder=1,
    )
    ax.add_patch(aws_box)
    ax.text(2.65, 8.03, "Nuvem AWS · Região us-east-1 (AWS Academy Learner Lab)", fontsize=9.0, fontweight="bold", color=COR_NAVY)

    # Molduras das 2 Zonas de Disponibilidade (Camada Compute)
    az_a = FancyBboxPatch(
        (4.55, 4.92),
        5.9,
        2.85,
        boxstyle="round,pad=0.05,rounding_size=0.14",
        facecolor=COR_AZUL_SUAVE,
        edgecolor="#94A3B8",
        linewidth=1.2,
        linestyle="--",
        zorder=2,
    )
    ax.add_patch(az_a)
    ax.text(4.72, 7.56, "Zona de Disponibilidade · us-east-1a", fontsize=8.3, fontweight="bold", color=COR_NAVY_CLARO, zorder=3)

    az_b = FancyBboxPatch(
        (4.55, 1.32),
        5.9,
        2.85,
        boxstyle="round,pad=0.05,rounding_size=0.14",
        facecolor=COR_AZUL_SUAVE,
        edgecolor="#94A3B8",
        linewidth=1.2,
        linestyle="--",
        zorder=2,
    )
    ax.add_patch(az_b)
    ax.text(4.72, 3.94, "Zona de Disponibilidade · us-east-1b", fontsize=8.3, fontweight="bold", color=COR_NAVY_CLARO, zorder=3)

    # Moldura Serviços Gerenciados Multi-AZ (Dados)
    dados_box = FancyBboxPatch(
        (10.85, 1.32),
        4.6,
        6.45,
        boxstyle="round,pad=0.05,rounding_size=0.14",
        facecolor="#F8FAFC",
        edgecolor=COR_TERRA,
        linewidth=1.4,
        linestyle="-",
        zorder=2,
    )
    ax.add_patch(dados_box)
    ax.text(11.05, 7.56, "Serviços Gerenciados Replicados (3+ AZs)", fontsize=8.5, fontweight="bold", color=COR_TERRA, zorder=3)

    # 1. Cliente CLI (fora da AWS)
    _caixa(
        ax,
        0.35,
        3.82,
        1.8,
        1.55,
        "Cliente / CLI",
        "cli.py / benchmark.py\nIdempotency-Key\nTimeout 5s · 4x backoff",
        cor_fundo=COR_BRANCO,
        cor_borda=COR_NAVY,
        tam_titulo=9.4,
        tam_sub=7.2,
    )

    # 2. Application Load Balancer
    _caixa(
        ax,
        2.68,
        3.82,
        1.55,
        1.55,
        "Application\nLoad Balancer",
        "HTTP :80 -> :8000\nGET /saude (10s)\n2 falhas: remove",
        cor_fundo=COR_TERRA_SUAVE,
        cor_borda=COR_TERRA,
        cor_titulo=COR_TERRA,
        tam_titulo=8.8,
        tam_sub=7.1,
    )

    # 3. Instâncias Servico de Entrada (AZ A e AZ B)
    _caixa(
        ax,
        4.8,
        5.42,
        2.12,
        1.52,
        "servico-entrada A",
        "EC2 t3.micro · FastAPI :8000\nIdempotência + Partição 20 lotes\nConsolidação VaR/CVaR",
        cor_fundo=COR_NAVY,
        cor_borda=COR_NAVY,
        cor_titulo=COR_BRANCO,
        cor_sub="#E2E8F0",
        tam_titulo=9.0,
        tam_sub=6.9,
    )
    _caixa(
        ax,
        4.8,
        1.82,
        2.12,
        1.52,
        "servico-entrada B",
        "EC2 t3.micro · FastAPI :8000\nIdempotência + Partição 20 lotes\nConsolidação VaR/CVaR",
        cor_fundo=COR_NAVY,
        cor_borda=COR_NAVY,
        cor_titulo=COR_BRANCO,
        cor_sub="#E2E8F0",
        tam_titulo=9.0,
        tam_sub=6.9,
    )

    # 4. Fila SQS + DLQ (posicionada exatamente na faixa central entre AZ A e AZ B)
    _caixa(
        ax,
        7.15,
        4.10,
        1.34,
        1.16,
        "Amazon SQS",
        "sdp-b3-lotes (20 lotes)\nVis.Timeout 45s + DLQ",
        cor_fundo=COR_AMARELO_SUAVE,
        cor_borda=COR_AMARELO,
        cor_titulo=COR_AMARELO,
        tam_titulo=8.3,
        tam_sub=6.6,
        zorder=5,
    )

    # 5. Instâncias Servico de Trabalho (AZ A e AZ B)
    _caixa(
        ax,
        8.72,
        5.42,
        1.52,
        1.52,
        "servico-trabalho A",
        "EC2 t3.micro\nProcessPool (2)\nMonte Carlo B3",
        cor_fundo="#2D3748",
        cor_borda="#1A202C",
        cor_titulo=COR_BRANCO,
        cor_sub="#E2E8F0",
        tam_titulo=8.6,
        tam_sub=6.9,
    )
    _caixa(
        ax,
        8.72,
        1.82,
        1.52,
        1.52,
        "servico-trabalho B",
        "EC2 t3.micro\nProcessPool (2)\nMonte Carlo B3",
        cor_fundo="#2D3748",
        cor_borda="#1A202C",
        cor_titulo=COR_BRANCO,
        cor_sub="#E2E8F0",
        tam_titulo=8.6,
        tam_sub=6.9,
    )

    # 6. Serviços Gerenciados de Dados (separados por posse!)
    _caixa(
        ax,
        11.1,
        5.62,
        4.1,
        1.62,
        "DynamoDB · Dono: servico-entrada",
        "sdp-pedidos-simulacao · sdp-chaves-idempotencia · sdp-lotes-recebidos\nLeitura FORTE (ConsistentRead=True -> Primário)\nTransactWriteItems atômico (sem soma dupla)",
        cor_fundo=COR_VERDE_SUAVE,
        cor_borda=COR_VERDE,
        cor_titulo=COR_VERDE,
        tam_titulo=8.4,
        tam_sub=6.8,
    )
    _caixa(
        ax,
        11.1,
        4.32,
        4.1,
        1.02,
        "DynamoDB GSI · gsi-ranking (Cópia Assíncrona)",
        "Ranking de carteiras (GET /ranking)\nLeitura EVENTUAL · pode vir desatualizada até ~1 s",
        cor_fundo=COR_AMARELO_SUAVE,
        cor_borda=COR_AMARELO,
        cor_titulo=COR_AMARELO,
        tam_titulo=8.2,
        tam_sub=6.8,
    )
    _caixa(
        ax,
        11.1,
        2.90,
        4.1,
        1.12,
        "DynamoDB · Dono: servico-trabalho",
        "sdp-resultados-lotes (controle ja_concluido + callback)\nLeitura FORTE (ConsistentRead=True -> Primário)",
        cor_fundo=COR_TERRA_SUAVE,
        cor_borda=COR_TERRA,
        cor_titulo=COR_TERRA,
        tam_titulo=8.3,
        tam_sub=6.8,
    )
    _caixa(
        ax,
        11.1,
        1.52,
        4.1,
        1.12,
        "Amazon S3 · sdp-b3-simulacao (3+ AZs)",
        "dados/b3_cotacoes.csv (leitura workers · 248 pregões reais)\nresultados/{id}/lote_XXX.json (dono: servico-trabalho)",
        cor_fundo=COR_AZUL_SUAVE,
        cor_borda=COR_NAVY_CLARO,
        cor_titulo=COR_NAVY,
        tam_titulo=8.3,
        tam_sub=6.8,
    )

    # Setas principais
    # Cliente -> ALB
    _seta(ax, (2.15, 4.60), (2.68, 4.60), cor=COR_NAVY, lw=1.8)
    _rotulo(ax, 2.38, 5.10, "HTTP REST\nPOST/GET", cor=COR_NAVY, fundo=COR_BG, tam=6.7, negrito=True)

    # ALB -> Entrada A / B
    _seta(ax, (4.23, 4.98), (4.8, 6.18), cor=COR_TERRA, lw=1.6)
    _seta(ax, (4.23, 4.22), (4.8, 2.65), cor=COR_TERRA, lw=1.6)

    # Entrada A / B -> SQS
    _seta(ax, (6.92, 5.90), (7.52, 5.26), cor=COR_AMARELO, lw=1.6)
    _seta(ax, (6.92, 2.95), (7.52, 4.10), cor=COR_AMARELO, lw=1.6)
    _rotulo(ax, 7.12, 5.60, "SendBatch", cor=COR_AMARELO, fundo=COR_AZUL_SUAVE, tam=6.6, negrito=True)

    # SQS -> Trabalho A / B
    _seta(ax, (8.16, 5.26), (8.72, 5.90), cor=COR_AMARELO, lw=1.6)
    _seta(ax, (8.16, 4.10), (8.72, 2.95), cor=COR_AMARELO, lw=1.6)
    _rotulo(ax, 8.46, 3.62, "Long Poll\n20s", cor=COR_AMARELO, fundo=COR_AZUL_SUAVE, tam=6.5, negrito=True)

    # Entrada -> DynamoDB Entrada (barramento limpo acima de servico-trabalho A)
    ax.plot([5.86, 5.86, 10.62, 10.62], [6.94, 7.22, 7.22, 6.42], color=COR_VERDE, linewidth=1.6, zorder=4)
    _seta(ax, (10.62, 6.42), (11.1, 6.42), cor=COR_VERDE, lw=1.6)
    _rotulo(ax, 8.55, 7.24, "HTTPS boto3 (ConsistentRead=True / GSI / TransactWrite)", cor=COR_VERDE, fundo=COR_BRANCO, tam=6.8, negrito=True)

    # Trabalho -> DynamoDB Trabalho & S3 (barramento limpo à direita de AZ A e AZ B)
    ax.plot([10.24, 10.62, 10.62], [6.05, 6.05, 3.45], color=COR_TERRA, linewidth=1.4, zorder=4)
    ax.plot([10.24, 10.62], [2.75, 2.75], color=COR_TERRA, linewidth=1.4, zorder=4)
    _seta(ax, (10.62, 3.45), (11.1, 3.45), cor=COR_TERRA, lw=1.5)
    _seta(ax, (10.62, 2.75), (10.62, 2.08), cor=COR_NAVY_CLARO, lw=1.4)
    _seta(ax, (10.62, 2.08), (11.1, 2.08), cor=COR_NAVY_CLARO, lw=1.5)

    # Callback REST: Trabalho -> ALB (caminho ortogonal limpo abaixo da Zona B!)
    ax.plot(
        [9.48, 9.48, 3.45, 3.45],
        [1.82, 0.90, 0.90, 3.74],
        color=COR_TERRA,
        linewidth=1.7,
        linestyle="--",
        zorder=4,
    )
    _seta(ax, (3.45, 3.55), (3.45, 3.82), cor=COR_TERRA, lw=1.7)
    _rotulo(
        ax,
        6.48,
        0.90,
        "Callback REST: PUT /interno/simulacoes/{id}/lotes/{lote_id} (timeout 5s, 4x backoff exponencial, idempotente)",
        cor=COR_TERRA,
        fundo=COR_TERRA_SUAVE,
        tam=7.1,
        negrito=True,
    )

    # Rodapé de segurança (R8)
    ax.text(
        0.4,
        0.16,
        "Segurança (R8): Credenciais AWS via LabInstanceProfile (zero chaves no código) · SSH (porta 22) restrito ao IP /32 da equipe · API :8000 restrita ao SG do ALB.",
        fontsize=7.6,
        color=COR_CINZA,
        style="italic",
    )

    fig.tight_layout(pad=0.3)
    fig.savefig(saida, dpi=300, facecolor=COR_BG)
    plt.close(fig)


def gerar_diagrama_fluxo_falha(saida: Path) -> None:
    fig, ax = plt.subplots(figsize=(15.5, 8.5), dpi=300)
    fig.patch.set_facecolor(COR_BG)
    ax.set_facecolor(COR_BG)
    ax.set_xlim(0, 15.5)
    ax.set_ylim(0, 8.5)
    ax.axis("off")

    ax.text(
        0.4,
        8.12,
        "GUIA VISUAL: TOLERÂNCIA A FALHAS (R5), IDEMPOTÊNCIA (R3) E CONSISTÊNCIA (R4)",
        fontsize=12.5,
        fontweight="bold",
        color=COR_NAVY,
    )
    ax.text(
        0.4,
        7.78,
        "O que acontece segundo a segundo quando encerramos uma instância EC2 ao vivo durante o processamento de 1 milhão de cenários",
        fontsize=8.4,
        color=COR_CINZA,
    )

    # --- PAINEL SUPERIOR: LINHA DO TEMPO DA FALHA ---
    p_top = FancyBboxPatch(
        (0.4, 4.35),
        14.7,
        3.2,
        boxstyle="round,pad=0.05,rounding_size=0.14",
        facecolor=COR_BRANCO,
        edgecolor=COR_NAVY,
        linewidth=1.4,
        zorder=1,
    )
    ax.add_patch(p_top)
    ax.text(0.65, 7.25, "1. Linha do Tempo do Teste de Falha ao Vivo (20 lotes × 50.000 cenários = 1.000.000 cenários)", fontsize=9.5, fontweight="bold", color=COR_NAVY)

    # Barra VisibilityTimeout
    vis_bar = FancyBboxPatch(
        (4.2, 6.45),
        5.8,
        0.46,
        boxstyle="round,pad=0.02,rounding_size=0.08",
        facecolor=COR_AMARELO_SUAVE,
        edgecolor=COR_AMARELO,
        linewidth=1.2,
        zorder=2,
    )
    ax.add_patch(vis_bar)
    ax.text(7.1, 6.68, "Janela de Invisibilidade SQS (VisibilityTimeout = 45 s) — lote em voo oculto até expirar", ha="center", va="center", fontsize=7.6, fontweight="bold", color=COR_AMARELO, zorder=3)

    # Eixo horizontal da linha do tempo
    ax.plot([1.0, 14.5], [5.85, 5.85], color="#94A3B8", linewidth=2.4, zorder=2)

    marcos = [
        (1.2, "t = 0 s", "Envio (POST)\n20 lotes na SQS\nHTTP 201 (<1s)", COR_NAVY),
        (4.2, "t = 12 s", "Worker A (1a)\npega Lote 5\n(em andamento)", COR_NAVY_CLARO),
        (5.8, "t = 15 s", "FALHA AO VIVO!\nWorker A encerrado\n(sem delete SQS)", COR_TERRA),
        (10.0, "t = 57 s", "Timeout expira!\nLote 5 volta\nvisível na fila", COR_AMARELO),
        (12.2, "t = 62 s", "Worker B (1b)\nconclui Lote 5\n(mesma seed!)", COR_VERDE),
        (14.2, "t = 63 s", "20/20 CONCLUÍDO\n1.000.000 cenários\n0 perda · 0 dobra", COR_VERDE),
    ]
    for x, tempo, desc, cor in marcos:
        ax.scatter([x], [5.85], s=140, color=cor, zorder=5, edgecolors=COR_BRANCO, linewidths=1.8)
        ax.text(x, 6.13, tempo, ha="center", va="bottom", fontsize=7.8, fontweight="bold", color=cor, zorder=5)
        ax.text(x, 5.56, desc, ha="center", va="top", fontsize=7.1, color="#1E293B", linespacing=1.25, zorder=5)

    ax.text(
        0.65,
        4.55,
        "Regra 1 (Slide 17): sqs.delete_message() só roda APÓS gravar no S3, registrar em sdp-resultados-lotes e receber 200/201 do callback PUT.\n"
        "Regra 2 (Slide 17): VisibilityTimeout (45 s) >> tempo de 1 lote (~4 s) -> margem de ~10x e recuperação rápida (< 60 s) dentro dos 2,5 min da apresentação.",
        fontsize=7.6,
        color=COR_CINZA,
    )

    # --- PAINEL INFERIOR ESQUERDO: CONSISTÊNCIA (R4) ---
    p_esq = FancyBboxPatch(
        (0.4, 0.45),
        7.15,
        3.6,
        boxstyle="round,pad=0.05,rounding_size=0.14",
        facecolor=COR_BRANCO,
        edgecolor=COR_VERDE,
        linewidth=1.4,
        zorder=1,
    )
    ax.add_patch(p_esq)
    ax.text(0.65, 3.76, "2. Mapa de Consistência (R4 — Coerente com o Código)", fontsize=9.3, fontweight="bold", color=COR_VERDE)

    _caixa(
        ax,
        0.68,
        2.25,
        6.58,
        1.25,
        "LEITURA FORTE -> PRIMÁRIO / LÍDER (ConsistentRead=True)",
        "• GET /simulacoes/{id} (status e resultado consolidado logo após envio)\n• Verificação de Idempotency-Key e contagem de lotes (TransactWriteItems)\n• Checagem ja_concluido no worker · S3 (read-after-write forte)",
        cor_fundo=COR_VERDE_SUAVE,
        cor_borda=COR_VERDE,
        cor_titulo=COR_VERDE,
        tam_titulo=8.2,
        tam_sub=7.0,
    )
    _caixa(
        ax,
        0.68,
        0.72,
        6.58,
        1.25,
        "LEITURA EVENTUAL -> CÓPIA ASSÍNCRONA (atraso típico < 1 s)",
        "• GET /ranking consulta o Global Secondary Index (gsi-ranking) no DynamoDB\n• O GSI replica escritas da tabela base de forma assíncrona em 3 AZs\n• Aceitável ver o ranking atualizado ~1 s após a simulação concluir",
        cor_fundo=COR_AMARELO_SUAVE,
        cor_borda=COR_AMARELO,
        cor_titulo=COR_AMARELO,
        tam_titulo=8.2,
        tam_sub=7.0,
    )

    # --- PAINEL INFERIOR DIREITO: DUPLA PROTEÇÃO CONTRA DUPLICIDADE (R3) ---
    p_dir = FancyBboxPatch(
        (7.95, 0.45),
        7.15,
        3.6,
        boxstyle="round,pad=0.05,rounding_size=0.14",
        facecolor=COR_BRANCO,
        edgecolor=COR_TERRA,
        linewidth=1.4,
        zorder=1,
    )
    ax.add_patch(p_dir)
    ax.text(8.2, 3.76, "3. Dupla Barreira de Idempotência (R3 — Zero Duplicação)", fontsize=9.3, fontweight="bold", color=COR_TERRA)

    _caixa(
        ax,
        8.22,
        2.25,
        6.58,
        1.25,
        "Barreira 1 · Entrada (POST /simulacoes com Idempotency-Key)",
        "• TransactWriteItems exige attribute_not_exists(idempotency_key)\n• 1ª chamada -> HTTP 201 Created | Repetição -> HTTP 200 OK (mesmo ID)\n• Não reenfileira lotes na SQS (evita cobrar/processar 2x)",
        cor_fundo=COR_TERRA_SUAVE,
        cor_borda=COR_TERRA,
        cor_titulo=COR_TERRA,
        tam_titulo=8.2,
        tam_sub=7.0,
    )
    _caixa(
        ax,
        8.22,
        0.72,
        6.58,
        1.25,
        "Barreira 2 · Lotes (PUT /interno + TransactWriteItems + Seed Fixa)",
        "• attribute_not_exists(lote_id) + ADD lotes_concluidos :1 na mesma transação\n• Conflito concorrente (TransactionConflict) -> retry interno com jitter\n• Seed sha256(sim_id:lote:sublote) -> reprocessamento gera números idênticos",
        cor_fundo=COR_AZUL_SUAVE,
        cor_borda=COR_NAVY_CLARO,
        cor_titulo=COR_NAVY,
        tam_titulo=8.2,
        tam_sub=7.0,
    )

    fig.tight_layout(pad=0.3)
    fig.savefig(saida, dpi=300, facecolor=COR_BG)
    plt.close(fig)


if __name__ == "__main__":
    gerar_diagrama_arquitetura(DOCS_DIR / "diagrama-arquitetura.png")
    gerar_diagrama_fluxo_falha(DOCS_DIR / "diagrama-fluxo-falha.png")
    print("Diagramas gerados com sucesso em:", DOCS_DIR)

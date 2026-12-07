"""Serviço de Entrada (REST / FastAPI) — Simulação de Investimentos na B3.

Responsabilidades (R1):
- Receber pedidos de simulação com proteção de idempotência (Idempotency-Key)
- Particionar a carga em lotes e publicar na fila SQS
- Receber callbacks idempotentes dos trabalhadores (PUT /interno/...) e consolidar o resultado
- Servir consultas fortes de status (ConsistentRead=True) e consulta eventual de ranking (GSI)
"""

from __future__ import annotations

import datetime as dt
import logging
import os
import urllib.request
import uuid
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Path, Response
from pydantic import BaseModel, Field, field_validator, model_validator

from db import RepositorioEntrada
from queue_client import PublicadorSQS

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [servico-entrada] %(message)s",
)
logger = logging.getLogger("servico-entrada")

ATIVOS_SUPORTADOS = {
    "PETR4",
    "VALE3",
    "ITUB4",
    "BBDC4",
    "BBAS3",
    "ABEV3",
    "WEGE3",
    "B3SA3",
}


def _obter_metadado_ec2(caminho: str, padrao: str) -> str:
    """Consulta metadados da instância EC2 via IMDSv2 (com fallback local)."""
    try:
        req_token = urllib.request.Request(
            "http://169.254.169.254/latest/api/token",
            method="PUT",
            headers={"X-aws-ec2-metadata-token-ttl-seconds": "60"},
        )
        with urllib.request.urlopen(req_token, timeout=1) as resp:
            token = resp.read().decode("utf-8")

        req_meta = urllib.request.Request(
            f"http://169.254.169.254/latest/meta-data/{caminho}",
            headers={"X-aws-ec2-metadata-token": token},
        )
        with urllib.request.urlopen(req_meta, timeout=1) as resp:
            return resp.read().decode("utf-8").strip()
    except Exception:
        return padrao


def _segundos_desde(iso_str: str | None) -> float:
    if not iso_str:
        return 999.0
    try:
        criado = dt.datetime.fromisoformat(iso_str)
        if criado.tzinfo is None:
            criado = criado.replace(tzinfo=dt.timezone.utc)
        return (dt.datetime.now(dt.timezone.utc) - criado).total_seconds()
    except ValueError:
        return 999.0


INSTANCIA_ID = os.getenv("INSTANCE_ID") or _obter_metadado_ec2("instance-id", "local-entrada")
ZONA_AZ = os.getenv("AVAILABILITY_ZONE") or _obter_metadado_ec2(
    "placement/availability-zone", "local-az"
)


class PedidoSimulacaoRequest(BaseModel):
    nome_carteira: str = Field(default="Carteira B3 Padrão", min_length=1, max_length=100)
    carteira: dict[str, float] = Field(
        ...,
        description="Mapa de ativo da B3 para peso relativo (ex.: {'PETR4': 0.4, 'VALE3': 0.3, 'ITUB4': 0.3})",
    )
    valor_inicial: float = Field(default=100_000.0, gt=0, le=1_000_000_000)
    cenarios: int = Field(default=1_000_000, ge=1_000, le=5_000_000)
    num_lotes: int = Field(default=20, ge=1, le=100)
    dias_uteis: int = Field(default=252, ge=20, le=504)

    @field_validator("carteira")
    @classmethod
    def validar_carteira(cls, valor: dict[str, float]) -> dict[str, float]:
        if not valor:
            raise ValueError("Informe ao menos um ativo da B3 na carteira.")
        normalizada: dict[str, float] = {}
        soma = 0.0
        for ticker, peso in valor.items():
            ativo = ticker.strip().upper()
            if ativo not in ATIVOS_SUPORTADOS:
                raise ValueError(
                    f"Ativo '{ativo}' não suportado. Disponíveis: {sorted(ATIVOS_SUPORTADOS)}"
                )
            if peso <= 0:
                raise ValueError(f"Peso do ativo '{ativo}' deve ser positivo.")
            normalizada[ativo] = float(peso)
            soma += float(peso)
        return {k: round(v / soma, 6) for k, v in normalizada.items()}

    @model_validator(mode="after")
    def validar_tamanho_do_lote(self) -> "PedidoSimulacaoRequest":
        # Garante que cada lote caiba com folga dentro do VisibilityTimeout (45 s) — Regra 2
        if self.cenarios / self.num_lotes > 150_000:
            raise ValueError(
                "Cada lote pode ter no máximo 150.000 cenários para respeitar o VisibilityTimeout da fila SQS. "
                "Aumente 'num_lotes' (ex.: 20 lotes para 1.000.000 cenários)."
            )
        return self


class CallbackLoteRequest(BaseModel):
    worker_id: str = Field(..., min_length=1)
    worker_az: str = Field(..., min_length=1)
    s3_key: str = Field(..., min_length=1)
    duracao_segundos: float = Field(..., ge=0)
    metricas: dict[str, Any]


def criar_app(
    repo: RepositorioEntrada | None = None,
    publicador: PublicadorSQS | None = None,
) -> FastAPI:
    """Factory do aplicativo FastAPI para facilitar injeção em testes automatizados."""
    app = FastAPI(
        title="Serviço de Entrada — Simulação de Investimentos B3 (Monte Carlo)",
        version="1.0.0",
    )

    app.state.repo = repo
    app.state.publicador = publicador

    def _repo() -> RepositorioEntrada:
        if app.state.repo is None:
            app.state.repo = RepositorioEntrada()
        return app.state.repo

    def _pub() -> PublicadorSQS:
        if app.state.publicador is None:
            app.state.publicador = PublicadorSQS()
        return app.state.publicador

    @app.get("/saude")
    def saude() -> dict[str, Any]:
        return {
            "status": "ok",
            "servico": "servico-entrada",
            "instancia": INSTANCIA_ID,
            "zona": ZONA_AZ,
        }

    @app.post("/simulacoes", status_code=201)
    def criar_simulacao(
        payload: PedidoSimulacaoRequest,
        response: Response,
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ) -> dict[str, Any]:
        if not idempotency_key or not idempotency_key.strip():
            raise HTTPException(
                status_code=400,
                detail="Cabeçalho 'Idempotency-Key' obrigatório para proteção contra duplicidade.",
            )

        chave = idempotency_key.strip()
        novo_id = str(uuid.uuid4())
        pedido, duplicado = _repo().criar_ou_obter_simulacao(
            idempotency_key=chave,
            simulacao_id=novo_id,
            nome_carteira=payload.nome_carteira,
            carteira=payload.carteira,
            valor_inicial=payload.valor_inicial,
            cenarios=payload.cenarios,
            total_lotes=payload.num_lotes,
            dias_uteis=payload.dias_uteis,
            instancia_entrada=f"{INSTANCIA_ID} ({ZONA_AZ})",
        )

        # Publica lotes se for pedido novo ou se uma execução anterior travou em ENFILEIRANDO (> 5 s)
        precisa_enfileirar = (not duplicado) or (
            pedido.get("status") == "ENFILEIRANDO" and _segundos_desde(pedido.get("criado_em")) > 5.0
        )
        if precisa_enfileirar:
            try:
                _pub().publicar_lotes(
                    simulacao_id=pedido["simulacao_id"],
                    carteira=pedido["carteira"],
                    valor_inicial=float(pedido["valor_inicial"]),
                    cenarios_totais=int(pedido["cenarios_solicitados"]),
                    total_lotes=int(pedido["total_lotes"]),
                    dias_uteis=int(pedido["dias_uteis"]),
                )
            except Exception as exc:
                logger.exception("Erro ao enfileirar lotes na SQS para simulacao=%s", pedido["simulacao_id"])
                raise HTTPException(
                    status_code=503,
                    detail="Fila de processamento temporariamente indisponível. Repita a chamada com a mesma Idempotency-Key.",
                ) from exc
            _repo().marcar_em_andamento(pedido["simulacao_id"])
            pedido["status"] = "EM_ANDAMENTO"

        if duplicado:
            response.status_code = 200
            logger.info(
                "[%s|%s] Pedido repetido absorvido por Idempotency-Key=%s -> simulacao_id=%s",
                INSTANCIA_ID,
                ZONA_AZ,
                chave,
                pedido["simulacao_id"],
            )
        else:
            response.status_code = 201
            logger.info(
                "[%s|%s] Nova simulacao=%s enfileirada (%d lotes, %d cenarios)",
                INSTANCIA_ID,
                ZONA_AZ,
                pedido["simulacao_id"],
                pedido["total_lotes"],
                pedido["cenarios_solicitados"],
            )

        return {
            "duplicado": duplicado,
            "instancia_atendimento": f"{INSTANCIA_ID} ({ZONA_AZ})",
            "simulacao": pedido,
        }

    @app.get("/simulacoes/{simulacao_id}")
    def consultar_simulacao(simulacao_id: str) -> dict[str, Any]:
        detalhes = _repo().obter_simulacao_detalhada(simulacao_id)
        if not detalhes:
            raise HTTPException(status_code=404, detail="Simulação não encontrada.")
        detalhes["instancia_atendimento"] = f"{INSTANCIA_ID} ({ZONA_AZ})"
        return detalhes

    @app.get("/ranking")
    def consultar_ranking(limite: int = 10) -> dict[str, Any]:
        limite_seguro = max(1, min(50, limite))
        resp = _repo().obter_ranking(limite=limite_seguro)
        resp["instancia_atendimento"] = f"{INSTANCIA_ID} ({ZONA_AZ})"
        return resp

    @app.put("/interno/simulacoes/{simulacao_id}/lotes/{lote_id}")
    def receber_lote_concluido(
        simulacao_id: str,
        payload: CallbackLoteRequest,
        lote_id: int = Path(..., ge=1, description="Número do lote, de 1 até total_lotes da simulação"),
    ) -> dict[str, Any]:
        try:
            resultado = _repo().registrar_lote_e_consolidar(
                simulacao_id=simulacao_id,
                lote_id=lote_id,
                worker_id=payload.worker_id,
                worker_az=payload.worker_az,
                s3_key=payload.s3_key,
                duracao_segundos=payload.duracao_segundos,
                metricas=payload.metricas,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            # Lote fora do intervalo 1..total_lotes: erro permanente, não deve ser somado
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        logger.info(
            "[%s|%s] Lote %d/%d da simulacao=%s recebido de %s (%s) | ja_contabilizado=%s | concluido_agora=%s",
            INSTANCIA_ID,
            ZONA_AZ,
            lote_id,
            resultado["total_lotes"],
            simulacao_id,
            payload.worker_id,
            payload.worker_az,
            resultado["ja_contabilizado"],
            resultado["concluido_agora"],
        )
        return resultado

    return app


app = criar_app()

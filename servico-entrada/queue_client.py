"""Publicação resiliente dos lotes de simulação na fila Amazon SQS."""

from __future__ import annotations

import json
import os
import time
from typing import Any

import boto3
from botocore.config import Config

AWS_REGION = os.getenv("AWS_REGION", os.getenv("AWS_DEFAULT_REGION", "us-east-1"))
SQS_QUEUE_URL = os.getenv("SQS_QUEUE_URL", "")


class PublicadorSQS:
    """Envia lotes para a fila SQS com timeout, backoff exponencial e particionamento em blocos de 10."""

    def __init__(self, sqs_client: Any = None, queue_url: str = SQS_QUEUE_URL) -> None:
        cfg = Config(
            region_name=AWS_REGION,
            connect_timeout=3,
            read_timeout=5,
            retries={"max_attempts": 4, "mode": "standard"},
        )
        self._sqs = sqs_client or boto3.client("sqs", config=cfg)
        self.queue_url = queue_url

    def publicar_lotes(
        self,
        simulacao_id: str,
        carteira: dict[str, float],
        valor_inicial: float,
        cenarios_totais: int,
        total_lotes: int,
        dias_uteis: int,
    ) -> int:
        """Divide os cenários igualmente em `total_lotes` mensagens SQS e publica com retry."""
        if not self.queue_url:
            raise RuntimeError("Variável SQS_QUEUE_URL não configurada.")

        base = cenarios_totais // total_lotes
        resto = cenarios_totais % total_lotes

        mensagens = []
        for lote_id in range(1, total_lotes + 1):
            cenarios_lote = base + (1 if lote_id <= resto else 0)
            corpo = {
                "simulacao_id": simulacao_id,
                "lote_id": lote_id,
                "total_lotes": total_lotes,
                "carteira": carteira,
                "valor_inicial": valor_inicial,
                "cenarios_no_lote": cenarios_lote,
                "dias_uteis": dias_uteis,
            }
            mensagens.append(
                {
                    "Id": f"lote-{lote_id}",
                    "MessageBody": json.dumps(corpo),
                }
            )

        enviadas = 0
        # Amazon SQS aceita no máximo 10 mensagens por chamada SendMessageBatch
        for inicio in range(0, len(mensagens), 10):
            pendentes = mensagens[inicio : inicio + 10]
            for tentativa in range(4):
                resp = self._sqs.send_message_batch(QueueUrl=self.queue_url, Entries=pendentes)
                falhas = resp.get("Failed", [])
                enviadas += len(resp.get("Successful", []))
                if not falhas:
                    break
                ids_falhos = {f["Id"] for f in falhas}
                pendentes = [m for m in pendentes if m["Id"] in ids_falhos]
                if tentativa < 3:
                    time.sleep(0.5 * (2**tentativa))
            else:
                raise RuntimeError(f"Falha ao publicar lotes na SQS após 4 tentativas: {pendentes}")

        return enviadas

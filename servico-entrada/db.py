"""Camada de acesso ao Amazon DynamoDB pertencente exclusivamente ao servico-entrada.

Tabelas gerenciadas (replicadas automaticamente em 3 AZs em us-east-1):
- sdp-chaves-idempotencia: garante unicidade de Idempotency-Key (leitura forte)
- sdp-pedidos-simulacao: estado e resultado da simulação (leitura forte no primário)
  + GSI gsi-ranking: ranking das carteiras concluídas (leitura eventual, atraso < 1 s)
- sdp-lotes-recebidos: garante que cada lote seja contabilizado exatamente uma vez
"""

from __future__ import annotations

import datetime as dt
import math
import os
import random
import time
from decimal import Decimal
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from boto3.dynamodb.types import TypeSerializer
from botocore.config import Config
from botocore.exceptions import ClientError

from agregador import consolidar_lotes

AWS_REGION = os.getenv("AWS_REGION", os.getenv("AWS_DEFAULT_REGION", "us-east-1"))
TABELA_PEDIDOS = os.getenv("TABELA_PEDIDOS", "sdp-pedidos-simulacao")
TABELA_IDEMPOTENCIA = os.getenv("TABELA_IDEMPOTENCIA", "sdp-chaves-idempotencia")
TABELA_LOTES_RECEBIDOS = os.getenv("TABELA_LOTES_RECEBIDOS", "sdp-lotes-recebidos")
GSI_RANKING = os.getenv("GSI_RANKING", "gsi-ranking")

_SERIALIZER = TypeSerializer()


def _agora_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def para_decimal(obj: Any) -> Any:
    """Converte floats recursivamente para Decimal para gravação no DynamoDB."""
    if isinstance(obj, bool):
        return obj
    if isinstance(obj, float):
        if not math.isfinite(obj):
            raise ValueError(f"Valor numérico inválido para DynamoDB: {obj}")
        return Decimal(str(round(obj, 6)))
    if isinstance(obj, dict):
        return {str(k): para_decimal(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [para_decimal(v) for v in obj]
    return obj


def _motivos_cancelamento(exc: ClientError) -> list[str]:
    """Extrai a lista de códigos CancellationReasons de uma TransactionCanceledException."""
    razoes = exc.response.get("CancellationReasons") or []
    return [r.get("Code", "None") for r in razoes]


def _tem_conflito_transacional(exc: ClientError) -> bool:
    """Identifica conflito concorrente transitório (TransactionConflict) no DynamoDB."""
    if exc.response["Error"]["Code"] != "TransactionCanceledException":
        return False
    codigos = _motivos_cancelamento(exc)
    if "TransactionConflict" in codigos:
        return True
    msg = exc.response["Error"].get("Message", "")
    return "TransactionConflict" in msg


def de_decimal(obj: Any) -> Any:
    """Converte Decimals retornados pelo DynamoDB para int/float nativos de JSON."""
    if isinstance(obj, Decimal):
        return int(obj) if obj % 1 == 0 else float(obj)
    if isinstance(obj, dict):
        return {k: de_decimal(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [de_decimal(v) for v in obj]
    return obj


def _serializar_item(item: dict[str, Any]) -> dict[str, Any]:
    convertido = para_decimal(item)
    return {k: _SERIALIZER.serialize(v) for k, v in convertido.items()}


class RepositorioEntrada:
    """Encapsula todas as operações DynamoDB do servico-entrada."""

    def __init__(
        self,
        dynamodb_resource: Any = None,
        dynamodb_client: Any = None,
        tabela_pedidos: str = TABELA_PEDIDOS,
        tabela_idempotencia: str = TABELA_IDEMPOTENCIA,
        tabela_lotes_recebidos: str = TABELA_LOTES_RECEBIDOS,
        gsi_ranking: str = GSI_RANKING,
    ) -> None:
        cfg = Config(
            region_name=AWS_REGION,
            connect_timeout=3,
            read_timeout=5,
            retries={"max_attempts": 4, "mode": "standard"},
        )
        self._resource = dynamodb_resource or boto3.resource("dynamodb", config=cfg)
        self._client = dynamodb_client or boto3.client("dynamodb", config=cfg)
        self.nome_pedidos = tabela_pedidos
        self.nome_idempotencia = tabela_idempotencia
        self.nome_lotes = tabela_lotes_recebidos
        self.gsi_ranking = gsi_ranking

        self.tbl_pedidos = self._resource.Table(self.nome_pedidos)
        self.tbl_idempotencia = self._resource.Table(self.nome_idempotencia)
        self.tbl_lotes = self._resource.Table(self.nome_lotes)

    def buscar_por_idempotency_key(self, idempotency_key: str) -> dict[str, Any] | None:
        """Consulta fortemente consistente no primário pela chave de idempotência."""
        resp = self.tbl_idempotencia.get_item(
            Key={"idempotency_key": idempotency_key},
            ConsistentRead=True,
        )
        item = resp.get("Item")
        if not item:
            return None
        return self.obter_pedido_cru(item["simulacao_id"])

    def obter_pedido_cru(self, simulacao_id: str) -> dict[str, Any] | None:
        """Lê o estado mais recente do pedido diretamente do líder/primário da partição."""
        resp = self.tbl_pedidos.get_item(
            Key={"simulacao_id": simulacao_id},
            ConsistentRead=True,
        )
        item = resp.get("Item")
        return de_decimal(item) if item else None

    def criar_ou_obter_simulacao(
        self,
        idempotency_key: str,
        simulacao_id: str,
        nome_carteira: str,
        carteira: dict[str, float],
        valor_inicial: float,
        cenarios: int,
        total_lotes: int,
        dias_uteis: int,
        instancia_entrada: str,
    ) -> tuple[dict[str, Any], bool]:
        """Cria simulação de forma atômica e idempotente. Retorna (pedido, duplicado)."""
        existente = self.buscar_por_idempotency_key(idempotency_key)
        if existente is not None:
            return existente, True

        agora = _agora_iso()
        item_chave = {
            "idempotency_key": idempotency_key,
            "simulacao_id": simulacao_id,
            "criado_em": agora,
        }
        item_pedido = {
            "simulacao_id": simulacao_id,
            "idempotency_key": idempotency_key,
            "nome_carteira": nome_carteira,
            "carteira": carteira,
            "valor_inicial": valor_inicial,
            "cenarios_solicitados": cenarios,
            "total_lotes": total_lotes,
            "dias_uteis": dias_uteis,
            "lotes_concluidos": 0,
            "status": "ENFILEIRANDO",
            "instancia_entrada": instancia_entrada,
            "criado_em": agora,
            "atualizado_em": agora,
        }

        for tentativa in range(5):
            try:
                self._client.transact_write_items(
                    TransactItems=[
                        {
                            "Put": {
                                "TableName": self.nome_idempotencia,
                                "Item": _serializar_item(item_chave),
                                "ConditionExpression": "attribute_not_exists(idempotency_key)",
                            }
                        },
                        {
                            "Put": {
                                "TableName": self.nome_pedidos,
                                "Item": _serializar_item(item_pedido),
                                "ConditionExpression": "attribute_not_exists(simulacao_id)",
                            }
                        },
                    ]
                )
                return item_pedido, False
            except ClientError as exc:
                if _tem_conflito_transacional(exc) and tentativa < 4:
                    time.sleep(0.05 * (2**tentativa) + random.uniform(0, 0.03))
                    continue
                if exc.response["Error"]["Code"] == "TransactionCanceledException":
                    existente = self.buscar_por_idempotency_key(idempotency_key)
                    if existente is not None:
                        return existente, True
                raise
        raise RuntimeError("Falha ao criar simulação após retries de conflito transacional.")

    def marcar_em_andamento(self, simulacao_id: str) -> None:
        """Transiciona ENFILEIRANDO -> EM_ANDAMENTO sem sobrescrever CONCLUIDO."""
        try:
            self.tbl_pedidos.update_item(
                Key={"simulacao_id": simulacao_id},
                UpdateExpression="SET #st = :andamento, atualizado_em = :agora",
                ConditionExpression="#st = :enfileirando",
                ExpressionAttributeNames={"#st": "status"},
                ExpressionAttributeValues={
                    ":enfileirando": "ENFILEIRANDO",
                    ":andamento": "EM_ANDAMENTO",
                    ":agora": _agora_iso(),
                },
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    def listar_lotes_recebidos(self, simulacao_id: str) -> list[dict[str, Any]]:
        """Lê todos os lotes recebidos de uma simulação com consistência forte (primário)."""
        itens: list[dict[str, Any]] = []
        kwargs: dict[str, Any] = {
            "KeyConditionExpression": Key("simulacao_id").eq(simulacao_id),
            "ConsistentRead": True,
        }
        while True:
            resp = self.tbl_lotes.query(**kwargs)
            itens.extend(de_decimal(i) for i in resp.get("Items", []))
            if "LastEvaluatedKey" not in resp:
                break
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
        return itens

    def obter_simulacao_detalhada(self, simulacao_id: str) -> dict[str, Any] | None:
        """Retorna estado completo do pedido + distribuição dos lotes por instância worker."""
        pedido = self.obter_pedido_cru(simulacao_id)
        if not pedido:
            return None

        lotes = self.listar_lotes_recebidos(simulacao_id)
        por_instancia: dict[str, list[int]] = {}
        for lote in sorted(lotes, key=lambda x: int(x["lote_id"])):
            rotulo = f"{lote.get('worker_id', 'desconhecido')} ({lote.get('worker_az', '?')})"
            por_instancia.setdefault(rotulo, []).append(int(lote["lote_id"]))

        pedido["lotes_por_instancia"] = por_instancia
        pedido["modelo_consistencia"] = "forte (ConsistentRead=True no primario DynamoDB)"
        return pedido

    def registrar_lote_e_consolidar(
        self,
        simulacao_id: str,
        lote_id: int,
        worker_id: str,
        worker_az: str,
        s3_key: str,
        duracao_segundos: float,
        metricas: dict[str, Any],
    ) -> dict[str, Any]:
        """Registra o lote exatamente uma vez (transação condicional) e consolida ao completar.

        Levanta KeyError se a simulação não existe e ValueError se o lote está fora de 1..total_lotes.
        """
        if int(lote_id) < 1:
            raise ValueError(f"Lote {lote_id} inválido: o número do lote começa em 1.")
        agora = _agora_iso()
        item_lote = {
            "simulacao_id": simulacao_id,
            "lote_id": int(lote_id),
            "worker_id": worker_id,
            "worker_az": worker_az,
            "s3_key": s3_key,
            "duracao_segundos": duracao_segundos,
            "metricas": metricas,
            "recebido_em": agora,
        }

        ja_contabilizado = False
        for tentativa in range(5):
            try:
                self._client.transact_write_items(
                    TransactItems=[
                        {
                            "Put": {
                                "TableName": self.nome_lotes,
                                "Item": _serializar_item(item_lote),
                                "ConditionExpression": "attribute_not_exists(lote_id)",
                            }
                        },
                        {
                            "Update": {
                                "TableName": self.nome_pedidos,
                                "Key": _serializar_item({"simulacao_id": simulacao_id}),
                                "UpdateExpression": "ADD lotes_concluidos :um SET atualizado_em = :agora",
                                # Só soma se a simulação existe E o lote está dentro de 1..total_lotes
                                "ConditionExpression": "attribute_exists(simulacao_id) AND total_lotes >= :lote",
                                "ExpressionAttributeValues": _serializar_item(
                                    {":um": 1, ":agora": agora, ":lote": int(lote_id)}
                                ),
                            }
                        },
                    ]
                )
                break
            except ClientError as exc:
                # Dois workers concluindo lotes distintos no mesmo ms podem disputar o item do pedido
                if _tem_conflito_transacional(exc) and tentativa < 4:
                    time.sleep(0.05 * (2**tentativa) + random.uniform(0, 0.04))
                    continue
                if exc.response["Error"]["Code"] == "TransactionCanceledException":
                    codigos = _motivos_cancelamento(exc)
                    # Motivo 0 = lote já inserido;
                    # Motivo 1 = simulação inexistente OU lote acima de total_lotes
                    if codigos and codigos[0] == "ConditionalCheckFailed":
                        ja_contabilizado = True
                        break
                    existente = self.tbl_lotes.get_item(
                        Key={"simulacao_id": simulacao_id, "lote_id": int(lote_id)},
                        ConsistentRead=True,
                    ).get("Item")
                    if existente is not None:
                        ja_contabilizado = True
                        break
                    pedido_existente = self.obter_pedido_cru(simulacao_id)
                    if pedido_existente is None:
                        raise KeyError(f"Simulação {simulacao_id} não encontrada.") from exc
                    total = int(pedido_existente["total_lotes"])
                    if int(lote_id) > total:
                        raise ValueError(
                            f"Lote {lote_id} fora do intervalo da simulação {simulacao_id} (1 a {total})."
                        ) from exc
                    # Cancelamento por outro motivo (ex.: conflito persistente): erro transitório,
                    # vira HTTP 500 e o worker repete o callback com backoff.
                    raise
                raise

        pedido = self.obter_pedido_cru(simulacao_id)
        if not pedido:
            raise KeyError(f"Simulação {simulacao_id} não encontrada.")

        concluido_agora = False
        if (
            int(pedido.get("lotes_concluidos", 0)) >= int(pedido["total_lotes"])
            and pedido.get("status") != "CONCLUIDO"
        ):
            lotes = self.listar_lotes_recebidos(simulacao_id)
            if len(lotes) >= int(pedido["total_lotes"]):
                resultado = consolidar_lotes(lotes, float(pedido["valor_inicial"]))
                concluido_em = _agora_iso()
                try:
                    self.tbl_pedidos.update_item(
                        Key={"simulacao_id": simulacao_id},
                        UpdateExpression=(
                            "SET #st = :concluido, resultado = :res, concluido_em = :fim, "
                            "atualizado_em = :fim, ranking_scope = :scope, "
                            "var_95_pct_ord = :var95"
                        ),
                        ConditionExpression="#st <> :concluido",
                        ExpressionAttributeNames={"#st": "status"},
                        ExpressionAttributeValues=para_decimal(
                            {
                                ":concluido": "CONCLUIDO",
                                ":res": resultado,
                                ":fim": concluido_em,
                                ":scope": "RANKING",
                                ":var95": resultado["perda_maxima_esperada_var95_pct"],
                            }
                        ),
                    )
                    concluido_agora = True
                except ClientError as exc:
                    if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                        raise

        return {
            "simulacao_id": simulacao_id,
            "lote_id": int(lote_id),
            "ja_contabilizado": ja_contabilizado,
            "lotes_concluidos": int(pedido.get("lotes_concluidos", 0)),
            "total_lotes": int(pedido["total_lotes"]),
            "concluido_agora": concluido_agora,
        }

    def obter_ranking(self, limite: int = 10) -> dict[str, Any]:
        """Consulta o ranking no GSI gsi-ranking (leitura eventual, pode atrasar ~1 s)."""
        resp = self.tbl_pedidos.query(
            IndexName=self.gsi_ranking,
            KeyConditionExpression=Key("ranking_scope").eq("RANKING"),
            ScanIndexForward=True,  # menor perda esperada (VaR 95%) primeiro
            Limit=limite,
        )
        itens = []
        for raw in resp.get("Items", []):
            item = de_decimal(raw)
            res = item.get("resultado", {})
            itens.append(
                {
                    "simulacao_id": item["simulacao_id"],
                    "nome_carteira": item.get("nome_carteira", ""),
                    "carteira": item.get("carteira", {}),
                    "valor_inicial": item.get("valor_inicial"),
                    "cenarios_simulados": res.get("cenarios_simulados"),
                    "perda_maxima_esperada_var95_pct": res.get("perda_maxima_esperada_var95_pct"),
                    "perda_maxima_esperada_var95_reais": res.get("perda_maxima_esperada_var95_reais"),
                    "retorno_medio_pct": res.get("retorno_medio_pct"),
                    "concluido_em": item.get("concluido_em"),
                }
            )
        return {
            "modelo_consistencia": "eventual (GSI gsi-ranking do DynamoDB, atraso tipico < 1s)",
            "total": len(itens),
            "ranking": itens,
        }

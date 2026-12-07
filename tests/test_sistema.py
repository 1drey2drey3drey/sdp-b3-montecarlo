"""Testes ponta a ponta do sistema distribuído de simulação B3 (R1, R2, R3, R4, R5).

Valida:
1. Determinismo e paralelismo do motor Monte Carlo com cotações reais da B3 (R2)
2. Idempotência de POST /simulacoes com Idempotency-Key (R3)
3. Fluxo completo Entrada -> SQS -> Trabalhador -> S3 -> Callback REST -> Consolidação (R1)
4. Proteção contra entrega duplicada SQS e crash após gravação no S3 (R3/R5)
5. Consistência forte (ConsistentRead=True no primário) vs eventual no GSI gsi-ranking (R4)
6. Retries com backoff exponencial no callback REST do trabalhador (R3)
"""

from __future__ import annotations

import io
import json
import sys
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import requests
from boto3.dynamodb.types import TypeDeserializer
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "servico-entrada"))
sys.path.insert(0, str(ROOT / "servico-trabalho"))

import app as entrada_app  # noqa: E402
from db import RepositorioEntrada  # noqa: E402
from monte_carlo import carregar_cotacoes_csv, simular_lote_paralelo  # noqa: E402
from queue_client import PublicadorSQS  # noqa: E402
from worker import TrabalhadorMonteCarlo  # noqa: E402

_DESERIALIZER = TypeDeserializer()


def _deserializar_item(item: dict[str, Any]) -> dict[str, Any]:
    return {k: _DESERIALIZER.deserialize(v) for k, v in item.items()}


class FakeDynamoStore:
    """Simula tabelas DynamoDB em memória, auditando ConsistentRead e condições atômicas."""

    def __init__(self) -> None:
        self.tabelas: dict[str, dict[tuple[Any, ...], dict[str, Any]]] = {
            "sdp-chaves-idempotencia": {},
            "sdp-pedidos-simulacao": {},
            "sdp-lotes-recebidos": {},
            "sdp-resultados-lotes": {},
        }
        self.chaves_primarias: dict[str, tuple[str, ...]] = {
            "sdp-chaves-idempotencia": ("idempotency_key",),
            "sdp-pedidos-simulacao": ("simulacao_id",),
            "sdp-lotes-recebidos": ("simulacao_id", "lote_id"),
            "sdp-resultados-lotes": ("simulacao_id", "lote_id"),
        }
        self.leituras_registradas: list[dict[str, Any]] = []
        self.injetar_conflitos_restantes = 0
        self.chamadas_transacao = 0

    def _chave(self, tabela: str, item_ou_key: dict[str, Any]) -> tuple[Any, ...]:
        return tuple(item_ou_key[k] for k in self.chaves_primarias[tabela])

    def Table(self, nome: str) -> "FakeTable":  # noqa: N802
        return FakeTable(self, nome)

    def transact_write_items(self, TransactItems: list[dict[str, Any]]) -> dict[str, Any]:  # noqa: N803
        self.chamadas_transacao += 1
        if self.injetar_conflitos_restantes > 0:
            self.injetar_conflitos_restantes -= 1
            raise ClientError(
                {
                    "Error": {
                        "Code": "TransactionCanceledException",
                        "Message": "Transaction cancelled [None, TransactionConflict]",
                    },
                    "CancellationReasons": [{"Code": "None"}, {"Code": "TransactionConflict"}],
                },
                "TransactWriteItems",
            )

        # Valida condições primeiro para garantir atomicidade da transação
        for idx, op in enumerate(TransactItems):
            if "Put" in op:
                p = op["Put"]
                tbl = p["TableName"]
                item = _deserializar_item(p["Item"])
                key = self._chave(tbl, item)
                cond = p.get("ConditionExpression", "")
                if "attribute_not_exists" in cond and key in self.tabelas[tbl]:
                    razoes = [{"Code": "None"} for _ in TransactItems]
                    razoes[idx] = {"Code": "ConditionalCheckFailed"}
                    raise ClientError(
                        {
                            "Error": {"Code": "TransactionCanceledException", "Message": "ConditionalCheckFailed"},
                            "CancellationReasons": razoes,
                        },
                        "TransactWriteItems",
                    )
            elif "Update" in op:
                u = op["Update"]
                tbl = u["TableName"]
                key_dict = _deserializar_item(u["Key"])
                key = self._chave(tbl, key_dict)
                cond = u.get("ConditionExpression", "")
                vals_cond = _deserializar_item(u.get("ExpressionAttributeValues", {}))
                fora_do_intervalo = (
                    "total_lotes >= :lote" in cond
                    and key in self.tabelas[tbl]
                    and int(self.tabelas[tbl][key]["total_lotes"]) < int(vals_cond[":lote"])
                )
                if ("attribute_exists" in cond and key not in self.tabelas[tbl]) or fora_do_intervalo:
                    razoes = [{"Code": "None"} for _ in TransactItems]
                    razoes[idx] = {"Code": "ConditionalCheckFailed"}
                    raise ClientError(
                        {
                            "Error": {"Code": "TransactionCanceledException", "Message": "ConditionalCheckFailed"},
                            "CancellationReasons": razoes,
                        },
                        "TransactWriteItems",
                    )

        # Aplica escritas atomicamente
        for op in TransactItems:
            if "Put" in op:
                p = op["Put"]
                tbl = p["TableName"]
                item = _deserializar_item(p["Item"])
                self.tabelas[tbl][self._chave(tbl, item)] = item
            elif "Update" in op:
                u = op["Update"]
                tbl = u["TableName"]
                key_dict = _deserializar_item(u["Key"])
                vals = _deserializar_item(u["ExpressionAttributeValues"])
                reg = self.tabelas[tbl][self._chave(tbl, key_dict)]
                reg["lotes_concluidos"] = int(reg.get("lotes_concluidos", 0)) + int(vals[":um"])
                reg["atualizado_em"] = vals[":agora"]
        return {}


class FakeTable:
    def __init__(self, store: FakeDynamoStore, nome: str) -> None:
        self.store = store
        self.nome = nome

    def get_item(self, Key: dict[str, Any], ConsistentRead: bool = False) -> dict[str, Any]:  # noqa: N803
        self.store.leituras_registradas.append(
            {"tabela": self.nome, "op": "get_item", "ConsistentRead": ConsistentRead}
        )
        key = self.store._chave(self.nome, Key)
        item = self.store.tabelas[self.nome].get(key)
        return {"Item": dict(item)} if item is not None else {}

    def put_item(self, Item: dict[str, Any], ConditionExpression: str = "") -> dict[str, Any]:  # noqa: N803
        key = self.store._chave(self.nome, Item)
        if "attribute_not_exists" in ConditionExpression and key in self.store.tabelas[self.nome]:
            raise ClientError(
                {"Error": {"Code": "ConditionalCheckFailedException", "Message": "Exists"}},
                "PutItem",
            )
        self.store.tabelas[self.nome][key] = dict(Item)
        return {}

    def update_item(
        self,
        Key: dict[str, Any],  # noqa: N803
        UpdateExpression: str,  # noqa: N803
        ExpressionAttributeValues: dict[str, Any],  # noqa: N803
        ConditionExpression: str = "",  # noqa: N803
        ExpressionAttributeNames: dict[str, str] | None = None,  # noqa: N803
    ) -> dict[str, Any]:
        key = self.store._chave(self.nome, Key)
        reg = self.store.tabelas[self.nome][key]
        if "#st = :enfileirando" in ConditionExpression and reg.get("status") != ExpressionAttributeValues[":enfileirando"]:
            raise ClientError(
                {"Error": {"Code": "ConditionalCheckFailedException", "Message": "Status mismatch"}},
                "UpdateItem",
            )
        if "#st <> :concluido" in ConditionExpression and reg.get("status") == ExpressionAttributeValues[":concluido"]:
            raise ClientError(
                {"Error": {"Code": "ConditionalCheckFailedException", "Message": "Already concluded"}},
                "UpdateItem",
            )

        if ":andamento" in ExpressionAttributeValues:
            reg["status"] = ExpressionAttributeValues[":andamento"]
            reg["atualizado_em"] = ExpressionAttributeValues[":agora"]
        elif ":concluido" in ExpressionAttributeValues:
            reg["status"] = ExpressionAttributeValues[":concluido"]
            reg["resultado"] = ExpressionAttributeValues[":res"]
            reg["concluido_em"] = ExpressionAttributeValues[":fim"]
            reg["atualizado_em"] = ExpressionAttributeValues[":fim"]
            reg["ranking_scope"] = ExpressionAttributeValues[":scope"]
            reg["var_95_pct_ord"] = ExpressionAttributeValues[":var95"]
        elif ":ok" in ExpressionAttributeValues:
            reg["callback_confirmado"] = ExpressionAttributeValues[":ok"]
            reg["confirmado_em"] = ExpressionAttributeValues[":agora"]
        return {}

    def query(
        self,
        KeyConditionExpression: Any = None,  # noqa: N803
        ConsistentRead: bool = False,  # noqa: N803
        IndexName: str | None = None,  # noqa: N803
        ScanIndexForward: bool = True,  # noqa: N803
        Limit: int = 100,  # noqa: N803
        **_kwargs: Any,
    ) -> dict[str, Any]:
        self.store.leituras_registradas.append(
            {
                "tabela": self.nome,
                "op": "query",
                "IndexName": IndexName,
                "ConsistentRead": ConsistentRead,
            }
        )
        itens = list(self.store.tabelas[self.nome].values())
        if IndexName == "gsi-ranking":
            filtrados = [i for i in itens if i.get("ranking_scope") == "RANKING"]
            filtrados.sort(key=lambda x: Decimal(str(x["var_95_pct_ord"])), reverse=not ScanIndexForward)
            return {"Items": [dict(i) for i in filtrados[:Limit]]}

        # Consulta na tabela base sdp-lotes-recebidos por simulacao_id
        valor_pk = KeyConditionExpression._values[1]
        filtrados = [dict(i) for i in itens if i.get("simulacao_id") == valor_pk]
        return {"Items": filtrados}


class FakeSQS:
    """Fila SQS em memória com controle de mensagens em voo e reentrega após falha."""

    def __init__(self) -> None:
        self.visiveis: list[dict[str, Any]] = []
        self.em_voo: dict[str, dict[str, Any]] = {}

    def send_message_batch(self, QueueUrl: str, Entries: list[dict[str, Any]]) -> dict[str, Any]:  # noqa: N803
        ok = []
        for entry in Entries:
            self.visiveis.append({"MessageId": str(uuid.uuid4()), "Body": entry["MessageBody"]})
            ok.append({"Id": entry["Id"], "MessageId": self.visiveis[-1]["MessageId"]})
        return {"Successful": ok, "Failed": []}

    def receive_message(self, QueueUrl: str, MaxNumberOfMessages: int = 1, WaitTimeSeconds: int = 0) -> dict[str, Any]:  # noqa: N803
        entregues = []
        for _ in range(min(MaxNumberOfMessages, len(self.visiveis))):
            msg = self.visiveis.pop(0)
            handle = str(uuid.uuid4())
            self.em_voo[handle] = msg
            entregues.append({**msg, "ReceiptHandle": handle})
        return {"Messages": entregues}

    def delete_message(self, QueueUrl: str, ReceiptHandle: str) -> dict[str, Any]:  # noqa: N803
        self.em_voo.pop(ReceiptHandle, None)
        return {}

    def simular_expiracao_visibility_timeout(self) -> int:
        """Simula a queda de um worker: mensagens em voo voltam a ficar visíveis."""
        qtd = len(self.em_voo)
        for msg in self.em_voo.values():
            self.visiveis.append(msg)
        self.em_voo.clear()
        return qtd


class FakeS3:
    def __init__(self) -> None:
        self.objetos: dict[tuple[str, str], bytes] = {}

    def put_object(self, Bucket: str, Key: str, Body: bytes, **_kwargs: Any) -> dict[str, Any]:  # noqa: N803
        self.objetos[(Bucket, Key)] = Body
        return {}

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803
        return {"Body": io.BytesIO(self.objetos[(Bucket, Key)])}


class AdaptadorTestClientHTTP:
    """Permite ao worker chamar a API FastAPI em memória via requests-like interface."""

    def __init__(self, client: TestClient, falhar_primeiras: int = 0) -> None:
        self.client = client
        self.falhar_restantes = falhar_primeiras
        self.chamadas = 0

    def put(self, url: str, json: dict[str, Any], timeout: float, headers: dict[str, str]) -> Any:
        self.chamadas += 1
        if self.falhar_restantes > 0:
            self.falhar_restantes -= 1
            raise requests.ConnectionError("Falha transitória simulada na rede")

        caminho = url.replace("http://alb-teste", "")
        resp = self.client.put(caminho, json=json, headers=headers)

        class _Resp:
            status_code = resp.status_code

            @staticmethod
            def raise_for_status() -> None:
                if resp.status_code >= 400:
                    raise requests.HTTPError(f"HTTP {resp.status_code}: {resp.text}", response=resp)

            @staticmethod
            def json() -> dict[str, Any]:
                return resp.json()

        return _Resp()


def _montar_ambiente(falhar_callbacks: int = 0):
    store = FakeDynamoStore()
    sqs = FakeSQS()
    s3 = FakeS3()
    csv_bytes = (ROOT / "dados" / "b3_cotacoes.csv").read_bytes()
    s3.put_object(Bucket="bucket-teste", Key="dados/b3_cotacoes.csv", Body=csv_bytes)

    repo = RepositorioEntrada(dynamodb_resource=store, dynamodb_client=store)
    pub = PublicadorSQS(sqs_client=sqs, queue_url="https://sqs.us-east-1.amazonaws.com/000/fila")
    app_inst = entrada_app.criar_app(repo=repo, publicador=pub)
    client = TestClient(app_inst)
    http_adapter = AdaptadorTestClientHTTP(client, falhar_primeiras=falhar_callbacks)

    worker_a = TrabalhadorMonteCarlo(
        sqs_client=sqs,
        s3_client=s3,
        dynamodb_resource=store,
        http_session=http_adapter,
        queue_url="https://sqs.us-east-1.amazonaws.com/000/fila",
        s3_bucket="bucket-teste",
        entrada_base_url="http://alb-teste",
        instancia_id="i-worker-a",
        zona_az="us-east-1a",
        max_workers=2,
    )
    worker_b = TrabalhadorMonteCarlo(
        sqs_client=sqs,
        s3_client=s3,
        dynamodb_resource=store,
        http_session=http_adapter,
        queue_url="https://sqs.us-east-1.amazonaws.com/000/fila",
        s3_bucket="bucket-teste",
        entrada_base_url="http://alb-teste",
        instancia_id="i-worker-b",
        zona_az="us-east-1b",
        max_workers=2,
    )
    return store, sqs, s3, client, http_adapter, worker_a, worker_b


def test_monte_carlo_determinismo_e_dados_reais_b3() -> None:
    series = carregar_cotacoes_csv(ROOT / "dados" / "b3_cotacoes.csv")
    carteira = {"PETR4": 0.4, "VALE3": 0.3, "ITUB4": 0.3}

    r1 = simular_lote_paralelo("sim-det-1", 1, carteira, 100_000.0, 4_000, series, max_workers=2)
    r2 = simular_lote_paralelo("sim-det-1", 1, carteira, 100_000.0, 4_000, series, max_workers=2)

    assert r1["n_cenarios"] == 4_000
    assert r1["soma_valor_final"] == pytest.approx(r2["soma_valor_final"])
    assert r1["histograma_retornos"] == r2["histograma_retornos"]
    assert sum(r1["histograma_retornos"].values()) == 4_000


def test_idempotencia_entrada_e_fluxo_completo_com_falha_e_consistencia() -> None:
    store, sqs, s3, client, _http, worker_a, worker_b = _montar_ambiente()

    chave = str(uuid.uuid4())
    payload = {
        "nome_carteira": "Carteira Teste Falha",
        "carteira": {"PETR4": 0.5, "VALE3": 0.3, "ITUB4": 0.2},
        "valor_inicial": 100_000.0,
        "cenarios": 20_000,
        "num_lotes": 4,
        "dias_uteis": 60,
    }

    # 1. Sem Idempotency-Key deve rejeitar (R3)
    sem_chave = client.post("/simulacoes", json=payload)
    assert sem_chave.status_code == 400

    # 2. Envio original -> 201 Created, 4 mensagens na fila SQS
    r1 = client.post("/simulacoes", json=payload, headers={"Idempotency-Key": chave})
    assert r1.status_code == 201
    sim_id = r1.json()["simulacao"]["simulacao_id"]
    assert r1.json()["duplicado"] is False
    assert len(sqs.visiveis) == 4

    # 3. Repetição com mesma Idempotency-Key -> 200 OK, mesmo ID, sem duplicar mensagens SQS
    r2 = client.post("/simulacoes", json=payload, headers={"Idempotency-Key": chave})
    assert r2.status_code == 200
    assert r2.json()["duplicado"] is True
    assert r2.json()["simulacao"]["simulacao_id"] == sim_id
    assert len(sqs.visiveis) == 4

    # 4. Worker A processa lote 1 com sucesso
    msg1 = sqs.receive_message(QueueUrl="u")["Messages"][0]
    worker_a.processar_mensagem(msg1)

    # 5. Worker A recebe lote 2 e MORRE antes de terminar (não chama delete_message!)
    _msg2_em_voo = sqs.receive_message(QueueUrl="u")["Messages"][0]
    assert len(sqs.em_voo) == 1
    devolvidas = sqs.simular_expiracao_visibility_timeout()
    assert devolvidas == 1

    # 6. Worker B assume os 3 lotes restantes (incluindo o lote 2 recuperado!)
    while sqs.visiveis:
        msg = sqs.receive_message(QueueUrl="u")["Messages"][0]
        worker_b.processar_mensagem(msg)

    # 7. Simula entrega duplicada (at-least-once do SQS) do lote 1 já concluído
    worker_b.processar_mensagem({**msg1, "ReceiptHandle": "dup-handle"})

    # 8. Verifica consulta forte do resultado consolidado (R4: ConsistentRead=True)
    resp_final = client.get(f"/simulacoes/{sim_id}")
    assert resp_final.status_code == 200
    sim = resp_final.json()
    assert sim["status"] == "CONCLUIDO"
    assert sim["lotes_concluidos"] == 4
    assert sim["resultado"]["cenarios_simulados"] == 20_000
    assert sim["resultado"]["lotes_consolidados"] == 4
    assert "i-worker-a (us-east-1a)" in sim["lotes_por_instancia"]
    assert "i-worker-b (us-east-1b)" in sim["lotes_por_instancia"]
    assert len(s3.objetos) == 5  # 1 CSV B3 + 4 arquivos JSON de lotes

    # 9. Verifica ranking no GSI eventual (R4)
    resp_rank = client.get("/ranking")
    assert resp_rank.status_code == 200
    rank = resp_rank.json()
    assert rank["total"] == 1
    assert rank["ranking"][0]["simulacao_id"] == sim_id
    assert "eventual" in rank["modelo_consistencia"]

    # 10. Audita que status/idempotência usaram ConsistentRead=True e ranking usou GSI
    leituras_pedidos = [l for l in store.leituras_registradas if l["tabela"] == "sdp-pedidos-simulacao"]
    assert any(l["op"] == "get_item" and l["ConsistentRead"] is True for l in leituras_pedidos)
    assert any(l["op"] == "query" and l["IndexName"] == "gsi-ranking" and l["ConsistentRead"] is False for l in leituras_pedidos)


def test_retry_backoff_callback_rest_do_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("worker.time.sleep", lambda _s: None)
    _store, sqs, _s3, client, http_adapter, worker_a, _worker_b = _montar_ambiente(falhar_callbacks=2)

    resp = client.post(
        "/simulacoes",
        json={
            "nome_carteira": "Teste Retry",
            "carteira": {"PETR4": 1.0},
            "valor_inicial": 50_000.0,
            "cenarios": 2_000,
            "num_lotes": 1,
            "dias_uteis": 30,
        },
        headers={"Idempotency-Key": str(uuid.uuid4())},
    )
    sim_id = resp.json()["simulacao"]["simulacao_id"]
    msg = sqs.receive_message(QueueUrl="u")["Messages"][0]

    worker_a.processar_mensagem(msg)
    assert http_adapter.chamadas == 3  # 2 falhas transitórias + 1 sucesso
    assert client.get(f"/simulacoes/{sim_id}").json()["status"] == "CONCLUIDO"


def test_conflito_transacional_dynamodb_com_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    """Valida que TransactionConflict concorrente no DynamoDB faz retry sem gerar falso 404."""
    monkeypatch.setattr("db.time.sleep", lambda _s: None)
    store, sqs, _s3, client, _http, worker_a, _worker_b = _montar_ambiente()

    resp = client.post(
        "/simulacoes",
        json={
            "nome_carteira": "Teste Conflito DynamoDB",
            "carteira": {"VALE3": 1.0},
            "valor_inicial": 80_000.0,
            "cenarios": 2_000,
            "num_lotes": 1,
            "dias_uteis": 30,
        },
        headers={"Idempotency-Key": str(uuid.uuid4())},
    )
    sim_id = resp.json()["simulacao"]["simulacao_id"]
    msg = sqs.receive_message(QueueUrl="u")["Messages"][0]

    # Simula 2 conflitos transacionais concorrentes no momento do callback do worker
    store.injetar_conflitos_restantes = 2
    chamadas_antes = store.chamadas_transacao

    worker_a.processar_mensagem(msg)
    assert store.chamadas_transacao - chamadas_antes == 3  # 2 conflitos + 1 sucesso
    sim = client.get(f"/simulacoes/{sim_id}").json()
    assert sim["status"] == "CONCLUIDO"
    assert sim["lotes_concluidos"] == 1


def test_recuperacao_crash_worker_apos_s3_antes_do_callback() -> None:
    """Simula crash do Worker A após gravar S3/DynamoDB, recuperado pelo Worker B sem recalcular."""
    store, sqs, s3, client, _http, worker_a, worker_b = _montar_ambiente()

    resp = client.post(
        "/simulacoes",
        json={
            "nome_carteira": "Teste Crash S3-Callback",
            "carteira": {"ITUB4": 1.0},
            "valor_inicial": 100_000.0,
            "cenarios": 2_000,
            "num_lotes": 1,
            "dias_uteis": 30,
        },
        headers={"Idempotency-Key": str(uuid.uuid4())},
    )
    sim_id = resp.json()["simulacao"]["simulacao_id"]
    msg = sqs.receive_message(QueueUrl="u")["Messages"][0]

    # Simula Worker A gravando no S3 e em sdp-resultados-lotes com callback_confirmado=False e morrendo
    series = worker_a.carregar_series_b3()
    metricas = simular_lote_paralelo(sim_id, 1, {"ITUB4": 1.0}, 100_000.0, 2_000, series, dias_uteis=30, max_workers=1)
    s3_key = worker_a.gravar_resultado_s3(
        sim_id,
        1,
        {"simulacao_id": sim_id, "lote_id": 1, "duracao_segundos": 0.5, "metricas": metricas},
    )
    worker_a.registrar_resultado_worker(sim_id, 1, s3_key, 0.5, callback_confirmado=False)

    # VisibilityTimeout expira e Worker B recebe a mensagem
    sqs.simular_expiracao_visibility_timeout()
    msg_reenviada = sqs.receive_message(QueueUrl="u")["Messages"][0]
    worker_b.processar_mensagem(msg_reenviada)

    sim = client.get(f"/simulacoes/{sim_id}").json()
    assert sim["status"] == "CONCLUIDO"
    assert sim["lotes_concluidos"] == 1
    assert store.tabelas["sdp-resultados-lotes"][(sim_id, 1)]["callback_confirmado"] is True
    assert len(sqs.visiveis) == 0 and len(sqs.em_voo) == 0


def test_validacao_limite_por_lote_e_sqs_indisponivel_503() -> None:
    """Valida teto de 150k cenários/lote (422) e retorno HTTP 503 limpo se SQS falhar."""
    store = FakeDynamoStore()
    repo = RepositorioEntrada(dynamodb_resource=store, dynamodb_client=store)

    class _SQSQuebrado:
        def send_message_batch(self, **_kwargs: Any) -> dict[str, Any]:
            raise RuntimeError("SQS fora do ar")

    pub = PublicadorSQS(sqs_client=_SQSQuebrado(), queue_url="https://sqs.us-east-1.amazonaws.com/000/fila")
    client = TestClient(entrada_app.criar_app(repo=repo, publicador=pub))

    # 1. Lote grande demais (1M em 1 lote -> > 150k/lote) deve falhar com 422
    r_invalido = client.post(
        "/simulacoes",
        json={"carteira": {"PETR4": 1.0}, "cenarios": 1_000_000, "num_lotes": 1},
        headers={"Idempotency-Key": str(uuid.uuid4())},
    )
    assert r_invalido.status_code == 422

    # 2. Falha na SQS deve retornar HTTP 503 limpo (e não 500 sem tratamento)
    r_503 = client.post(
        "/simulacoes",
        json={"carteira": {"PETR4": 1.0}, "cenarios": 10_000, "num_lotes": 2},
        headers={"Idempotency-Key": str(uuid.uuid4())},
    )
    assert r_503.status_code == 503


def test_worker_nao_repete_erro_permanente_404() -> None:
    """Erro permanente HTTP 404 no callback não deve desperdiçar 4 tentativas."""
    _store, _sqs, _s3, _client, http_adapter, worker_a, _worker_b = _montar_ambiente()

    with pytest.raises(requests.HTTPError):
        worker_a.notificar_entrada_com_retry(
            simulacao_id="sim-inexistente",
            lote_id=1,
            s3_key="resultados/sim-inexistente/lote_001.json",
            duracao_segundos=0.1,
            metricas={"n_cenarios": 100},
        )
    assert http_adapter.chamadas == 1


def test_callback_rejeita_lote_fora_do_intervalo_sem_somar() -> None:
    """Um callback com lote fora de 1..total_lotes não pode somar no contador nem consolidar cedo."""
    store, _sqs, _s3, client, _http, _worker_a, _worker_b = _montar_ambiente()

    r = client.post(
        "/simulacoes",
        json={"carteira": {"PETR4": 1.0}, "cenarios": 4_000, "num_lotes": 4, "dias_uteis": 20},
        headers={"Idempotency-Key": str(uuid.uuid4())},
    )
    assert r.status_code == 201
    sim_id = r.json()["simulacao"]["simulacao_id"]

    corpo = {
        "worker_id": "i-forjado",
        "worker_az": "us-east-1a",
        "s3_key": "resultados/falso.json",
        "duracao_segundos": 0.1,
        "metricas": {"n_cenarios": 1_000},
    }

    # Lote acima do total (5 de 4) e lote zero devem ser recusados com 422
    for lote_invalido in (5, 999, 0):
        resp = client.put(f"/interno/simulacoes/{sim_id}/lotes/{lote_invalido}", json=corpo)
        assert resp.status_code == 422, (lote_invalido, resp.text)

    pedido = store.tabelas["sdp-pedidos-simulacao"][(sim_id,)]
    assert int(pedido["lotes_concluidos"]) == 0
    assert pedido["status"] != "CONCLUIDO"
    assert not [k for k in store.tabelas["sdp-lotes-recebidos"] if k[0] == sim_id]

    # Simulação inexistente continua retornando 404
    resp_404 = client.put("/interno/simulacoes/nao-existe/lotes/1", json=corpo)
    assert resp_404.status_code == 404

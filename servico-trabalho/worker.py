"""Serviço de Trabalho (Worker SQS) — Execução Paralela de Monte Carlo.

Responsabilidades (R1, R2, R3, R4, R5):
- Consumir lotes da fila Amazon SQS com long polling (WaitTimeSeconds=20)
- Carregar cotações históricas da B3 do Amazon S3 (com cache em memória)
- Executar a simulação de Monte Carlo em paralelo (ProcessPoolExecutor)
- Persistir resultados detalhados no S3 e controle em sdp-resultados-lotes (posse exclusiva)
- Notificar servico-entrada via callback REST PUT idempotente (timeout 5s + 4x backoff exponencial)
- Apagar a mensagem da fila SQS SOMENTE após persistir resultado e confirmar entrega (Regra 1)
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import signal
import time
import urllib.request
from decimal import Decimal
from pathlib import Path
from typing import Any

import boto3
import requests
from botocore.config import Config
from botocore.exceptions import ClientError

from monte_carlo import carregar_cotacoes_csv, simular_lote_paralelo

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [servico-trabalho] %(message)s",
)
logger = logging.getLogger("servico-trabalho")

AWS_REGION = os.getenv("AWS_REGION", os.getenv("AWS_DEFAULT_REGION", "us-east-1"))
SQS_QUEUE_URL = os.getenv("SQS_QUEUE_URL", "")
S3_BUCKET = os.getenv("S3_BUCKET", "")
S3_COTACOES_KEY = os.getenv("S3_COTACOES_KEY", "dados/b3_cotacoes.csv")
TABELA_RESULTADOS_LOTES = os.getenv("TABELA_RESULTADOS_LOTES", "sdp-resultados-lotes")
ENTRADA_BASE_URL = os.getenv("ENTRADA_BASE_URL", "").rstrip("/")
B3_CSV_LOCAL = os.getenv("B3_CSV_LOCAL", "")
WORKER_PROCESSOS = int(os.getenv("WORKER_PROCESSOS", str(max(2, os.cpu_count() or 2))))
HTTP_TIMEOUT_S = float(os.getenv("CALLBACK_TIMEOUT_S", "5"))
HTTP_MAX_TENTATIVAS = int(os.getenv("CALLBACK_MAX_TENTATIVAS", "4"))


def _agora_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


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


def _para_decimal(obj: Any) -> Any:
    if isinstance(obj, bool):
        return obj
    if isinstance(obj, float):
        return Decimal(str(round(obj, 6)))
    if isinstance(obj, dict):
        return {str(k): _para_decimal(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_para_decimal(v) for v in obj]
    return obj


class TrabalhadorMonteCarlo:
    """Consome mensagens SQS, processa lotes em paralelo e garante entrega sem duplicidade."""

    def __init__(
        self,
        sqs_client: Any = None,
        s3_client: Any = None,
        dynamodb_resource: Any = None,
        http_session: Any = None,
        queue_url: str = SQS_QUEUE_URL,
        s3_bucket: str = S3_BUCKET,
        s3_cotacoes_key: str = S3_COTACOES_KEY,
        tabela_resultados: str = TABELA_RESULTADOS_LOTES,
        entrada_base_url: str = ENTRADA_BASE_URL,
        instancia_id: str | None = None,
        zona_az: str | None = None,
        max_workers: int = WORKER_PROCESSOS,
        csv_local: str = B3_CSV_LOCAL,
    ) -> None:
        cfg_aws = Config(
            region_name=AWS_REGION,
            connect_timeout=3,
            read_timeout=10,
            retries={"max_attempts": 4, "mode": "standard"},
        )
        cfg_sqs = Config(
            region_name=AWS_REGION,
            connect_timeout=3,
            read_timeout=25,  # acima do WaitTimeSeconds=20 do long polling
            retries={"max_attempts": 4, "mode": "standard"},
        )

        self.sqs = sqs_client or boto3.client("sqs", config=cfg_sqs)
        self.s3 = s3_client or boto3.client("s3", config=cfg_aws)
        ddb = dynamodb_resource or boto3.resource("dynamodb", config=cfg_aws)
        self.tbl_resultados = ddb.Table(tabela_resultados)
        self.http = http_session or requests.Session()

        self.queue_url = queue_url
        self.s3_bucket = s3_bucket
        self.s3_cotacoes_key = s3_cotacoes_key
        self.entrada_base_url = entrada_base_url.rstrip("/")
        self.instancia_id = instancia_id or os.getenv("INSTANCE_ID") or _obter_metadado_ec2(
            "instance-id", "local-worker"
        )
        self.zona_az = zona_az or os.getenv("AVAILABILITY_ZONE") or _obter_metadado_ec2(
            "placement/availability-zone", "local-az"
        )
        self.max_workers = max_workers
        self.csv_local = csv_local
        self._series_b3: dict[str, list[float]] | None = None
        self._rodando = True

    def carregar_series_b3(self) -> dict[str, list[float]]:
        """Carrega cotações históricas da B3 (cache em memória a partir do S3 ou CSV local)."""
        if self._series_b3 is not None:
            return self._series_b3

        if self.csv_local and Path(self.csv_local).exists():
            logger.info("Carregando cotações B3 de arquivo local: %s", self.csv_local)
            self._series_b3 = carregar_cotacoes_csv(Path(self.csv_local))
            return self._series_b3

        logger.info("Baixando cotações B3 de s3://%s/%s", self.s3_bucket, self.s3_cotacoes_key)
        resp = self.s3.get_object(Bucket=self.s3_bucket, Key=self.s3_cotacoes_key)
        conteudo = resp["Body"].read().decode("utf-8")
        self._series_b3 = carregar_cotacoes_csv(conteudo)
        logger.info("Cotações B3 carregadas (%d ativos).", len(self._series_b3))
        return self._series_b3

    def buscar_lote_concluido(self, simulacao_id: str, lote_id: int) -> dict[str, Any] | None:
        """Verifica no primário do DynamoDB (ConsistentRead=True) se o lote já foi processado."""
        resp = self.tbl_resultados.get_item(
            Key={"simulacao_id": simulacao_id, "lote_id": int(lote_id)},
            ConsistentRead=True,
        )
        return resp.get("Item")

    def gravar_resultado_s3(
        self, simulacao_id: str, lote_id: int, payload_completo: dict[str, Any]
    ) -> str:
        """Grava resultado detalhado do lote em chave determinística no Amazon S3."""
        s3_key = f"resultados/{simulacao_id}/lote_{lote_id:03d}.json"
        self.s3.put_object(
            Bucket=self.s3_bucket,
            Key=s3_key,
            Body=json.dumps(payload_completo, ensure_ascii=False).encode("utf-8"),
            ContentType="application/json",
        )
        return s3_key

    def ler_resultado_s3(self, s3_key: str) -> dict[str, Any]:
        resp = self.s3.get_object(Bucket=self.s3_bucket, Key=s3_key)
        return json.loads(resp["Body"].read().decode("utf-8"))

    def registrar_resultado_worker(
        self,
        simulacao_id: str,
        lote_id: int,
        s3_key: str,
        duracao_segundos: float,
        callback_confirmado: bool = False,
    ) -> None:
        """Persiste o controle do lote na tabela exclusiva do servico-trabalho."""
        item = _para_decimal(
            {
                "simulacao_id": simulacao_id,
                "lote_id": int(lote_id),
                "worker_id": self.instancia_id,
                "worker_az": self.zona_az,
                "s3_key": s3_key,
                "duracao_segundos": duracao_segundos,
                "callback_confirmado": callback_confirmado,
                "processado_em": _agora_iso(),
            }
        )
        try:
            self.tbl_resultados.put_item(
                Item=item,
                ConditionExpression="attribute_not_exists(lote_id)",
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    def marcar_callback_confirmado(self, simulacao_id: str, lote_id: int) -> None:
        self.tbl_resultados.update_item(
            Key={"simulacao_id": simulacao_id, "lote_id": int(lote_id)},
            UpdateExpression="SET callback_confirmado = :ok, confirmado_em = :agora",
            ExpressionAttributeValues={":ok": True, ":agora": _agora_iso()},
        )

    def notificar_entrada_com_retry(
        self,
        simulacao_id: str,
        lote_id: int,
        s3_key: str,
        duracao_segundos: float,
        metricas: dict[str, Any],
    ) -> dict[str, Any]:
        """Envia callback REST PUT idempotente ao servico-entrada com timeout e backoff exponencial."""
        url = f"{self.entrada_base_url}/interno/simulacoes/{simulacao_id}/lotes/{lote_id}"
        chave = f"{simulacao_id}:{lote_id}"
        corpo = {
            "worker_id": self.instancia_id,
            "worker_az": self.zona_az,
            "s3_key": s3_key,
            "duracao_segundos": duracao_segundos,
            "metricas": metricas,
        }

        ultimo_erro: Exception | None = None
        for tentativa in range(HTTP_MAX_TENTATIVAS):
            try:
                resp = self.http.put(
                    url,
                    json=corpo,
                    timeout=HTTP_TIMEOUT_S,
                    headers={"Idempotency-Key": chave},
                )
                if resp.status_code in (408, 429) or resp.status_code >= 500:
                    resp.raise_for_status()
                if resp.status_code >= 400:
                    # Erro permanente do cliente (ex.: 400/404) não deve repetir
                    resp.raise_for_status()
                return resp.json()
            except requests.HTTPError as exc:
                status = getattr(getattr(exc, "response", None), "status_code", None)
                if status is not None and 400 <= status < 500 and status not in (408, 429):
                    raise
                ultimo_erro = exc
            except requests.RequestException as exc:
                ultimo_erro = exc

            espera = 0.5 * (2**tentativa)  # 0,5 s; 1 s; 2 s; 4 s
            logger.warning(
                "[%s|%s] Falha no callback PUT %s (tentativa %d/%d): %s.%s",
                self.instancia_id,
                self.zona_az,
                url,
                tentativa + 1,
                HTTP_MAX_TENTATIVAS,
                ultimo_erro,
                f" Aguardando {espera:.1f}s..." if tentativa < HTTP_MAX_TENTATIVAS - 1 else "",
            )
            if tentativa < HTTP_MAX_TENTATIVAS - 1:
                time.sleep(espera)

        raise RuntimeError(
            f"Falha ao notificar servico-entrada para {simulacao_id} lote {lote_id}: {ultimo_erro}"
        )

    def processar_mensagem(self, mensagem: dict[str, Any]) -> bool:
        """Processa uma mensagem SQS de ponta a ponta e só apaga da fila após sucesso total."""
        pedido = json.loads(mensagem["Body"])
        simulacao_id = pedido["simulacao_id"]
        lote_id = int(pedido["lote_id"])
        total_lotes = int(pedido["total_lotes"])

        existente = self.buscar_lote_concluido(simulacao_id, lote_id)
        if existente is not None:
            if existente.get("callback_confirmado"):
                logger.info(
                    "[%s|%s] Lote %d/%d da simulacao=%s ja concluido anteriormente (idempotente). Apagando duplicata SQS.",
                    self.instancia_id,
                    self.zona_az,
                    lote_id,
                    total_lotes,
                    simulacao_id,
                )
                self.sqs.delete_message(
                    QueueUrl=self.queue_url,
                    ReceiptHandle=mensagem["ReceiptHandle"],
                )
                return False

            # Recuperação de crash entre gravação no S3 e confirmação do callback
            logger.info(
                "[%s|%s] Reenviando callback pendente do lote %d/%d da simulacao=%s...",
                self.instancia_id,
                self.zona_az,
                lote_id,
                total_lotes,
                simulacao_id,
            )
            salvo = self.ler_resultado_s3(existente["s3_key"])
            self.notificar_entrada_com_retry(
                simulacao_id=simulacao_id,
                lote_id=lote_id,
                s3_key=existente["s3_key"],
                duracao_segundos=float(salvo["duracao_segundos"]),
                metricas=salvo["metricas"],
            )
            self.marcar_callback_confirmado(simulacao_id, lote_id)
            self.sqs.delete_message(
                QueueUrl=self.queue_url,
                ReceiptHandle=mensagem["ReceiptHandle"],
            )
            return True

        logger.info(
            "[%s|%s] INICIANDO simulacao=%s lote=%d/%d (%d cenarios, %d processos)",
            self.instancia_id,
            self.zona_az,
            simulacao_id,
            lote_id,
            total_lotes,
            int(pedido["cenarios_no_lote"]),
            self.max_workers,
        )

        series_b3 = self.carregar_series_b3()
        resultado_lote = simular_lote_paralelo(
            simulacao_id=simulacao_id,
            lote_id=lote_id,
            carteira=pedido["carteira"],
            valor_inicial=float(pedido["valor_inicial"]),
            cenarios_no_lote=int(pedido["cenarios_no_lote"]),
            series_b3=series_b3,
            dias_uteis=int(pedido.get("dias_uteis", 252)),
            max_workers=self.max_workers,
        )

        duracao_s = float(resultado_lote["duracao_segundos"])
        payload_s3 = {
            "simulacao_id": simulacao_id,
            "lote_id": lote_id,
            "total_lotes": total_lotes,
            "worker_id": self.instancia_id,
            "worker_az": self.zona_az,
            "duracao_segundos": duracao_s,
            "processado_em": _agora_iso(),
            "metricas": resultado_lote,
        }

        # Passo 1: persiste resultado no S3 e controle na tabela exclusiva do worker
        s3_key = self.gravar_resultado_s3(simulacao_id, lote_id, payload_s3)
        self.registrar_resultado_worker(
            simulacao_id=simulacao_id,
            lote_id=lote_id,
            s3_key=s3_key,
            duracao_segundos=duracao_s,
            callback_confirmado=False,
        )

        # Passo 2: notifica servico-entrada com timeout, backoff exponencial e idempotência
        resp_entrada = self.notificar_entrada_com_retry(
            simulacao_id=simulacao_id,
            lote_id=lote_id,
            s3_key=s3_key,
            duracao_segundos=duracao_s,
            metricas=resultado_lote,
        )
        self.marcar_callback_confirmado(simulacao_id, lote_id)

        # Passo 3 (Regra 1): apaga mensagem SQS SOMENTE após persistir e confirmar entrega
        self.sqs.delete_message(
            QueueUrl=self.queue_url,
            ReceiptHandle=mensagem["ReceiptHandle"],
        )

        logger.info(
            "[%s|%s] CONCLUIDO simulacao=%s lote=%d/%d em %.2fs (progresso global: %d/%d)",
            self.instancia_id,
            self.zona_az,
            simulacao_id,
            lote_id,
            total_lotes,
            duracao_s,
            resp_entrada.get("lotes_concluidos", 0),
            total_lotes,
        )
        return True

    def parar(self, *_args: Any) -> None:
        logger.info("[%s|%s] Sinal de encerramento recebido; parando consumo...", self.instancia_id, self.zona_az)
        self._rodando = False

    def executar_loop(self) -> None:
        """Laço principal do trabalhador (conforme slide 18 do material de apoio)."""
        if not self.queue_url or not self.s3_bucket or not self.entrada_base_url:
            raise RuntimeError(
                "Configure SQS_QUEUE_URL, S3_BUCKET e ENTRADA_BASE_URL antes de iniciar o worker."
            )

        logger.info(
            "[%s|%s] Worker iniciado. Fila=%s | Bucket=%s | Entrada=%s | Processos=%d",
            self.instancia_id,
            self.zona_az,
            self.queue_url,
            self.s3_bucket,
            self.entrada_base_url,
            self.max_workers,
        )
        # Pré-carrega cotações da B3 na inicialização para responder imediatamente ao primeiro lote
        self.carregar_series_b3()

        while self._rodando:
            try:
                resp = self.sqs.receive_message(
                    QueueUrl=self.queue_url,
                    MaxNumberOfMessages=1,
                    WaitTimeSeconds=20,
                )
                mensagens = resp.get("Messages", [])
                for msg in mensagens:
                    if not self._rodando:
                        break
                    try:
                        self.processar_mensagem(msg)
                    except Exception:
                        # NÃO apaga a mensagem: após VisibilityTimeout ela volta para outra instância
                        logger.exception(
                            "[%s|%s] Erro ao processar mensagem; mantendo na fila para retentativa.",
                            self.instancia_id,
                            self.zona_az,
                        )
            except Exception:
                logger.exception("[%s|%s] Erro no polling SQS; tentando novamente em 2s.", self.instancia_id, self.zona_az)
                time.sleep(2)


if __name__ == "__main__":
    worker = TrabalhadorMonteCarlo()
    signal.signal(signal.SIGTERM, worker.parar)
    signal.signal(signal.SIGINT, worker.parar)
    worker.executar_loop()

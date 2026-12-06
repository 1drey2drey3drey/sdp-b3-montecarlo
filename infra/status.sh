#!/bin/bash
# Exibe o estado atual de todos os recursos criados pelo implantar.sh (util na demonstracao).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ -f "${SCRIPT_DIR}/config.env" ]]; then
  # shellcheck disable=SC1091
  source "${SCRIPT_DIR}/config.env"
fi
if [[ -f "${SCRIPT_DIR}/.deploy_state.env" ]]; then
  # shellcheck disable=SC1091
  source "${SCRIPT_DIR}/.deploy_state.env"
fi

export AWS_DEFAULT_REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-us-east-1}}"
export AWS_PAGER=""
export MSYS_NO_PATHCONV=1
PROJETO="${PROJETO:-sdp-b3}"

echo "========================================================================"
echo "STATUS DA SOLUCAO — ${PROJETO} ($(date '+%Y-%m-%d %H:%M:%S %Z'))"
if [[ -n "${DEPLOY_TIMESTAMP:-}" ]]; then
  echo "Ultima execucao do implantar.sh: ${DEPLOY_TIMESTAMP}"
fi
echo "========================================================================"

echo ""
echo "--- Instancias EC2 (Servico, Zona, Estado, IP) ---"
aws ec2 describe-instances \
  --filters "Name=tag:Project,Values=${PROJETO}" "Name=instance-state-name,Values=pending,running,stopping,stopped" \
  --query 'Reservations[].Instances[].[Tags[?Key==`Name`].Value|[0],InstanceId,Placement.AvailabilityZone,State.Name,PublicIpAddress]' \
  --output table

echo ""
echo "--- Application Load Balancer e Verificacao de Saude ---"
ALB_DNS_ATUAL="$(aws elbv2 describe-load-balancers --names "${PROJETO}-alb" \
  --query 'LoadBalancers[0].DNSName' --output text 2>/dev/null || echo "NAO ENCONTRADO")"
echo "URL do ALB: http://${ALB_DNS_ATUAL}"

TG_ARN_ATUAL="$(aws elbv2 describe-target-groups --names "${PROJETO}-tg-entrada" \
  --query 'TargetGroups[0].TargetGroupArn' --output text 2>/dev/null || echo "")"
if [[ -n "${TG_ARN_ATUAL}" && "${TG_ARN_ATUAL}" != "None" ]]; then
  aws elbv2 describe-target-health \
    --target-group-arn "${TG_ARN_ATUAL}" \
    --query 'TargetHealthDescriptions[].[Target.Id,TargetHealth.State,TargetHealth.Reason]' \
    --output table
fi

echo ""
echo "--- Filas Amazon SQS (Principal e DLQ) ---"
QUEUE_URL_ATUAL="$(aws sqs get-queue-url --queue-name "${PROJETO}-lotes" --query QueueUrl --output text 2>/dev/null || echo "")"
if [[ -n "${QUEUE_URL_ATUAL}" ]]; then
  aws sqs get-queue-attributes \
    --queue-url "${QUEUE_URL_ATUAL}" \
    --attribute-names ApproximateNumberOfMessages ApproximateNumberOfMessagesNotVisible VisibilityTimeout \
    --output table
fi
DLQ_URL_ATUAL="$(aws sqs get-queue-url --queue-name "${PROJETO}-lotes-dlq" --query QueueUrl --output text 2>/dev/null || echo "")"
if [[ -n "${DLQ_URL_ATUAL}" ]]; then
  DLQ_COUNT="$(aws sqs get-queue-attributes --queue-url "${DLQ_URL_ATUAL}" --attribute-names ApproximateNumberOfMessages --query 'Attributes.ApproximateNumberOfMessages' --output text)"
  echo "Mensagens na DLQ (${PROJETO}-lotes-dlq): ${DLQ_COUNT}"
fi

echo ""
echo "--- Tabelas DynamoDB ---"
for tbl in sdp-chaves-idempotencia sdp-pedidos-simulacao sdp-lotes-recebidos sdp-resultados-lotes; do
  st="$(aws dynamodb describe-table --table-name "${tbl}" --query 'Table.TableStatus' --output text 2>/dev/null || echo "AUSENTE")"
  echo "  - ${tbl}: ${st}"
done

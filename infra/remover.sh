#!/bin/bash
# Remove todos os recursos criados na AWS para economizar creditos do Learner Lab (Secao 8).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ -f "${SCRIPT_DIR}/config.env" ]]; then
  # shellcheck disable=SC1091
  source "${SCRIPT_DIR}/config.env"
fi

export AWS_DEFAULT_REGION="${AWS_REGION:-us-east-1}"
export AWS_PAGER=""
export MSYS_NO_PATHCONV=1
PROJETO="${PROJETO:-sdp-b3}"

if [[ "${1:-}" != "--yes" ]]; then
  read -r -p "Tem certeza que deseja REMOVER todos os recursos '${PROJETO}' em ${AWS_DEFAULT_REGION}? (digite SIM): " RESP
  if [[ "${RESP}" != "SIM" ]]; then
    echo "Operacao cancelada."
    exit 0
  fi
fi

ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
S3_BUCKET="${PROJETO}-simulacao-${ACCOUNT_ID}"

echo "[1/6] Encerrando instancias EC2 do projeto ${PROJETO}..."
INST_IDS="$(aws ec2 describe-instances \
  --filters "Name=tag:Project,Values=${PROJETO}" "Name=instance-state-name,Values=pending,running,stopping,stopped" \
  --query 'Reservations[].Instances[].InstanceId' --output text)"
if [[ -n "${INST_IDS}" && "${INST_IDS}" != "None" ]]; then
  # shellcheck disable=SC2086
  aws ec2 terminate-instances --instance-ids ${INST_IDS} >/dev/null
  echo "      Encerradas: ${INST_IDS}"
else
  echo "      Nenhuma instancia ativa."
fi

echo "[2/6] Removendo ALB, Listener e Target Group..."
ALB_ARN="$(aws elbv2 describe-load-balancers --names "${PROJETO}-alb" \
  --query 'LoadBalancers[0].LoadBalancerArn' --output text 2>/dev/null || echo "None")"
if [[ -n "${ALB_ARN}" && "${ALB_ARN}" != "None" ]]; then
  aws elbv2 delete-load-balancer --load-balancer-arn "${ALB_ARN}"
  echo "      ALB removido (aguardando liberacao de interfaces de rede...)."
fi

TG_ARN="$(aws elbv2 describe-target-groups --names "${PROJETO}-tg-entrada" \
  --query 'TargetGroups[0].TargetGroupArn' --output text 2>/dev/null || echo "None")"
if [[ -n "${TG_ARN}" && "${TG_ARN}" != "None" ]]; then
  for _ in 1 2 3 4 5 6; do
    if aws elbv2 delete-target-group --target-group-arn "${TG_ARN}" 2>/dev/null; then
      echo "      Target Group removido."
      break
    fi
    sleep 10
  done
fi

echo "[3/6] Removendo filas SQS..."
for qname in "${PROJETO}-lotes" "${PROJETO}-lotes-dlq"; do
  qurl="$(aws sqs get-queue-url --queue-name "${qname}" --query QueueUrl --output text 2>/dev/null || echo "")"
  if [[ -n "${qurl}" ]]; then
    aws sqs delete-queue --queue-url "${qurl}"
    echo "      Fila ${qname} removida."
  fi
done

echo "[4/6] Removendo tabelas DynamoDB..."
for tbl in sdp-chaves-idempotencia sdp-pedidos-simulacao sdp-lotes-recebidos sdp-resultados-lotes; do
  if aws dynamodb describe-table --table-name "${tbl}" >/dev/null 2>&1; then
    aws dynamodb delete-table --table-name "${tbl}" >/dev/null
    echo "      Tabela ${tbl} marcada para remocao."
  fi
done

echo "[5/6] Esvaziando e removendo bucket S3 ${S3_BUCKET}..."
if aws s3api head-bucket --bucket "${S3_BUCKET}" >/dev/null 2>&1; then
  aws s3 rb "s3://${S3_BUCKET}" --force
  echo "      Bucket ${S3_BUCKET} removido."
fi

echo "[6/6] Aguardando encerramento das EC2s para remover Security Groups..."
if [[ -n "${INST_IDS}" && "${INST_IDS}" != "None" ]]; then
  # shellcheck disable=SC2086
  aws ec2 wait instance-terminated --instance-ids ${INST_IDS} || true
fi

VPC_ID="$(aws ec2 describe-vpcs --filters Name=isDefault,Values=true --query 'Vpcs[0].VpcId' --output text)"
for sg_name in "${PROJETO}-sg-entrada" "${PROJETO}-sg-trabalho" "${PROJETO}-sg-alb"; do
  sg_id="$(aws ec2 describe-security-groups \
    --filters Name=vpc-id,Values="${VPC_ID}" Name=group-name,Values="${sg_name}" \
    --query 'SecurityGroups[0].GroupId' --output text 2>/dev/null || echo "None")"
  if [[ -n "${sg_id}" && "${sg_id}" != "None" ]]; then
    for _ in 1 2 3 4 5 6 7 8; do
      if aws ec2 delete-security-group --group-id "${sg_id}" 2>/dev/null; then
        echo "      Security Group ${sg_name} (${sg_id}) removido."
        break
      fi
      sleep 10
    done
  fi
done

rm -f "${SCRIPT_DIR}/.deploy_state.env"
echo "Limpeza completa concluida em $(date '+%Y-%m-%d %H:%M:%S %Z')."
echo "Obs.: aguarde ~60 s antes de rodar ./infra/implantar.sh novamente (cooldown de recriacao de fila SQS)."

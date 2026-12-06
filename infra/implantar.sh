#!/bin/bash
# Script idempotente de implantacao na AWS Academy Learner Lab (R6 e R8).
# Cria ou atualiza S3, DynamoDB (com GSI eventual), SQS (+ DLQ), Security Groups,
# Application Load Balancer e 4 instancias EC2 (2 entrada + 2 trabalho) em 2 AZs.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

if [[ -f "${SCRIPT_DIR}/config.env" ]]; then
  # shellcheck disable=SC1091
  source "${SCRIPT_DIR}/config.env"
fi

export AWS_DEFAULT_REGION="${AWS_REGION:-us-east-1}"
export AWS_PAGER=""
export MSYS_NO_PATHCONV=1

caminho_aws() {
  if command -v cygpath >/dev/null 2>&1; then
    cygpath -m "$1"
  else
    printf '%s' "$1"
  fi
}

RECRIAR_EC2="false"
if [[ "${1:-}" == "--recriar" ]]; then
  RECRIAR_EC2="true"
fi

PROJETO="${PROJETO:-sdp-b3}"
INSTANCE_TYPE="${INSTANCE_TYPE:-t3.micro}"
VISIBILITY_TIMEOUT="${VISIBILITY_TIMEOUT:-45}"
WORKER_PROCESSOS="${WORKER_PROCESSOS:-2}"
KEY_NAME="${KEY_NAME:-}"

TABELA_PEDIDOS="sdp-pedidos-simulacao"
TABELA_IDEMPOTENCIA="sdp-chaves-idempotencia"
TABELA_LOTES_RECEBIDOS="sdp-lotes-recebidos"
TABELA_RESULTADOS_LOTES="sdp-resultados-lotes"
GSI_RANKING="gsi-ranking"

echo "========================================================================"
echo "IMPLANTACAO AUTOMATIZADA — ${PROJETO} (Regiao: ${AWS_DEFAULT_REGION})"
echo "Horario de inicio: $(date '+%Y-%m-%d %H:%M:%S %Z')"
echo "========================================================================"

for cmd in aws tar curl; do
  if ! command -v "${cmd}" >/dev/null 2>&1; then
    echo "ERRO: comando '${cmd}' nao encontrado no PATH." >&2
    exit 1
  fi
done

if [[ ! -f "${ROOT_DIR}/dados/b3_cotacoes.csv" ]]; then
  echo "ERRO: arquivo ${ROOT_DIR}/dados/b3_cotacoes.csv nao encontrado. Execute dados/coletar_b3.py." >&2
  exit 1
fi

if ! ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text 2>/dev/null)"; then
  echo "ERRO: credenciais AWS ausentes ou sessao do Learner Lab expirada. Configure ~/.aws/credentials." >&2
  exit 1
fi
S3_BUCKET="${PROJETO}-simulacao-${ACCOUNT_ID}"
echo "[1/8] Conta AWS identificada: ${ACCOUNT_ID} | Bucket: ${S3_BUCKET}"

# 1. Bucket S3 (replicado em >= 3 AZs automaticamente)
if ! aws s3api head-bucket --bucket "${S3_BUCKET}" >/dev/null 2>&1; then
  echo "      Criando bucket S3 ${S3_BUCKET}..."
  aws s3api create-bucket --bucket "${S3_BUCKET}" --region "${AWS_DEFAULT_REGION}" >/dev/null
  aws s3api put-public-access-block \
    --bucket "${S3_BUCKET}" \
    --public-access-block-configuration \
    "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true"
else
  echo "      Bucket S3 ja existe (reutilizando)."
fi

# Empacota servicos e envia dados da B3 para o S3 (sem chaves Git nas EC2s)
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT

tar --exclude='__pycache__' --exclude='*.pyc' --exclude='.venv' \
  -czf "${TMP_DIR}/servico-entrada.tar.gz" -C "${ROOT_DIR}/servico-entrada" .
tar --exclude='__pycache__' --exclude='*.pyc' --exclude='.venv' \
  -czf "${TMP_DIR}/servico-trabalho.tar.gz" -C "${ROOT_DIR}/servico-trabalho" .

aws s3 cp "$(caminho_aws "${ROOT_DIR}/dados/b3_cotacoes.csv")" "s3://${S3_BUCKET}/dados/b3_cotacoes.csv" --only-show-errors
aws s3 cp "$(caminho_aws "${TMP_DIR}/servico-entrada.tar.gz")" "s3://${S3_BUCKET}/deploy/servico-entrada.tar.gz" --only-show-errors
aws s3 cp "$(caminho_aws "${TMP_DIR}/servico-trabalho.tar.gz")" "s3://${S3_BUCKET}/deploy/servico-trabalho.tar.gz" --only-show-errors
echo "      Pacotes dos servicos e b3_cotacoes.csv enviados ao S3."

# 2. Tabelas DynamoDB (replicadas automaticamente em 3 AZs)
echo "[2/8] Criando/verificando tabelas DynamoDB..."

criar_tabela_se_ausente() {
  local nome="$1"
  shift
  if ! aws dynamodb describe-table --table-name "${nome}" >/dev/null 2>&1; then
    echo "      Criando tabela ${nome}..."
    aws dynamodb create-table --table-name "${nome}" "$@" --billing-mode PAY_PER_REQUEST >/dev/null
    aws dynamodb wait table-exists --table-name "${nome}"
  else
    echo "      Tabela ${nome} ja existe."
  fi
}

criar_tabela_se_ausente "${TABELA_IDEMPOTENCIA}" \
  --attribute-definitions AttributeName=idempotency_key,AttributeType=S \
  --key-schema AttributeName=idempotency_key,KeyType=HASH

cat <<EOF >"${TMP_DIR}/gsi_ranking.json"
[
  {
    "IndexName": "${GSI_RANKING}",
    "KeySchema": [
      {"AttributeName": "ranking_scope", "KeyType": "HASH"},
      {"AttributeName": "var_95_pct_ord", "KeyType": "RANGE"}
    ],
    "Projection": {"ProjectionType": "ALL"}
  }
]
EOF

criar_tabela_se_ausente "${TABELA_PEDIDOS}" \
  --attribute-definitions \
    AttributeName=simulacao_id,AttributeType=S \
    AttributeName=ranking_scope,AttributeType=S \
    AttributeName=var_95_pct_ord,AttributeType=N \
  --key-schema AttributeName=simulacao_id,KeyType=HASH \
  --global-secondary-indexes "file://$(caminho_aws "${TMP_DIR}/gsi_ranking.json")"

criar_tabela_se_ausente "${TABELA_LOTES_RECEBIDOS}" \
  --attribute-definitions \
    AttributeName=simulacao_id,AttributeType=S \
    AttributeName=lote_id,AttributeType=N \
  --key-schema \
    AttributeName=simulacao_id,KeyType=HASH \
    AttributeName=lote_id,KeyType=RANGE

criar_tabela_se_ausente "${TABELA_RESULTADOS_LOTES}" \
  --attribute-definitions \
    AttributeName=simulacao_id,AttributeType=S \
    AttributeName=lote_id,AttributeType=N \
  --key-schema \
    AttributeName=simulacao_id,KeyType=HASH \
    AttributeName=lote_id,KeyType=RANGE

# 3. Filas Amazon SQS (principal + Dead-Letter Queue)
echo "[3/8] Criando/verificando filas Amazon SQS..."
DLQ_NAME="${PROJETO}-lotes-dlq"
QUEUE_NAME="${PROJETO}-lotes"

DLQ_URL="$(aws sqs create-queue --queue-name "${DLQ_NAME}" --query QueueUrl --output text)"
DLQ_ARN="$(aws sqs get-queue-attributes --queue-url "${DLQ_URL}" --attribute-names QueueArn --query Attributes.QueueArn --output text)"

REDRIVE_JSON="{\"deadLetterTargetArn\":\"${DLQ_ARN}\",\"maxReceiveCount\":\"3\"}"
cat <<EOF >"${TMP_DIR}/sqs_attrs.json"
{
  "VisibilityTimeout": "${VISIBILITY_TIMEOUT}",
  "ReceiveMessageWaitTimeSeconds": "20",
  "RedrivePolicy": "$(printf '%s' "${REDRIVE_JSON}" | sed 's/"/\\"/g')"
}
EOF

if ! SQS_QUEUE_URL="$(aws sqs get-queue-url --queue-name "${QUEUE_NAME}" --query QueueUrl --output text 2>/dev/null)"; then
  SQS_QUEUE_URL="$(aws sqs create-queue \
    --queue-name "${QUEUE_NAME}" \
    --attributes "file://$(caminho_aws "${TMP_DIR}/sqs_attrs.json")" \
    --query QueueUrl --output text)"
else
  aws sqs set-queue-attributes \
    --queue-url "${SQS_QUEUE_URL}" \
    --attributes "file://$(caminho_aws "${TMP_DIR}/sqs_attrs.json")"
fi
echo "      Fila SQS: ${SQS_QUEUE_URL} (VisibilityTimeout=${VISIBILITY_TIMEOUT}s)"

# 4. Rede (VPC padrao + 2 sub-redes em AZs distintas)
echo "[4/8] Descobrindo VPC padrao e 2 zonas de disponibilidade..."
VPC_ID="$(aws ec2 describe-vpcs --filters Name=isDefault,Values=true --query 'Vpcs[0].VpcId' --output text)"
SUBREDE_A="$(aws ec2 describe-subnets \
  --filters Name=vpc-id,Values="${VPC_ID}" Name=availability-zone,Values="${AWS_DEFAULT_REGION}a" \
  --query 'Subnets[0].SubnetId' --output text)"
SUBREDE_B="$(aws ec2 describe-subnets \
  --filters Name=vpc-id,Values="${VPC_ID}" Name=availability-zone,Values="${AWS_DEFAULT_REGION}b" \
  --query 'Subnets[0].SubnetId' --output text)"
ZONA_A="${AWS_DEFAULT_REGION}a"
ZONA_B="${AWS_DEFAULT_REGION}b"

if [[ "${SUBREDE_A}" == "None" || -z "${SUBREDE_A}" || "${SUBREDE_B}" == "None" || -z "${SUBREDE_B}" ]]; then
  SUBS_FALLBACK="$(aws ec2 describe-subnets \
    --filters Name=vpc-id,Values="${VPC_ID}" \
    --query 'Subnets[0:2].[SubnetId,AvailabilityZone]' --output text)"
  SUBREDE_A="$(echo "${SUBS_FALLBACK}" | sed -n '1p' | awk '{print $1}')"
  ZONA_A="$(echo "${SUBS_FALLBACK}" | sed -n '1p' | awk '{print $2}')"
  SUBREDE_B="$(echo "${SUBS_FALLBACK}" | sed -n '2p' | awk '{print $1}')"
  ZONA_B="$(echo "${SUBS_FALLBACK}" | sed -n '2p' | awk '{print $2}')"
fi

echo "      VPC=${VPC_ID} | ${ZONA_A}=${SUBREDE_A} | ${ZONA_B}=${SUBREDE_B}"

# 5. Security Groups com menor privilegio (R8: SSH apenas do IP da equipe)
echo "[5/8] Configurando Security Groups (R8)..."
if [[ -z "${MEU_IP_CIDR:-}" ]]; then
  MEU_IP="$(curl -4 -fsS --max-time 5 https://checkip.amazonaws.com | tr -d '[:space:]')"
  MEU_IP_CIDR="${MEU_IP}/32"
fi
echo "      SSH (porta 22) restrito ao IP da equipe: ${MEU_IP_CIDR}"

obter_ou_criar_sg() {
  local nome="$1"
  local desc="$2"
  local sg_id
  sg_id="$(aws ec2 describe-security-groups \
    --filters Name=vpc-id,Values="${VPC_ID}" Name=group-name,Values="${nome}" \
    --query 'SecurityGroups[0].GroupId' --output text)"
  if [[ "${sg_id}" == "None" || -z "${sg_id}" ]]; then
    sg_id="$(aws ec2 create-security-group \
      --group-name "${nome}" \
      --description "${desc}" \
      --vpc-id "${VPC_ID}" \
      --tag-specifications "ResourceType=security-group,Tags=[{Key=Project,Value=${PROJETO}}]" \
      --query GroupId --output text)"
  fi
  echo "${sg_id}"
}

autorizar_porta() {
  aws ec2 authorize-security-group-ingress "$@" >/dev/null 2>&1 || true
}

SG_ALB="$(obter_ou_criar_sg "${PROJETO}-sg-alb" "ALB HTTP publico ${PROJETO}")"
SG_ENTRADA="$(obter_ou_criar_sg "${PROJETO}-sg-entrada" "API servico-entrada ${PROJETO}")"
SG_TRABALHO="$(obter_ou_criar_sg "${PROJETO}-sg-trabalho" "Workers SQS ${PROJETO}")"

autorizar_porta --group-id "${SG_ALB}" --protocol tcp --port 80 --cidr 0.0.0.0/0
autorizar_porta --group-id "${SG_ENTRADA}" --protocol tcp --port 8000 --source-group "${SG_ALB}"
autorizar_porta --group-id "${SG_ENTRADA}" --protocol tcp --port 22 --cidr "${MEU_IP_CIDR}"
autorizar_porta --group-id "${SG_TRABALHO}" --protocol tcp --port 22 --cidr "${MEU_IP_CIDR}"

echo "      SGs: ALB=${SG_ALB} | Entrada=${SG_ENTRADA} | Trabalho=${SG_TRABALHO}"

# 6. Application Load Balancer + Target Group (/saude a cada 10s, 2 falhas)
echo "[6/8] Configurando Application Load Balancer e verificacao de saude..."
ALB_NAME="${PROJETO}-alb"
TG_NAME="${PROJETO}-tg-entrada"

ALB_ARN="$(aws elbv2 describe-load-balancers --names "${ALB_NAME}" \
  --query 'LoadBalancers[0].LoadBalancerArn' --output text 2>/dev/null || echo "None")"
if [[ "${ALB_ARN}" == "None" || -z "${ALB_ARN}" ]]; then
  ALB_ARN="$(aws elbv2 create-load-balancer \
    --name "${ALB_NAME}" \
    --subnets "${SUBREDE_A}" "${SUBREDE_B}" \
    --security-groups "${SG_ALB}" \
    --scheme internet-facing \
    --type application \
    --tags "Key=Project,Value=${PROJETO}" \
    --query 'LoadBalancers[0].LoadBalancerArn' --output text)"
fi
ALB_DNS="$(aws elbv2 describe-load-balancers --load-balancer-arns "${ALB_ARN}" \
  --query 'LoadBalancers[0].DNSName' --output text)"

TG_ARN="$(aws elbv2 describe-target-groups --names "${TG_NAME}" \
  --query 'TargetGroups[0].TargetGroupArn' --output text 2>/dev/null || echo "None")"
if [[ "${TG_ARN}" == "None" || -z "${TG_ARN}" ]]; then
  TG_ARN="$(aws elbv2 create-target-group \
    --name "${TG_NAME}" \
    --protocol HTTP \
    --port 8000 \
    --vpc-id "${VPC_ID}" \
    --target-type instance \
    --health-check-protocol HTTP \
    --health-check-path /saude \
    --health-check-interval-seconds 10 \
    --health-check-timeout-seconds 5 \
    --healthy-threshold-count 2 \
    --unhealthy-threshold-count 2 \
    --matcher HttpCode=200 \
    --tags "Key=Project,Value=${PROJETO}" \
    --query 'TargetGroups[0].TargetGroupArn' --output text)"
fi

LISTENER_ARN="$(aws elbv2 describe-listeners --load-balancer-arn "${ALB_ARN}" \
  --query 'Listeners[0].ListenerArn' --output text 2>/dev/null || echo "None")"
if [[ "${LISTENER_ARN}" == "None" || -z "${LISTENER_ARN}" ]]; then
  aws elbv2 create-listener \
    --load-balancer-arn "${ALB_ARN}" \
    --protocol HTTP \
    --port 80 \
    --default-actions "Type=forward,TargetGroupArn=${TG_ARN}" >/dev/null
fi
echo "      ALB DNS: http://${ALB_DNS}"

# Publica configuracao de runtime no S3 (sem credenciais - acesso via LabInstanceProfile)
cat <<EOF >"${TMP_DIR}/runtime.env"
AWS_REGION=${AWS_DEFAULT_REGION}
AWS_DEFAULT_REGION=${AWS_DEFAULT_REGION}
S3_BUCKET=${S3_BUCKET}
S3_COTACOES_KEY=dados/b3_cotacoes.csv
SQS_QUEUE_URL=${SQS_QUEUE_URL}
TABELA_PEDIDOS=${TABELA_PEDIDOS}
TABELA_IDEMPOTENCIA=${TABELA_IDEMPOTENCIA}
TABELA_LOTES_RECEBIDOS=${TABELA_LOTES_RECEBIDOS}
TABELA_RESULTADOS_LOTES=${TABELA_RESULTADOS_LOTES}
GSI_RANKING=${GSI_RANKING}
ENTRADA_BASE_URL=http://${ALB_DNS}
WORKER_PROCESSOS=${WORKER_PROCESSOS}
OPENBLAS_NUM_THREADS=1
OMP_NUM_THREADS=1
MKL_NUM_THREADS=1
CALLBACK_TIMEOUT_S=5
CALLBACK_MAX_TENTATIVAS=4
EOF
aws s3 cp "$(caminho_aws "${TMP_DIR}/runtime.env")" "s3://${S3_BUCKET}/deploy/runtime.env" --only-show-errors

# 7. Instancias EC2 em 2 zonas (Amazon Linux 2023 + LabInstanceProfile)
echo "[7/8] Provisionando/religando 4 instancias EC2 (2 entrada + 2 trabalho) em 2 AZs..."
AMI_ID="$(aws ec2 describe-images \
  --owners amazon \
  --filters \
    "Name=name,Values=al2023-ami-2023.*-kernel-*-x86_64" \
    "Name=state,Values=available" \
    "Name=architecture,Values=x86_64" \
    "Name=virtualization-type,Values=hvm" \
    "Name=root-device-type,Values=ebs" \
  --query 'sort_by(Images, &CreationDate)[-1].ImageId' --output text)"
echo "      AMI selecionada (AL2023): ${AMI_ID}"

sed -e "s|__S3_BUCKET__|${S3_BUCKET}|g" -e "s|__AWS_REGION__|${AWS_DEFAULT_REGION}|g" \
  "${SCRIPT_DIR}/userdata-entrada.sh" > "${TMP_DIR}/userdata-entrada.sh"
sed -e "s|__S3_BUCKET__|${S3_BUCKET}|g" -e "s|__AWS_REGION__|${AWS_DEFAULT_REGION}|g" \
  "${SCRIPT_DIR}/userdata-trabalho.sh" > "${TMP_DIR}/userdata-trabalho.sh"

garantir_ec2() {
  local nome="$1"
  local servico="$2"
  local subrede="$3"
  local sg_id="$4"
  local userdata_path="$5"
  local zona="$6"

  local existente
  existente="$(aws ec2 describe-instances \
    --filters "Name=tag:Name,Values=${nome}" "Name=instance-state-name,Values=pending,running,stopping,stopped" \
    --query 'Reservations[0].Instances[0].[InstanceId,State.Name]' --output text)"

  local inst_id estado
  inst_id="$(echo "${existente}" | awk '{print $1}')"
  estado="$(echo "${existente}" | awk '{print $2}')"

  if [[ -n "${inst_id}" && "${inst_id}" != "None" ]]; then
    if [[ "${RECRIAR_EC2}" == "true" ]]; then
      echo "      Recriando instancia ${nome} (${inst_id}) por solicitacao --recriar..." >&2
      aws ec2 terminate-instances --instance-ids "${inst_id}" >/dev/null
      aws ec2 wait instance-terminated --instance-ids "${inst_id}"
    else
      if [[ "${estado}" == "stopped" || "${estado}" == "stopping" ]]; then
        echo "      Religando instancia parada ${nome} (${inst_id}, ${zona})..." >&2
        aws ec2 wait instance-stopped --instance-ids "${inst_id}" 2>/dev/null || true
        aws ec2 start-instances --instance-ids "${inst_id}" >/dev/null
      else
        echo "      Instancia ${nome} (${inst_id}, ${zona}) ja esta ${estado}." >&2
      fi
      echo "${inst_id}"
      return
    fi
  fi

  local key_args=()
  if [[ -n "${KEY_NAME}" ]]; then
    key_args=(--key-name "${KEY_NAME}")
  fi

  echo "      Criando nova instancia ${nome} (${INSTANCE_TYPE}, ${zona})..." >&2
  inst_id="$(aws ec2 run-instances \
    --image-id "${AMI_ID}" \
    --instance-type "${INSTANCE_TYPE}" \
    --subnet-id "${subrede}" \
    --security-group-ids "${sg_id}" \
    --iam-instance-profile Name=LabInstanceProfile \
    --associate-public-ip-address \
    --user-data "file://$(caminho_aws "${userdata_path}")" \
    --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=${nome}},{Key=Project,Value=${PROJETO}},{Key=Service,Value=${servico}},{Key=Zone,Value=${zona}}]" \
    ${key_args[@]+"${key_args[@]}"} \
    --query 'Instances[0].InstanceId' --output text)"
  echo "${inst_id}"
}

ENTRADA_A="$(garantir_ec2 "${PROJETO}-entrada-a" "servico-entrada" "${SUBREDE_A}" "${SG_ENTRADA}" "${TMP_DIR}/userdata-entrada.sh" "${ZONA_A}")"
ENTRADA_B="$(garantir_ec2 "${PROJETO}-entrada-b" "servico-entrada" "${SUBREDE_B}" "${SG_ENTRADA}" "${TMP_DIR}/userdata-entrada.sh" "${ZONA_B}")"
TRABALHO_A="$(garantir_ec2 "${PROJETO}-trabalho-a" "servico-trabalho" "${SUBREDE_A}" "${SG_TRABALHO}" "${TMP_DIR}/userdata-trabalho.sh" "${ZONA_A}")"
TRABALHO_B="$(garantir_ec2 "${PROJETO}-trabalho-b" "servico-trabalho" "${SUBREDE_B}" "${SG_TRABALHO}" "${TMP_DIR}/userdata-trabalho.sh" "${ZONA_B}")"

echo "[8/8] Aguardando instancias e registrando servico-entrada no ALB..."
aws ec2 wait instance-running --instance-ids "${ENTRADA_A}" "${ENTRADA_B}" "${TRABALHO_A}" "${TRABALHO_B}"
aws elbv2 wait load-balancer-available --load-balancer-arns "${ALB_ARN}"
aws elbv2 register-targets \
  --target-group-arn "${TG_ARN}" \
  --targets "Id=${ENTRADA_A},Port=8000" "Id=${ENTRADA_B},Port=8000"

cat <<EOF >"${SCRIPT_DIR}/.deploy_state.env"
PROJETO=${PROJETO}
AWS_DEFAULT_REGION=${AWS_DEFAULT_REGION}
S3_BUCKET=${S3_BUCKET}
SQS_QUEUE_URL=${SQS_QUEUE_URL}
ALB_DNS=${ALB_DNS}
ALB_ARN=${ALB_ARN}
TG_ARN=${TG_ARN}
ENTRADA_A=${ENTRADA_A}
ENTRADA_B=${ENTRADA_B}
TRABALHO_A=${TRABALHO_A}
TRABALHO_B=${TRABALHO_B}
DEPLOY_TIMESTAMP="$(date '+%Y-%m-%d %H:%M:%S %Z')"
EOF

echo "========================================================================"
echo "IMPLANTACAO CONCLUIDA COM SUCESSO!"
echo "Horario de termino: $(date '+%Y-%m-%d %H:%M:%S %Z')"
echo "URL do ALB:         http://${ALB_DNS}"
echo "Entrada (2 AZs):    ${ENTRADA_A} (1a) | ${ENTRADA_B} (1b)"
echo "Trabalho (2 AZs):   ${TRABALHO_A} (1a) | ${TRABALHO_B} (1b)"
echo "Fila SQS:           ${SQS_QUEUE_URL}"
echo "Bucket S3:          s3://${S3_BUCKET}"
echo ""
echo "Obs.: aguarde ~60-90 s na primeira inicializacao para o user-data concluir."
echo "Acompanhe o status com:  ./infra/status.sh"
echo "Teste de saude:          py cliente/cli.py saude --url http://${ALB_DNS}"
echo "========================================================================"

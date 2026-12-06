#!/bin/bash
set -euo pipefail

exec > >(tee /var/log/userdata-entrada.log | logger -t userdata-entrada) 2>&1

S3_BUCKET="__S3_BUCKET__"
AWS_REGION="__AWS_REGION__"

echo "[$(date -Is)] Iniciando bootstrap do servico-entrada (bucket=${S3_BUCKET}, regiao=${AWS_REGION})"

dnf install -y python3.11 python3.11-pip tar gzip

mkdir -p /opt/sdp/servico-entrada

cat <<EOF >/opt/sdp/sync-entrada.sh
#!/bin/bash
set -euo pipefail
export PATH="/usr/local/bin:/usr/bin:/bin"
for tentativa in 1 2 3; do
  if aws s3 cp "s3://${S3_BUCKET}/deploy/runtime.env" /opt/sdp/runtime.env --region "${AWS_REGION}" \
    && aws s3 cp "s3://${S3_BUCKET}/deploy/servico-entrada.tar.gz" /tmp/servico-entrada.tar.gz --region "${AWS_REGION}"; then
    tar -xzf /tmp/servico-entrada.tar.gz -C /opt/sdp/servico-entrada
    exit 0
  fi
  sleep 3
done
echo "Falha ao sincronizar artefatos do S3 apos 3 tentativas." >&2
exit 1
EOF
chmod +x /opt/sdp/sync-entrada.sh
/opt/sdp/sync-entrada.sh

python3.11 -m venv /opt/sdp/venv
/opt/sdp/venv/bin/pip install --no-cache-dir -r /opt/sdp/servico-entrada/requirements.txt

# Wrapper garante que runtime.env atualizado do S3 seja carregado ANTES de iniciar o uvicorn
cat <<'EOF' >/opt/sdp/run-entrada.sh
#!/bin/bash
set -euo pipefail
/opt/sdp/sync-entrada.sh
set -a
# shellcheck disable=SC1091
source /opt/sdp/runtime.env
set +a
cd /opt/sdp/servico-entrada
exec /opt/sdp/venv/bin/uvicorn app:app --host 0.0.0.0 --port 8000 --workers 2
EOF
chmod +x /opt/sdp/run-entrada.sh

cat <<EOF >/etc/systemd/system/servico-entrada.service
[Unit]
Description=Servico de Entrada - Simulacao B3 (FastAPI)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=/opt/sdp/servico-entrada
ExecStart=/opt/sdp/run-entrada.sh
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable servico-entrada.service
systemctl restart servico-entrada.service

echo "[$(date -Is)] servico-entrada ativo na porta 8000."

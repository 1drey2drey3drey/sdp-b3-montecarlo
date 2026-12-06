#!/bin/bash
set -euo pipefail

exec > >(tee /var/log/userdata-trabalho.log | logger -t userdata-trabalho) 2>&1

S3_BUCKET="__S3_BUCKET__"
AWS_REGION="__AWS_REGION__"

echo "[$(date -Is)] Iniciando bootstrap do servico-trabalho (bucket=${S3_BUCKET}, regiao=${AWS_REGION})"

dnf install -y python3.11 python3.11-pip tar gzip

mkdir -p /opt/sdp/servico-trabalho

cat <<EOF >/opt/sdp/sync-trabalho.sh
#!/bin/bash
set -euo pipefail
export PATH="/usr/local/bin:/usr/bin:/bin"
for tentativa in 1 2 3; do
  if aws s3 cp "s3://${S3_BUCKET}/deploy/runtime.env" /opt/sdp/runtime.env --region "${AWS_REGION}" \
    && aws s3 cp "s3://${S3_BUCKET}/deploy/servico-trabalho.tar.gz" /tmp/servico-trabalho.tar.gz --region "${AWS_REGION}"; then
    tar -xzf /tmp/servico-trabalho.tar.gz -C /opt/sdp/servico-trabalho
    exit 0
  fi
  sleep 3
done
echo "Falha ao sincronizar artefatos do S3 apos 3 tentativas." >&2
exit 1
EOF
chmod +x /opt/sdp/sync-trabalho.sh
/opt/sdp/sync-trabalho.sh

python3.11 -m venv /opt/sdp/venv
/opt/sdp/venv/bin/pip install --no-cache-dir -r /opt/sdp/servico-trabalho/requirements.txt

# Wrapper garante que runtime.env atualizado do S3 seja carregado ANTES de iniciar o worker
cat <<'EOF' >/opt/sdp/run-trabalho.sh
#!/bin/bash
set -euo pipefail
/opt/sdp/sync-trabalho.sh
set -a
# shellcheck disable=SC1091
source /opt/sdp/runtime.env
set +a
cd /opt/sdp/servico-trabalho
exec /opt/sdp/venv/bin/python -u worker.py
EOF
chmod +x /opt/sdp/run-trabalho.sh

cat <<EOF >/etc/systemd/system/servico-trabalho.service
[Unit]
Description=Servico de Trabalho - Monte Carlo B3 (Worker SQS)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=/opt/sdp/servico-trabalho
ExecStart=/opt/sdp/run-trabalho.sh
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable servico-trabalho.service
systemctl restart servico-trabalho.service

echo "[$(date -Is)] servico-trabalho iniciado com sucesso."

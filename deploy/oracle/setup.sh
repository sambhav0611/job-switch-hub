#!/usr/bin/env bash
# One-shot setup for an Oracle Always Free Ubuntu VM (works on any Ubuntu/Debian box).
#   git clone <your repo> ~/job-switch-hub && cd ~/job-switch-hub && sudo -E bash deploy/oracle/setup.sh
# Idempotent. Installs deps, a venv, the env file and the cron schedule.
set -euo pipefail

APP_USER="${SUDO_USER:-$USER}"
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV_FILE=/etc/jobhub.env
LOG_DIR="/home/${APP_USER}/jobhub-data"

echo "[setup] app dir: ${APP_DIR}  user: ${APP_USER}"
apt-get update -y
apt-get install -y python3 python3-venv python3-pip git cron tzdata
timedatectl set-timezone Asia/Kolkata || true

sudo -u "${APP_USER}" bash -c "cd '${APP_DIR}' && python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt"
sudo -u "${APP_USER}" mkdir -p "${LOG_DIR}"

if [[ ! -f "${ENV_FILE}" ]]; then
  cat > "${ENV_FILE}" <<'ENV'
# Secrets for jobhub. Never commit this file.
GOOGLE_SERVICE_ACCOUNT_JSON=/home/ubuntu/service-account.json
SHEET_ID=
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=
GEMINI_API_KEY=
ENV
  chown "root:${APP_USER}" "${ENV_FILE}"; chmod 640 "${ENV_FILE}"
  echo "[setup] created ${ENV_FILE}: fill in the values."
fi

PY="${APP_DIR}/.venv/bin/python"
cat > /etc/cron.d/jobhub <<CRON
SHELL=/bin/bash
JOBHUB_DATA=${LOG_DIR}

# Resource log every minute (feeds the idle-risk report)
* * * * * ${APP_USER} cd ${APP_DIR} && ${PY} -m worker.jobhub.ops.metrics sample

# Anti-reclamation: 3 x 30 min CPU bursts a day; each skips itself when p95 is already high
10 3,11,19 * * * ${APP_USER} cd ${APP_DIR} && ${PY} -m worker.jobhub.ops.keepalive --minutes 30 >> ${LOG_DIR}/keepalive.log 2>&1

# Daily report line
5 8 * * * ${APP_USER} cd ${APP_DIR} && ${PY} -m worker.jobhub.ops.metrics report >> ${LOG_DIR}/report.log 2>&1

# Scan LinkedIn -> score -> Telegram. flock prevents overlapping runs; skips quietly if secrets are unset.
15 */2 * * * ${APP_USER} cd ${APP_DIR} && flock -n /tmp/jobhub.lock bash -c 'set -a; . ${ENV_FILE}; set +a; ${PY} -m worker.jobhub.pipeline' >> ${LOG_DIR}/pipeline.log 2>&1
CRON
chmod 644 /etc/cron.d/jobhub
systemctl enable --now cron
echo "[setup] done. Check later with: ${PY} -m worker.jobhub.ops.metrics report"

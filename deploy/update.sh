#!/usr/bin/env bash
# 拉取最新代码并重启服务：sudo bash deploy/update.sh
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$APP_DIR"
git pull --ff-only
"$APP_DIR/backend/venv/bin/pip" install -q -r backend/requirements.txt
systemctl restart accio-demo
sleep 3
curl -s http://127.0.0.1:8000/api/health | head -c 200; echo

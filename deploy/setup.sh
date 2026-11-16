#!/usr/bin/env bash
# 一键部署（Ubuntu 22.04 / 24.04）：安装依赖 → 写入配置 → 注册为系统服务 → nginx 对外提供 80 端口。
# 用法：在服务器上 git clone 仓库后，执行  sudo bash deploy/setup.sh
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE="$APP_DIR/backend/.env"
echo "项目目录：$APP_DIR"

echo "==> 1/5 安装系统依赖（python、nginx）"
apt-get update -y
apt-get install -y python3 python3-venv python3-pip nginx

echo "==> 2/5 创建 Python 虚拟环境并安装依赖"
python3 -m venv "$APP_DIR/backend/venv"
"$APP_DIR/backend/venv/bin/pip" install -q --upgrade pip
"$APP_DIR/backend/venv/bin/pip" install -q -r "$APP_DIR/backend/requirements.txt"

echo "==> 3/5 写入配置 backend/.env"
if [ -f "$ENV_FILE" ]; then
  echo "已存在 $ENV_FILE，保留原配置（要修改请直接编辑该文件，然后 sudo systemctl restart accio-demo）"
else
  read -r -s -p "请粘贴百炼 API Key（输入时不显示）：" KEY; echo
  read -r -p "设置访问码（发给面试官的链接里会带上它，留空表示不设）：" CODE
  ADMIN=$(head -c 16 /dev/urandom | od -An -tx1 | tr -d ' \n')
  cat > "$ENV_FILE" <<CONF
DASHSCOPE_API_KEY=$KEY
DASHSCOPE_BASE_URL=https://dashscope.aliyuncs.com
ACCESS_CODE=$CODE
PUBLIC_MODE=1
ADMIN_TOKEN=$ADMIN
RATE_PER_IP=30
DAILY_LIMIT=400
CONF
  chmod 600 "$ENV_FILE"
  echo "管理口令（上传文档时用，已写入 .env）：$ADMIN"
fi

echo "==> 4/5 注册系统服务 accio-demo（开机自启、崩溃自动重启）"
cat > /etc/systemd/system/accio-demo.service <<UNIT
[Unit]
Description=Accio Work 国际站生意助手演示
After=network.target

[Service]
WorkingDirectory=$APP_DIR/backend
ExecStart=$APP_DIR/backend/venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now accio-demo
systemctl restart accio-demo

echo "==> 5/5 配置 nginx 反向代理（80 端口 → 8000）"
cp "$APP_DIR/deploy/nginx.conf" /etc/nginx/sites-available/accio-demo
ln -sf /etc/nginx/sites-available/accio-demo /etc/nginx/sites-enabled/accio-demo
rm -f /etc/nginx/sites-enabled/default
nginx -t && systemctl reload nginx

sleep 3
IP=$(curl -s --max-time 5 ifconfig.me || echo "服务器公网IP")
CODE=$(grep '^ACCESS_CODE=' "$ENV_FILE" | cut -d= -f2)
echo
echo "部署完成。健康检查：$(curl -s --max-time 5 http://127.0.0.1:8000/api/health | head -c 120)"
if [ -n "$CODE" ]; then
  echo "分享链接：http://$IP/?code=$CODE"
else
  echo "分享链接：http://$IP/"
fi
echo "记得在阿里云控制台的「防火墙」里放行 80 端口。"

#!/usr/bin/env bash
# One-time install on Ubuntu/Debian. Run from the repository folder:  sudo bash deploy/install.sh
set -euo pipefail

APP_DIR=/opt/caitlygen
APP_USER=caitlygen

apt-get update -y
apt-get install -y ffmpeg python3 python3-venv fonts-dejavu-core

id -u "$APP_USER" >/dev/null 2>&1 || useradd --system --home "$APP_DIR" --shell /usr/sbin/nologin "$APP_USER"
mkdir -p "$APP_DIR"
cp -r caitlygen requirements.txt deploy "$APP_DIR"/
[ -f "$APP_DIR/.env" ] || cp .env.example "$APP_DIR/.env"
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"
chown -R "$APP_USER":"$APP_USER" "$APP_DIR"
chmod 600 "$APP_DIR/.env"

cp deploy/caitlygen.service /etc/systemd/system/caitlygen.service
systemctl daemon-reload
systemctl enable caitlygen

echo
echo "Installed. Next:"
echo "  1. sudo nano $APP_DIR/.env      (keys, email, CG_PASSWORD, CG_BASE_URL)"
echo "  2. sudo systemctl start caitlygen && curl -sI http://127.0.0.1:8100 | head -1"
echo "  3. Put nginx in front: see deploy/nginx-caitlygen.conf"

#!/usr/bin/env bash
# Einrichtung auf einem frischen Ubuntu-Server (Hetzner o. Ä.). Als root ausführen:
#   bash install.sh
set -euo pipefail
APP=/opt/dreams-bts

echo "==> Pakete installieren (ffmpeg, Python, Schriftart)"
apt-get update -y
apt-get install -y ffmpeg python3 python3-venv python3-pip
apt-get install -y fonts-inter || echo "(Schrift Inter nicht gefunden – nutze Standardschrift)"

echo "==> Programm nach $APP kopieren"
mkdir -p "$APP"
cp -r ./*.py requirements.txt config.env.example "$APP"/
mkdir -p "$APP/assets"
[ -d assets ] && cp -r assets/. "$APP/assets/" || true
[ -f "$APP/config.env" ] || cp "$APP/config.env.example" "$APP/config.env"

echo "==> Python-Umgebung"
python3 -m venv "$APP/venv"
"$APP/venv/bin/pip" install --upgrade pip
"$APP/venv/bin/pip" install -r "$APP/requirements.txt"

echo "==> Whisper-Modell vorab laden (einmalig, ca. 500 MB)"
"$APP/venv/bin/python" -c "from faster_whisper import WhisperModel; WhisperModel('small', device='cpu', compute_type='int8')" || true

echo "==> Dienst einrichten (startet automatisch, auch nach Neustart)"
cat > /etc/systemd/system/dreams-bts.service <<UNIT
[Unit]
Description=Dreams BTS Autopilot
After=network-online.target

[Service]
WorkingDirectory=$APP
ExecStart=$APP/venv/bin/python $APP/bot.py
Restart=always
RestartSec=20

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable dreams-bts

echo
echo "Fertig! Jetzt:"
echo "  1. nano $APP/config.env   (Schlüssel eintragen)"
echo "  2. service_account.json nach $APP kopieren, Logo nach $APP/assets/logo.png"
echo "  3. systemctl restart dreams-bts && journalctl -u dreams-bts -f"

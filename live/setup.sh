#!/usr/bin/env bash
# Puts the live demo on a new Ubuntu 24.04 server. It is safe to run again, for example to update.
#
#   git clone https://github.com/initishgrover/oncall-agent
#   sudo bash oncall-agent/live/setup.sh my-demo.swedencentral.cloudapp.azure.com
#
# Only use a server that has nothing else on it. The demo may start and stop Docker containers,
# and that is as powerful as being the administrator.
set -euo pipefail

address=${1:-}
if [[ ! $address =~ ^[a-z0-9.-]+\.[a-z]+$ || $EUID -ne 0 ]]; then
  echo "Usage: sudo bash oncall-agent/live/setup.sh YOUR-SERVER-ADDRESS"
  exit 2
fi
home=/opt/oncall-agent

echo "1/6 Installing Docker, Python and the web server"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -yq git docker.io docker-buildx docker-compose-v2 python3-venv caddy

echo "2/6 Adding 2 GB of swap, because small servers have little memory"
if [[ ! -f /swapfile ]]; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  echo "/swapfile none swap sw 0 0" >> /etc/fstab
fi
swapon -a

echo "3/6 Getting the code"
id demo &>/dev/null || useradd --system --create-home --groups docker demo
if [[ -d $home/.git ]]; then
  sudo -u demo git -C "$home" pull --ff-only
else
  install -d -o demo -g demo "$home"
  sudo -u demo git clone https://github.com/initishgrover/oncall-agent "$home"
fi
sudo -u demo python3 -m venv "$home/.venv"
sudo -u demo "$home/.venv/bin/pip" install -q -r "$home/agent/requirements.txt"

echo "4/6 Saving the API key"
if [[ ! -s $home/.env ]]; then
  read -rsp "Paste the API key for the demo and press Enter (nothing is shown): " key
  echo
  (umask 077 && printf 'ANTHROPIC_API_KEY=%s\n' "$key" > "$home/.env")
  chown demo:demo "$home/.env"
fi

echo "5/6 Building the shop (this takes a few minutes)"
sudo -u demo docker compose --project-directory "$home" build -q

echo "6/6 Starting the demo"
cat > /etc/systemd/system/oncall-demo.service <<EOF
[Unit]
Description=Live demo of the AI on-call engineer
Requires=docker.service
After=docker.service network-online.target
Wants=network-online.target

[Service]
User=demo
WorkingDirectory=$home
ExecStart=$home/.venv/bin/python live/demo.py
Restart=always
RestartSec=5
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
EOF
# Caddy gets the certificate for https by itself.
cat > /etc/caddy/Caddyfile <<EOF
$address {
	request_body {
		max_size 4KB
	}
	header {
		X-Content-Type-Options nosniff
		X-Frame-Options DENY
		Referrer-Policy no-referrer
		Strict-Transport-Security max-age=31536000
	}
	reverse_proxy 127.0.0.1:8080
}
EOF
systemctl daemon-reload
systemctl enable -q oncall-demo caddy
systemctl restart oncall-demo caddy

echo
echo "Done. In about a minute, open https://$address"
echo "To see what the demo is doing: sudo journalctl -fu oncall-demo"

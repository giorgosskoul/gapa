#!/bin/sh
# Update GAPA on the server to the latest commit of its branch and restart it.
# Run as your normal user (it asks for your sudo password): sh /opt/gapa/app/deploy/update.sh
set -eu
sudo -u gapa git -C /opt/gapa/app pull --ff-only
sudo -u gapa sh -c 'cd /opt/gapa/app && /usr/local/bin/uv sync --locked --no-dev'
sudo install -m 755 /opt/gapa/app/deploy/gapa /usr/local/bin/gapa
sudo install -m 644 /opt/gapa/app/deploy/systemd/gapa.service /opt/gapa/app/deploy/systemd/gapa-tick.service \
    /opt/gapa/app/deploy/systemd/gapa-tick.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl restart gapa
sleep 2
systemctl is-active gapa && echo "GAPA is running: $(sudo -u gapa git -C /opt/gapa/app log --oneline -1)"

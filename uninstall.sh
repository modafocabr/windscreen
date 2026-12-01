#!/bin/bash
# Removes the service. History (wind.db) is kept. / Remove o servico, o historico fica.
RUN_USER="${SUDO_USER:-$USER}"
HOME_DIR="$(getent passwd "$RUN_USER" | cut -d: -f6)"
IDLE="${WS_IDLE_SCRIPT:-$HOME_DIR/screen-idle.sh}"

sudo systemctl disable --now windscreen.service 2>/dev/null
sudo rm -f /etc/systemd/system/windscreen.service
sudo systemctl daemon-reload
rm -f /dev/shm/wind_active
if grep -q "windscreen" "$IDLE" 2>/dev/null; then
  sed -i '/windscreen/d' "$IDLE"
  pkill -f "$(basename "$IDLE")"; sleep 1
  setsid "$IDLE" >/dev/null 2>&1 < /dev/null &
fi
echo "removed (history kept in $HOME_DIR/windscreen/wind.db)"

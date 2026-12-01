#!/bin/bash
# Removes the service. History (wind.db) is kept. / Remove o servico, o historico fica.
RUN_USER="${SUDO_USER:-${USER:-$(id -un)}}"
HOME_DIR="$(getent passwd "$RUN_USER" | cut -d: -f6)"
DEST="${WS_DEST:-$HOME_DIR/windscreen}"
IDLE="${WS_IDLE_SCRIPT:-$HOME_DIR/screen-idle.sh}"
MARK="# windscreen: tela de vento aberta, nao apaga"

as_user() {
  if [ "$(id -u)" = 0 ] && [ "$RUN_USER" != root ]; then sudo -u "$RUN_USER" -H "$@"; else "$@"; fi
}

sudo systemctl disable --now windscreen.service 2>/dev/null
sudo rm -f /etc/systemd/system/windscreen.service
sudo systemctl daemon-reload
rm -f /dev/shm/wind_active
rm -rf "$HOME_DIR/.windscreen-chromium"   # perfil do Chromium do kiosk
# tira so a linha que o install.sh colocou no script de backlight
if grep -qF "$MARK" "$IDLE" 2>/dev/null; then
  as_user sed -i "\\|$MARK|d" "$IDLE"
  pkill -f "$(basename "$IDLE")"; sleep 1
  as_user setsid "$IDLE" >/dev/null 2>&1 < /dev/null &
fi
echo "removed (history kept in $DEST/wind.db)"

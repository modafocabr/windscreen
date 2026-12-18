#!/bin/bash
# Wind screen / Tela de vento - installer
# Usage / Uso:  bash install.sh      (as the desktop user, e.g. pi; it calls sudo when needed)
set -e

RUN_USER="${SUDO_USER:-${USER:-$(id -un)}}"
if [ "$RUN_USER" = root ]; then
  echo "Run it as the desktop user (e.g. pi), not as root: the service and Chromium must run as that user."
  exit 1
fi
HOME_DIR="$(getent passwd "$RUN_USER" | cut -d: -f6)"
DEST="${WS_DEST:-$HOME_DIR/windscreen}"
SRC="$(cd "$(dirname "$0")" && pwd)"
IDLE="${WS_IDLE_SCRIPT:-$HOME_DIR/screen-idle.sh}"
MARK="# windscreen: tela de vento aberta, nao apaga"

# roda como o usuario do desktop mesmo quando o script foi chamado com sudo
as_user() {
  if [ "$(id -u)" = 0 ] && [ "$RUN_USER" != root ]; then sudo -u "$RUN_USER" -H "$@"; else "$@"; fi
}

echo "== windscreen: installing for user '$RUN_USER' into $DEST =="

python3 - <<'EOF'
import sys
if sys.version_info < (3, 7):
    sys.exit("Python 3.7+ required, found " + sys.version)
print("python3 ok:", sys.version.split()[0])
EOF

if command -v chromium-browser >/dev/null || command -v chromium >/dev/null; then
  echo "chromium ok"
else
  echo "WARNING: chromium not found - the screen won't open by itself (the page is still served on the network)"
fi
command -v xset >/dev/null || echo "WARNING: xset not found (apt install x11-xserver-utils) - X may blank the screen"
command -v xrandr >/dev/null || echo "WARNING: xrandr not found - set WS_GEOMETRY in windscreen.env"
command -v xinput >/dev/null || echo "WARNING: xinput not found (apt install xinput) - touch won't be pinned to the wind screen"
if pgrep -x labwc >/dev/null || pgrep -x wayfire >/dev/null; then
  echo "WARNING: Wayland desktop detected. windscreen needs X11 (xrandr/xset/xinput):"
  echo "         sudo raspi-config -> Advanced Options -> Wayland -> X11, then reboot"
fi

# files
if [ "$SRC" != "$DEST" ]; then
  mkdir -p "$DEST/static"
  cp "$SRC/windscreen.py" "$DEST/"
  cp "$SRC/static/index.html" "$DEST/static/"
  cp "$SRC/uninstall.sh" "$DEST/" 2>/dev/null || true
  [ -f "$DEST/windscreen.env" ] || cp "$SRC/windscreen.env.example" "$DEST/windscreen.env" 2>/dev/null || true
fi
[ -f "$DEST/windscreen.env" ] || cp "$SRC/windscreen.env.example" "$DEST/windscreen.env" 2>/dev/null || touch "$DEST/windscreen.env"
chmod 600 "$DEST/windscreen.env"   # may hold WS_SK_TOKEN
[ -f "$DEST/sk-token" ] && chmod 600 "$DEST/sk-token"
chown -R "$RUN_USER": "$DEST" 2>/dev/null || true
chmod +x "$DEST/windscreen.py"
echo "files in $DEST"

# systemd service
sudo tee /etc/systemd/system/windscreen.service >/dev/null <<EOF
[Unit]
Description=Wind screen for Signal K (windscreen)
After=network.target signalk.service

[Service]
User=$RUN_USER
WorkingDirectory=$DEST
Environment=PYTHONUNBUFFERED=1
Environment=DISPLAY=:0
Environment=XAUTHORITY=$HOME_DIR/.Xauthority
EnvironmentFile=-$DEST/windscreen.env
ExecStart=/usr/bin/python3 $DEST/windscreen.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable windscreen.service >/dev/null 2>&1
sudo systemctl restart windscreen.service
echo "service windscreen running"

# optional: custom backlight idle script (see tools/screen-idle.sh)
if [ -f "$IDLE" ]; then
  if grep -qF "$MARK" "$IDLE"; then
    echo "$IDLE already patched"
  else
    # muda uma copia, confere a sintaxe e so depois troca: um erro nunca deixa o backlight parado
    TMP_IDLE="$IDLE.tmp-windscreen"
    as_user cp -p "$IDLE" "$TMP_IDLE"
    if as_user python3 - "$TMP_IDLE" "$MARK" <<'EOF2' && bash -n "$TMP_IDLE"; then
import sys
path, mark = sys.argv[1], sys.argv[2]
lines = open(path).read().split("\n")
out, done = [], False
for l in lines:
    out.append(l)
    if not done and "idle=$(xprintidle" in l:
        indent = l[: len(l) - len(l.lstrip())]
        out.append(indent + "[ -f /dev/shm/wind_active ] && idle=0   " + mark)
        done = True
if not done:
    sys.exit("xprintidle line not found in " + path + ", nothing changed")
open(path, "w").write("\n".join(out))
EOF2
      [ -f "$IDLE.bak-windscreen" ] || as_user cp -p "$IDLE" "$IDLE.bak-windscreen"
      as_user sh -c 'cat "$1" > "$2"' sh "$TMP_IDLE" "$IDLE"
      echo "patched $IDLE (backup: $IDLE.bak-windscreen)"
      # so o script rodando (iniciado como "bash $IDLE" pelo autostart), nao um editor aberto
      pkill -u "$RUN_USER" -f "bash $IDLE" || true
      # os filhos da copia antiga (sleep, curl) seguram o flock por alguns segundos: espera,
      # senao a copia nova sai na hora e a tela fica sem controle
      freed=0
      for _ in 1 2 3 4 5 6 7 8 9 10 11 12; do as_user flock -n /tmp/screen-idle.lock true 2>/dev/null && { freed=1; break; }; sleep 0.5; done
      [ "$freed" = 1 ] || echo "WARNING: the old $IDLE is still running (started by another user?) - the change takes effect after a reboot"
      as_user setsid "$IDLE" >/dev/null 2>&1 < /dev/null &
      echo "$IDLE restarted"
    else
      echo "WARNING: could not patch $IDLE - left as it was"
    fi
    rm -f "$TMP_IDLE"
  fi
else
  echo "no $IDLE found - skipped (only needed if you use a custom backlight idle script)"
fi

sleep 2
IP=$(hostname -I | awk '{print $1}')
PORT=$(sed -n 's/^WS_HTTP_PORT=//p' "$DEST/windscreen.env" | tail -1)
echo
echo "== Done =="
echo "Local screen: opens by itself when wind data starts arriving."
echo "Network:      http://$IP:${PORT:-8099}/"
echo "Logs:         journalctl -u windscreen -f"

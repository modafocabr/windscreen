#!/bin/bash
# Wind screen / Tela de vento - installer
# Usage / Uso:  bash install.sh      (as the desktop user, e.g. pi; it calls sudo when needed)
set -e

RUN_USER="${SUDO_USER:-$USER}"
HOME_DIR="$(getent passwd "$RUN_USER" | cut -d: -f6)"
DEST="${WS_DEST:-$HOME_DIR/windscreen}"
SRC="$(cd "$(dirname "$0")" && pwd)"
IDLE="${WS_IDLE_SCRIPT:-$HOME_DIR/screen-idle.sh}"
MARK="# windscreen: tela de vento aberta, nao apaga"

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

# files
if [ "$SRC" != "$DEST" ]; then
  mkdir -p "$DEST/static"
  cp "$SRC/windscreen.py" "$DEST/"
  cp "$SRC/static/index.html" "$DEST/static/"
  cp "$SRC/uninstall.sh" "$DEST/" 2>/dev/null || true
  [ -f "$DEST/windscreen.env" ] || cp "$SRC/windscreen.env.example" "$DEST/windscreen.env" 2>/dev/null || true
fi
[ -f "$DEST/windscreen.env" ] || cp "$SRC/windscreen.env.example" "$DEST/windscreen.env" 2>/dev/null || touch "$DEST/windscreen.env"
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
  if grep -q "windscreen" "$IDLE"; then
    echo "$IDLE already patched"
  else
    cp "$IDLE" "$IDLE.bak-windscreen"
    python3 - "$IDLE" "$MARK" <<'EOF'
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
print("patched " + path + " (backup: " + path + ".bak-windscreen)")
EOF
    bash -n "$IDLE" && echo "syntax ok"
    pkill -f "$(basename "$IDLE")" || true
    sleep 1
    setsid "$IDLE" >/dev/null 2>&1 < /dev/null &
    echo "$IDLE restarted"
  fi
else
  echo "no $IDLE found - skipped (only needed if you use a custom backlight idle script)"
fi

sleep 2
IP=$(hostname -I | awk '{print $1}')
echo
echo "== Done =="
echo "Local screen: opens by itself when wind data starts arriving."
echo "Network:      http://$IP:8099/"
echo "Logs:         journalctl -u windscreen -f"

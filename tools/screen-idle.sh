#!/bin/bash
# Optional: backlight idle + sun-based brightness for the official Raspberry Pi 7" DSI display.
# - turns the backlight off after IDLE_MS without mouse/touch input
# - brightness follows the sun elevation (position from Signal K), dim at night
# - never turns off while the wind screen is open (/dev/shm/wind_active)
# Start it from the desktop autostart, e.g. ~/.config/lxsession/LXDE-pi/autostart:
#   @/home/pi/screen-idle.sh
# Needs: xprintidle (apt install xprintidle), write access to the backlight sysfs files.

exec 9>/tmp/screen-idle.lock
flock -n 9 || exit 0

export DISPLAY=:0
export XAUTHORITY=$HOME/.Xauthority

BL_DIR=/sys/class/backlight/10-0045        # official 7" DSI; check yours with: ls /sys/class/backlight
BL_POWER=$BL_DIR/bl_power
BRIGHT=$BL_DIR/brightness
MAX=$(cat $BL_DIR/max_brightness)

IDLE_MS=60000     # 1 min idle -> backlight off
POLL=1

SK_URL="http://localhost:3000/signalk/v1/api/vessels/self/navigation/position"
LAT=40.7          # fallback position (1 degree precision is enough)
LON=8.5
POS_INTERVAL=600
pos_ts=0

# sun elevation (degrees) -> brightness (%)
ELEV="-12 -6  0  10  25  40"
PCTS="8   15  30 60  90  100"

atualiza_posicao() {
  local p
  p=$(curl -s -m 3 "$SK_URL" | python3 -c 'import sys,json
v=json.load(sys.stdin)["value"]; print(float(v["latitude"]), float(v["longitude"]))' 2>/dev/null)
  [ -n "$p" ] && read LAT LON <<< "$p"
  pos_ts=$(date +%s)
}

elevacao_sol() {
  local d
  d=$(date -u +"%j %H %M %S")
  awk -v lat="$LAT" -v lon="$LON" -v d="$d" 'BEGIN{
    pi=atan2(0,-1); r=pi/180; split(d,a," ")
    N=a[1]+0; hr=a[2]+a[3]/60+a[4]/3600
    g=2*pi/365*(N-1+(hr-12)/24)
    eq=229.18*(0.000075+0.001868*cos(g)-0.032077*sin(g)-0.014615*cos(2*g)-0.040849*sin(2*g))
    de=0.006918-0.399912*cos(g)+0.070257*sin(g)-0.006758*cos(2*g)+0.000907*sin(2*g)-0.002697*cos(3*g)+0.00148*sin(3*g)
    ha=((hr*60+eq+4*lon)/4-180)*r
    c=sin(lat*r)*sin(de)+cos(lat*r)*cos(de)*cos(ha)
    printf "%.2f", atan2(c,sqrt(1-c*c))/r }'
}

pct_por_elev() {
  awk -v e="$1" -v es="$ELEV" -v ps="$PCTS" 'BEGIN{
    n=split(es,E," "); split(ps,P," ")
    if(e<=E[1]){print P[1];exit}
    if(e>=E[n]){print P[n];exit}
    for(i=1;i<n;i++) if(e>=E[i]&&e<=E[i+1]){
      f=(e-E[i])/(E[i+1]-E[i]); print P[i]+(P[i+1]-P[i])*f; exit }
  }'
}

aplica_brilho() {
  local pct val
  pct=$(pct_por_elev "$(elevacao_sol)")
  val=$(awk -v p="$pct" -v m="$MAX" 'BEGIN{v=int(m*p/100+0.5); if(v<1)v=1; if(v>m)v=m; print v}')
  if [ "$val" != "$(cat $BRIGHT)" ]; then echo "$val" > "$BRIGHT"; fi
}

while true; do
  idle=$(xprintidle 2>/dev/null) || { sleep 2; continue; }
  [ -f /dev/shm/wind_active ] && idle=0   # windscreen: tela de vento aberta, nao apaga
  [ $(( $(date +%s) - pos_ts )) -ge $POS_INTERVAL ] && atualiza_posicao
  atual=$(cat "$BL_POWER")
  if [ "$idle" -ge "$IDLE_MS" ]; then
    [ "$atual" != "1" ] && echo 1 > "$BL_POWER"
  else
    [ "$atual" != "0" ] && echo 0 > "$BL_POWER"
    aplica_brilho
  fi
  sleep "$POLL"
done

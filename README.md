# windscreen: a storm-ready wind display for Signal K

*[Versão em português](README.pt-BR.md)*

A full-screen wind display for a Raspberry Pi running **Signal K / OpenPlotter**, made for the moment you're at anchor, it's blowing hard, and you don't want to go outside to look at the instrument.

**It opens by itself on the small cockpit/nav screen when you switch the wind instrument on, keeps the screen awake while wind data is arriving, and closes when you switch it off.** It also keeps the gust history and records, so you can show your friends what the boat went through. 😄

Built aboard S/V *Sailing Utopia* (Skysail 39) with a NASA Clipper Tactical Wind, a Raspberry Pi 4 and the official 7" DSI display.

![Day](docs/img/screen-day.png)

| Night mode (automatic after sunset) | Hall of fame |
|---|---|
| ![Night](docs/img/screen-night.png) | ![Hall of fame](docs/img/hall-of-fame.png) |

![On board](docs/img/real-dsi-night.jpg)

<img src="docs/img/phone-portrait.png" width="260" alt="Phone, portrait">

> **Connecting a NASA Clipper wind instrument to Signal K?** Start with **[the NASA Clipper Tactical NMEA guide](docs/nasa-clipper-tactical-nmea.md)**. It covers exactly which interface worked (and which didn't) and why.

## Features

- **Huge live wind speed** (smoothed, 10 Hz input) with **Beaufort force** and name, plus a trend indicator (rising / steady / falling).
- **Apparent wind angle dial** with red/green close-hauled sectors, a port/starboard colored needle, and a band showing **how much the boat swung at anchor** in the last 10 minutes.
- **Gust (10 min)** computed the WMO way, as the highest 3-second average (not a single noisy sample). Also **10-min mean**, **2-min mean**, **session max** and the **all-time record** (today's max is in the API).
- **History chart**: 15 min / 1 h / 6 h / 24 h, mean line + gust band + session-max reference, with touch tooltips.
- **Mini sparklines** (15 min) for angle and mean wind.
- **"At anchor · apparent ≈ true" badge** when GPS SOG is ~0. Without a heading sensor this is the honest label.
- **Hall of fame**: the all-time gust record (date, time, position, Beaufort, instantaneous peak) and the **30 windiest days**.
- **"NEW RECORD" banner** (with a trophy) when a storm beats the record ([screenshot](docs/img/new-record.png)).
- **Red night mode**, switched automatically by **sun elevation** computed from the boat's GPS position (or forced day/night). Without GPS it uses a fixed fallback position (40.7° N, 8.5° E, Sardinia), set in `static/index.html`.
- **Instrument-aware kiosk**: data starts → Chromium opens full-screen on the chosen monitor (found via `xrandr`) and X is kept awake; data stops for ~30 s → browser closes and normal screen blanking resumes. The **×** button (only on the kiosk itself) closes it until the instruments are switched off and on again.
- **"No signal" and "no connection" overlays**: when the instrument stops sending, or when the page loses `windscreen.py`, the screen says so instead of freezing on the last value.
- Also served on the LAN: open `http://<pi>:8099/` on a phone or tablet. **One responsive layout**: the same page adapts to the DSI, a TV, tablets and phones, landscape or portrait (portrait stacks the blocks full width).
- **Storage**: 5-second buckets in SQLite (1 year by default) plus a **permanent per-day summary**, so the records are never lost. Buckets are written once a minute in a single transaction (and on shutdown), to spare the SD card.
- **No dependencies**: Python 3.7+ standard library only, and a single self-contained HTML file. Works offline at sea.

UI language: **Portuguese (pt-BR)** for now. PRs for i18n are welcome.

## Hardware

What we run (anything that gets `environment.wind.*` into Signal K should work):

| Part | Ours |
|---|---|
| Wind sensor | NASA Marine Clipper Tactical Wind (TWS-1, 3-wire) |
| NMEA interface | **Waveshare USB TO RS485/422 Isolated Converter, SKU 23949**. See the [guide](docs/nasa-clipper-tactical-nmea.md) |
| Computer | Raspberry Pi 4 Model B, OpenPlotter (Raspberry Pi OS, X11/LXDE) |
| Server | Signal K server |
| Screen | Official Raspberry Pi 7" DSI touch display (800×480), alongside a Cello C2224WS-TRAV 12 V TV on HDMI (1920×1080) |
| GPS (optional) | Anything feeding `navigation.position` / `speedOverGround`. Ours: McMurdo Smartfind M10 AIS, into Signal K through the GeDaD MCS v1.5 HAT; the same M10 also feeds the NASA display (via a MiniPlex-41BT) for true wind. See [the guide, section 5](docs/nasa-clipper-tactical-nmea.md#5-gps-true-wind-on-the-display-position-for-windscreen) |

## How it works

![System](docs/img/system.svg)

```
NASA TWS-1 ──NMEA 0183──▶ Waveshare (isolated) ──USB──▶ Signal K ◀── MCS (ttySC3) ◀── M10 GPS (optional)
                                                          │ websocket (environment.wind.*, navigation.*)
                                                          ▼
                                                    windscreen.py ── SQLite (history, records)
                                                     │        │
                         HTTP + Server-Sent Events ◀─┘        └─▶ Chromium kiosk on the DSI
                         (page on :8099)                         + /dev/shm/wind_active flag
```

`windscreen.py` runs as a systemd service. It subscribes to Signal K over WebSocket, computes the statistics, stores history and serves the page. When wind data has been streaming for ~2 s, it creates `/dev/shm/wind_active`, wakes X (`xset s reset`, `xset dpms force on`, repeated every 10 s) and starts Chromium in kiosk mode on the configured monitor. About 30 s after the data stops, it closes the browser and removes the flag.

With two screens, turning the HDMI TV on/off shifts the layout: windscreen notices it (every 3 s), reopens the kiosk on the right monitor and re-pins the touchscreen to it. A hotplug can also make Chromium move the window to the main screen without the DSI changing position, so the kiosk page reports where it really is every 2 s; if it's off the DSI for 3 s, windscreen reopens it there.

A stale value re-sent by Signal K on reconnect will **not** open the screen. It needs a real stream (≥3 samples in 5 s, with fresh timestamps; works even with a 1 Hz instrument).

## Install

On the Pi, as the desktop user (e.g. `pi`):

```bash
git clone https://github.com/modafocabr/windscreen.git ~/windscreen-src
cd ~/windscreen-src
bash install.sh
```

Keep the clone separate from `~/windscreen`, which is where the installer puts the app and your data.

The installer:
- copies the app to `~/windscreen`,
- creates and starts `windscreen.service`,
- creates `~/windscreen/windscreen.env` from the example,
- if you use the optional backlight script `~/screen-idle.sh` ([tools/screen-idle.sh](tools/screen-idle.sh)), patches it so the backlight never goes off while the wind screen is open (a backup is kept). The installer doesn't install that script for you: copy it to `~/screen-idle.sh` and follow the notes at its top (autostart, `xprintidle`, backlight path).

The installer honours two optional variables: `WS_DEST` (install folder, default `~/windscreen`) and `WS_IDLE_SCRIPT` (backlight script to patch, default `~/screen-idle.sh`). The copy in `tools/` already has the windscreen line, so it is left as is.

Logs: `journalctl -u windscreen -f` · Uninstall: `bash uninstall.sh` (keeps your history).

### Update

```bash
cd ~/windscreen-src && git pull && bash install.sh
```

Your history and `windscreen.env` are kept. What changed in each version is in [CHANGELOG.md](CHANGELOG.md).

### Requirements

- Signal K receiving wind as `environment.wind.speedApparent` / `angleApparent`. With Signal K security on, either "Allow Readonly Access" is on or windscreen needs a token (see below).
- An **X11** desktop. Wayland (the Raspberry Pi OS Bookworm default) isn't supported, because the kiosk relies on `xrandr`, `xset` and `xinput`. Switch with `sudo raspi-config` → Advanced Options → Wayland → X11.
- Python 3.7+, `chromium-browser` (or `chromium`), `xset` and `xrandr` (x11-xserver-utils), and `xinput` for the touch mapping. The installer warns about anything missing.

### Signal K with security on

If "Allow Readonly Access" is off in Signal K (Security → Settings), the server accepts the connection but sends nothing without a login. windscreen notices it, logs a warning and the page shows **"O SIGNAL K PEDE LOGIN"**. Give it a read-only token:

1. In the Signal K admin, **Security → Users → Add**: User ID `windscreen`, any password (it isn't used), Permissions **Read Only**, then **Apply**.
2. On the Pi, generate a token for that user and save it where windscreen looks for it:
   ```bash
   (umask 077; "$(npm root -g)/signalk-server/bin/signalk-generate-token" -u windscreen -e 10y -s ~/.signalk/security.json > ~/windscreen/sk-token)
   chmod 600 ~/windscreen/sk-token
   sudo systemctl restart windscreen
   ```
   `-e 10y` is the token's lifetime. If `npm root -g` points somewhere without signalk-server, look for `signalk-generate-token` with `which signalk-generate-token`.
3. The log should say `conectado ao SignalK ... com token`.

The token only has the permissions of the `windscreen` user, so it can read but never change anything. It stops working if the user is deleted or the server's secret key changes; then the page says the token was refused and you generate a new one. The `sk-token` file is kept by the installer and the uninstaller.

### Configuration

Edit `~/windscreen/windscreen.env`, then `sudo systemctl restart windscreen`:

| Variable | Default | |
|---|---|---|
| `WS_MONITOR` | `DSI` | monitor to open on (matched in `xrandr --listmonitors`) |
| `WS_GEOMETRY` | *(auto)* | force `x,y,w,h` |
| `WS_TOUCH` | `ft5x06` | touchscreen pinned to that monitor (re-applied on layout changes); empty = leave touch alone |
| `WS_NO_DPMS` | `1` | turn off X screensaver/DPMS so X never blanks the panel; blanking is left to the backlight |
| `WS_KIOSK` | `1` | `0` = don't open a browser, only serve the page |
| `WS_HTTP_BIND` / `WS_HTTP_PORT` | `0.0.0.0` / `8099` | page and API; `127.0.0.1` = only the Pi (for example behind Caddy on the Pi) |
| `WS_ALLOWED_HOSTS` | `openplotter,openplotter.local` | names accepted in the `Host` header (IPs and `localhost` always are); add your own domain here. Protects against DNS rebinding |
| `WS_ALLOWED_NETS` | private LANs, Tailscale `100.64.0.0/10`, loopback | who may open the page; behind Caddy on the Pi, checked on the last `X-Forwarded-For` address. `127.0.0.0/8,::1/128,100.64.0.0/10,fd7a:115c:a1e0::/48` = only the Pi and Tailscale |
| `WS_MAX_CONNS` | `64` | simultaneous connections from outside the Pi |
| `WS_MAX_STREAMS` | `16` | pages open live at the same time (Server-Sent Events), proxy included |
| `SK_HOST` / `SK_PORT` | `127.0.0.1` / `3000` | Signal K server |
| `WS_SK_TOKEN_FILE` | `~/windscreen/sk-token` | file with the Signal K token (see above) |
| `WS_SK_TOKEN` | *(empty)* | the token itself; takes priority over the file |
| `WS_RETENTION_DAYS` | `365` | detailed history; the daily summary is kept forever |
| `WS_CLOCK_READY_FILE` | *(empty)* | history is only written after this file exists (for example created by your own GPS clock script); empty = wait until the kernel reports the clock as synchronised (see "Clock and power cuts") |
| `WS_CLOCK_WAIT` | `1` | `0` = write history right away without checking the clock (for example a Pi with a battery RTC and no NTP) |
| `WS_FLAG` | `/dev/shm/wind_active` | flag file for your own scripts (the `screen-idle.sh` line expects the default path) |
| `WS_DB` | `~/windscreen/wind.db` | SQLite database |
| `WS_DISPLAY` / `WS_XAUTHORITY` | `:0` / `~/.Xauthority` | X display used for the kiosk and the X tools |
| `WS_PROFILE` | `~/.windscreen-chromium` | Chromium profile used by the kiosk |
| `WS_ANCHOR_FLAG` | `/dev/shm/anchor_screen` | anchorscreen's flag (see below); empty = ignore it |

### Sharing the DSI with anchorscreen

[anchorscreen](https://github.com/modafocabr/anchorscreen) (anchor alarm) can share the DSI. While its window is
open on the DSI (anchor down) it keeps `/dev/shm/anchor_screen`, renewed every 10 s; while that flag is fresh (under
60 s old) windscreen doesn't open its own window, and anchorscreen shows wind and anchor side by side in its window, using
this page's compact layout (`?layout=half`, 400x480: live wind on top, gust and maximums below). Everything else
is unchanged: windscreen still detects the instruments, keeps the history and the `/dev/shm/wind_active` flag.
Without anchorscreen installed nothing changes.

## API

| Endpoint | |
|---|---|
| `GET /api/state` | current values, gust/mean, session, today, record, swing, position |
| `GET /api/history?range=15m\|1h\|6h\|24h` | downsampled series (mean, gust, angle) |
| `GET /api/top` | record + 30 windiest days |
| `GET /api/stream` | Server-Sent Events: `live` (~5 Hz) and `state` (1 Hz); `bye` just before the server closes a stream on purpose (every 10 min, not for the Pi's own screen), so the page reopens at once |
| `POST /api/dismiss` | close the kiosk until the next instrument cycle; only from the Pi itself, with the header `X-Windscreen: 1` |
| `POST /api/where` | used by the kiosk page (`?kiosk=1`) to report its window position; localhost only |

Add `?theme=day|night` to force the theme, `?layout=half` for the compact half-screen layout and `?testebanner` to
preview the record banner.

## Testing without a boat

```bash
python3 tools/sim_signalk.py 3000 &                         # fake Signal K with gusty wind
WS_KIOSK=0 WS_TOUCH= WS_NO_DPMS=0 WS_DB=/tmp/wind.db WS_FLAG=/tmp/wind_active python3 windscreen.py
# open http://localhost:8099/
```

`SIM_ANGLE=180 python3 tools/sim_signalk.py 3000` centres the simulated wind astern (default 20°), handy to test the ±180° wrap.

## Notes

- **Apparent** wind. With no heading sensor, true wind direction isn't available. At anchor, apparent ≈ true.
- Gust = max of 3-s averages over 10 min (WMO convention); "peak" = highest single sample.
- **Official 7" DSI and X blanking:** on our Pi, X's screensaver/DPMS (600 s) blanked the picture even with the backlight on, and the touch stopped responding with `edt_ft5x06 ... error: -121` in `dmesg`. Our guess is that the touch controller loses power when DRM powers the panel down. That's why windscreen turns X DPMS off by default (`WS_NO_DPMS=1`) and leaves blanking to the backlight. (Our own touch panel later turned out to be faulty as well, so we run it with the `edt_ft5x06` module blacklisted and use a mouse.)
- **Own domain with HTTPS:** windscreen can sit behind Caddy (for example `https://wind.example.com/` over Tailscale), next to anchorscreen; the steps are in anchorscreen's README, ["Your own domain with HTTPS"](https://github.com/modafocabr/anchorscreen#your-own-domain-with-https-optional). Behind the proxy every request comes from 127.0.0.1, so a request with a proxy header (`X-Forwarded-For`, `Forwarded`, `X-Real-IP`) is never treated as the kiosk, and the network check uses the last `X-Forwarded-For` address. Add the domain to `WS_ALLOWED_HOSTS` in `~/windscreen/windscreen.env` (`WS_ALLOWED_HOSTS=openplotter,openplotter.local,wind.example.com`), or the page answers 421.
- **Clock and power cuts:** the Raspberry Pi has no battery clock (the Pi 5 can take one). After a power cut it starts with the last time saved by `fake-hwclock` (up to an hour behind) until chrony (internet) or a GPS time source corrects it, which can take from seconds to many minutes at sea. Samples written with that clock would land on old times. So windscreen only writes history once the clock can be trusted: with `WS_CLOCK_READY_FILE` set, when that file exists; otherwise when the kernel reports it as synchronised (read with `adjtimex`, with the same rule as `System clock synchronized: yes` in `timedatectl`: maximum error under 16 s; outside Linux, or if `adjtimex` fails, it doesn't wait). Only NTP-style sources (chrony, ntpd, systemd-timesyncd) tell the kernel: a clock set with `date`, or by Signal K's `set-system-time` plugin, never counts as synchronised, so with those use `WS_CLOCK_READY_FILE` (your own signal) or `WS_CLOCK_WAIT=0`. Until then the screen works as usual and the 5-second blocks wait in memory (up to 6 hours); when the clock becomes trusted they are written, and if it stepped meanwhile their times are corrected by the monotonic clock (`CLOCK_BOOTTIME`, which also counts suspend). The record is kept in memory the same way. As further safety nets: two blocks with the same time are merged, never replaced; a sample more than 60 s older than the newest stored one is refused (logged at most every 10 minutes); with a trusted clock, samples stored more than 5 minutes in the future (written once with a clock running ahead) are moved out of the history to the `samples_future` table (checked at every write, so also when the clock ran ahead and came back while windscreen was running), with their future days to `days_future`, so they neither block new samples nor collide with them later; and old history is only pruned with a trusted clock and a sample from the last day, at most 2 days per daily run (a clock a year ahead would otherwise delete everything).
- Records are only as good as your sensor and its mounting. 😉

## References

- Gust definition: WMO, "maximum value, over the observing cycle, of the 3-second running average wind speed" ([WMO OSCAR, wind gust](https://space.oscar.wmo.int/variables/view/wind_gust); see also the [WMO Guide to Instruments and Methods of Observation, WMO-No. 8](https://community.wmo.int/node/37733)).
- Sun elevation for the automatic night mode: [NOAA GML, General Solar Position Calculations](https://gml.noaa.gov/grad/solcalc/solareqns.PDF) (low-accuracy equations, plenty for day/night).
- Beaufort force limits in knots: [Met Office, Beaufort wind force scale](https://metoffice.gov.uk/guide/weather/marine/beaufort-scale).
- Signal K paths used (`environment.wind.*`, `navigation.position`, `navigation.speedOverGround`): [Signal K specification](https://signalk.org/specification/latest/).
- Everything about the NASA wiring and the interfaces we tried: [NASA Clipper Tactical NMEA guide](docs/nasa-clipper-tactical-nmea.md#7-references), with its own references.

## License

MIT, © Matheus Rocha, S/V *Sailing Utopia*.

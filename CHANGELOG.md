# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.4.2] - 2026-12-24

### Fixed
- The screen showed "SEM CONEXÃO" for about 5 seconds every 10 minutes, on the Pi's own screen and on phones. Every
  live stream is closed on purpose every 10 minutes (so a suspended phone tab doesn't hold a slot for ever), but
  the server sent `Connection: keep-alive`, which makes Python's `http.server` keep the socket open waiting for
  another request (up to 30 s): the stream stopped without ending, so the browser never reconnected, and only the
  page's own watchdog reopened it after 10 s without data. Seen on the Pi (the kiosk stream stopped and the next
  one opened 9 to 10 s later, twice in a row) and with a probe (30 s of silence). The stream now says
  `Connection: close` and the socket closes as soon as it ends; the "too many open pages" 503 says it too.
- Before closing a stream on purpose the server sends a `bye` event and the page opens the next one at once, so
  the change every 10 minutes is no longer visible. On an error the page reopens the stream itself after 2 s,
  doubling the wait up to 15 s while the errors go on (server down, 503, Caddy's 502), instead of relying on the browser.
- A step of the clock (chrony corrects the Pi in steps after a power cut) no longer causes trouble on the screen:
  the server's 1-second rhythm, the page's "SEM CONEXÃO" watchdog, its reload backoff and the chart refresh use a
  monotonic clock. Before, a step back froze the chart until the clock caught up and could pause the live stream
  until the watchdog reopened it, and a step forward showed "SEM CONEXÃO" and could reload the kiosk page.
- A phone coming back from sleep checks how long it went without data and reopens the stream and the chart at
  once when it was more than 5 s.

## [1.4.1] - 2026-12-23

### Fixed
- After a power cut the history could get wind with the wrong time and lose real samples: the Pi has no battery
  clock, so it starts with the last time saved by `fake-hwclock` until chrony or a GPS time source corrects it, and
  the first samples landed on old times, replacing (`INSERT OR REPLACE`) samples recorded up to an hour before the
  cut. windscreen now writes history only once the clock can be trusted: when the file in `WS_CLOCK_READY_FILE`
  exists, or, without it, when the kernel reports the clock as synchronised (`adjtimex` with the rule of
  `timedatectl`: maximum error under 16 s; outside Linux, or if `adjtimex` fails, it doesn't wait). A clock set
  with `date` or Signal K's `set-system-time` never counts as synchronised: use `WS_CLOCK_READY_FILE` or
  `WS_CLOCK_WAIT=0` (which turns the check off). Meanwhile the screen works as usual, the 5-second blocks wait in
  memory (up to 6 hours) and the chart shows them; when the clock becomes trusted they are written, with their times
  corrected by the monotonic clock (`CLOCK_BOOTTIME` on Linux, which also counts suspend) if it stepped meanwhile.
  A block still open when the clock steps is corrected the same way, and the clock offset is read together with the
  sample, before waiting for any lock. The record waits in memory too, and its time follows the step.
- A stored sample is never replaced any more: two blocks with the same time (a service restart inside the same 5 s,
  or the two pieces of a block cut by a clock step) are merged (counts added, weighted mean, highest gust) and the
  daily summary still counts one block. A sample more than 60 s older than the newest stored one is refused, logged
  at most every 10 minutes.
- Samples stored in the future (written once with a clock running ahead) could block the history until that time
  came, and collide with the real samples then. With a trusted clock (ready file or kernel), samples more than
  5 minutes ahead are moved to a `samples_future` table (and their future days to `days_future`; today's summary is
  recounted without them). This is checked at every write with a primary-key lookup, so it also catches a clock
  that ran ahead and came back while windscreen was running, and a second move never overwrites what was already
  kept there. New samples more than 5 minutes ahead are refused, and the newest sample used as reference ignores
  them. With `WS_CLOCK_WAIT=0` the newest stored sample is still the reference.
- Pruning the detailed history needs a trusted clock and a sample from the last day, deletes at most 2 days from the
  oldest sample per run, and is scheduled on the monotonic clock: a clock running far ahead could otherwise delete
  the whole history (the samples it writes would satisfy the "recent sample" check by themselves).
- A test of the kiosk stream could fail at random (it read the event before the server had marked the stream).

## [1.4.0] - 2026-12-23

Performance on the Raspberry Pi 4 with OpenPlotter v4 (Debian 12 Bookworm, newer Chromium).

### Fixed
- The kiosk could stay for hours on "SEM CONEXÃO · o windscreen não está respondendo" with the server working: the
  live stream (`EventSource`) stopped without ever reaching the closed state, so the page never reconnected. The page
  now replaces the stream whenever 10 s pass without data, whatever its state (waiting 10 s, then up to 30 s between
  tries); the kiosk window also reloads itself after 1 minute without data if the server answers (then after 2, 4, 8
  and at most every 15 minutes while it keeps failing; the count lives in `sessionStorage` and is reset by the first
  data); and `windscreen.py` reopens Chromium if the kiosk page receives nothing for 2 minutes (at most 3 times in 30
  minutes; measured on the monotonic clock, because the Pi has no RTC and chrony steps the wall clock at boot). Every
  request of the page now has a time limit, so a request that never gets an answer cannot hold one of the browser's
  connections.

### Changed
- The page no longer runs a 60 fps loop with the screen still (the kiosk's Chromium used about 45% of a core). The
  needle is animated at up to 30 fps only while it moves to a new angle (it stops 0.2° from it, under half a pixel);
  the big number, which shows one decimal and was already changed every 220 ms, is stepped every 220 ms; the loop
  stops when both get there (an error inside a frame cannot leave it marked as running and freeze the needle). Text,
  Beaufort bar and tiles are only touched when their value changes; theme colours are read once per theme; the chart
  is redrawn when its data changes (the "now" dot every 5 s, it was every 1 s); the status dot pulses with
  `transform`/`opacity` instead of `box-shadow`, and on the Pi's own screen (the kiosk window and the half-screen
  layout shown by anchorscreen) it doesn't pulse at all, as in the night theme: even a compositor-only animation kept
  Chromium and Xorg drawing 60 frames a second, about a quarter of a core on the Pi 4.
- History: the 15-minute history is fetched once and shared by the chart and the two sparklines (it was fetched up to
  3 times every 10 s). Each chart range refreshes at a pace matching its bucket size (15 min: 5 s, 1 h: 10 s,
  6 h: 30 s, 24 h: 60 s).
- `xrandr --current --listmonitors` instead of `xrandr --listmonitors` (without `--current` Xorg probes every output
  on each call), with one cached result shared by the layout, window and touch checks; a full probe still runs once a
  minute. With `WS_TOUCH` empty the touch check doesn't run at all.
- The 5-second buckets are kept in memory and written to SQLite once a minute in a single transaction, outside the
  wind lock (the reading of the wind never waits for the SD card), and on shutdown (`SIGTERM` from systemd). The
  chart, the day maximum and the hall of fame include the samples not yet written. On shutdown the samples are written
  first, each shutdown step on its own, so a failure closing Chromium cannot cost the last minute. After 3 failed
  batch writes in a row the samples are written one by one: a row that always fails is dropped (logged) instead of
  blocking the others; if every row fails it is the disk, and nothing is dropped.
- Chromium flags: `--disable-component-update` and `--disable-background-networking` (the kiosk profile had downloaded
  140 MB of components over the boat's 4G); removed the obsolete `--disable-infobars` and `--disable-translate`
  (translation stays off through `--disable-features=Translate,TranslateUI`).

### Added
- `WS_HTTP_BIND` (default `0.0.0.0`, as before): `127.0.0.1` serves only the Pi itself, for example behind Caddy.

## [1.3.0] - 2026-12-18

### Added
- Network rules like anchorscreen's: `Host` header check (`WS_ALLOWED_HOSTS`, against DNS rebinding) and allowed
  networks (`WS_ALLOWED_NETS`, checked on the last `X-Forwarded-For` address behind a proxy on the Pi). Behind
  Caddy with your own domain, add the domain to `WS_ALLOWED_HOSTS`.
- Limits: socket timeout of 30 s per connection, `WS_MAX_CONNS` (64) connections from outside the Pi and
  `WS_MAX_STREAMS` (16) live pages; the Pi's own screen is never refused, and each live stream ends after 10 min
  (the browser reconnects at once), so a suspended phone tab does not hold a slot.
- Tests for the HTTP layer (`tests/`).

### Security
- `install.sh` makes `windscreen.env` and `sk-token` readable only by their user (the env may hold `WS_SK_TOKEN`).
- Removed `Access-Control-Allow-Origin: *`: any website open on a phone in the same network or tailnet could read
  the boat's position and the daily record positions. The page is same-origin and never needed it.
- `POST /api/dismiss` only from the Pi itself and with the header `X-Windscreen: 1`; before, any website could close
  the wind screen with a plain form post.

### Fixed
- Installing or uninstalling could leave the backlight script stopped (`pkill` without `-u` matched any process
  naming the script, and the new copy started while the old one still held its lock). The script is now patched in
  a copy, checked with `bash -n` before replacing, and restarted after the lock is free.
- The page now reconnects when the live stream closes after an HTTP error, instead of staying on "SEM CONEXÃO".

## [1.2.1] - 2026-12-18

### Fixed
- Behind a reverse proxy on the Pi (for example Caddy serving your own domain) every request comes from 127.0.0.1,
  so `POST /api/where`, meant only for the kiosk window, was open to anyone reaching the proxy. Requests carrying a
  proxy header (`X-Forwarded-For`, `Forwarded`, `X-Real-IP`) are no longer treated as the kiosk.

## [1.2.0] - 2026-12-17

### Added
- Compact half-screen layout, `?layout=half` (400x480): live wind and angle on top, gust, mean, session maximum and
  record below.
- Sharing the DSI with anchorscreen: while `/dev/shm/anchor_screen` is fresh (`WS_ANCHOR_FLAG`, kept by
  anchorscreen while its window is on the DSI, renewed every 10 s, ignored after 60 s) windscreen doesn't open its
  own window; anchorscreen shows wind and
  anchor side by side. Nothing changes without anchorscreen.

### Fixed
- Browsers closing their connection no longer print tracebacks to the journal.

## [1.1.0] - 2026-12-13

### Added
- Signal K token support, for servers with security on and "Allow Readonly Access" off. In that
  case Signal K accepts the WebSocket but sends no data, so the wind screen silently never opened.
  windscreen now sends `Authorization: Bearer <token>` from `~/windscreen/sk-token` (or
  `WS_SK_TOKEN` / `WS_SK_TOKEN_FILE`), checks the REST API to tell when a login is required, logs a
  clear warning, and the page shows "O SIGNAL K PEDE LOGIN" (missing or refused token). README:
  new "Signal K with security on" section with the read-only user and `signalk-generate-token` steps.

## [1.0.2] - 2026-12-10

### Fixed
- "Giro 10 min" sparkline went haywire with the wind from astern: angles come as -180..180, so a
  wind around 180° flipped between +179 and -179 and the line jumped from top to bottom. The series
  is now unwrapped (each point follows the previous one by the shortest way) before it is drawn.
  The swing value itself was already right.

### Added
- `SIM_ANGLE` in `tools/sim_signalk.py` to centre the simulated wind anywhere (e.g. 180 for astern).

### Changed
- Docs review (EN and PT kept in sync):
  - READMEs: the kiosk's × button, the "no signal" / "no connection" overlays, `POST /api/where`,
    the installer's `WS_DEST` / `WS_IDLE_SCRIPT` variables, and a note that the `screen-idle.sh`
    line expects the default `WS_FLAG` path. The Portuguese README gained the UI-language note and
    the "honest label" remark it was missing.
  - NASA guide: the MiniPlex Out2 note now explains that B is also used by the VHF and why the NASA
    0 V is on B rather than Com; the Waveshare termination note cites the wiki's own contradiction
    and drops a jumper colour we hadn't verified; clearer wording on why a second HAT wasn't an option.

## [1.0.1] - 2026-12-05

### Fixed
- Kiosk window stuck on the TV after the TV is turned on. The HDMI hotplug makes the DSI blink and
  Chromium moves the window to the main screen while the DSI keeps its position, so the xrandr
  check never noticed. The kiosk page (`?kiosk=1`) now reports its real position and screen size to
  `POST /api/where` every 2 s (localhost only); if the window stays off the DSI for 3 s, windscreen
  reopens it there (at most 3 times in 10 min).

### Added
- Version number, logged at startup.
- CHANGELOG, pull request template, and an "Update" section in the READMEs.

### Changed
- READMEs now clone into `~/windscreen-src`, separate from the installed app in `~/windscreen`.

## [1.0.0] - 2026-12-01

First public release.

### Added
- Live wind screen for Signal K: apparent wind dial, speed, Beaufort, WMO 3-second gusts, 10-min
  and 2-min means, wind swing, history chart (15 min to 24 h), session max and all-time record.
- Permanent daily maxima and a top-30 hall of fame, kept in SQLite.
- Kiosk that opens on the 7" DSI when wind data starts, keeps the screen awake, and closes when the
  instruments are switched off; reopens on the right monitor when the screen layout changes.
- One responsive layout for the DSI, TVs, tablets and phones, landscape or portrait.
- Automatic red night mode from sun elevation (GPS position, with a fixed fallback).
- Installer and uninstaller, systemd service, env-file configuration.
- Guide to getting NASA Clipper Tactical (TWS-1) wind NMEA 0183 into Signal K, in English and
  Portuguese, with wiring diagrams and references.

[Unreleased]: https://github.com/modafocabr/windscreen/compare/v1.4.2...HEAD
[1.4.2]: https://github.com/modafocabr/windscreen/compare/v1.4.1...v1.4.2
[1.4.1]: https://github.com/modafocabr/windscreen/compare/v1.4.0...v1.4.1
[1.4.0]: https://github.com/modafocabr/windscreen/compare/v1.3.0...v1.4.0
[1.3.0]: https://github.com/modafocabr/windscreen/compare/v1.2.1...v1.3.0
[1.2.1]: https://github.com/modafocabr/windscreen/compare/v1.2.0...v1.2.1
[1.2.0]: https://github.com/modafocabr/windscreen/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/modafocabr/windscreen/compare/v1.0.2...v1.1.0
[1.0.2]: https://github.com/modafocabr/windscreen/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/modafocabr/windscreen/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/modafocabr/windscreen/releases/tag/v1.0.0

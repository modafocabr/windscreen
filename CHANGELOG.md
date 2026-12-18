# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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

[Unreleased]: https://github.com/modafocabr/windscreen/compare/v1.2.1...HEAD
[1.2.1]: https://github.com/modafocabr/windscreen/compare/v1.2.0...v1.2.1
[1.2.0]: https://github.com/modafocabr/windscreen/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/modafocabr/windscreen/compare/v1.0.2...v1.1.0
[1.0.2]: https://github.com/modafocabr/windscreen/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/modafocabr/windscreen/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/modafocabr/windscreen/releases/tag/v1.0.0

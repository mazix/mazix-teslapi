# Changelog

All notable changes to this project, newest first. Each entry references
the commit hash so you can `git show <hash>` for the actual diff. Items
marked **live-only** were applied to the running Pi but not committed to
the repo (yet) — they're either user-specific (Turkish keyboard layout)
or out-of-scope tweaks (mate-polkit duplicate suppression).

## 2026-11-29 — YouTube in the car's browser (v0.7)

YouTube used to mean opening the Desktop tile and a browser inside KasmVNC
(re-encoded, capped at the VNC video size). The new YouTube tile plays it
the way CarPlay and HDMI already work: the Pi fetches YouTube's own H.264
and the car decodes it.

### Added
- **`mazix-youtube`** (module 18, user service on `127.0.0.1:8094`,
  gateway path `/mx/svc/youtube/`):
  - search (`/search?q=`, a pasted YouTube link or id works too) and a
    history of the last 40 videos with their position (`/history`,
    `~/.local/state/mazix/youtube-history.json`) — reopening a video resumes
    where it was left;
  - yt-dlp in its own venv (`~/.local/lib/mazix/youtube/venv`) with Deno
    for YouTube's JavaScript challenges; H.264 formats only, up to
    `YOUTUBE_MAX_H` (720 by default); waits for the stream URLs'
    `available_at` time (YouTube answers 403 before it);
  - ffmpeg: video `-c:v copy` into MPEG-TS (the service reads each access
    unit with its PTS/DTS), audio decoded to 48 kHz PCM; reconnects on
    network errors, re-resolves and carries on if a URL expires;
  - flow control from the page's clock: media goes out at most 1.5 s ahead
    of what the car is playing, ffmpeg at most 30 s ahead (then its pipes
    block and the download pauses).
- **YouTube page** (`web/youtube/`): search, recently watched (with a
  progress bar), results; full-screen player with play/pause, ±10 s and a
  seek bar. The sound is the clock (Web Audio, unlocked by the tap that
  starts the video); frames are decoded with WebCodecs just ahead of it and
  painted on a canvas when their time comes, so seeking keeps lip-sync and
  a network stall pauses picture and sound together. Every message carries
  a generation number, so nothing from before a seek is ever shown.
- **Signing in** (person button on the YouTube page): sign in to YouTube
  once in the Pi's own Chromium (Desktop tile), close the tab, then *Link
  account*. The service picks the Chromium profile that has a YouTube login
  and checks it against the subscriptions feed. Cookies are never copied:
  every yt-dlp call reads them from that profile as they are right now, so
  the browser rotating them doesn't break the link
  (`~/.config/mazix/youtube-account.json` only names the profile).
  Signed in, the page gets chips for *Home*, *Subscriptions*, *Watch
  later*, *Liked*, *History* and *On this Pi*, age-restricted videos play,
  and played videos are marked watched on YouTube. Link/unlink are POSTs
  that need an `X-Mazix` header (as on the Settings page). Known yt-dlp
  errors (sign-in needed, bot check, age check, unavailable) are shown as
  plain English / Turkish messages.
- **`mazix-youtube-update.timer`**: upgrades yt-dlp + Deno every 6 hours and
  restarts the service only when it runs an older yt-dlp and nothing plays.
- Launcher tile *YouTube* (order 30, badge: Ready / Playing · title).
- Tests: `services/youtube/test_mazix_youtube.py` (TS demuxer, wire format,
  and an end-to-end play / seek / stop over the WebSocket with a local
  fragmented MP4, `YOUTUBE_FAKE_MEDIA`).

### Upgrading an existing Pi
```bash
git pull
./install.sh 15-gateway 18-youtube    # 15 adds the /mx/svc/youtube/ route
```

## 2026-11-29 — Launcher: white Model Y hero, three.js glitch, flat logo (v0.6)

The launcher's grid of big cards on a blue-grey gradient becomes a black,
Tesla-style home screen: a white Model Y as the centrepiece, the apps as a
dock standing on its floor, and every few seconds a short digital glitch
drawn with three.js. Everything is served by the Pi itself, so it works on
a hotspot without internet.

### Added
- **Hero** (`web/launcher/hero.js`, `hero-car.webp`): a white Model Y
  Performance (3/4 front view) cut out of its white studio background and
  set on a dark studio floor — soft light pool, contact shadow, a faint
  reflection, and the glass darkened so no studio white shows through the
  windows (paint, wheels and lights untouched). Lossless WebP, ~245 KB,
  pure black edges. Drawn by three.js (core only: one full-screen shader pass) at
  exactly the spot where the plain photo sits. Every 5–12 s a 120–600 ms
  burst of 1–3 stutters (slices sliding sideways, RGB split, blocky
  "datamosh" rectangles, scanlines and noise, a thin tear across the whole
  screen, 1–3 px frame jitter) that jumps at 12–24 Hz instead of animating
  smoothly; about one burst in six is a strong one. On load the car
  glitches in from black. The header logo glitches along with each burst
  (CSS, driven by a `mx-glitch` event). Timings and odds are constants at
  the top of `hero.js`.
  - Power: frames are rendered only during a burst. At rest the last clean
    frame stays on screen with no animation loop, and nothing runs while
    the page is hidden. `prefers-reduced-motion` gets the still photo and
    never loads three.js.
  - Progressive enhancement: the page starts as a plain `<img>`. Without
    three.js, WebGL2 or the photo, or after a lost GPU context, it is just
    a still photo; tiles, clock and badges never depend on the hero.
  - GPU check: before the canvas is ever shown, the clean frame is drawn
    off-screen and a few pixels are read back. If the GPU renders the photo
    black (it ran fine on SwiftShader and the Pi's V3D but showed no car on
    Apple devices in the first test), the plain photo stays.
  - Diagnostics: the page reports how the hero came up (WebGL or photo, GPU
    name, read-back luma, and 6 s later whether the car is visible) as a
    GET to `/mx/diag`, which nginx answers with 204. The car's browser has
    no devtools; `grep /mx/diag /var/log/nginx/access.log` shows what
    happened there.
  - Debug hooks: `?glitch=off`, `?glitch=0.8&seed=3` (one frozen glitch
    frame), `?hero=img` (still photo), `window.mxHero` (`burst(ms,
    strength)`, `boot()`, `stats.frames`).
- **three.js r187** vendored in `web/vendor/three/` (MIT, `LICENSE`
  included): `three.module.min.js` + `three.core.min.js`, the npm
  package's own builds minified with terser (upstream no longer ships
  minified files; the recipe and hashes are in `README.txt`). The launcher
  maps `three` to it with an import map — no CDN.
- **Inter** (SIL OFL, `web/vendor/inter/`, Latin + Latin Extended for
  Turkish, 133 KB) for the launcher, so the thin clock looks the same in
  the car and on phones.
- **Flat logo** — the "blade X": a forward-leaning X whose white blade
  passes over the red one (`#ff2a3d`, also the launcher's `--brand` in
  `mx.css`) through a narrow cut. Solid colours only:
  `web/icons/mazix-logo.svg` (horizontal lockup, launcher header; the
  wordmark is Archivo Expanded, SIL OFL 1.1, outlined to paths, with a
  custom slanted X), `web/icons/mazix-glyph.svg` (the bare mark) and a new
  `web/icons/mazix.svg` (app icon / favicon).

### Changed
- **Launcher layout**: pure black page; logo top-left, a large thin clock
  and the date (English / Turkish) top-right; the photo fills the middle;
  the tiles are compact dark cards in a dock along the bottom, on the
  photo's floor — one row when they fit, balanced rows for more (8 → 4 + 4),
  2 columns on phones. Same tile registry, order, texts and 4-second status
  badges as before; badge polling now pauses while the page is hidden. The
  host name stays, in small print at the bottom.
- **Module 15** deploys every file of `web/launcher/` (not only
  `index.html` and `launcher.js`), the whole `web/vendor/` directory (like
  `common/`) and the new `mazix-logo` / `mazix-glyph` icons.
- **nginx** (`snippets/mazix-app.conf`): gzip for CSS, JavaScript, SVG and
  JSON under `/mx/` — three.js crosses the hotspot as ~230 KB instead of
  ~770 KB.

### Upgrading an existing Pi
```bash
git pull
./install.sh 15-gateway
```
Then reload the launcher in the car; no cache clearing needed (`/mx/` is
served with `Cache-Control: no-cache`).

## 2026-11-29 — Settings move into the launcher (v0.5)

The Tk "maziX TeslaPI Settings" window only existed on the Pi's own
desktop: changing anything from the car meant opening the Desktop tile and
poking a desktop app through VNC. Settings is now a launcher tile next to
CarPlay and HDMI, made for the car's touch screen, and the settings that
had no reason to exist are gone.

### Added
- **Settings page** (`https://DOMAIN/mx/settings/`, module 15), backed by
  `mazix-settings` (aiohttp user service on `127.0.0.1:8093`):
  - **Bluetooth & sound** — scan, one-tap *Pair & connect* (pair + trust +
    connect), disconnect, forget; *Make visible* for pairing from the car's
    side (whatever pairs during those 3 minutes is trusted automatically);
    every PipeWire sink as a sound output, and a *Play sound here* button on
    connected Bluetooth devices.
  - **Desktop** — KasmVNC ↔ accelerated through `tesla-display`, with the
    state of the services behind it. The backend is its own systemd unit, so
    the cgroup trap of 2026-05-13 can't happen (no `systemd-run --scope`).
  - **CarPlay & HDMI** — the `HDMI_*` / `CARPLAY_*` options as touch
    controls (HDMI sizes and frame rates come from the capture stick).
    Saving rewrites the service's env file *and* `config.env` (comments and
    quoting kept, so re-running a module doesn't undo it) and restarts it.
  - **System** — version, temperature, power supply (under-voltage /
    throttling from `vcgencmd get_throttled`), memory, storage, hotspot
    clients, upstream interface; *Restart Pi* / *Power off*.
  - Launcher badge: temperature; warns on under-voltage or ≥ 80 °C.
  - English / Turkish, phone-width layout for the hotspot's other devices.
- **Unlock with the desktop (KasmVNC) password**, checked against
  `~/.kasmpasswd` (users with write/owner rights). HttpOnly, SameSite=Strict
  cookie (Secure over https) for `SETTINGS_SESSION_DAYS` (30); changing the
  KasmVNC password signs every browser out. 5 failed attempts per client per
  5 minutes, every POST needs an `X-Mazix` header (no cross-site forms).
  `SETTINGS_AUTH=off` turns the lock off.
- `/etc/sudoers.d/mazix-settings` — `systemctl reboot` and
  `systemctl poweroff` only, checked with `visudo`.
- nginx: the `/mx/…` locations moved to `snippets/mazix-app.conf`, shared by
  the car's TLS server and a new loopback-only one on `127.0.0.1:8440` for the
  Pi's own screen. The desktop icon **maziX Settings** opens the page there.
- Tests: `services/settings/test_mazix_settings.py` (unittest; fake
  `bluetoothctl`, `pactl`, `systemctl`, `sudo`, `tesla-display`, … on PATH).

### Removed
- **Module 14** (`14-settings-gui.sh`) and the Tk window
  (`templates/teslapi-settings.*`). Module 15 deletes `~/teslapi-settings`
  and its desktop icon.
- The separate **boot default** control: switching the desktop already
  makes it the boot default (`tesla-display set-default` is still there).
- The **Trust** button (see *Pair & connect* / *Make visible*), the
  **Refresh** buttons (the page refreshes itself), the raw
  `tesla-display status` text box and the hard-coded "v1.0" About tab.

### Fixed
- *Set as Audio Out* picked the **first** `bluez_output` sink, not the
  selected device's. Sinks are now listed and matched to their device.
- `mazix-hdmi-stream` no longer writes a journal line for every launcher
  badge poll (every 4 s, all day, on an SD card).
- The Desktop tile no longer says "& settings"; it got a Turkish subtitle.

### Upgrading an existing Pi
```bash
git pull
# optional: copy SETTINGS_AUTH / SETTINGS_SESSION_DAYS from config.example.env
./install.sh 05-port-redirect 15-gateway 16-hdmi-stream
```
Then open the launcher → **Settings** and unlock it with the desktop
password. (`05` refreshes `mazix-443` for the Desktop tile text, `16` the
HDMI logging fix.)

## 2026-11-28 — Home launcher + media straight into the car's browser (v0.4)

Video used to reach the car only through KasmVNC: the Pi decoded the HDMI
stick's JPEGs / the CarPlay dongle's H.264 into the X session and KasmVNC
re-encoded the screen, capped at 854×480 in video mode. The new path sends
the already-compressed stream to the car untouched and lets the car's
browser decode it and draw it on a canvas.

### Added
- **Web gateway + home launcher** (module 15). nginx on `:8442` with the
  existing Let's Encrypt cert; `https://DOMAIN/` now opens a touch launcher
  (CarPlay, HDMI, Desktop tiles with live status badges). Everything that
  isn't the launcher or a media service is proxied to the active desktop
  backend, so KasmVNC / hwaccel work unchanged behind the Desktop tile.
  Tile registry = JSON files in `/usr/local/share/mazix/www/tiles/`.
- **`mazix-443`** — single owner of the `:443` nft redirect (module 05).
  Picks gateway `:8442` when nginx is healthy, otherwise the desktop
  backend directly; `tesla-display` and the boot applier delegate to it.
- **HDMI direct stream** (module 16, `mazix-hdmi-stream`). ffmpeg copies the
  stick's MJPEG (`-c:v copy`, `mjpeg2jpeg` for missing Huffman tables), the
  service fans the newest frame out over a WebSocket, the page draws it with
  `createImageBitmap` on a canvas. Native resolution, near-zero Pi CPU, slow
  clients skip frames instead of lagging. Audio: Bluetooth loopback
  (default) or PCM into the page.
- **CarPlay bridge** (module 17, `mazix-carplay-bridge`). node-carplay's
  Node driver owns the dongle; H.264 access units go to the car untouched
  (late joiners start on an IDR with cached SPS/PPS), the page decodes with
  WebCodecs and sends touches back. Audio from the dongle's PCM → PipeWire
  (Bluetooth) or the page. Demo mode (`CARPLAY_DEMO_FILE`) for testing the
  car side without a dongle.
- **Module 10 (optional)** `10-desktop-tweaks.sh` + `tools/capture-live-tweaks.sh`
  for the live-only tweaks listed below.
- Tests: `services/hdmi-stream/test_mazix_hdmi_stream.py` (unittest,
  includes an ffmpeg end-to-end run) and `services/carplay-bridge/test/`
  (`npm test`, includes a demo-mode end-to-end run).

### Changed
- KasmVNC video-mode cap is configurable (`KASMVNC_VIDEO_W/H/QUALITY`);
  `config.example.env` now suggests 1280×720 @ 5. Existing `config.env`
  files without the keys keep 854×480 @ 3.
- CarPlay kiosk (module 13) pauses the bridge while it runs — only one
  program can own the dongle.
- `templates/port-redirect.nft` removed; the rule is generated by `mazix-443`.
- README module table: `10-bt-gui.sh` (replaced by module 14 long ago)
  removed, modules 14–17 added.

### Upgrading an existing Pi
```bash
git pull
# copy the new KASMVNC_VIDEO_*, HDMI_* and CARPLAY_* keys from
# config.example.env into config.env, then:
./install.sh 05-port-redirect 11-hwaccel-display 15-gateway 16-hdmi-stream 17-carplay-bridge
./install.sh 13-carplay          # only if you use the on-Pi kiosk (bridge pause)
./install.sh 06-kasmvnc          # only if you changed KASMVNC_VIDEO_*
```

## 2026-05-13 — Switcher self-heals through KasmVNC's cgroup

### Fixed
- **Display Backend GUI half-applying switches** when invoked from inside
  KasmVNC's X session. Symptom: clicking `Apply: Hwaccel` would stop
  KasmVNC but never start x11vnc/websockify, leaving nothing serving
  `:443`; you had to drop to HDMI and trigger the switch again.
  Root cause traced via per-step rc logging at `/tmp/tesla-display.log`:
  every subprocess spawned by the Tk GUI inherits `kasmvnc.service`'s
  systemd cgroup. The switcher's first action is
  `systemctl disable --now kasmvnc.service`, so systemd SIGTERMs the
  entire cgroup — *including the switcher itself*. `start_new_session=True`
  doesn't help because it only changes POSIX session leadership, not
  cgroup membership.
  Two-layer fix: (1) wrap the GUI's subprocess in
  `systemd-run --user --scope --quiet --collect --` so the switcher
  lives in its own transient scope under `user@1000.service`, outside
  kasmvnc's cgroup; (2) inside the script, self-elevate at the top via
  the NOPASSWD rule, drop inner `sudo X` calls, and wrap each switch
  body in `set +e` with per-step `rc=$?` logging — so the *next* time
  something half-applies, the log will name the failing step. ([490bd91])

  Earlier `bb8c7f4` was a partial fix and was reverted (`99fbf15`)
  because it didn't account for the cgroup membership angle.

## 2026-05-12 — HDMI capture + CarPlay/AA kiosks land

### Added
- **HDMI capture viewer** (module 12). One-tap fullscreen of a USB HDMI
  capture stick (tested MS2109) via `mpv av://v4l2:/dev/video0`. Auto-
  detects the dongle's USB audio source by name and `pactl module-loopback`
  routes it to the active default sink — so a Xiaomi TV Stick plays to
  whatever the user has wired (BT-to-Tesla, BT speaker, local HDMI).
  Custom HDMI-plug SVG icon, semi-transparent Tk close-X overlay in the
  bottom-right that survives mpv's fullscreen window. ([8ffd5c4])
- **CarPlay / Android Auto kiosk** (module 13). Carlinkit CPC200-CCPA
  dongle. `node-CarPlay`'s `carplay-web-app` (React + Web Workers +
  WebUSB) runs as a Chromium kiosk on `localhost:5005`. No long-running
  Node bridge — the browser talks the Carlinkit protocol directly via
  WebUSB. Custom car-with-app-grid SVG icon, same close-X overlay.
  udev rule grants the logged-in user access to vendor 1314 product
  1521. Module clones the upstream repo, npm-installs + builds the React
  SPA, stages it at `~/carplay/web-dist`, wires up a systemd unit, and
  drops the desktop launcher. ([b880fd1])

### Known open issue
- CarPlay **audio is silent so far**. Video + touch + handshake work on
  both KasmVNC (SwiftShader software WebGL) and hwaccel (V3D hardware
  WebGL) backends. fps 60→30 doesn't change anything; render layer
  isn't the bottleneck. Hypothesis: AudioWorklet / `pcm-ringbuf-player`
  isn't reaching the default PulseAudio sink — direct `paplay` to the
  same sink works fine. Next step: DevTools console during fresh
  launch to see AudioContext state + `getUserMedia` outcome.

## 2026-05-12 — GUI + dual-stack polish

### Added
- **Tk GUI switcher** for the display backend: desktop icon `Display
  Backend` opens a small window with `Active now` / `Boot default`
  radio groups + Apply / Save / Refresh / Close buttons + a live
  status panel. ([9fbd838])
- **NOPASSWD sudoers rule** locked to `/usr/local/bin/tesla-display`
  so the GUI can switch backends without a password prompt and without
  granting the user general sudo. ([9fbd838])

### Fixed
- `tesla-display status` output was duplicating "unknown" lines because
  the `|| echo unknown` fallback ran *after* `systemctl is-active` had
  already printed `inactive` to stdout. Removed the fallback. ([9fbd838])
- `tesla-display` user-service calls were failing when the script ran
  via `sudo` (the GUI's path) because `systemctl --user` needs the
  user's DBus session. Added a `user_systemctl` helper that switches
  to `runuser -u pi env XDG_RUNTIME_DIR=/run/user/1000` when we're
  root, falls back to direct `systemctl --user` when we're already
  pi. ([9fbd838])
- `tesla-display-boot` (boot-time applier) was originally trying to
  call `systemctl --user` itself, which fails at boot because no user
  DBus session is up yet. Rewrote it to only touch system services
  and nft; linger keeps the KasmVNC user service alive independently.
  Bug surfaced after a reboot: the boot service exited 1, no nft rule
  got written, and `https://pi.tesladock.com` timed out until we put
  the rule back by hand. ([fd5eae9])

## 2026-05-11 — The Tesla wall: PNA, A2DP, and assorted bugs

The browser on Tesla refused to load `pi.tesladock.com` while every
other client on the hotspot worked. Three independent walls, fixed in
sequence. Full debugging notes in `docs/troubleshooting.md`.

### Added
- **Hardware-accelerated display backend** (optional, kept disabled by
  default). `x11vnc` binds to the real `:0` Xorg session (HDMI, V3D
  GPU) and serves its framebuffer through `websockify` + `noVNC` on
  port 8444 with the existing Let's Encrypt cert. A `tesla-display`
  CLI (kept in `/usr/local/bin/`) flips the nft 443 redirect between
  8443 (KasmVNC) and 8444 (hwaccel); the choice is persisted to
  `/etc/tesla-display/active` and reapplied at boot by a oneshot
  service.
  Decision after live A/B test: KasmVNC's WebP/video-region encoder
  beats classic RFB on the same Pi for video-heavy work, so default
  stays KasmVNC. Hwaccel is the right answer for GPU-bound work
  (IDE/CAD/WebGL) and the foundation for any future Sunshine + H.264
  experiment. ([fd5eae9])
- **HTTP `:80` → 301 redirector** (small Python service). Some
  browsers — including Tesla's Chromium when there's no HSTS entry —
  try `http://` before `https://`. With nothing on `:80` the kernel
  was sending TCP RST and the browser showed
  `ERR_CONNECTION_REFUSED`. ([6ac7336])
- **Documented Tesla's Private Network Access (PNA)** behaviour at
  length in `docs/troubleshooting.md` with a tcpdump signature so the
  next person hitting it can match the pattern in one step.
  ([96a5f3b])
- **Documented the public DNS A-record requirement** in
  `docs/prerequisites.md`. Modern browsers (Tesla's Chromium, macOS
  iCloud Private Relay, Chrome Secure DNS) issue DoH queries to public
  resolvers and ignore the Pi's local dnsmasq hijack, so the public
  answer has to match the local one. ([7db4bd0])

### Changed
- `HOTSPOT_IP` default `10.42.0.1` → **`198.51.100.1`** (RFC 5737
  TEST-NET-2). RFC 1918 is in Chromium's PNA "private" set; resolving
  a public hostname to it makes Tesla's browser silently abort with
  zero TCP SYNs. TEST-NET is not in the private set, not BGP-routable,
  and reserved for documentation — no collisions, no PNA trigger.
  ([4f22b3f])
- `BT_DEVICE_CLASS` default `0x5A020C` (phone) → **`0x240404`**
  (Audio/Video → Headphones). Tesla pairs phone-class devices for
  calls only (HFP/HSP) and never offers an A2DP profile, even after
  pairing. Headphones class makes Tesla treat the Pi as a Bluetooth
  speaker / media device from the first pair; A2DP opens on connect
  and audio runs stereo 48 kHz. ([d331605])
- README architecture diagram + "What you get" rewritten to mention
  TEST-NET-2 and the Headphones class, plus pointers to
  troubleshooting for the reasoning. ([4f22b3f], [d331605])

### Fixed
- **HTTPS leak on hotspot clients**: the nft `:443 → :8443` redirect
  was matching *forwarded* traffic too, so any HTTPS site a hotspot
  client visited got rerouted to KasmVNC, which served
  `pi.tesladock.com`'s cert for unrelated origins — every site showed
  `NET::ERR_CERT_COMMON_NAME_INVALID`. Scoped the redirect with
  `fib daddr type local` so only packets aimed at this host match.
  ([64d88be])
- `modules/03-wifi-hotspot.sh` was setting `ipv4.method=shared` on the
  NetworkManager connection but never `ipv4.addresses`, so
  `HOTSPOT_IP` in `config.env` was *advertised in log messages but
  silently ignored*. NM fell back to 10.42.0.1/24 every time. Module
  03 now plumbs `ipv4.addresses=$HOTSPOT_IP/24`. ([4f22b3f])
- `modules/09-bluetooth-audio.sh` used
  `sed -i s|^#?Class\s*=.*|Class = $BT_DEVICE_CLASS|`, which is a
  *no-op* when `/etc/bluetooth/main.conf` ships without a `Class =`
  line at all (Trixie's default). Now the module checks first and
  appends under `[General]` if missing. ([d331605])

## 2026-05-10 — Initial publication

### Added
- **`maziX TeslaPI` v0** (first published as `tesla-pi-station`): full installer modules 01-10 covering Pi
  hotspot (NM `shared`), iPhone USB tether with TTL=65 carrier bypass,
  KasmVNC remote desktop with Let's Encrypt cert via Cloudflare
  DNS-01, dnsmasq hostname hijack, BlueZ + PipeWire BT audio source,
  and a small Tk pairing GUI. Idempotent modules, `config.env` driven,
  uninstall script included. ([1985545])
- **`ROADMAP.md`** with HDMI capture, USB-dongle CarPlay/Android Auto,
  OBD-II, dashcam, multi-zone audio, companion mobile app, captive
  portal, voice control. Includes a safety/responsibility section
  (in-motion features are passenger-only). ([5d516c9])

---

## Live-only adjustments (not yet in the repo)

These were applied to the running Pi during the 2026-05-11/12 session
and work, but the corresponding install module/template hasn't been
committed yet. If you reinstall from a clean checkout you'll need to
redo these by hand.

- **matchbox-keyboard panel launcher** (`~/.local/bin/matchbox-keyboard-toggle`
  with PID-file based open/close + `xdotool` bottom-dock, panel button
  injected directly into `~/.config/lxpanel-pi/panels/panel`).
- **Turkish QWERTY alphanumeric layout** (`/usr/share/matchbox-keyboard/
  keyboard-tr.xml`, custom XML wrapping `base-fragment-tr_TR.xml` plus
  a numeric row).
- **mate-polkit autostart override** (`~/.config/autostart/
  polkit-mate-authentication-agent-1.desktop` with `Hidden=true`) —
  suppresses the GDBus "agent already exists" popup on LXDE-pi.
- **Default Chromium cache wipe**: `~/.cache/chromium` was 760 MB with
  a stale index; clearing it removed cold-start lag for non-KasmVNC
  use of Chromium. No structural fix — just a maintenance note.

If any of these are worth repo'ing, a future module `10b-desktop-tweaks.sh`
could bundle them.

[490bd91]: https://github.com/mazix/mazix-teslapi/commit/490bd91
[b880fd1]: https://github.com/mazix/mazix-teslapi/commit/b880fd1
[8ffd5c4]: https://github.com/mazix/mazix-teslapi/commit/8ffd5c4
[9fbd838]: https://github.com/mazix/mazix-teslapi/commit/9fbd838
[fd5eae9]: https://github.com/mazix/mazix-teslapi/commit/fd5eae9
[d331605]: https://github.com/mazix/mazix-teslapi/commit/d331605
[96a5f3b]: https://github.com/mazix/mazix-teslapi/commit/96a5f3b
[4f22b3f]: https://github.com/mazix/mazix-teslapi/commit/4f22b3f
[7db4bd0]: https://github.com/mazix/mazix-teslapi/commit/7db4bd0
[6ac7336]: https://github.com/mazix/mazix-teslapi/commit/6ac7336
[64d88be]: https://github.com/mazix/mazix-teslapi/commit/64d88be
[5d516c9]: https://github.com/mazix/mazix-teslapi/commit/5d516c9
[1985545]: https://github.com/mazix/mazix-teslapi/commit/1985545

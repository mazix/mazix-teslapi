# Changelog

All notable changes to this project, newest first. Each entry references
the commit hash so you can `git show <hash>` for the actual diff. Items
marked **live-only** were applied to the running Pi but not committed to
the repo (yet) — they're either user-specific (Turkish keyboard layout)
or out-of-scope tweaks (mate-polkit duplicate suppression).

## 2026-10-18 — Wired LAN share (module 15) + reboot-free port switch

Live-tested on the Pi (2026-10-18): share mode installed on 2026-08-04,
`tesla-eth switch normal` from the Settings GUI brought the port back to
DHCP client with a cable in and a lease arrived immediately.

### Added
- **`modules/15-lan-share.sh`** — shares the iPhone tether uplink out over the
  wired port so the Pi can stand in for a dead house modem: unplug the modem
  from the switch, plug `eth0` in, every device stays online.
  Implemented as a second NetworkManager `shared` connection
  (`eth-lan-share`, `10.0.1.1/24`), which is the same mechanism module 03
  uses for the hotspot. NM runs a separate dnsmasq instance and a separate nft
  table per shared connection, so nothing about the existing setup was
  rewritten — and three behaviours came along for free:
  the `ttlfix` rule is `oifname <tether>` at postrouting, so LAN traffic
  forwarded to the iPhone gets the same carrier-detection bypass;
  `portfwd`'s `fib daddr type local` guard keeps LAN clients' HTTPS browsing
  out of the 443→8443 redirect; and `shared` installs no default route, so
  module 04's metric ordering is untouched.
  The subnet is plain RFC 1918, not the hotspot's TEST-NET range — no Tesla
  browser on this side means no PNA constraint. `10.0.1.0/24` is deliberately
  a block of its own rather than a clone of the modem's LAN: clients need a
  fresh lease and statics need re-addressing, but nothing collides if the modem
  is left on the same switch by accident. Module refuses to install if the
  chosen subnet collides with the hotspot's or the tether's.
  The wired port's DHCP-client profile has autoconnect disabled rather than
  deleted, so the old role is one `nmcli connection up` away. ([68904a6])
- **`templates/tesla-eth`** + **Settings → Network tab** — reboot-free switch
  between the port's two roles: `tesla-eth switch normal` (DHCP client, the
  cable feeds the Pi) and `tesla-eth switch share` (the Pi feeds the cable).
  The persistent half is the two profiles' `connection.autoconnect` flags —
  whichever is armed owns the port at boot and on every cable insert — and
  the immediate half is `nmcli connection up` on the chosen profile when a
  cable is present (`--wait 25`, so a missing DHCP server reads as "pending",
  NM keeps retrying). With no cable the switch just arms the profile.
  `status` / `mode` are unprivileged nmcli reads so the GUI can poll them;
  only `switch` self-elevates through a NOPASSWD rule scoped to the one
  binary (`/etc/sudoers.d/tesla-eth`), same pattern as `tesla-display`.
  Module 15 installs the CLI and the rule, and on a re-run it restores a
  user-chosen `normal` mode instead of silently re-arming share. ([68904a6])

### Fixed
- `install.sh` died on its closing line with `HOTSPOT_SSID: unbound
  variable` after an otherwise successful run: modules load `config.env`
  in their own subshell, so the installer never had those names in scope
  under `set -u`. The closing hint now uses `${VAR:-fallback}`. ([68904a6])

### Docs
- README: module 10 marked retired (folded into 14), the two old desktop
  icons replaced by **maziX TeslaPI Settings** in "After install", a
  third mini-diagram for the wired port's two roles, `LAN_SHARE_*` under
  Customization, roadmap summary brought up to date.
- `docs/architecture.md`: new "Wired port roles" and "Display backends"
  sections; boot sequence now lists both `eth0` profiles, the
  tesla-display boot re-applier, the :80 redirector and carplay-server.
- `docs/customization.md` + `docs/prerequisites.md` + `docs/troubleshooting.md`:
  LAN share variables, drop-in mode, the `dnsmasq-shared.d` footgun and
  a troubleshooting section for the share/normal switch.
- ROADMAP: Network (v0.4) shipped block, kiosk launcher renumbered to
  module 16, new "Vehicle telemetry panel" section (`bt-panel/` UI
  prototype; BLE feed under evaluation, CAN-FD via CANable as fallback),
  OBD-II idea rewritten around CAN-FD.

## 2026-05-13 / 14 — Rebrand to maziX TeslaPI, unified Settings GUI, docs

### Added
- **maziX TeslaPI Settings** (module 14, `14-settings-gui.sh`): one Tk
  window (ttk.Notebook, dark theme) with Bluetooth, Display and About
  tabs, replacing the standalone `btaudio.py` GUI (module 10) and the
  GUI half of module 11. The installer removes both legacy desktop
  icons. Display tab launches `tesla-display` through
  `systemd-run --user --scope` so the switch survives kasmvnc.service
  stopping its own cgroup. ([7bb8834])

### Changed
- Brand rename in user-facing text: `tesla-pi-station` → **maziX
  TeslaPI**; repo URL `github.com/mazix/mazix-teslapi` across README,
  CHANGELOG and the About tab, old name noted as the former one.
  ([7bb8834])
- Module 10 retired; `install.sh` module list updated. ([7bb8834])

### Docs
- Hardware + flows for HDMI capture and CarPlay documented
  (`prerequisites.md`, `architecture.md`, `customization.md`, README
  second diagram); stale BT class reference fixed. ([6d2869d])
- ROADMAP restructured into Core / Display / Media shipped blocks, HDMI
  capture + CarPlay moved to Shipped (audio still open), "Next up"
  section added. ([24ddaa5])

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

If any of these are worth repo'ing, a future desktop-tweaks module could
bundle them (next free number — 16 is reserved for the kiosk launcher).

[68904a6]: https://github.com/mazix/mazix-teslapi/commit/68904a6
[24ddaa5]: https://github.com/mazix/mazix-teslapi/commit/24ddaa5
[6d2869d]: https://github.com/mazix/mazix-teslapi/commit/6d2869d
[7bb8834]: https://github.com/mazix/mazix-teslapi/commit/7bb8834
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

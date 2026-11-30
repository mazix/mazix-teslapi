# maziX TeslaPI

Turn a Raspberry Pi 5 into a self-contained connectivity + media station for a
Tesla (or anything with a browser): the car connects to the Pi's Wi-Fi, the Pi
connects to the internet via iPhone USB tether, and the carrier's hotspot
detection is bypassed so it counts against your unlimited cellular data instead
of your hotspot quota. The car opens the Pi by name (no port number, valid
TLS) and lands on a touch-friendly home screen: CarPlay / Android Auto and
HDMI sources streamed straight into the car's browser, plus the Pi's full
remote desktop.

> Repository: <https://github.com/mazix/mazix-teslapi>
> (formerly published as `tesla-pi-station`; GitHub keeps the old URL
> redirecting for now).

## What you get

- Pi as **Wi-Fi access point** (NetworkManager `shared` mode) on a
  RFC 5737 TEST-NET range, chosen to bypass Tesla Chromium's Private Network
  Access check (see [docs/troubleshooting.md](docs/troubleshooting.md)).
- **iPhone Personal Hotspot over USB** as upstream — TTL rewritten to 65 so
  your carrier sees TTL=64 (looks native to the iPhone).
- **Home launcher** at `https://your.domain` — a black, Tesla-style home
  screen: a white Model Y that glitches now and then (three.js, served by the
  Pi — no internet needed) above a dock of touch tiles for CarPlay, HDMI, the
  desktop, YouTube and Settings. Served by a small nginx gateway (module 15) that
  sits behind the 443 redirect (80→443 redirector for browsers that try
  HTTP first).
- **CarPlay / Android Auto in the car's browser** (module 17) — the
  Carlinkit dongle's H.264 goes to the car untouched and is decoded there
  with WebCodecs; touch goes back over the same WebSocket.
- **HDMI sources in the car's browser** (module 16) — the capture stick's
  own JPEG frames are passed through as-is: native resolution, almost no
  Pi CPU.
- **YouTube in the car's browser** (module 18) — search and watch without
  the desktop: yt-dlp finds the video, YouTube's own H.264 goes to the car
  untouched (WebCodecs on a canvas) with the sound as the clock, so seeking
  keeps lip-sync. Remembers where you stopped; yt-dlp updates itself.
  Optional sign-in through the Pi's own Chromium for subscriptions, watch
  later, liked videos and history.
- **KasmVNC** browser remote desktop (LXDE-pi) behind the launcher's
  Desktop tile, still switchable to the V3D-accelerated backend.
- **Let's Encrypt** cert via Cloudflare DNS-01. A public DNS-only A record
  on your Cloudflare zone points the hostname at the Pi's hotspot IP — this
  is required so DoH-using clients (Tesla, macOS Private Relay, Chrome
  Secure DNS) get the same answer the Pi's local dnsmasq would have given.
- **Bluetooth audio source** (PipeWire/BlueZ) advertised as a Headphones-
  class device (`0x240404`). Tesla treats the Pi as a media source and
  opens A2DP automatically on connect. Phone-class advertisement looks
  intuitive but Tesla then refuses A2DP — see
  [docs/troubleshooting.md](docs/troubleshooting.md).
- **Settings in the launcher** (module 15) — Bluetooth pairing and sound
  output, desktop backend, CarPlay / HDMI options, temperature and
  under-voltage, restart / power off. From the car's screen, unlocked with
  the desktop (KasmVNC) password; English and Turkish.
- Headless boot — `loginctl enable-linger` + systemd user services, everything
  comes up automatically.

## Architecture

```
                                     ┌────────────────────────┐
              ┌─────────┐  USB       │  Raspberry Pi 5        │
              │ iPhone  ├───────────►│  (Trixie)              │
              │ Hotspot │  eth1      │                        │
              └─────────┘  ipheth    │  ┌──────────────────┐  │  Wi-Fi   ┌────────┐
                                     │  │ NM hotspot       │◄─┼──────────┤ Tesla  │
                                     │  │ wlan0=198.51.100 │  │          │ Browser│
                                     │  │ .1 (TEST-NET-2)  │  │          └────────┘
                                     │  │ shared (NAT/DHCP │  │
                                     │  │ + dnsmasq)       │  │
                                     │  └────────┬─────────┘  │
                                     │           │            │
                                     │  ┌────────▼─────────┐  │
                                     │  │ nftables         │  │
                                     │  │ - 443 → 8442     │  │
                                     │  │ - TTL=65 on eth1 │  │
                                     │  └────────┬─────────┘  │
                                     │           │            │
                                     │  ┌────────▼─────────┐  │
                                     │  │ nginx :8442      │  │
                                     │  │ + LE cert (CF)   │  │
                                     │  │ / → launcher     │  │
                                     │  └┬────┬─────┬────┬─┘  │
                                     │   ▼    ▼     ▼    ▼    │
                                     │ Kasm  HDMI  Car-  Set- │
                                     │ VNC   stick Play  tings│
                                     │ :8443 :8091 :8092 :8093│
                                     │                        │
                                     │  ┌──────────────────┐  │  A2DP
                                     │  │ PipeWire/BlueZ   ├──┼─────────► Tesla
                                     │  │ Class=0x240404   │  │
                                     │  │ + bt-agent       │  │
                                     │  └──────────────────┘  │
                                     └────────────────────────┘
```

**Media modules** (each plugs onto the same Pi; 16 and 17 stream straight to
the car's browser, 12 and 13 show the same sources on the Pi's own desktop):

```
   HDMI source ──USB──►  MS2109 / MS2130 capture stick   ──►  JPEG passthrough → car (16)
   (console / Apple TV /   (e.g. Apera GA06)                  or v4l2 + mpv on the Pi (12)
    phone / laptop)                                           audio → PipeWire loopback
                                                              → default sink (BT → Tesla)

   Phone ─wireless────►  Carlinkit CPC200-CCPA (1314:1521)──►  H.264 passthrough → car,
   CarPlay / Android Auto  "Magic Communication Auto Box"      WebCodecs decode (17)
                                                               or Chromium kiosk on the Pi (13)
```

## Requirements

- **Raspberry Pi 5** with **Raspberry Pi OS Trixie** (X11 session — the
  installer flips the system off Wayland for you).
- A **domain you own** with DNS managed at **Cloudflare**.
- A **public DNS-only A record** for the hostname pointing at the Pi's
  hotspot IP (default `198.51.100.1`). See [docs/prerequisites.md].
- A **Cloudflare API token** scoped to *Edit zone DNS* on that zone.
- An iPhone with **unlimited cellular data** (this is for routing through
  cellular without tripping hotspot quotas — not for piracy).
- A USB cable iPhone → Pi.
- Email for Let's Encrypt registration.

**Optional hardware for the media modules** (each module is opt-in):

- *Module 12 — HDMI capture:* any **MS2109 / MS2130**-based USB capture
  stick (e.g. [Apera GA06](https://www.trendyol.com/apera/ga06-type-c-3-1-to-hdmi-1080p-60hz-4k-30hz-video-capture-goruntu-yakalama-karti-p-934269466)
  or any rebrand of the same chipset).
- *Module 13 — CarPlay / Android Auto:* a [**Carlinkit CPC200-CCPA**](https://www.hepsiburada.com/carlinkit-ccpa-kablosuz-apple-carplay-android-auto-android-multimedya-ekrani-donusturucu-cpc200-ccpa-pm-HBC000059X6G5)
  wireless dongle (USB ID `1314:1521`, "Magic Communication Auto Box").

## Quick start

```bash
git clone https://github.com/mazix/mazix-teslapi.git
cd mazix-teslapi
cp config.example.env config.env
$EDITOR config.env             # set domain, SSID, password, CF token, email

./install.sh                   # runs all modules in order
```

The installer will prompt for sudo once. After it finishes, plug the iPhone
into USB with Personal Hotspot enabled; the Pi will pick it up automatically.

Open `https://your.domain` from any device joined to your Pi's hotspot.

To run a single step:

```bash
./install.sh 06-kasmvnc 07-letsencrypt
```

## Modules

| # | Script | What it does |
|---|--------|--------------|
| 01 | `01-prereqs.sh` | apt install everything (NM, BlueZ, PipeWire, dnsmasq, nftables, …) |
| 02 | `02-iphone-tether.sh` | Loads `ipheth`, makes it persistent |
| 03 | `03-wifi-hotspot.sh` | NetworkManager AP `pi-hotspot` (shared NAT+DHCP) |
| 04 | `04-routing-bypass.sh` | Route metrics + TTL/HopLimit=65 on the tether interface |
| 05 | `05-port-redirect.sh` | `mazix-443`: nftables :443 → the gateway (`:8442`), or straight to the desktop backend without it |
| 06 | `06-kasmvnc.sh` | Installs KasmVNC, xstartup (LXDE-pi `rpd-x`), user systemd service |
| 07 | `07-letsencrypt.sh` | acme.sh + Cloudflare DNS-01 issues your cert |
| 08 | `08-dns-hijack.sh` | NM hotspot dnsmasq resolves your domain to the Pi |
| 09 | `09-bluetooth-audio.sh` | BT class = Headphones (so Tesla opens A2DP), persistent pairing agent, BlueZ + PipeWire |
| 10 | `10-desktop-tweaks.sh` | *Optional, run by name.* Desktop tweaks that used to be live-only: MATE polkit popup suppression, on-screen keyboard toggle + Turkish layout (once captured with `tools/capture-live-tweaks.sh`) |
| 11 | `11-hwaccel-display.sh` | *Optional* second backend (`x11vnc + noVNC` on `:0`, V3D-accelerated) + `tesla-display` switcher CLI (what *Settings → Desktop* uses) |
| 12 | `12-hdmi-capture.sh` | One-tap fullscreen viewer for a USB HDMI capture stick (tested with **MS2109 / MS2130** UVC sticks, e.g. *Apera GA06* + Xiaomi TV Stick / Apple TV / console). Auto-routes dongle audio via PipeWire loopback to the default sink. |
| 13 | `13-carplay.sh` | CarPlay / Android Auto kiosk *on the Pi's desktop* via **Carlinkit CPC200-CCPA** (`1314:1521`). Clones + builds `node-CarPlay`'s React `carplay-web-app`, serves it on `localhost:5005`, Chromium kiosk talks WebUSB to the dongle. Audio is an open issue here; module 17 reads the dongle's PCM directly and should sidestep it. |
| 15 | `15-gateway.sh` | nginx web gateway on `:8442` + **home launcher** + **Settings page** (`mazix-settings`: Bluetooth & sound, desktop backend, CarPlay/HDMI options, system; unlocked with the desktop password). `:443` → launcher, media services and (everything else) the active desktop. Tile registry in `/usr/local/share/mazix/www/tiles/`. Falls back to the direct desktop redirect if nginx is unhealthy. Replaces the Tk Settings window of the former module 14. |
| 16 | `16-hdmi-stream.sh` | **HDMI → car, no VNC**: the capture stick's JPEG frames passed through (`ffmpeg -c:v copy`) over a WebSocket and drawn on a canvas. Audio via Bluetooth (default) or in-page. |
| 17 | `17-carplay-bridge.sh` | **CarPlay / Android Auto → car, no re-encode**: `node-carplay`'s Node driver forwards the dongle's H.264; the car decodes it with WebCodecs, touches go back over the WebSocket. Audio from the dongle's PCM → Bluetooth (default) or in-page. |
| 18 | `18-youtube.sh` | **YouTube → car, no VNC**: `mazix-youtube` searches with yt-dlp (own venv + Deno, updated every 6 h) and streams the video's H.264 untouched (`ffmpeg -c:v copy` → MPEG-TS with timestamps) plus PCM; the page decodes with WebCodecs and paints on the audio clock. Search, history/resume, ±10 s, seek bar; optional sign-in via the Pi's Chromium profile (cookies read live, never copied) for subscriptions / watch later / liked / history. Needs the `/mx/svc/youtube/` route from module 15. |

Each module is idempotent — re-run as many times as you like.

Module 11 is opt-in. After install both stacks are present but only
KasmVNC serves `:443`; switch with `tesla-display switch hwaccel`
(or launcher → Settings → Desktop) when you want V3D acceleration on `:0`. See
[`docs/troubleshooting.md`](docs/troubleshooting.md) for when each
backend wins.

## After install

- Tesla / phone / laptop: connect to the Wi-Fi `HOTSPOT_SSID`.
- Browser: visit `https://<DOMAIN>` → home launcher (CarPlay, HDMI,
  Desktop, Settings). Without module 15 it opens the desktop directly, as before.
- Audio: launcher → **Settings** (desktop password) → *Bluetooth & sound*:
  **Scan** → **Pair & connect** — or **Make visible** and add the Pi from the
  car's Bluetooth menu — then **Play sound here** on the car's row.
- Display backend: KasmVNC is default; switch in *Settings → Desktop* or
  with `tesla-display switch hwaccel`. `tesla-display status` shows the
  current state.
- CarPlay / HDMI resolution, frame rate, sound: *Settings → CarPlay & HDMI*
  (or `config.env` + re-run the module — the page keeps both in sync).

## Customization

Everything is driven by `config.env`. The most common knobs:

- `DOMAIN` — pick anything on a Cloudflare-managed zone you own.
- `HOTSPOT_SSID` / `HOTSPOT_PASSWORD` — the Wi-Fi the car joins.
- `KASMVNC_RES_W` / `KASMVNC_RES_H` — virtual desktop resolution.
- `BT_DEVICE_CLASS` — `0x240404` (Audio/Video Headphones) is what makes
  Tesla open A2DP on first connect. If your
  car is fussy, [tweak the class bits](docs/troubleshooting.md).

## Uninstall

```bash
./uninstall.sh
```

## Docs

- [`docs/architecture.md`](docs/architecture.md) — packet/data flow.
- [`docs/prerequisites.md`](docs/prerequisites.md) — checklist before install.
- [`docs/troubleshooting.md`](docs/troubleshooting.md) — every footgun we hit,
  including the Tesla PNA and A2DP write-ups.
- [`docs/customization.md`](docs/customization.md) — alternate domains, SSIDs,
  multiple hotspots, etc.
- [`CHANGELOG.md`](CHANGELOG.md) — what landed when, with commit references.

## Roadmap

See [`ROADMAP.md`](ROADMAP.md) for what's coming next:

- HDMI capture and CarPlay / Android Auto are shipped — now streamed
  straight into the car's browser (modules 16 / 17).
- Next: OBD-II overlay, backup cam, multi-zone audio, companion mobile app,
  and more.

⚠️ Some of these features can be used while the car is in motion. **That's
your call — not the project's.** See the safety notes in
[`ROADMAP.md`](ROADMAP.md#-safety--responsibility); the maintainers
disclaim liability for how, where and when you use it.

## License

MIT. See [LICENSE](LICENSE).

Third-party files keep their own licences:

- `web/vendor/three/` — three.js r187, MIT, © three.js authors
  ([LICENSE](web/vendor/three/LICENSE)).
- `web/vendor/inter/` — Inter, SIL Open Font License 1.1
  ([OFL.txt](web/vendor/inter/OFL.txt)); not covered by the MIT licence above.
- The logo wordmark in `web/icons/mazix-logo.svg` is outlined from Archivo
  Expanded (SIL OFL 1.1).
- `web/launcher/hero.js` uses Dave Hoskins' "Hash without Sine" functions
  (MIT, © 2014 David Hoskins).

## A note on the carrier-bypass

Carriers detect tethering primarily via TTL/HopLimit deviation. Setting Pi's
egress TTL to 65 makes packets indistinguishable from native iPhone traffic
*after* the iPhone's own decrement. This is **not** circumventing payment —
it is intended for unlimited / non-throttled plans where the only friction is
the carrier counting the data against the wrong bucket. Read your contract;
your terms may differ.

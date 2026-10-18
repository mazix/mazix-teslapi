# maziX TeslaPI

Turn a Raspberry Pi 5 into a self-contained connectivity + media station for a
Tesla (or anything with a browser): the car connects to the Pi's Wi-Fi, the Pi
connects to the internet via iPhone USB tether, and the carrier's hotspot
detection is bypassed so it counts against your unlimited cellular data instead
of your hotspot quota. The Pi also serves a touch-friendly, browser-based
remote desktop that the car can open by name (no port number, valid TLS).

> Repository: <https://github.com/mazix/mazix-teslapi>
> (formerly published as `tesla-pi-station`; GitHub keeps the old URL
> redirecting for now).

## What you get

- Pi as **Wi-Fi access point** (NetworkManager `shared` mode) on a
  RFC 5737 TEST-NET range, chosen to bypass Tesla Chromium's Private Network
  Access check (see [docs/troubleshooting.md](docs/troubleshooting.md)).
- **iPhone Personal Hotspot over USB** as upstream — TTL rewritten to 65 so
  your carrier sees TTL=64 (looks native to the iPhone).
- **KasmVNC** browser remote desktop (LXDE-pi), reachable as
  `https://your.domain` (port 443→8443 redirect, 80→443 redirector for
  browsers that try HTTP first).
- **Let's Encrypt** cert via Cloudflare DNS-01. A public DNS-only A record
  on your Cloudflare zone points the hostname at the Pi's hotspot IP — this
  is required so DoH-using clients (Tesla, macOS Private Relay, Chrome
  Secure DNS) get the same answer the Pi's local dnsmasq would have given.
- **Bluetooth audio source** (PipeWire/BlueZ) advertised as a Headphones-
  class device (`0x240404`). Tesla treats the Pi as a media source and
  opens A2DP automatically on connect. Phone-class advertisement looks
  intuitive but Tesla then refuses A2DP — see
  [docs/troubleshooting.md](docs/troubleshooting.md).
- **maziX TeslaPI Settings** — one Tk control panel on the desktop:
  Bluetooth pairing + audio routing, display-backend switch, wired-port
  role, About. No terminal needed for day-to-day operation.
- Optional **V3D-accelerated display backend** (`x11vnc + noVNC` on `:0`)
  installed next to KasmVNC; `tesla-display switch` flips between them
  without a reboot.
- **Wired LAN share** — the Ethernet port can hand the tether's internet to
  a house switch (NAT + DHCP + DNS) when the modem dies, and go back to a
  plain DHCP client any time with `tesla-eth switch` — no reboot.
- **HDMI capture** and **CarPlay / Android Auto** kiosks (modules 12 + 13),
  surfaced inside the same remote desktop.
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
                                     │  │ - 443 → 8443     │  │
                                     │  │ - TTL=65 on eth1 │  │
                                     │  └────────┬─────────┘  │
                                     │           │            │
                                     │  ┌────────▼─────────┐  │
                                     │  │ KasmVNC :8443    │  │
                                     │  │ + LE cert (CF)   │  │
                                     │  │ + LXDE-pi (rpd-x)│  │
                                     │  └──────────────────┘  │
                                     │                        │
                                     │  ┌──────────────────┐  │  A2DP
                                     │  │ PipeWire/BlueZ   ├──┼─────────► Tesla
                                     │  │ Class=0x240404   │  │
                                     │  │ + bt-agent + GUI │  │
                                     │  └──────────────────┘  │
                                     └────────────────────────┘
```

**Optional media modules** (each plugs onto the same Pi, surfaced through the
same KasmVNC X session):

```
   HDMI source ──USB──►  MS2109 / MS2130 capture stick   ──►  v4l2 + mpv  (module 12)
   (console / Apple TV /   (e.g. Apera GA06)                  audio → PipeWire loopback
    phone / laptop)                                           → default sink (BT → Tesla)

   Phone ─wireless────►  Carlinkit CPC200-CCPA (1314:1521)──►  Chromium kiosk + WebUSB
   CarPlay / Android Auto  "Magic Communication Auto Box"      → node-carplay web app (13)
                                                               audio → PipeWire loopback
```

**The wired port (`eth0`) has two roles** (module 15), flipped with
`tesla-eth switch normal|share` or Settings → Network — no reboot:

```
   normal : home LAN / modem ──eth0──►  Pi    DHCP client, route metric 700 (the tether still wins)
   share  : house switch     ◄──eth0──  Pi    NM `shared` 10.0.1.1/24 — NAT → tether, DHCP + DNS for the LAN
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
| 05 | `05-port-redirect.sh` | nftables 443 → 8443 |
| 06 | `06-kasmvnc.sh` | Installs KasmVNC, xstartup (LXDE-pi `rpd-x`), user systemd service |
| 07 | `07-letsencrypt.sh` | acme.sh + Cloudflare DNS-01 issues your cert |
| 08 | `08-dns-hijack.sh` | NM hotspot dnsmasq resolves your domain to the Pi |
| 09 | `09-bluetooth-audio.sh` | BT class = Headphones (so Tesla opens A2DP), persistent pairing agent, BlueZ + PipeWire |
| 10 | *(retired)* | The standalone `btaudio.py` GUI — folded into module 14's Settings app; the installer removes the old icon. |
| 11 | `11-hwaccel-display.sh` | *Optional* second backend (`x11vnc + noVNC` on `:0`, V3D-accelerated) + `tesla-display` switcher CLI, boot-time re-applier and its NOPASSWD rule (the GUI half lives in module 14) |
| 12 | `12-hdmi-capture.sh` | One-tap fullscreen viewer for a USB HDMI capture stick (tested with **MS2109 / MS2130** UVC sticks, e.g. *Apera GA06* + Xiaomi TV Stick / Apple TV / console). Auto-routes dongle audio via PipeWire loopback to the default sink. |
| 13 | `13-carplay.sh` | CarPlay / Android Auto kiosk via **Carlinkit CPC200-CCPA** (`1314:1521`). Clones + builds `node-CarPlay`'s React `carplay-web-app`, serves it on `localhost:5005`, Chromium kiosk talks WebUSB to the dongle. Video + touch work today; audio is an open issue (see CHANGELOG). |
| 14 | `14-settings-gui.sh` | **maziX TeslaPI Settings** — one Tk window with Bluetooth, Display, Network (wired-port role) and About tabs; desktop icon of the same name. Replaces the two older standalone launchers. |
| 15 | `15-lan-share.sh` | Turns the wired port into a **LAN port** that shares the tether's internet (NM `shared`: NAT + DHCP + DNS). Emergency modem replacement — unplug the modem from the switch, plug the Pi in, the house stays online. Also installs `tesla-eth`, the reboot-free role switch, and its NOPASSWD rule. |

Each module is idempotent — re-run as many times as you like.

Module 15 takes the wired port's DHCP-client role away (it disables
autoconnect on the port's other profiles) — the Pi becomes the thing that
*serves* that cable rather than the thing that's fed by it. Its subnet
defaults to `10.0.1.0/24` (Pi at `.1`, clients from `.10`), a block of its own
rather than a clone of the modem's LAN: clients need a fresh lease and statics
need re-addressing, but nothing collides. Set `LAN_SHARE_IP` to the modem's own
LAN IP if you'd rather have a transparent drop-in.
**Never leave the modem and the Pi on the same switch at once** — two DHCP
servers on one broadcast domain, whatever the addressing.

The role is switchable without a reboot — `tesla-eth switch normal` gives the
port back to its DHCP-client profile (the cable feeds the Pi again),
`tesla-eth switch share` hands it to the share profile, `tesla-eth status`
shows which one owns the port right now. The same toggle lives in the
Settings GUI under **Network**. Both halves happen at once: the chosen
profile is armed for boot (autoconnect) and activated immediately if a cable
is in.

Module 11 is opt-in. After install both stacks are present but only
KasmVNC serves `:443`; switch with `tesla-display switch hwaccel`
(or the GUI) when you want V3D acceleration on `:0`. See
[`docs/troubleshooting.md`](docs/troubleshooting.md) for when each
backend wins.

## After install

- Tesla / phone / laptop: connect to the Wi-Fi `HOTSPOT_SSID`.
- Browser: visit `https://<DOMAIN>` (or with `:443` explicit if you like).
- Everything below also lives in the **maziX TeslaPI Settings** icon on
  the Pi desktop (one window, four tabs).
- Audio — *Bluetooth* tab: scan, pair Tesla / a Bluetooth speaker, Trust,
  Connect, then "Set as Audio Out".
- Display backend — *Display* tab, or `tesla-display switch hwaccel` /
  `kasmvnc`. KasmVNC is the default; `tesla-display status` shows the
  current state.
- Wired port — *Network* tab, or `tesla-eth switch normal|share`;
  `tesla-eth status` shows which profile owns `eth0` right now. Fresh
  installs come up in `share` mode (that is what module 15 arms).

## Customization

Everything is driven by `config.env`. The most common knobs:

- `DOMAIN` — pick anything on a Cloudflare-managed zone you own.
- `HOTSPOT_SSID` / `HOTSPOT_PASSWORD` — the Wi-Fi the car joins.
- `KASMVNC_RES_W` / `KASMVNC_RES_H` — virtual desktop resolution.
- `BT_DEVICE_CLASS` — `0x240404` (Audio/Video Headphones) is what makes
  Tesla open A2DP on first connect. If your
  car is fussy, [tweak the class bits](docs/troubleshooting.md).
- `LAN_SHARE_IP` / `LAN_SHARE_IFACE` — the subnet and port module 15
  serves in `share` mode. Set the IP to your modem's own LAN address for a
  transparent drop-in; see [docs/customization.md](docs/customization.md).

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

- **CarPlay audio** — video + touch work, sound is the open issue.
- **Kiosk-style home launcher** — fullscreen tile grid instead of the
  LXDE desktop as the car-facing entry point.
- **Vehicle telemetry panel** — `bt-panel/` holds the offline UI
  prototype; the data feed over Bluetooth LE (Tesla's vehicle-command
  protocol) is being evaluated, CAN-FD via a CANable adapter is the
  fallback for the signals BLE doesn't carry.
- Backup cam, multi-zone audio, companion mobile app, and more.

⚠️ Some of these features can be used while the car is in motion. **That's
your call — not the project's.** See the safety notes in
[`ROADMAP.md`](ROADMAP.md#-safety--responsibility); the maintainers
disclaim liability for how, where and when you use it.

## License

MIT. See [LICENSE](LICENSE).

## A note on the carrier-bypass

Carriers detect tethering primarily via TTL/HopLimit deviation. Setting Pi's
egress TTL to 65 makes packets indistinguishable from native iPhone traffic
*after* the iPhone's own decrement. This is **not** circumventing payment —
it is intended for unlimited / non-throttled plans where the only friction is
the carrier counting the data against the wrong bucket. Read your contract;
your terms may differ.

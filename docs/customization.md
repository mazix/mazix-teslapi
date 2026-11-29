# Customization

Everything is in `config.env`. Re-run `./install.sh` (or just the affected
module) after editing.

## Use your own domain

Set `DOMAIN` to anything on a Cloudflare-managed zone you own:

```bash
DOMAIN="pi.example.com"        # or tesla.example.org, or just example.org
```

Re-run modules 07 + 08:

```bash
./install.sh 07-letsencrypt 08-dns-hijack
```

The cert is valid for whatever name you set; the dnsmasq hijack updates to
match. No public A record is required.

### Wildcard cert

To cover multiple subdomains, switch to a wildcard. In
`modules/07-letsencrypt.sh`, change the `--issue` line to:

```sh
"$ACME" --issue --dns dns_cf -d "$DOMAIN" -d "*.$DOMAIN" --server letsencrypt
```

(Cloudflare DNS-01 supports wildcards out of the box.)

## Different SSID / password

```bash
HOTSPOT_SSID="MyCarHotspot"
HOTSPOT_PASSWORD="something-better"
```

Re-run module 03:

```bash
./install.sh 03-wifi-hotspot
```

## Different upstream than iPhone

Anything that surfaces as a Linux network interface works. To use, e.g., a
USB-C ethernet adapter:

- Plug it in; NM should auto-create a connection.
- Set its `route-metric` lower than `eth0`'s in `04-routing-bypass.sh` (or
  manually with `nmcli`).
- The TTL rewrite rule references `$TETHER_IFACE`. Edit the variable in the
  generated `/etc/nftables.d/ttl-fix.conf` to match the new interface name.

## Different Bluetooth class for stubborn cars

Set `BT_DEVICE_CLASS`:

| Value | Meaning |
|-------|---------|
| `0x240404` | Audio/Video → Headphones (**default**, what Tesla pairs as A2DP) |
| `0x240414` | Audio/Video → Loudspeaker |
| `0x240418` | Audio/Video → Headset+Speaker |
| `0x5A020C` | Phone, smartphone with audio + telephony + networking (historical — Tesla pairs HFP only) |

Re-run module 09. See [`docs/troubleshooting.md`](troubleshooting.md) for
why Headphones beats Phone on Tesla.

## HDMI capture overrides (module 12)

`hdmi-capture.py` reads env vars at launch — set them in the desktop
launcher's `Exec=` line, or run from a terminal:

| Var | Default | Notes |
|-----|---------|-------|
| `HDMI_DEV` | `/dev/video0` | First UVC device. Use `/dev/video1` if you have a second cam. |
| `HDMI_FPS` | `60` | Drop to `30` for bandwidth-constrained KasmVNC. |
| `HDMI_W` / `HDMI_H` | `1920` / `1080` | Match the source; 1280×720 saves a lot of CPU. |
| `HDMI_AUDIO_SRC` | auto | PulseAudio source name; override if your stick isn't named `MACROSILICON_*`. |

## CarPlay overrides (module 13)

| Var | Default | Notes |
|-----|---------|-------|
| `CARPLAY_URL` | `http://localhost:5005/` | The carplay-web-app build served by `carplay-server.service`. |
| `CARPLAY_AUDIO_SRC` | auto | PulseAudio source name for the dongle (matches `Auto_Box` / `Magic_Communication` / `Carlinkit` / `CCPA`). |

## KasmVNC resolution / framerate

Tune for your client device. Tesla's center display works well at 1280×720,
24 fps. For a phone screen, 1024×600 or even 800×480 is more responsive.

```bash
KASMVNC_RES_W=1024
KASMVNC_RES_H=600
KASMVNC_FPS=20
```

Re-run module 06.

KasmVNC's *video mode* (what it switches to when a region keeps changing)
used to be hard-coded to 854×480 at quality 3. It is now:

```bash
KASMVNC_VIDEO_W=1280
KASMVNC_VIDEO_H=720
KASMVNC_VIDEO_QUALITY=5   # 0-9
```

Higher values cost Pi CPU; watch `top` while a video plays and step back if
Xvnc pegs the cores. A `config.env` without these keys keeps 854×480 @ 3.
HDMI and CarPlay don't depend on it any more (modules 16 / 17 bypass VNC).

## Web gateway + launcher (module 15)

nginx on `:8442` sits behind the `:443` redirect. Paths:

| Path | Goes to |
|------|---------|
| `/` | 302 → `/mx/` (the launcher) |
| `/?desktop=1`, everything not below | the active remote desktop (KasmVNC `:8443` or hwaccel `:8444`) |
| `/mx/` | launcher + media pages from `/usr/local/share/mazix/www` |
| `/mx/tiles/` | JSON listing of the tile registry |
| `/mx/svc/hdmi/` | `mazix-hdmi-stream` on `127.0.0.1:8091` |
| `/mx/svc/carplay/` | `mazix-carplay-bridge` on `127.0.0.1:8092` |
| `/mx/svc/settings/` | `mazix-settings` on `127.0.0.1:8093` (Settings page) |

The same `/mx/…` paths are also served on `http://127.0.0.1:8440/` for the
Pi's own screen (loopback only, no TLS needed there).

**Add your own tile**: drop a JSON file into
`/usr/local/share/mazix/www/tiles/` — it shows up on the next launcher load:

```json
{
  "id": "music",
  "title": "Music",
  "title_tr": "Müzik",
  "subtitle": "Navidrome on the Pi",
  "href": "https://music.example.com/",
  "icon": "/mx/icons/mazix.svg",
  "order": 40
}
```

Optional `"status": "<url>"` makes the launcher poll that URL for
`{"badge": {"level": "ok|warn|off", "text": "…", "text_tr": "…"}}`.

**Back to the old behaviour** (desktop straight on `:443`): `sudo rm
/etc/mazix/gateway.enabled && sudo mazix-443 apply`. Re-run module 15 to
switch back. If nginx ever fails its config test or isn't running,
`mazix-443` falls back to the direct redirect on its own.

## Settings page (module 15)

| Var | Default | Notes |
|-----|---------|-------|
| `SETTINGS_AUTH` | `kasm` | `kasm` = unlock with the desktop (KasmVNC) password from `~/.kasmpasswd`. `off` = no lock (anyone on the hotspot can change settings). |
| `SETTINGS_SESSION_DAYS` | `30` | How long a browser stays unlocked. Changing the KasmVNC password ends all sessions early. |

Re-run `./install.sh 15-gateway` after changing them. The HDMI and CarPlay
options below can also be changed on the page (*Settings → CarPlay &
HDMI*); it writes the service's env file **and** `config.env`, keeping your
comments, so the two never drift apart.

## HDMI direct stream (module 16)

Set in `config.env` (or on the Settings page), then re-run
`./install.sh 16-hdmi-stream` (or edit
`~/.config/mazix/hdmi-stream.env` and `systemctl --user restart
mazix-hdmi-stream`):

| Var | Default | Notes |
|-----|---------|-------|
| `HDMI_DEV` | `auto` | First `/dev/video*` that offers MJPG, or a fixed path. |
| `HDMI_STREAM_W` / `HDMI_STREAM_H` | `1280` / `720` | Must be a mode the stick offers (`v4l2-ctl --list-formats-ext`). |
| `HDMI_STREAM_FPS` | `30` | The stick's JPEGs travel as-is: 1080p30 is ~30–60 Mb/s, too much for many 2.4 GHz links. |
| `HDMI_AUDIO` | `bt` | `bt` = PipeWire loopback to the default sink (Bluetooth to the car), `browser` = PCM over the WebSocket into the page (one tap to enable), `off`. |
| `HDMI_AUDIO_SRC` | `auto` | PipeWire source of the stick. |

The stream only holds the stick while a page is watching (it lets go 5 s
after the last viewer leaves), so the module 12 desktop viewer can still be
used — just not at the same moment.

## CarPlay bridge (module 17)

Set in `config.env` (or on the Settings page), then re-run
`./install.sh 17-carplay-bridge` (or edit
`~/.config/mazix/carplay-bridge.env` and `systemctl --user restart
mazix-carplay-bridge`):

| Var | Default | Notes |
|-----|---------|-------|
| `CARPLAY_W` / `CARPLAY_H` | `1280` / `720` | Resolution the dongle renders. Matching the car browser's aspect avoids black bars. |
| `CARPLAY_FPS` | `30` | |
| `CARPLAY_DPI` | `160` | Larger → bigger CarPlay UI elements. |
| `CARPLAY_AUDIO` | `pipewire` | `pipewire` (default sink, i.e. Bluetooth to the car), `browser` (Web Audio in the page), `both`, `off`. |
| `CARPLAY_WIFI` | `5ghz` | Dongle ↔ phone Wi-Fi band. |
| `CARPLAY_HAND` | `lhd` | `rhd` mirrors the CarPlay layout. |
| `CARPLAY_NAME` | `maziX` | Name the phone sees when pairing. |

**Without a dongle** — check the car side with any H.264 file:

```bash
ffmpeg -f lavfi -i testsrc2=size=1280x720:rate=30 -t 10 -c:v libx264 -g 30 -bf 0 /tmp/demo.h264
systemctl --user stop mazix-carplay-bridge
CARPLAY_DEMO_FILE=/tmp/demo.h264 node ~/.local/lib/mazix/carplay-bridge/bridge.mjs
```

Touches are logged instead of sent to a phone.

## Skip modules

The installer accepts module names:

```bash
./install.sh 03-wifi-hotspot 06-kasmvnc
```

You can also run them by hand:

```bash
bash modules/03-wifi-hotspot.sh
```

## Persistent across SD card swaps

Most state lives in `/etc/` and `/home/$USER/`. To replicate this Pi to
another:

1. `git clone` this repo + bring `config.env`.
2. `./install.sh`.
3. Restore your KasmVNC password, BT pairings, and Cloudflare token.

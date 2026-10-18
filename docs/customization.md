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

## Wired port: LAN share (module 15)

The Ethernet port has two roles. `normal` is the stock DHCP client (the
cable feeds the Pi). `share` turns the port into a LAN port that hands the
tether's internet out — the "modem died, plug the Pi into the switch"
case. Flip between them any time, no reboot:

```bash
tesla-eth switch share      # the Pi feeds the cable (NAT + DHCP + DNS)
tesla-eth switch normal     # back to DHCP client
tesla-eth status            # which profile owns the port right now
```

The same toggle is the **Network** tab of maziX TeslaPI Settings. Both
halves happen together: the chosen profile is armed for boot
(`connection.autoconnect`) and activated immediately if a cable is in;
with no cable it simply waits for one.

| Var | Default | Notes |
|-----|---------|-------|
| `LAN_SHARE_IFACE` | `eth0` | The port that serves the LAN. |
| `LAN_SHARE_IP` | `10.0.1.1` | Pi = gateway + DNS; NM hands out `.10–.254`. Set it to your modem's own LAN IP for a transparent drop-in (devices with an unexpired lease or a static address keep working). |
| `LAN_SHARE_PREFIX` | `24` | |
| `LAN_SHARE_CON` | `eth-lan-share` | NetworkManager profile name. |

Re-run module 15 after editing:

```bash
./install.sh 15-lan-share
```

The subnet must not share a /24 with `HOTSPOT_IP` or with the iPhone
tether (`172.20.10.0/28`); the module refuses to install if it does. A
re-run re-arms `share` mode unless the port is currently in `normal` by
your choice, in which case it restores `normal` at the end.

Two things **not** to do:

- Don't tune the DHCP range through `/etc/NetworkManager/dnsmasq-shared.d/`
  — every NM shared instance reads that directory, so a `dhcp-range=` for
  the LAN subnet also lands in the hotspot's dnsmasq and takes hotspot DHCP
  down with it. Leave NM's default range; `.2–.9` stays free for statics.
- Don't leave the modem and the Pi on the same switch in `share` mode —
  two DHCP servers on one broadcast domain.

`tesla-eth` auto-detects the port's DHCP-client profile (NM's
`Wired connection 1` on a stock install) and creates `eth-normal` if there
is none. To pin a specific profile, add `NORMAL_CON="..."` to
`/etc/default/tesla-eth`.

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

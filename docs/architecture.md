# Architecture

## Address space

The hotspot uses **RFC 5737 TEST-NET-2 (`198.51.100.0/24`)** by default,
not RFC 1918. This is a deliberate choice forced by client-side security
behavior in modern browsers:

- **Tesla's Chromium fork** (and Chromium in general, evolving from 2024+)
  applies a **Private Network Access (PNA)** check: when a public-DNS
  hostname resolves to an RFC 1918 / link-local / CGNAT / loopback address,
  the browser silently aborts the connection. No TCP SYN is even sent.
  Pi's previous `10.42.0.1` default tripped this and produced
  `ERR_CONNECTION_REFUSED` on Tesla while everything else worked.
- TEST-NET ranges are reserved for documentation, **not in PNA's private
  address-space list**, and **not announced in BGP** — so they can't
  collide with anything real on the public internet. The full investigation
  is in [troubleshooting.md](troubleshooting.md).

`HOTSPOT_IP` is set in `config.env`; module 03 plumbs it into NM as
`ipv4.addresses=$HOTSPOT_IP/24`. Defaults assume 198.51.100.1.

## Packet flow

When Tesla loads `https://your.domain` over the Pi's hotspot:

1. **DNS** — Two independent mechanisms answer the same way:
   - Tesla's DHCP-supplied resolver is the Pi (`198.51.100.1`).
     NetworkManager's shared-mode dnsmasq has an
     `address=/your.domain/198.51.100.1` override and replies locally.
   - Tesla's Chromium also fires a DoH query to its public resolver
     (Cloudflare). The DNS-only A record we publish on Cloudflare points
     at the same IP, so the DoH path returns the same answer.
   Without the public record, DoH wins and gets NXDOMAIN — see
   troubleshooting.md.
2. **TCP 80 → 301 → 443** — A tiny Python redirector listens on :80 and
   answers `301 Location: https://...`. Tesla's browser will try HTTP
   first when no HSTS cache exists; without :80 listener it sees
   `ERR_CONNECTION_REFUSED`.
3. **TCP 443 → 8443** — On the Pi, a nftables `prerouting` rule with
   `fib daddr type local` redirects packets that target *this host* on
   port 443 to 8443 where KasmVNC's Xvnc is listening. The `fib`
   predicate is critical: without it, *forwarded* 443 traffic (a hotspot
   client browsing https://youtube.com) is also caught here and serves
   KasmVNC's cert for every HTTPS site → CN mismatch errors.
4. **TLS** — KasmVNC presents the Let's Encrypt cert for `your.domain`.
   Tesla browser validates it the same as any internet site.
5. **WebSocket** — KasmVNC web client opens `wss://...:443`, the redirect
   lands it on 8443, the framebuffer streams as JPEG/WebP.

## Internet path

When Tesla makes any other request:

1. **DHCP** — Pi's hotspot dnsmasq gives Tesla an IP in the
   `HOTSPOT_IP/24` range (default `198.51.100.0/24`, `.10–.254`) and
   the Pi's IP as gateway + DNS.
2. **Forward** — Pi forwards via the *active default route*. With the
   metrics we set, that's `eth1` (iPhone) when present, `eth0` (home
   ethernet) otherwise — in the port's `normal` role. In the `share`
   role `eth0` is a downstream LAN and never carries a default route
   (`ipv4.never-default=yes`), so the tether is the only way out.
3. **NAT** — NetworkManager's shared mode runs `nft` masquerade on the
   upstream interface, hiding hotspot clients behind the Pi's IP.
4. **TTL rewrite** — Our nftables rule sets every packet's TTL=65 on egress
   from `eth1`. iPhone forwards with `--TTL` → carrier sees TTL=64, which
   matches native iPhone traffic.
5. **Cellular** — Carrier doesn't see anything that looks like tethering and
   counts the bytes against the iPhone's normal data bucket.

## Wired port roles (module 15)

`eth0` is owned by exactly one of two NetworkManager profiles. Which one
is decided by their `connection.autoconnect` flags — the persistent half
of the switch — and applied on the spot by `nmcli connection up` when a
cable is present. `tesla-eth` does both; nothing needs a reboot.

```
 normal  "Wired connection 1"   ipv4.method=auto    route-metric 700
         home LAN / modem ──eth0──► Pi              the cable feeds the Pi;
                                                    eth1 (metric 100) still wins the default route

 share   eth-lan-share          ipv4.method=shared  10.0.1.1/24, never-default
         house switch ◄──eth0── Pi                  the Pi feeds the cable:
            ├─ dnsmasq (NM-spawned, 2nd instance)   DHCP .10–.254 + DNS
            ├─ nft table nm-shared-eth0             masquerade → default route (= tether)
            └─ ip_forward=1                         set by NM while any shared profile is up
```

Share mode is additive on top of the hotspot. NM spawns a *separate*
dnsmasq instance and a *separate* nft table per shared connection, so
`pi-hotspot`, the `ttlfix` table and the `portfwd` redirect are untouched,
and three behaviours fall out for free:

- `ttlfix` rewrites TTL on `oifname <tether>` at postrouting, so LAN
  traffic forwarded to the iPhone gets the same carrier-detection bypass
  as hotspot traffic.
- `portfwd` is gated on `fib daddr type local`, so LAN clients browsing
  HTTPS sites are not redirected into KasmVNC — only requests aimed at the
  Pi itself are.
- `shared` installs no default route, so module 04's metric ordering is
  untouched.

One sharp edge: `/etc/NetworkManager/dnsmasq-shared.d/` is read by *every*
NM shared instance. A `dhcp-range=` meant for the LAN subnet also lands in
the hotspot's dnsmasq, which then refuses to start. Leave NM's default
range alone (see troubleshooting.md).

Runtime pieces: `/usr/local/bin/tesla-eth` (`switch normal|share`,
`status`, `mode`), its config `/etc/default/tesla-eth` (port + profile
name, written by module 15) and `/etc/sudoers.d/tesla-eth` (NOPASSWD for
that one binary, so the Settings GUI can switch without a prompt). Only
`switch` elevates; `status`/`mode` are plain nmcli reads. Each switch is
logged step by step to `/tmp/tesla-eth.log`.

## Bluetooth audio

```
[Pi PipeWire] --A2DP source--> [Tesla / BT speaker]
       ^
       |
[bt-agent (NoInputNoOutput)] handles pairing prompts in the background
[BT class 0x240404]          tells peers we're a stereo Headphones device
```

PipeWire's `bluez5` plugin advertises us as A2DP source automatically once a
device pairs. The BT class controls how peers decide whether we're a valid
audio source — Tesla is restrictive: it pairs phone-class devices for HFP
only and refuses A2DP, but reliably opens A2DP for the
**Audio/Video → Headphones** class (`0x240404`). See troubleshooting.md for
the longer story.

## HDMI capture (module 12)

```
[HDMI source]              [USB capture stick]            [Pi]
 console/Apple TV/    →    MS2109 / MS2130 UVC    →   /dev/video0 (V4L2)
 phone/laptop/etc.         (e.g. Apera GA06)         + PA source MACROSILICON_*
                                                            │
                                                            ▼
                                              [hdmi-capture.py wrapper]
                                              ├─ pactl load-module
                                              │     module-loopback
                                              │     source=<capture>
                                              ├─ mpv --fs --hwdec=auto
                                              │     --profile=low-latency
                                              │     av://v4l2:/dev/video0
                                              └─ Tk overlay × close button
                                                            │
                                                            ▼
                                       PipeWire default sink (BT → Tesla,
                                       or whichever sink the user picked)
                                                            │
                                                            ▼
                                              X session (Xvnc :1) →
                                              KasmVNC → Tesla browser
```

The capture chip is plain UVC: the kernel exposes a `/dev/videoN` and an
ALSA/PipeWire source automatically — module 12 only installs `mpv`,
`v4l-utils`, `ffmpeg`, `pulseaudio-utils` and a launcher. The launcher
auto-detects the source by name (`MACROSILICON`, `USB_Video`,
`HDMI_Capture`) so any rebrand of the same chipset works.

## CarPlay / Android Auto (module 13)

```
[iPhone / Android phone]
      ↕ Wi-Fi + BT (wireless pairing handled by the dongle itself)
[Carlinkit CPC200-CCPA]      USB 1314:1521 — "Magic Communication Auto Box"
      ↕ USB (Carlinkit protocol: H.264 + touch + USB-audio class)
[Pi]
 ├─ udev: 99-carlinkit.rules → TAG+=uaccess (no root needed)
 ├─ carplay-server.service   → python http.server on :5005
 │      serving the prebuilt React app from ~/carplay/web-dist
 ├─ carplay-launch.py        →  chromium --app=http://localhost:5005/
 │      --use-angle=swiftshader (KasmVNC Xvnc has no GPU → SwiftShader WebGL)
 │      --use-fake-ui-for-media-stream (auto-allow Siri mic)
 │      --autoplay-policy=no-user-gesture-required
 │      + Tk overlay × close button
 └─ pactl load-module module-loopback source=<Auto_Box / CCPA>
        → routes dongle's USB-audio to default sink (BT → Tesla)
```

The dongle handles the actual CarPlay / Android Auto wireless handshake
with the phone. The Pi only speaks WebUSB to the dongle — there is no
long-running Node daemon; Chromium itself drives the protocol via
`node-CarPlay`'s React example app, which decodes H.264 via WebCodecs.
On a Xvnc display (`:1`) WebGL has no GPU so we force ANGLE's SwiftShader
backend; the `tesla-display switch hwaccel` backend (`:0`) gives real V3D
acceleration if the kiosk needs it.

## Display backends (module 11)

Two remote-desktop stacks are installed; only one serves `:443` at a time.

| Stack | Port | X server | Renderer | Encoder |
|---|---|---|---|---|
| KasmVNC (default) | 8443 | Xvnc `:1` (virtual) | software | KasmVNC WebP + video-region detection |
| hwaccel | 8444 | `:0` real Xorg (HDMI) | V3D | classic RFB via `x11vnc`, served as noVNC by `websockify` |

`tesla-display switch <name>` rewrites the nft 443 redirect target,
starts/stops the matching services and records the choice in
`/etc/tesla-display/active`; `tesla-display-boot.service` re-applies the
nft rule at boot (system services only — KasmVNC's user service is kept
alive by linger). KasmVNC stays the default because its encoder beats
classic RFB for video on this hardware even though `:1` has no GPU;
hwaccel is for GPU-bound interactive work.

## Boot sequence

```
power on
 │
 ├── systemd
 │    ├── NetworkManager
 │    │    ├── pi-hotspot     (autoconnect=yes → wlan0 AP)
 │    │    ├── eth0: exactly one of   "Wired connection 1" (DHCP client, metric 700)
 │    │    │                     or   eth-lan-share       (shared 10.0.1.1/24)
 │    │    │        — whichever tesla-eth last armed (autoconnect flag)
 │    │    └── eth1 connection if iPhone present (route metric 100)
 │    ├── nftables.service
 │    │    └── /etc/nftables.d/{ttl-fix,port-redirect}.conf
 │    ├── tesla-display-boot.service  (oneshot: re-applies the 443 → 8443/8444 target)
 │    ├── http-redirect.service       (:80 → 301 https)
 │    ├── x11vnc / websockify-tls     (only when hwaccel is the active backend)
 │    ├── carplay-server.service      (:5005 static server for module 13)
 │    ├── bluetooth.service   (Class=0x240404 in /etc/bluetooth/main.conf)
 │    └── usbmuxd.socket      (socket-activated)
 │
 └── linger user=pi (loginctl enable-linger)
       └── systemd --user
            ├── kasmvnc.service     (Xvnc :1 + LXDE-pi rpd-x session)
            ├── bt-agent.service    (pairing agent)
            └── pipewire / pipewire-pulse / wireplumber
```

Once the iPhone is plugged in (or eth0 is unplugged), `eth1` wins the
default route and traffic flows through cellular automatically. In the
port's `share` role `eth0` never competes for the default route at all.

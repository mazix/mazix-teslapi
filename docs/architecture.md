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
3. **TCP 443 → 8442 (or 8443)** — On the Pi, a nftables `prerouting`
   rule with `fib daddr type local` redirects packets that target *this
   host* on port 443. `mazix-443` (module 05) owns the rule: with the web
   gateway (module 15) installed and healthy it points at nginx on 8442,
   otherwise straight at the desktop backend (KasmVNC 8443 / hwaccel
   8444). The `fib` predicate is critical: without it, *forwarded* 443
   traffic (a hotspot client browsing https://youtube.com) is also caught
   here and serves the Pi's cert for every HTTPS site → CN mismatch errors.
4. **TLS** — nginx (or KasmVNC directly) presents the Let's Encrypt cert
   for `your.domain`. Tesla browser validates it the same as any internet
   site — which also makes the page a *secure context*, the precondition
   for WebCodecs on the CarPlay page.
5. **Routing** — `/` redirects to the launcher at `/mx/`; `/mx/svc/hdmi/`
   and `/mx/svc/carplay/` go to the media services on loopback; every
   other path (KasmVNC's page, assets, `/websockify`, its `/api/…`) is
   proxied to the active desktop backend, so the remote desktop behaves
   exactly as before behind the gateway ("Desktop" tile → `/?desktop=1`).
6. **WebSocket** — the desktop client streams the framebuffer as
   JPEG/WebP; the media pages get the capture stick's JPEGs or the
   dongle's H.264 untouched (sections below).

## Internet path

When Tesla makes any other request:

1. **DHCP** — Pi's hotspot dnsmasq gives Tesla an IP in the
   `HOTSPOT_IP/24` range (default `198.51.100.0/24`, `.10–.254`) and
   the Pi's IP as gateway + DNS.
2. **Forward** — Pi forwards via the *active default route*. With the
   metrics we set, that's `eth1` (iPhone) when present, `eth0` (home
   ethernet) otherwise.
3. **NAT** — NetworkManager's shared mode runs `nft` masquerade on the
   upstream interface, hiding hotspot clients behind the Pi's IP.
4. **TTL rewrite** — Our nftables rule sets every packet's TTL=65 on egress
   from `eth1`. iPhone forwards with `--TTL` → carrier sees TTL=64, which
   matches native iPhone traffic.
5. **Cellular** — Carrier doesn't see anything that looks like tethering and
   counts the bytes against the iPhone's normal data bucket.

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

## Web gateway + launcher (module 15)

```
Tesla ──443──► nft redirect ──► nginx :8442 (LE cert)
                                  ├─ /                 → 302 /mx/
                                  ├─ /mx/              → launcher, media pages, Settings page
                                  │                      /usr/local/share/mazix/www
                                  ├─ /mx/tiles/        → JSON autoindex (tile registry)
                                  ├─ /mx/svc/hdmi/     → 127.0.0.1:8091 (module 16)
                                  ├─ /mx/svc/carplay/  → 127.0.0.1:8092 (module 17)
                                  ├─ /mx/svc/settings/ → 127.0.0.1:8093 (mazix-settings)
                                  └─ everything else   → upstream mazix_desktop
                                                          (conf.d/mazix-desktop-upstream.conf,
                                                           8443 KasmVNC | 8444 hwaccel)

Pi's own screen ──► nginx 127.0.0.1:8440 (plain HTTP, loopback only)
                                  └─ the same /mx/… locations (snippets/mazix-app.conf)
```

- **One owner for :443.** `mazix-443 apply` reads `/etc/tesla-display/active`
  and `/etc/mazix/gateway.enabled`, rewrites the desktop upstream and the
  launcher's Desktop tile, reloads nginx and only then moves the nft rule
  to 8442. `tesla-display switch …` and the boot applier call it, so
  switching desktop backends keeps working behind the gateway.
- **Fail-safe.** If `nginx -t` fails or nginx isn't running, `mazix-443`
  points :443 at the desktop backend directly — the car never loses its
  way in because of the gateway.
- **Tile registry.** Each module drops `tiles/NN-name.json`; the launcher
  reads nginx's JSON listing of that directory, so modules add themselves
  without editing the launcher. Tiles may name a `status` URL that returns
  a badge (`ok` / `warn` / `off`).
- **Cert renewal.** `mazix-gateway-cert.path` watches `~/.vnc/cert.pem`
  (rewritten by acme.sh) and reloads nginx.
- **Two servers, one set of apps.** The `/mx/…` locations live in
  `snippets/mazix-app.conf`, included by the car's TLS server and by a
  loopback-only server on `127.0.0.1:8440`. Browsers treat loopback as a
  secure context, so the Pi's own Chromium (desktop icon *maziX Settings*)
  gets the same pages without DNS or certificate tricks.

## Settings page (module 15)

```
car ─► /mx/settings/ (static page) ─fetch─► /mx/svc/settings/api/… ─► mazix-settings 127.0.0.1:8093
                                                                         ├─ bluetoothctl   (scan / pair / trust / connect / remove)
                                                                         ├─ pactl          (sinks, default sink)
                                                                         ├─ sudo tesla-display switch …   (/etc/sudoers.d/tesla-display)
                                                                         ├─ ~/.config/mazix/*.env + config.env, systemctl --user restart …
                                                                         ├─ vcgencmd, /sys/class/thermal, ip, iw
                                                                         └─ sudo systemctl reboot|poweroff (/etc/sudoers.d/mazix-settings)
```

- **Lock.** Unlocked with the desktop password: the service checks it with
  `crypt(3)` against `~/.kasmpasswd` (KasmVNC's own file; users with `w` or
  `o` rights) and hands out an HMAC-signed cookie (HttpOnly, SameSite=Strict,
  Secure over https, `Path=/mx/svc/settings/`). The signature covers a hash
  of `~/.kasmpasswd`, so a new KasmVNC password signs every browser out. Key:
  `~/.config/mazix/settings.secret` (0600). Five wrong passwords per client
  address (nginx passes `X-Real-IP`) block it for five minutes.
- **No cross-site writes.** Every POST must carry `X-Mazix: 1`, which a
  form or image on another site can't send (and the service sends no CORS
  headers that would let a script).
- **Two places, one value.** Saving CarPlay / HDMI options rewrites the
  service's env file (what systemd starts it with) and the same keys in
  `config.env` (comments, order and quoting kept), so re-running module
  16/17 later doesn't undo a change made in the car.
- **Own unit, own cgroup.** The desktop switch runs `tesla-display` from
  `mazix-settings.service`, not from the session it stops — the reason the
  old Tk window needed `systemd-run --scope` (CHANGELOG, 2026-05-13).
- **Badge.** `GET /status` needs no login: temperature, or a warning on
  under-voltage / ≥ 80 °C, for the launcher tile.

## HDMI direct stream (module 16)

```
[HDMI source] → [MS2109/MS2130 stick] ─UVC MJPEG─► ffmpeg -c:v copy -bsf:v mjpeg2jpeg -f mpjpeg
                                                          │  (no decode, no re-encode)
                                                          ▼
                                     mazix-hdmi-stream (aiohttp, 127.0.0.1:8091)
                                     ├─ splits frames by Content-length
                                     ├─ "latest frame" fan-out: slow viewers skip, never queue
                                     └─ audio: PipeWire loopback → default sink (bt)
                                              or parec 48 kHz PCM → WebSocket (browser)
                                                          │ wss /mx/svc/hdmi/ws
                                                          ▼
                                     Tesla: createImageBitmap(JPEG) → <canvas>
```

The stick already compresses every frame, so the Pi only moves bytes: the
picture arrives at the stick's native size instead of KasmVNC's video-mode
cap. ffmpeg runs only while a page is open and stops 5 s after the last
viewer leaves (the module 12 viewer can't share the stick concurrently).
`mjpeg2jpeg` restores Huffman tables some UVC sticks omit, which browsers'
JPEG decoders require.

## CarPlay bridge (module 17)

```
[phone] ⇄ Wi-Fi/BT ⇄ [Carlinkit CPC200-CCPA] ─USB─► mazix-carplay-bridge (Node, 127.0.0.1:8092)
                                                     node-carplay Node driver (libusb)
                                                     ├─ VideoData (H.264 AU) ──► VideoFanout
                                                     │    viewers start on an IDR, cached SPS/PPS
                                                     │    prepended, slow viewers resync on next IDR
                                                     ├─ AudioData (PCM) ──► pacat → default sink (BT)
                                                     │                   └► WebSocket (browser mode)
                                                     └─ touch / keys ◄── JSON from the page
                                                               │ wss /mx/svc/carplay/ws
                                                               ▼
                         Tesla: VideoDecoder (WebCodecs) → <canvas>, pointer events → touch
```

Versus module 13 (kiosk on the Pi inside KasmVNC): the Pi no longer decodes
H.264, renders it with software WebGL and re-encodes the screen — the car's
browser decodes the dongle's stream itself. Frames are painted from the
decoder's output callback; there is no `<video>` element and no playout
buffer. When the car can't keep up (`decodeQueueSize` grows), the page drops
to the next IDR and asks the bridge for one, trading a skipped moment for
constant latency. The dongle's audio arrives as PCM over USB
(`audioTransferMode` off), so it no longer depends on the kiosk Chromium's
audio path where module 13's open audio issue sits (expected to sidestep
it; to be confirmed on the car).

Only one program can own the dongle: the module 13 kiosk stops
`mazix-carplay-bridge` while it runs and starts it again afterwards.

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

## Boot sequence

```
power on
 │
 ├── systemd
 │    ├── NetworkManager
 │    │    ├── pi-hotspot     (autoconnect=yes → wlan0 AP)
 │    │    ├── eth0 connection (route metric 700)
 │    │    └── eth1 connection if iPhone present (route metric 100)
 │    ├── nftables.service
 │    │    └── /etc/nftables.d/{ttl-fix,port-redirect}.conf
 │    ├── bluetooth.service   (Class=0x240404 in /etc/bluetooth/main.conf)
 │    ├── usbmuxd.socket      (socket-activated)
 │    ├── nginx.service       (web gateway :8442, module 15)
 │    └── tesla-display-boot  (→ mazix-443 apply: :443 → gateway or desktop)
 │
 └── linger user=pi (loginctl enable-linger)
       └── systemd --user
            ├── kasmvnc.service              (Xvnc :1 + LXDE-pi rpd-x session)
            ├── bt-agent.service             (pairing agent)
            ├── mazix-settings.service       (module 15, Settings page backend :8093)
            ├── mazix-hdmi-stream.service    (module 16, idle until a page opens)
            ├── mazix-carplay-bridge.service (module 17, owns the dongle)
            └── pipewire / pipewire-pulse / wireplumber
```

Once the iPhone is plugged in (or eth0 is unplugged), `eth1` wins the
default route and traffic flows through cellular automatically.

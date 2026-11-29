# Troubleshooting

Issues we hit during development, and fixes that worked.

## KasmVNC

### "Could not start Xvnc — Unrecognized option: -MaxConnectionTime"

RealVNC is pre-installed on Pi OS and its `Xvnc` binary shadows KasmVNC's.
Module 06 already handles this by removing RealVNC. If it comes back via an
update, run:

```bash
sudo apt remove --purge realvnc-vnc-server realvnc-vnc-viewer
sudo apt install --reinstall ./kasmvncserver_trixie_*.deb
```

### Black screen / no taskbar after connecting

Default `xstartup` calls `lxsession` (generic) which doesn't load Pi OS's
desktop. You need the Pi-specific session profile. The template ships with:

```sh
exec dbus-launch --exit-with-session lxsession -s rpd-x -e LXDE
```

### `dbus-launch: not found` in xstartup log

Module 01 installs `dbus-x11`. If you skipped it:

```bash
sudo apt install -y dbus-x11
```

### `/etc/ssl/private/ssl-cert-snakeoil.key: certificate file doesn't exist`

The systemd user manager doesn't have `ssl-cert` group access at boot. The
template avoids this by pointing KasmVNC at user-owned cert files in
`~/.vnc/`. Module 07 installs the Let's Encrypt cert there.

### `/tmp/.X1-lock` left behind, service fails to start

Already handled by the service unit:

```
ExecStartPre=-/usr/bin/rm -f /tmp/.X1-lock /tmp/.X11-unix/X1
```

## Bluetooth

### `bluetoothctl pair MAC` succeeds but `Paired: no`

No pairing agent is registered. We run `bt-agent --capability=NoInputNoOutput`
as a user systemd service (module 09). Verify:

```bash
systemctl --user is-active bt-agent.service
```

### Tesla refuses to add the Pi as a media device

This used to recommend a "phone" class (`0x5A020C`) but that turns out
to be a trap on current Tesla firmware: Tesla pairs the device but
**only negotiates HFP**, never A2DP, and the Pi shows up only under
"Phone", not under media sources. The driver-visible failure mode is
"connection failed" on subsequent pair attempts.

The reliable class is **`0x240404` (Audio/Video → Headphones)** — Tesla
treats it as a Bluetooth speaker / media device from the first pair,
A2DP opens automatically, and the Pi appears in the car's media-source
list. Set in `config.env`:

```
BT_DEVICE_CLASS="0x240404"
```

then re-run module 09. The module appends `Class = ...` under `[General]`
if the line is missing (older builds only did `sed s|^#?Class|...|`,
which was a no-op when the default config shipped without that line).

If you have to switch from a phone class to Headphones on an existing
install, the cleanest order is:

```bash
# 1. On Tesla: Settings → Bluetooth → iPhone-Pi → Forget Device
# 2. On the Pi:
bluetoothctl remove <TESLA_MAC>
sudo sed -i 's|^Class = .*|Class = 0x240404|' /etc/bluetooth/main.conf
sudo systemctl restart bluetooth
sleep 3
bluetoothctl pairable on
bluetoothctl discoverable on
# 3. On Tesla: Add Device → iPhone-Pi → pair
```

### Tesla pairs but no audio — A2DP profile is missing

Even with the Headphones class, the *first* connection from Tesla can
land in `headset-head-unit` (HSP/HFP, mono 16 kHz). The sink format
`s16le 1ch 16000Hz` is the telltale. Fix is to trust the device and
reconnect explicitly:

```bash
bluetoothctl trust <TESLA_MAC>
bluetoothctl connect <TESLA_MAC>
```

After that, `pactl list cards | grep "Active Profile"` should report
`a2dp-sink`, the sink format becomes `s16le 2ch 48000Hz`, and Pi audio
plays through the car speakers.

The launcher's **Settings → Bluetooth & sound** does the same from the car:
**Pair & connect** pairs, trusts and connects in one go (on an already
paired device, **Connect** trusts it first), and **Play sound here** on the
car's row makes it the sound output.

### Tesla says "connection failed" when pairing

Usually one of:

1. **Pi's Discoverable window expired** — only 180 seconds by default.
   Re-arm with **Settings → Make visible** (or `bluetoothctl discoverable
   on`). Whatever pairs while the page shows *Visible* is trusted
   automatically.
2. **Stale cache on Tesla** — if the Pi was previously paired under a
   different class (e.g. you migrated from `0x5A020C` to `0x240404`),
   Tesla still has the old link key and rejects the fresh pair. Forget
   the device on Tesla first, then `bluetoothctl remove` on the Pi,
   then start a fresh discoverable window.
3. **bt-agent not registered** — `journalctl --user -u bt-agent` should
   show "Agent registered" and "Default agent requested". Restart
   `bt-agent.service` if missing.

### "Desktop icon doesn't open — pcmanfm asks Execute / Run in Terminal"

Module 15 marks the *maziX Settings* `.desktop` file trusted (`gio set …
metadata::trusted true`); pcmanfm still asks unless *Edit → Preferences →
General → Don't ask options on launch executable file* is ticked
(`quick_exec=1` in `~/.config/libfm/libfm.conf`). The icon only opens
`http://127.0.0.1:8440/mx/settings/` in the browser — you can type that in
yourself.

## Network / hotspot detection

### Carrier still detected hotspot use

Verify TTL=65 is actually applied:

```bash
sudo tcpdump -nn -v -i eth1 -c 5 'tcp port 443'
# Should show "ttl 65" on outgoing packets.
```

If TTL is 64, the rule didn't load:

```bash
sudo nft list table inet ttlfix
sudo systemctl restart nftables
```

Some carriers also detect via:

- IPv6 (HopLimit). Module 04 disables IPv6 on the tether interface.
- DNS lookups to known tether-detection endpoints. Not addressed here.
- Browser User-Agent of the hotspot client (rare, unreliable detection).

### Mac on home Wi-Fi *and* PiTesla resolves wrong

macOS uses the highest-priority service's DNS for `nslookup`. To force
PiTesla as primary, drag it to the top of *System Settings → Network →
Set Service Order*, or temporarily disable the home connection.

## DNS hijack

### `pi.your.domain` doesn't resolve from a hotspot client

Hotspot dnsmasq overrides only apply for clients that use the Pi as their
DNS server. Verify the client got the Pi's IP (default `198.51.100.1`) as
DNS via DHCP. From the Pi:

```bash
sudo cat /var/lib/NetworkManager/dnsmasq-wlan0.leases
```

Lease entries should show clients with the right IP range.

If your override isn't applied, restart the hotspot:

```bash
sudo nmcli connection down pi-hotspot
sudo nmcli connection up pi-hotspot
```

### Mac says `DNS_PROBE_FINISHED_NXDOMAIN` but the local hijack works on the Pi

The browser is doing DNS over HTTPS (Chrome Secure DNS, macOS iCloud
Private Relay, Firefox DoH, Tesla's Chromium) and asking a *public*
resolver, not the Pi. The public answer is `NXDOMAIN` because no public
record exists for the name.

Fix: publish a public DNS-only A record at Cloudflare for the hostname
pointing at the Pi's hotspot IP (default `198.51.100.1`), proxy off. TTL
60s. Then both the dnsmasq hijack and DoH return the same answer.

```bash
# Sanity check from any machine:
nslookup pi.your.domain 1.1.1.1
# ;; ANSWER: pi.your.domain. 60 IN A 198.51.100.1
```

## HTTPS leakage / certificate errors

### Every HTTPS site from a hotspot client shows CN mismatch (`NET::ERR_CERT_COMMON_NAME_INVALID`)

The :443 → :8443 nftables redirect was previously too broad: it had no
destination filter, so any 443 packet *forwarded* through the Pi was also
redirected to KasmVNC. The browser then saw the Pi's
`pi.your.domain` certificate for unrelated sites.

Already fixed — `mazix-443` (module 05, `templates/mazix-443`) always writes
the rule with a destination filter:

```nft
fib daddr type local tcp dport 443 redirect to :8443   # or :8444 / :8442
```

`fib daddr type local` matches only packets whose destination address
belongs to this host. If you're on an older checkout, rerun module 05.

### Tesla browser: `ERR_CONNECTION_REFUSED` on `pi.your.domain`, but Mac is fine

Tesla's Chromium tries `http://` before `https://` when no HSTS entry
exists. With nothing on :80 the kernel sends TCP RST and the browser
shows REFUSED. Modern Chrome/macOS use HTTPS-First and never see this.

Module 05 now ships a tiny Python redirector on :80 that returns
`301 → https://`. Verify:

```bash
systemctl status http-redirect.service
curl -sI http://pi.your.domain   # expect: HTTP/1.0 301 + Location: https://...
```

## Tesla browser refuses to connect (deep cut: Private Network Access)

If everything above is working — `:80` answers 301, `:443` reaches
KasmVNC, the cert is valid, the public DNS A record returns the right
IP, `dnsmasq` hijack returns the right IP, Mac/iPhone/laptop clients on
the hotspot all reach KasmVNC fine — and **Tesla alone** still shows
`ERR_CONNECTION_REFUSED` after browser cache clear, Wi-Fi forget+reconnect,
and a touchscreen reboot, you are hitting **Chromium's Private Network
Access (PNA) check.**

### What PNA does

When a *public* hostname (e.g. `pi.your.domain`) resolves to a *private*
IP address, Chromium silently aborts the connection without sending a
TCP SYN. The reason is a class of DNS-rebinding attacks: a malicious
public domain could resolve to a victim's LAN IP and pivot the browser
against internal services. Chromium's defence is to refuse the
transition outright.

The "private" address space Chromium recognises includes:

| Range | What |
|---|---|
| `10.0.0.0/8` | RFC 1918 |
| `172.16.0.0/12` | RFC 1918 |
| `192.168.0.0/16` | RFC 1918 |
| `100.64.0.0/10` | RFC 6598 CGNAT |
| `169.254.0.0/16` | link-local |
| `127.0.0.0/8` | loopback |
| `fc00::/7` | IPv6 ULA |

NetworkManager's `shared` mode defaults to `10.42.0.1/24` — squarely
inside RFC 1918, so Tesla's PNA implementation blocks the connection.

### How to confirm it's PNA and not something else

Run a tcpdump capture on the Pi while you trigger the request on Tesla:

```bash
sudo timeout 25 tcpdump -nn -tttt -i wlan0 -c 200 'host <tesla_ip>'
```

You'll see Tesla query DNS for the hostname (`A? pi.your.domain.`) and
get an answer (`A 10.42.0.1`) — but **no subsequent TCP SYN to that
address**. All of Tesla's TCP traffic in the capture goes to unrelated
public IPs (its own telemetry, FCM, NTP, etc.). The browser got the DNS
answer, looked at the private IP, and silently gave up.

### Fix: use a TEST-NET address for the hotspot

The fix is to put the hotspot in **RFC 5737 TEST-NET space**
(`192.0.2.0/24`, `198.51.100.0/24`, or `203.0.113.0/24`). These ranges
are:

- Not RFC 1918 → Chromium PNA treats them as public addresses.
- Reserved by IETF for documentation → no real internet host uses them.
- Not announced in BGP → no routing collisions, ever.

Default since this fix: **`198.51.100.0/24`** (TEST-NET-2), gateway
`198.51.100.1`. Set via `HOTSPOT_IP` in `config.env`; module 03 applies
it to NetworkManager as `ipv4.addresses=$HOTSPOT_IP/24`.

To roll your own deployment to this:

```bash
# 1. Update config.env
HOTSPOT_IP="198.51.100.1"

# 2. Apply
./install.sh 03-wifi-hotspot 08-dns-hijack

# 3. Update Cloudflare A record for pi.your.domain → 198.51.100.1
#    (DNS-only / proxy off)

# 4. On each client (Mac/Tesla): Wi-Fi forget + reconnect so DHCP
#    leases come from the new range.
```

### Why CGNAT (`100.64.0.0/10`) doesn't work

It's tempting to use CGNAT space (RFC 6598) because it's "not RFC 1918".
But Chromium's PNA explicitly lists `100.64/10` as private — same
treatment as `10/8`. Use TEST-NET instead.

### Why `.local` mDNS doesn't work

`.local` would be in the right "private" namespace for PNA to allow it,
but Let's Encrypt won't issue a certificate for a `.local` hostname.
You'd need a self-signed cert; Tesla's browser will refuse it without
ceremony, and HSTS preload on the real domain wouldn't apply.

### Let's Encrypt issuance fails with "DNS problem"

Cloudflare token might lack edit permission on the zone. Re-create with
"Edit zone DNS" template, *Specific zone* set to your domain. Account ID is
usually unnecessary with scoped tokens — leave `CF_ACCOUNT_ID=""`.

## Web gateway, launcher and direct streams (modules 15–17)

### What answers on :443 right now?

```bash
sudo mazix-443 status      # desktop backend, gateway state, current :443 target
sudo nginx -t              # gateway config
journalctl -u nginx -n 30
```

`mazix-443` only points `:443` at the gateway (`:8442`) when nginx passes
`nginx -t` *and* is running; otherwise it points straight at the desktop
backend, exactly like before module 15. `sudo mazix-443 apply` re-evaluates.

### A launcher tile says "Not running"

The badge polls the service through the gateway. Check the service itself:

```bash
systemctl --user status mazix-hdmi-stream     # or mazix-carplay-bridge
journalctl --user -u mazix-hdmi-stream -n 50
curl -s http://127.0.0.1:8091/status          # 8092 for CarPlay
```

### HDMI page: "Capture error … Device or resource busy"

Only one program can read the capture stick. The module 12 viewer (mpv on
the Pi desktop) is probably open — close it. The direct stream releases the
stick 5 s after the last page closes, so the viewer works again afterwards.

### HDMI picture stutters or lags behind

The stick's JPEG frames travel as they are, and the Pi's onboard Wi-Fi AP is
2.4 GHz only. 1080p30 MJPEG is roughly 30–60 Mb/s; 720p30 is comfortable.
The page always draws the newest frame and drops late ones, so this shows as
a lower frame rate, not as growing delay. Lower `HDMI_STREAM_W/H/FPS` in
`config.env` and re-run module 16. The fps / Mb/s pill (tap the screen) shows
what actually arrives.

### CarPlay page: "This browser can't decode the CarPlay video"

The page needs WebCodecs (`VideoDecoder`), which Chromium only exposes on
secure origins. Open it as `https://<DOMAIN>/` with the valid Let's Encrypt
cert — not by IP and not over `http://`. Older car firmware without
WebCodecs can still use the CarPlay kiosk through the Desktop tile.

### CarPlay page stays on "Plug in the CarPlay dongle"

- `lsusb | grep 1314` — the dongle must show up as `1314:1520` or `1314:1521`.
- The module 13 kiosk on the Pi desktop and the bridge can't share the
  dongle. The kiosk stops the bridge while it runs and restarts it when it
  closes; if a kiosk crashed, `systemctl --user start mazix-carplay-bridge`.
- Permissions: the user must be in `plugdev` (module 17 adds it; reboot
  once so the user services pick the group up).

### Settings page won't unlock

- The password is the **desktop (KasmVNC) password** — the one the Desktop
  tile asks for, stored in `~/.kasmpasswd`. Set or change it with
  `kasmvncpasswd -u pi -wo` (changing it signs the car out of Settings).
  View-only KasmVNC users (`-r`) can't unlock Settings.
- "Too many attempts": five wrong passwords lock that device out for five
  minutes. Other devices on the hotspot aren't affected.
- "The settings service is not running": `systemctl --user status
  mazix-settings`, `journalctl --user -u mazix-settings -n 50`.
- Don't want a lock at all: `SETTINGS_AUTH="off"` in `config.env`, re-run
  module 15. Anyone on the hotspot can then change settings.

### Settings: Bluetooth "not available", or the list stays empty

The service runs `bluetoothctl` as your user without a desktop session.
Check `bluetoothctl show` over SSH as that user. If it can't reach
bluetoothd, the user must be in the `bluetooth` group — module 15 adds it;
reboot once so the user services get the group.

### Settings: "Restart Pi" / "Power off" says not allowed

Those buttons use `/etc/sudoers.d/mazix-settings` (exactly `systemctl
reboot` and `systemctl poweroff`). Re-run `./install.sh 15-gateway`; check
with `sudo -l -U pi`.

### Settings: desktop switch fails with "sudo refused tesla-display"

The switch runs `sudo -n /usr/local/bin/tesla-display`, allowed by
`/etc/sudoers.d/tesla-display` from module 11. That file is written for the
user `pi`; with another user name, edit the user in it (`sudo visudo -f
/etc/sudoers.d/tesla-display`).

### Page changes don't show up in the car

The gateway serves `/mx/` with `Cache-Control: no-cache`, so a reload
revalidates. If an old copy still sticks: Controls → Service → Clear
Browser Data on the car.

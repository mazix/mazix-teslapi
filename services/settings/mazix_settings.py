#!/usr/bin/env python3
"""mazix-settings — backend of the launcher's Settings page.

Replaces the Tk "maziX TeslaPI Settings" window (old module 14). That window
only ran inside the Pi's own desktop; this is a page in the car's launcher,
next to CarPlay and HDMI:

    Tesla ─https─► gateway  /mx/settings/        static page (module 15)
                            /mx/svc/settings/…   ─► this service, 127.0.0.1:8093

Sections, and what changed compared with the Tk window:
  Bluetooth  scan · pair + trust + connect in one tap · disconnect · forget ·
             "visible to the car" for pairing from the car's side. Devices
             paired while visible are trusted automatically (no Trust button).
  Audio out  every PipeWire sink, pick one. The Tk button always took the
             *first* bluez_output sink, whichever device that was.
  Display    KasmVNC ↔ accelerated desktop through tesla-display. A switch is
             also the boot default, so the separate boot-default control is gone.
  Media      HDMI stream + CarPlay bridge options (new): writes the service's
             env file and config.env, then restarts the service.
  System     real version (not a hard-coded "v1.0"), temperature, power
             (under-voltage), network; restart / power off.

Login uses the desktop (KasmVNC) password: ~/.kasmpasswd, entries with write
or owner rights. A signed cookie keeps the car logged in for
SETTINGS_SESSION_DAYS; changing the KasmVNC password logs every browser out.
SETTINGS_AUTH=off drops the login (the hotspot's WPA2 is then the only gate).

Endpoints (loopback only):
  GET  /status                   launcher badge, no login
  GET  /api/session              {auth, authenticated, password_set}
  POST /api/login {password}     POST /api/logout
  GET  /api/bluetooth            POST /api/bluetooth {action, mac?}
  GET  /api/audio                POST /api/audio {sink}
  GET  /api/display              POST /api/display {backend}
  GET  /api/media                POST /api/media {service, values} | {service, action: "restart"}
  GET  /api/system               POST /api/system {action: "reboot" | "poweroff"}
Every POST must carry "X-Mazix: 1" — a cross-site form or image can't send it.
"""
from __future__ import annotations

import asyncio
import base64
import ctypes
import ctypes.util
import glob
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import shutil
import signal
import socket
import stat
import threading
import time
import warnings
from collections import deque

from aiohttp import ClientSession, ClientTimeout, web

log = logging.getLogger("mazix-settings")

COOKIE = "mx_session"
LOGIN_WINDOW_SEC = 300
LOGIN_MAX_FAILS = 5
MAX_BODY = 16 * 1024

MAC_RE = re.compile(r"^[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}$")
BACKENDS = ("kasmvnc", "hwaccel")


def _env_int(env, name, default):
    try:
        return int(env.get(name, default))
    except (TypeError, ValueError):
        return default


class Config:
    def __init__(self, env=None):
        env = os.environ if env is None else env
        home = env.get("HOME") or os.path.expanduser("~")
        self.env_dir = env.get("MAZIX_ENV_DIR") or os.path.join(home, ".config", "mazix")
        self.bind = env.get("SETTINGS_BIND", "127.0.0.1")
        self.port = _env_int(env, "SETTINGS_PORT", 8093)
        auth = env.get("SETTINGS_AUTH", "kasm").strip().lower()
        self.auth = auth if auth in ("kasm", "off") else "kasm"
        self.session_days = max(1, _env_int(env, "SETTINGS_SESSION_DAYS", 30))
        self.kasmpasswd = env.get("KASMPASSWD_FILE") or os.path.join(home, ".kasmpasswd")
        self.secret_file = env.get("SETTINGS_SECRET_FILE") or os.path.join(self.env_dir, "settings.secret")
        self.config_env = env.get("MAZIX_CONFIG_ENV", "")
        self.version = env.get("MAZIX_VERSION", "dev")
        self.repo_url = env.get("MAZIX_REPO_URL", "https://github.com/mazix/mazix-teslapi")
        self.hotspot_ssid = env.get("HOTSPOT_SSID", "")
        self.wifi_iface = env.get("WIFI_IFACE", "wlan0")
        self.tesla_display = env.get("TESLA_DISPLAY", "/usr/local/bin/tesla-display")
        self.display_active_file = env.get("DISPLAY_ACTIVE_FILE", "/etc/tesla-display/active")
        self.systemctl = env.get("SYSTEMCTL_PATH", "/usr/bin/systemctl")
        self.scan_seconds = max(5, _env_int(env, "SETTINGS_BT_SCAN_SEC", 20))
        self.visible_seconds = max(30, _env_int(env, "SETTINGS_BT_VISIBLE_SEC", 180))
        self.thermal_file = env.get("THERMAL_FILE", "/sys/class/thermal/thermal_zone0/temp")
        self.hdmi_status_url = env.get("HDMI_STATUS_URL", "http://127.0.0.1:8091/status")
        self.carplay_status_url = env.get("CARPLAY_STATUS_URL", "http://127.0.0.1:8092/status")


class UserError(Exception):
    """An error the page shows as-is (English + Turkish)."""

    def __init__(self, status, en, tr=None, code=None, **extra):
        super().__init__(en)
        self.status = status
        self.en = en
        self.tr = tr or en
        self.code = code
        self.extra = extra


def error_response(status, en, tr=None, code=None, **extra):
    body = {"ok": False, "error": en, "error_tr": tr or en}
    if code:
        body["code"] = code
    body.update(extra)
    return web.json_response(body, status=status, headers={"Cache-Control": "no-store"})


# --------------------------------------------------------------------------
# Running host tools
# --------------------------------------------------------------------------

def _killpg(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass


async def run(argv, timeout=10.0, stdin_data=None, merge=True, kill_on_timeout=True):
    """Run argv (no shell). Returns (returncode, output).

    127 = not installed, 124 = timed out. stderr is folded into the output
    unless merge=False (for JSON on stdout).
    """
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE if stdin_data is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT if merge else asyncio.subprocess.DEVNULL,
            start_new_session=True,
        )
    except FileNotFoundError:
        return 127, f"{argv[0]}: not installed"
    except PermissionError:
        return 126, f"{argv[0]}: permission denied"
    try:
        out, _ = await asyncio.wait_for(proc.communicate(stdin_data), timeout)
    except asyncio.TimeoutError:
        if kill_on_timeout:
            _killpg(proc)
            try:
                await asyncio.wait_for(proc.wait(), 2)
            except asyncio.TimeoutError:
                pass
        return 124, f"{argv[0]}: no answer after {timeout:.0f} s"
    return proc.returncode, (out or b"").decode("utf-8", "replace")


ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|[\x01\x02\r]")


def clean(text: str) -> str:
    return ANSI_RE.sub("", text or "")


def last_line(text: str) -> str:
    lines = [ln.strip() for ln in clean(text).splitlines() if ln.strip()]
    return lines[-1] if lines else ""


# --------------------------------------------------------------------------
# Login: ~/.kasmpasswd + signed cookie
# --------------------------------------------------------------------------

def _load_crypt():
    """crypt(3) without the 'crypt' module (removed in Python 3.13)."""
    for name in (ctypes.util.find_library("crypt"), "libcrypt.so.1", "libcrypt.so.2"):
        if not name:
            continue
        try:
            lib = ctypes.CDLL(name)
            fn = lib.crypt
        except (OSError, AttributeError):
            continue
        fn.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        fn.restype = ctypes.c_char_p
        lock = threading.Lock()   # crypt() keeps its result in a static buffer

        def _crypt(word: str, salt: str, _fn=fn, _lock=lock):
            with _lock:
                res = _fn(word.encode("utf-8"), salt.encode("utf-8"))
            return res.decode("ascii", "replace") if res else None
        return _crypt
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            import crypt as _crypt_mod  # type: ignore[import-not-found]
        return _crypt_mod.crypt
    except ImportError:
        return None


CRYPT = _load_crypt()


def parse_kasmpasswd(data: bytes):
    """[(user, hash, perms)] — same rules as KasmVNC's readkasmpasswd()."""
    entries = []
    for line in data.decode("utf-8", "replace").splitlines():
        parts = line.split(":", 2)
        if len(parts) != 3 or not parts[0] or not parts[1]:
            continue
        entries.append((parts[0], parts[1], parts[2].strip()))
    return entries


def load_secret(path: str) -> bytes:
    try:
        with open(path, "rb") as f:
            data = f.read()
        if len(data) >= 32:
            return data
    except FileNotFoundError:
        pass
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    data = secrets.token_bytes(32)
    tmp = f"{path}.tmp{os.getpid()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, path)
    return data


class Auth:
    def __init__(self, cfg: Config, crypt_fn=None):
        self.cfg = cfg
        self.secret = load_secret(cfg.secret_file)
        self.crypt = crypt_fn or CRYPT
        self.max_age = cfg.session_days * 86400
        self.failures: dict[str, deque] = {}

    @property
    def enabled(self) -> bool:
        return self.cfg.auth != "off"

    def _read(self) -> bytes:
        try:
            with open(self.cfg.kasmpasswd, "rb") as f:
                return f.read()
        except OSError:
            return b""

    def _controllers(self, data: bytes):
        # 'w' = may control the desktop, 'o' = owner. View-only users can't log in here.
        return [e for e in parse_kasmpasswd(data) if set(e[2]) & {"w", "o"}]

    def password_set(self) -> bool:
        return bool(self._controllers(self._read()))

    def check(self, password) -> bool:
        if not isinstance(password, str) or not password or len(password) > 256 or self.crypt is None:
            return False
        ok = False
        for _user, hashed, _perms in self._controllers(self._read()):
            got = self.crypt(password, hashed)
            if got and hmac.compare_digest(got.encode(), hashed.encode()):
                ok = True
        return ok

    def _fingerprint(self) -> str:
        # Bound into every cookie: a new KasmVNC password ends all sessions.
        return hashlib.sha256(self._read()).hexdigest()[:24]

    def _sig(self, exp: int, nonce: str) -> str:
        msg = f"{exp}.{nonce}.{self._fingerprint()}".encode()
        digest = hmac.new(self.secret, msg, hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest).decode().rstrip("=")

    def issue(self, now=None) -> str:
        exp = int(now if now is not None else time.time()) + self.max_age
        nonce = secrets.token_urlsafe(9)
        return f"{exp}.{nonce}.{self._sig(exp, nonce)}"

    def verify(self, token, now=None):
        """Expiry (epoch seconds) of a valid token, else None."""
        try:
            exp_s, nonce, sig = token.split(".")
            exp = int(exp_s)
        except (AttributeError, ValueError):
            return None
        if exp < (now if now is not None else time.time()):
            return None
        if not hmac.compare_digest(sig.encode(), self._sig(exp, nonce).encode()):
            return None
        return exp

    def retry_after(self, ip: str, now=None) -> float:
        now = now if now is not None else time.monotonic()
        q = self.failures.get(ip)
        if not q:
            return 0.0
        while q and now - q[0] > LOGIN_WINDOW_SEC:
            q.popleft()
        if len(q) >= LOGIN_MAX_FAILS:
            return max(1.0, LOGIN_WINDOW_SEC - (now - q[0]))
        return 0.0

    def record_failure(self, ip: str, now=None):
        if len(self.failures) > 256 and ip not in self.failures:
            self.failures.pop(next(iter(self.failures)))
        self.failures.setdefault(ip, deque()).append(now if now is not None else time.monotonic())

    def record_success(self, ip: str):
        self.failures.pop(ip, None)


def client_ip(request: web.Request) -> str:
    peer = request.remote or ""
    if peer in ("127.0.0.1", "::1"):           # nginx in front of us
        return request.headers.get("X-Real-IP", peer)
    return peer


def cookie_path(request: web.Request) -> str:
    prefix = request.headers.get("X-Forwarded-Prefix", "/")
    return prefix if prefix.startswith("/") else "/"


def set_session_cookie(resp, request, token, max_age):
    secure = request.headers.get("X-Forwarded-Proto", request.scheme) == "https"
    resp.set_cookie(COOKIE, token, max_age=max_age, path=cookie_path(request),
                    httponly=True, secure=secure, samesite="Strict")


# --------------------------------------------------------------------------
# Bluetooth (bluetoothctl)
# --------------------------------------------------------------------------

DEVICE_LINE_RE = re.compile(r"^Device\s+([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5})\s*(.*)$")
PROMPT_RE = re.compile(r"^\[[^\]]*\]#\s*")      # "[bluetooth]# " (not "[NEW] " / "[DEL] " events)
PROP_RE = re.compile(r"^[\t ]+([A-Za-z][A-Za-z0-9 ]*?):\s?(.*)$")


def yes(value) -> bool:
    return str(value or "").strip().lower().startswith("yes")


def parse_bt_devices(text: str):
    """`bluetoothctl devices` → [(MAC, name)] (order kept, duplicates dropped)."""
    seen = {}
    for raw in clean(text).splitlines():
        m = DEVICE_LINE_RE.match(PROMPT_RE.sub("", raw.strip()))
        if m:
            seen.setdefault(m.group(1).upper(), m.group(2).strip())
    return list(seen.items())


def parse_bt_props(text: str) -> dict:
    """Indented `Key: value` lines of `bluetoothctl show` / `info`."""
    props: dict = {}
    for raw in clean(text).splitlines():
        m = PROP_RE.match(raw)
        if not m:
            continue
        key, val = m.group(1).strip(), m.group(2).strip()
        if key == "UUID":
            props.setdefault("UUIDs", []).append(val)
        else:
            props.setdefault(key, val)
    return props


def _rssi(value):
    if not value:
        return None
    m = re.search(r"\((-?\d+)\)", value) or re.match(r"\s*(-?\d+)\s*$", value)
    return int(m.group(1)) if m else None


def bt_device(mac: str, listed_name: str, props: dict) -> dict:
    dashed = mac.replace(":", "-")
    name = props.get("Alias") or listed_name or props.get("Name") or ""
    if name.upper() == dashed:               # BlueZ uses the address when there's no name
        name = props.get("Name") or ""
    uuids = " ".join(props.get("UUIDs", [])).lower()
    icon = props.get("Icon", "")
    return {
        "mac": mac,
        "name": name,
        "paired": yes(props.get("Paired")),
        "trusted": yes(props.get("Trusted")),
        "connected": yes(props.get("Connected")),
        "icon": icon,
        "rssi": _rssi(props.get("RSSI")),
        "audio": "0000110b" in uuids or "audio sink" in uuids or icon.startswith("audio"),
    }


def bt_ok(rc: int, out: str, marker: str) -> bool:
    text = clean(out)
    if marker in text:
        return True
    return rc == 0 and not re.search(r"Failed|not available|Error|No default controller", text)


class Bluetooth:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.scan_until = 0.0
        self.visible_until = 0.0
        self._scan_task = None
        self._visible_task = None
        self._lock = asyncio.Lock()
        self.busy = None
        self.trust_poll = 3.0
        self._paired_before: set = set()
        self.auto_trusted: list = []

    async def ctl(self, *args, timeout=8.0):
        return await run(["bluetoothctl", *args], timeout=timeout)

    def scanning(self) -> bool:
        return time.monotonic() < self.scan_until

    async def adapter(self):
        rc, out = await self.ctl("show", timeout=5)
        if rc == 127:
            return None, "bluetoothctl is not installed"
        props = parse_bt_props(out)
        if rc != 0 or "Powered" not in props:
            return None, last_line(out) or "No Bluetooth adapter"
        return props, ""

    async def devices(self):
        rc, out = await self.ctl("devices", timeout=5)
        listed = parse_bt_devices(out) if rc == 0 else []
        sem = asyncio.Semaphore(6)

        async def one(mac, name):
            async with sem:
                irc, info = await self.ctl("info", mac, timeout=5)
            return bt_device(mac, name, parse_bt_props(info) if irc == 0 else {})

        return list(await asyncio.gather(*(one(m, n) for m, n in listed)))

    async def state(self) -> dict:
        props, why = await self.adapter()
        if props is None:
            return {"available": False, "reason": why, "devices": [], "hidden": 0}
        devices = await self.devices()
        shown = [d for d in devices if d["name"] or d["paired"] or d["connected"]]
        # connected, then paired (by name), then new ones by signal strength
        shown.sort(key=lambda d: (not d["connected"], not d["paired"],
                                  0 if d["paired"] else -(d["rssi"] if d["rssi"] is not None else -999),
                                  d["name"].lower()))
        now = time.monotonic()
        return {
            "available": True,
            "powered": yes(props.get("Powered")),
            "alias": props.get("Alias", ""),
            "discoverable": yes(props.get("Discoverable")),
            "visible_left": max(0, round(self.visible_until - now)),
            "scanning": self.scanning(),
            "scan_left": max(0, round(self.scan_until - now)),
            "busy": self.busy,
            "devices": shown,
            "hidden": len(devices) - len(shown),
        }

    # ---- scanning: discovery lives as long as the bluetoothctl that asked for it

    async def start_scan(self):
        self.scan_until = time.monotonic() + self.cfg.scan_seconds
        if self._scan_task is None or self._scan_task.done():
            self._scan_task = asyncio.create_task(self._scan())

    def stop_scan(self):
        self.scan_until = 0.0

    async def _end_scan(self):
        self.stop_scan()
        task = self._scan_task
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), 6)
            except asyncio.TimeoutError:
                pass

    async def _scan(self):
        try:
            proc = await asyncio.create_subprocess_exec(
                "bluetoothctl", stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                start_new_session=True)
        except FileNotFoundError:
            self.scan_until = 0.0
            return
        try:
            proc.stdin.write(b"power on\nscan on\n")
            await proc.stdin.drain()
            while self.scanning() and proc.returncode is None:
                await asyncio.sleep(min(0.5, max(0.05, self.scan_until - time.monotonic())))
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            self.scan_until = 0.0
            try:
                proc.stdin.write(b"scan off\nquit\n")
                await proc.stdin.drain()
                proc.stdin.close()
            except (BrokenPipeError, ConnectionResetError, RuntimeError):
                pass
            try:
                await asyncio.wait_for(proc.wait(), 5)
            except asyncio.TimeoutError:
                _killpg(proc)
            if self.scanning():                 # Scan tapped again while this one was closing
                self._scan_task = asyncio.get_running_loop().create_task(self._scan())

    # ---- visible: the car pairs from its side; bt-agent (module 09) accepts

    async def make_visible(self):
        rc1, out1 = await self.ctl("pairable", "on")
        rc2, out2 = await self.ctl("discoverable", "on")
        if not bt_ok(rc2, out2, "succeeded"):
            return False, last_line(out2) or last_line(out1) or "discoverable on failed"
        if self._visible_task is None or self._visible_task.done():
            self._paired_before = {d["mac"] for d in await self.devices() if d["paired"]}
            self._visible_task = asyncio.create_task(self._trust_new_pairings())
        self.visible_until = time.monotonic() + self.cfg.visible_seconds
        return True, "visible"

    async def _trust_new_pairings(self):
        """While the Pi is visible, trust what pairs with it from the car's
        side — what the Tk window's separate Trust button was for. Devices
        that were already paired before are left alone."""
        try:
            while True:
                await asyncio.sleep(self.trust_poll)
                if time.monotonic() >= self.visible_until:
                    break
                for d in await self.devices():
                    if d["paired"] and not d["trusted"] and d["mac"] not in self._paired_before:
                        rc, out = await self.ctl("trust", d["mac"])
                        if bt_ok(rc, out, "trust succeeded"):
                            log.info("trusted newly paired %s (%s)", d["mac"], d["name"])
                            self.auto_trusted.append(d["mac"])
        except Exception:                                  # noqa: BLE001 — best effort
            log.exception("auto-trust loop failed")
        finally:
            self.visible_until = 0.0

    # ---- device actions

    async def action(self, action: str, mac=None):
        if action == "scan":
            await self.start_scan()
            return True, "scanning"
        if action == "stop-scan":
            self.stop_scan()
            return True, "stopped"
        if action == "visible":
            return await self.make_visible()
        if action == "power-on":
            rc, out = await self.ctl("power", "on")
            return bt_ok(rc, out, "succeeded"), last_line(out)
        if action not in ("connect", "disconnect", "forget"):
            raise UserError(400, f"Unknown Bluetooth action: {action}", f"Bilinmeyen Bluetooth işlemi: {action}")
        if not isinstance(mac, str) or not MAC_RE.match(mac):
            raise UserError(400, "Bad device address.", "Geçersiz cihaz adresi.")
        mac = mac.upper()
        if self._lock.locked():
            raise UserError(409, "Another Bluetooth action is still running.",
                            "Başka bir Bluetooth işlemi sürüyor.")
        async with self._lock:
            self.busy = {"mac": mac, "action": action}
            try:
                if action == "connect":
                    return await self._connect(mac)
                if action == "disconnect":
                    rc, out = await self.ctl("disconnect", mac, timeout=15)
                    return bt_ok(rc, out, "Successful disconnected"), last_line(out)
                rc, out = await self.ctl("remove", mac, timeout=15)
                return bt_ok(rc, out, "has been removed"), last_line(out)
            finally:
                self.busy = None

    async def _connect(self, mac: str):
        rc, info = await self.ctl("info", mac, timeout=5)
        props = parse_bt_props(info) if rc == 0 else {}
        if not yes(props.get("Paired")):
            await self._end_scan()              # BlueZ pairs more reliably without discovery
            rc, out = await self.ctl("pair", mac, timeout=45)
            if not (bt_ok(rc, out, "Pairing successful") or "AlreadyExists" in out):
                return False, last_line(out) or "Pairing failed"
        if not yes(props.get("Trusted")):
            await self.ctl("trust", mac)
        rc, out = await self.ctl("connect", mac, timeout=30)
        return bt_ok(rc, out, "Connection successful"), last_line(out)


# --------------------------------------------------------------------------
# Audio output (pactl → pipewire-pulse)
# --------------------------------------------------------------------------

BT_SINK_RE = re.compile(r"^bluez_(?:output|sink)\.([0-9A-Fa-f]{2}(?:_[0-9A-Fa-f]{2}){5})")


def sink_entry(name: str, description: str = "", state: str = "") -> dict:
    m = BT_SINK_RE.match(name)
    return {
        "name": name,
        "description": description or name,
        "state": (state or "").lower(),
        "bluetooth": bool(m),
        "mac": m.group(1).replace("_", ":").upper() if m else None,
    }


def parse_sinks_json(text: str):
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, list):
        return None
    return [sink_entry(s.get("name", ""), s.get("description", ""), s.get("state", ""))
            for s in data if isinstance(s, dict) and s.get("name")]


def parse_sinks_short(text: str):
    sinks = []
    for line in text.splitlines():
        cols = line.split("\t")
        if len(cols) >= 2 and cols[1].strip():
            sinks.append(sink_entry(cols[1].strip(), "", cols[4].strip() if len(cols) > 4 else ""))
    return sinks


class Audio:
    async def sinks(self):
        rc, out = await run(["pactl", "-f", "json", "list", "sinks"], timeout=5, merge=False)
        sinks = parse_sinks_json(out) if rc == 0 else None
        if sinks is None:
            rc, out = await run(["pactl", "list", "short", "sinks"], timeout=5, merge=False)
            if rc != 0:
                return None
            sinks = parse_sinks_short(out)
        return [s for s in sinks if s["name"] != "auto_null"]

    async def default_sink(self) -> str:
        rc, out = await run(["pactl", "get-default-sink"], timeout=5, merge=False)
        if rc == 0 and out.strip():
            return out.strip().splitlines()[-1]
        rc, out = await run(["pactl", "info"], timeout=5, merge=False)
        m = re.search(r"^Default Sink:\s*(\S+)", out, re.M) if rc == 0 else None
        return m.group(1) if m else ""

    async def state(self) -> dict:
        sinks = await self.sinks()
        if sinks is None:
            return {"available": False, "default": "", "sinks": []}
        default = await self.default_sink()
        for s in sinks:
            s["default"] = s["name"] == default
        return {"available": True, "default": default, "sinks": sinks}

    async def set_default(self, name) -> str:
        sinks = await self.sinks() or []
        if not isinstance(name, str) or name not in {s["name"] for s in sinks}:
            raise UserError(400, "That audio output is not available.", "Bu ses çıkışı mevcut değil.")
        rc, out = await run(["pactl", "set-default-sink", name], timeout=5)
        if rc != 0:
            raise UserError(500, f"pactl failed: {last_line(out)}", f"pactl başarısız: {last_line(out)}")
        return name


# --------------------------------------------------------------------------
# Display backend (tesla-display, module 11)
# --------------------------------------------------------------------------

def _first_word(out: str) -> str:
    words = clean(out).split()
    return words[0] if words else "unknown"


class Display:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.lock = asyncio.Lock()
        self.last = None

    def installed(self) -> bool:
        return os.access(self.cfg.tesla_display, os.X_OK)

    def active(self) -> str:
        try:
            with open(self.cfg.display_active_file) as f:
                value = f.read().strip()
        except OSError:
            value = ""
        return value if value in BACKENDS else "kasmvnc"

    async def state(self) -> dict:
        async def unit_state(*args):
            _rc, out = await run(["systemctl", *args], timeout=5)
            return _first_word(out)

        kasm, x11, ws, nginx = await asyncio.gather(
            unit_state("--user", "is-active", "kasmvnc.service"),
            unit_state("is-active", "x11vnc.service"),
            unit_state("is-active", "websockify-tls.service"),
            unit_state("is-active", "nginx.service"),
        )
        return {
            "installed": self.installed(),
            "active": self.active(),
            "switching": self.lock.locked(),
            "services": {"kasmvnc": kasm, "x11vnc": x11, "websockify": ws, "gateway": nginx},
            "last": self.last,
        }

    async def switch(self, backend):
        if backend not in BACKENDS:
            raise UserError(400, "Unknown desktop backend.", "Bilinmeyen masaüstü türü.")
        if not self.installed():
            raise UserError(409, "Only KasmVNC is installed (module 11 adds the accelerated desktop).",
                            "Yalnızca KasmVNC kurulu (hızlandırılmış masaüstünü modül 11 ekler).")
        if self.lock.locked():
            raise UserError(409, "A switch is already running.", "Zaten bir geçiş sürüyor.")
        async with self.lock:
            # tesla-display stops/starts services as root; never kill it half-way.
            rc, out = await run(["sudo", "-n", self.cfg.tesla_display, "switch", backend],
                                timeout=90, kill_on_timeout=False)
        ok = rc == 0 and self.active() == backend
        msg = last_line(out) or ("done" if ok else "failed")
        if rc != 0 and re.search(r"password is required|a terminal is required|not allowed", out):
            msg = "sudo refused tesla-display — re-run ./install.sh 11-hwaccel-display"
        self.last = {"ok": ok, "backend": backend, "message": msg, "at": int(time.time())}
        return ok, msg


# --------------------------------------------------------------------------
# Media services (modules 16 / 17): env file + config.env + restart
# --------------------------------------------------------------------------

ENV_LINE_RE = re.compile(r"^(?P<lead>\s*(?:export\s+)?)(?P<key>[A-Za-z_][A-Za-z0-9_]*)=(?P<rest>.*)$")


def split_env_value(rest: str, shell: bool):
    """Value part of KEY=… → (value, quote, trailer).

    shell=True (config.env, sourced by bash): a bare value ends at blanks and
    may be followed by "  # comment". shell=False (systemd EnvironmentFile):
    a bare value is the rest of the line.
    """
    if rest[:1] in ('"', "'"):
        q = rest[0]
        end = rest.find(q, 1)
        if end == -1:
            return rest[1:], q, ""
        return rest[1:end], q, rest[end + 1:]
    if not shell:
        return rest.strip(), "", ""
    m = re.match(r"([^\s#]*)(.*)$", rest)
    return m.group(1), "", m.group(2)


def read_env_text(text: str, shell: bool) -> dict:
    values = {}
    for line in text.splitlines():
        m = ENV_LINE_RE.match(line)
        if m:
            values[m.group("key")] = split_env_value(m.group("rest"), shell)[0]
    return values


def _fmt_value(value: str, quote: str) -> str:
    if quote:
        return f"{quote}{value}{quote}"
    if not value or re.search(r"\s", value):
        return f'"{value}"'
    return value


def update_env_text(text: str, updates: dict, shell: bool) -> str:
    """Rewrite KEY=… lines in place (comments, order and quoting kept);
    keys the file doesn't have yet are appended."""
    out, seen = [], set()
    for line in text.splitlines():
        m = ENV_LINE_RE.match(line)
        if m and m.group("key") in updates:
            key = m.group("key")
            _old, quote, trailer = split_env_value(m.group("rest"), shell)
            out.append(f"{m.group('lead')}{key}={_fmt_value(updates[key], quote)}{trailer}")
            seen.add(key)
        else:
            out.append(line)
    missing = [k for k in updates if k not in seen]
    if missing:
        if out and out[-1].strip():
            out.append("")
        out.append("# Set from the Settings page")
        out.extend(f"{k}={_fmt_value(updates[k], '')}" for k in missing)
    return "\n".join(out) + "\n"


def write_file_keeping_mode(path: str, text: str):
    """Atomic replace that keeps mode/owner; in place if the directory is read-only."""
    st = os.stat(path)
    mode = stat.S_IMODE(st.st_mode)
    if os.path.islink(path):
        with open(path, "w") as f:
            f.write(text)
        return
    tmp = os.path.join(os.path.dirname(path) or ".", f".{os.path.basename(path)}.mx{os.getpid()}")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    except PermissionError:
        with open(path, "w") as f:
            f.write(text)
        return
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        try:
            os.chown(tmp, st.st_uid, st.st_gid)
        except PermissionError:
            pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _opts(values):
    return [{"value": str(v), "label": str(v)} for v in values]


def _opts_tr(triples):
    return [{"value": v, "label": en, "label_tr": tr} for v, en, tr in triples]


def _with_current(options, current):
    if current and current not in {o["value"] for o in options}:
        options = [{"value": current, "label": current}] + options
    return options


def _size_sort(sizes):
    def key(s):
        w, h = (int(x) for x in s.split("x"))
        return (-w * h, -w)
    return sorted(set(sizes), key=key)


HDMI_FALLBACK_SIZES = ["1920x1080", "1280x720", "1024x768", "800x600", "640x480"]
HDMI_FALLBACK_FPS = [60, 30, 25, 20, 15]
HDMI_AUDIO_OPTS = [("bt", "Bluetooth", "Bluetooth"),
                   ("browser", "In the page", "Sayfada"),
                   ("off", "Off", "Kapalı")]
CARPLAY_SIZES = ["1920x1080", "1600x900", "1280x720", "1024x600", "800x480"]
CARPLAY_AUDIO_OPTS = [("pipewire", "Bluetooth", "Bluetooth"),
                      ("browser", "In the page", "Sayfada"),
                      ("both", "Both", "İkisi de"),
                      ("off", "Off", "Kapalı")]
CARPLAY_WIFI_OPTS = [("5ghz", "5 GHz", "5 GHz"), ("2.4ghz", "2.4 GHz", "2,4 GHz")]
CARPLAY_HAND_OPTS = [("lhd", "Left-hand drive", "Direksiyon solda"),
                     ("rhd", "Right-hand drive", "Direksiyon sağda")]
NAME_RE = re.compile(r"^[\w .\-]{1,24}$")


def parse_v4l2_formats(text: str) -> dict:
    """`v4l2-ctl --list-formats-ext` → {"WxH": {fps, …}} for the MJPG format."""
    sizes: dict = {}
    fourcc, cur = None, None
    for raw in text.splitlines():
        s = raw.strip()
        m = re.match(r"^(?:\[\d+\]:|Pixel Format\s*:)\s*'(\w{3,4})'", s)
        if m:
            fourcc, cur = m.group(1), None
            continue
        if fourcc != "MJPG":
            continue
        m = re.match(r"^Size:\s*Discrete\s+(\d+)x(\d+)", s)
        if m:
            cur = f"{m.group(1)}x{m.group(2)}"
            sizes.setdefault(cur, set())
            continue
        m = re.match(r"^Interval:\s*Discrete\s+[\d.]+s\s+\(([\d.]+)\s*fps\)", s)
        if m and cur:
            sizes[cur].add(int(round(float(m.group(1)))))
    return sizes


def _natural_key(path: str):
    m = re.search(r"(\d+)$", path)
    return int(m.group(1)) if m else 0


class MediaService:
    def __init__(self, sid, title, title_tr, unit, env_name, status_url, defaults, size_keys):
        self.id = sid
        self.title = title
        self.title_tr = title_tr
        self.unit = unit
        self.env_name = env_name
        self.status_url = status_url
        self.defaults = defaults
        self.size_keys = size_keys


class Media:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.services = {
            "hdmi": MediaService(
                "hdmi", "HDMI", "HDMI", "mazix-hdmi-stream.service", "hdmi-stream.env",
                cfg.hdmi_status_url,
                {"HDMI_DEV": "auto", "HDMI_STREAM_W": "1280", "HDMI_STREAM_H": "720",
                 "HDMI_STREAM_FPS": "30", "HDMI_AUDIO": "bt"},
                ("HDMI_STREAM_W", "HDMI_STREAM_H")),
            "carplay": MediaService(
                "carplay", "CarPlay", "CarPlay", "mazix-carplay-bridge.service", "carplay-bridge.env",
                cfg.carplay_status_url,
                {"CARPLAY_W": "1280", "CARPLAY_H": "720", "CARPLAY_FPS": "30", "CARPLAY_DPI": "160",
                 "CARPLAY_AUDIO": "pipewire", "CARPLAY_WIFI": "5ghz", "CARPLAY_HAND": "lhd",
                 "CARPLAY_NAME": "maziX"},
                ("CARPLAY_W", "CARPLAY_H")),
        }
        self._probe = (0.0, None, None)
        self._busy = set()

    def env_path(self, svc: MediaService) -> str:
        return os.path.join(self.cfg.env_dir, svc.env_name)

    def installed(self, svc: MediaService) -> bool:
        return os.path.isfile(self.env_path(svc))

    def values(self, svc: MediaService) -> dict:
        vals = dict(svc.defaults)
        try:
            with open(self.env_path(svc)) as f:
                found = read_env_text(f.read(), shell=False)
        except OSError:
            found = {}
        vals.update({k: v for k, v in found.items() if k in vals and v != ""})
        return vals

    async def probe_hdmi(self, configured: str):
        """MJPG sizes/fps of the capture stick (cached 30 s)."""
        at, dev, modes = self._probe
        if time.monotonic() - at < 30 and dev is not None:
            return dev, modes
        if configured and configured != "auto":
            candidates = [configured]
        else:
            candidates = sorted(glob.glob("/dev/video*"), key=_natural_key)[:12]
        dev, modes = "", {}
        for cand in candidates:
            rc, out = await run(["v4l2-ctl", "-d", cand, "--list-formats-ext"], timeout=3)
            if rc != 0:
                continue
            found = parse_v4l2_formats(out)
            if found:
                dev, modes = cand, found
                break
        self._probe = (time.monotonic(), dev, modes)
        return dev, modes

    async def fields(self, svc: MediaService, vals: dict) -> list:
        if svc.id == "hdmi":
            dev, modes = await self.probe_hdmi(vals.get("HDMI_DEV", "auto"))
            sizes = _size_sort(modes) if modes else HDMI_FALLBACK_SIZES
            fps = sorted({f for s in modes.values() for f in s if f > 0}, reverse=True) if modes else []
            fps = fps or HDMI_FALLBACK_FPS
            size = f"{vals['HDMI_STREAM_W']}x{vals['HDMI_STREAM_H']}"
            hint = (f"Sizes {dev} offers", f"{dev} kartının desteklediği boyutlar") if dev else \
                   ("Capture stick not plugged in — common sizes", "Yakalama kartı takılı değil — yaygın boyutlar")
            return [
                {"key": "size", "type": "choice", "label": "Resolution", "label_tr": "Çözünürlük",
                 "options": _with_current(_opts(sizes), size), "value": size,
                 "hint": hint[0], "hint_tr": hint[1]},
                {"key": "HDMI_STREAM_FPS", "type": "choice", "label": "Frame rate", "label_tr": "Kare hızı",
                 "options": _with_current(_opts(fps), vals["HDMI_STREAM_FPS"]), "value": vals["HDMI_STREAM_FPS"],
                 "hint": "Lower it if the picture stutters on 2.4 GHz Wi-Fi",
                 "hint_tr": "2,4 GHz Wi-Fi'da görüntü takılırsa düşür"},
                {"key": "HDMI_AUDIO", "type": "choice", "label": "Sound", "label_tr": "Ses",
                 "options": _with_current(_opts_tr(HDMI_AUDIO_OPTS), vals["HDMI_AUDIO"]),
                 "value": vals["HDMI_AUDIO"]},
            ]
        size = f"{vals['CARPLAY_W']}x{vals['CARPLAY_H']}"
        return [
            {"key": "size", "type": "choice", "label": "Resolution", "label_tr": "Çözünürlük",
             "options": _with_current(_opts(CARPLAY_SIZES), size), "value": size},
            {"key": "CARPLAY_FPS", "type": "choice", "label": "Frame rate", "label_tr": "Kare hızı",
             "options": _with_current(_opts([60, 30]), vals["CARPLAY_FPS"]), "value": vals["CARPLAY_FPS"]},
            {"key": "CARPLAY_DPI", "type": "choice", "label": "Icon size (DPI)", "label_tr": "Simge boyutu (DPI)",
             "options": _with_current(_opts([120, 140, 160, 180, 200, 240]), vals["CARPLAY_DPI"]),
             "value": vals["CARPLAY_DPI"], "hint": "Bigger = larger CarPlay icons",
             "hint_tr": "Büyük değer = daha iri CarPlay simgeleri"},
            {"key": "CARPLAY_AUDIO", "type": "choice", "label": "Sound", "label_tr": "Ses",
             "options": _with_current(_opts_tr(CARPLAY_AUDIO_OPTS), vals["CARPLAY_AUDIO"]),
             "value": vals["CARPLAY_AUDIO"]},
            {"key": "CARPLAY_WIFI", "type": "choice", "label": "Dongle Wi-Fi", "label_tr": "Dongle Wi-Fi",
             "options": _with_current(_opts_tr(CARPLAY_WIFI_OPTS), vals["CARPLAY_WIFI"]),
             "value": vals["CARPLAY_WIFI"]},
            {"key": "CARPLAY_HAND", "type": "choice", "label": "Layout", "label_tr": "Yerleşim",
             "options": _with_current(_opts_tr(CARPLAY_HAND_OPTS), vals["CARPLAY_HAND"]),
             "value": vals["CARPLAY_HAND"]},
            {"key": "CARPLAY_NAME", "type": "text", "label": "Name on the phone", "label_tr": "Telefonda görünen ad",
             "value": vals["CARPLAY_NAME"], "maxlength": 24,
             "hint": "Letters, digits, space, . _ -", "hint_tr": "Harf, rakam, boşluk, . _ -"},
        ]

    async def live_status(self, svc: MediaService):
        try:
            async with ClientSession(timeout=ClientTimeout(total=1.5)) as s:
                async with s.get(svc.status_url) as r:
                    if r.status == 200:
                        return await r.json(content_type=None)
        except Exception:                                  # noqa: BLE001 — not running = None
            return None
        return None

    async def state(self) -> dict:
        async def one(svc):
            if not self.installed(svc):
                return {"id": svc.id, "title": svc.title, "title_tr": svc.title_tr, "installed": False}
            vals = self.values(svc)
            fields, live = await asyncio.gather(self.fields(svc, vals), self.live_status(svc))
            return {"id": svc.id, "title": svc.title, "title_tr": svc.title_tr, "installed": True,
                    "unit": svc.unit, "fields": fields, "busy": svc.id in self._busy,
                    "badge": (live or {}).get("badge")
                    or {"level": "off", "text": "Not running", "text_tr": "Çalışmıyor"}}
        return {"services": list(await asyncio.gather(*(one(s) for s in self.services.values())))}

    def _service(self, sid) -> MediaService:
        svc = self.services.get(sid) if isinstance(sid, str) else None
        if svc is None:
            raise UserError(404, "Unknown media service.", "Bilinmeyen medya servisi.")
        if not self.installed(svc):
            raise UserError(409, f"{svc.title} is not installed.", f"{svc.title_tr} kurulu değil.")
        return svc

    async def validate(self, svc: MediaService, incoming) -> dict:
        if not isinstance(incoming, dict):
            raise UserError(400, "Bad settings.", "Geçersiz ayarlar.")
        vals = self.values(svc)
        fields = {f["key"]: f for f in await self.fields(svc, vals)}
        unknown = sorted(set(incoming) - set(fields))
        if unknown:
            raise UserError(400, f"Unknown setting: {unknown[0]}", f"Bilinmeyen ayar: {unknown[0]}")
        updates = {}
        for key, raw in incoming.items():
            f = fields[key]
            value = str(raw).strip()
            if f["type"] == "choice":
                if value not in {o["value"] for o in f["options"]}:
                    raise UserError(400, f"{f['label']}: invalid choice.", f"{f['label_tr']}: geçersiz seçim.")
            elif not NAME_RE.match(value):
                raise UserError(400, f"{f['label']}: {f['hint']}", f"{f['label_tr']}: {f['hint_tr']}")
            if key == "size":
                m = re.fullmatch(r"(\d{3,4})x(\d{3,4})", value)
                if not m:
                    raise UserError(400, "Resolution: invalid.", "Çözünürlük: geçersiz.")
                updates[svc.size_keys[0]], updates[svc.size_keys[1]] = m.group(1), m.group(2)
            else:
                updates[key] = value
        return {k: v for k, v in updates.items() if vals.get(k) != v}

    def sync_config_env(self, updates: dict) -> str:
        path = self.cfg.config_env
        if not path or not os.path.isfile(path):
            return "missing"
        try:
            with open(path) as f:
                text = f.read()
            new = update_env_text(text, updates, shell=True)
            if new == text:
                return "unchanged"
            write_file_keeping_mode(path, new)
            return "updated"
        except PermissionError:
            return "read-only"
        except OSError as e:
            log.warning("config.env update failed: %s", e)
            return "error"

    async def restart(self, svc: MediaService):
        rc, out = await run(["systemctl", "--user", "restart", svc.unit], timeout=30)
        return rc == 0, last_line(out)

    async def save(self, sid, incoming) -> dict:
        svc = self._service(sid)
        if svc.id in self._busy:
            raise UserError(409, f"{svc.title} is restarting.", f"{svc.title_tr} yeniden başlıyor.")
        updates = await self.validate(svc, incoming)
        if not updates:
            return {"ok": True, "changed": False}
        self._busy.add(svc.id)
        try:
            path = self.env_path(svc)
            with open(path) as f:
                text = f.read()
            write_file_keeping_mode(path, update_env_text(text, updates, shell=False))
            config_env = self.sync_config_env(updates)
            restarted, msg = await self.restart(svc)
        finally:
            self._busy.discard(svc.id)
        log.info("%s settings changed: %s (config.env: %s, restart: %s)", svc.id, updates, config_env, restarted)
        return {"ok": restarted, "changed": True, "updated": updates, "config_env": config_env,
                "restarted": restarted, "message": msg}

    async def restart_only(self, sid) -> dict:
        svc = self._service(sid)
        if svc.id in self._busy:
            raise UserError(409, f"{svc.title} is restarting.", f"{svc.title_tr} yeniden başlıyor.")
        self._busy.add(svc.id)
        try:
            ok, msg = await self.restart(svc)
        finally:
            self._busy.discard(svc.id)
        return {"ok": ok, "restarted": ok, "message": msg}


# --------------------------------------------------------------------------
# System info + power
# --------------------------------------------------------------------------

def decode_throttled(value: int) -> dict:
    """vcgencmd get_throttled bit field (Raspberry Pi firmware)."""
    return {
        "raw": f"0x{value:x}",
        "undervoltage_now": bool(value & 0x1),
        "capped_now": bool(value & 0x2),
        "throttled_now": bool(value & 0x4),
        "temp_limit_now": bool(value & 0x8),
        "undervoltage_seen": bool(value & 0x10000),
        "capped_seen": bool(value & 0x20000),
        "throttled_seen": bool(value & 0x40000),
        "temp_limit_seen": bool(value & 0x80000),
    }


def read_first(path: str) -> str:
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def parse_meminfo(text: str) -> dict:
    vals = {}
    for line in text.splitlines():
        m = re.match(r"^(\w+):\s+(\d+)\s*kB", line)
        if m:
            vals[m.group(1)] = int(m.group(2)) * 1024
    return {"total": vals.get("MemTotal"), "available": vals.get("MemAvailable")}


class System:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._cache = {}
        self.pending = None
        self._power_task = None

    async def _cached(self, key, ttl, coro_fn):
        at, value = self._cache.get(key, (0.0, None))
        if time.monotonic() - at < ttl:
            return value
        value = await coro_fn()
        self._cache[key] = (time.monotonic(), value)
        return value

    def temperature(self):
        raw = read_first(self.cfg.thermal_file)
        try:
            return round(int(raw) / 1000.0, 1)
        except ValueError:
            return None

    async def throttled(self):
        async def probe():
            rc, out = await run(["vcgencmd", "get_throttled"], timeout=3)
            m = re.search(r"throttled=(0x[0-9a-fA-F]+)", out) if rc == 0 else None
            return decode_throttled(int(m.group(1), 16)) if m else None
        return await self._cached("throttled", 3, probe)

    async def network(self) -> dict:
        rc, out = await run(["ip", "-j", "route", "show", "default"], timeout=3, merge=False)
        upstream = ""
        try:
            routes = json.loads(out) if rc == 0 else []
            upstream = routes[0].get("dev", "") if routes else ""
        except (ValueError, AttributeError, IndexError):
            pass
        rc, out = await run(["ip", "-j", "-4", "addr", "show"], timeout=3, merge=False)
        addresses = []
        try:
            for iface in json.loads(out) if rc == 0 else []:
                if iface.get("ifname") == "lo":
                    continue
                for a in iface.get("addr_info", []):
                    if a.get("local"):
                        addresses.append({"iface": iface.get("ifname", ""), "ip": a["local"]})
        except (ValueError, AttributeError, TypeError):
            pass
        clients = None
        rc, out = await run(["iw", "dev", self.cfg.wifi_iface, "station", "dump"], timeout=3)
        if rc == 0:
            clients = sum(1 for ln in out.splitlines() if ln.startswith("Station "))
        return {"ssid": self.cfg.hotspot_ssid, "clients": clients,
                "upstream": upstream, "addresses": addresses}

    async def state(self) -> dict:
        throttled, net = await asyncio.gather(self.throttled(), self.network())
        try:
            uptime = int(float(read_first("/proc/uptime").split()[0]))
        except (ValueError, IndexError):
            uptime = None
        try:
            load = [round(x, 2) for x in os.getloadavg()]
        except OSError:
            load = None
        du = shutil.disk_usage("/")
        return {
            "version": self.cfg.version,
            "repo": self.cfg.repo_url,
            "hostname": socket.gethostname(),
            "uptime": uptime,
            "temperature": self.temperature(),
            "throttled": throttled,
            "load": load,
            "memory": parse_meminfo(read_first("/proc/meminfo")),
            "disk": {"total": du.total, "free": du.free},
            "network": net,
            "pending": self.pending,
        }

    async def badge(self) -> dict:
        temp = self.temperature()
        thr = await self.throttled()
        t = f"{temp:.0f} °C" if temp is not None else ""
        if thr and thr["undervoltage_now"]:
            return {"level": "warn", "text": "Low voltage!", "text_tr": "Düşük voltaj!"}
        if temp is not None and temp >= 80:
            return {"level": "warn", "text": f"Hot · {t}", "text_tr": f"Sıcak · {t}"}
        if thr and thr["undervoltage_seen"]:
            return {"level": "warn", "text": f"{t} · voltage dipped".strip(" ·"),
                    "text_tr": f"{t} · voltaj düştü".strip(" ·")}
        return {"level": "ok", "text": t or "Ready", "text_tr": t or "Hazır"}

    async def power(self, action) -> None:
        if action not in ("reboot", "poweroff"):
            raise UserError(400, "Unknown action.", "Bilinmeyen işlem.")
        if self.pending:
            raise UserError(409, "Already shutting down.", "Zaten kapanıyor.")
        argv = ["sudo", "-n", self.cfg.systemctl, action]
        # Ask sudo first, so the page hears about a missing sudoers rule.
        rc, out = await run(["sudo", "-n", "-l", self.cfg.systemctl, action], timeout=5)
        if rc != 0:
            raise UserError(403, "Not allowed: re-run ./install.sh 15-gateway (adds the sudo rule).",
                            "İzin yok: ./install.sh 15-gateway'i yeniden çalıştır (sudo kuralını ekler).")
        self.pending = action
        log.warning("%s requested from the Settings page", action)

        async def later():
            await asyncio.sleep(1.5)          # let the HTTP answer reach the car first
            rc, out = await run(argv, timeout=20)
            if rc != 0:
                log.error("%s failed: %s", action, last_line(out))
                self.pending = None
        self._power_task = asyncio.get_running_loop().create_task(later())


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------

PUBLIC_PATHS = {"/status", "/healthz", "/api/session", "/api/login", "/api/logout"}


async def read_json(request: web.Request) -> dict:
    if request.content_length is not None and request.content_length > MAX_BODY:
        raise UserError(413, "Request too large.", "İstek çok büyük.")
    try:
        data = await request.json()
    except (ValueError, UnicodeDecodeError):
        raise UserError(400, "Bad JSON.", "Geçersiz JSON.") from None
    if not isinstance(data, dict):
        raise UserError(400, "Bad JSON.", "Geçersiz JSON.")
    return data


class Server:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.auth = Auth(cfg)
        self.bt = Bluetooth(cfg)
        self.audio = Audio()
        self.display = Display(cfg)
        self.media = Media(cfg)
        self.system = System(cfg)

    @web.middleware
    async def guard(self, request: web.Request, handler):
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("X-Mazix") != "1":
            return error_response(403, "Missing X-Mazix header.", "X-Mazix başlığı eksik.")
        exp = None
        if self.auth.enabled and request.path not in PUBLIC_PATHS:
            exp = self.auth.verify(request.cookies.get(COOKIE, ""))
            if exp is None:
                return error_response(401, "Log in first.", "Önce giriş yap.", code="login")
        try:
            resp = await handler(request)
        except UserError as e:
            resp = error_response(e.status, e.en, e.tr, e.code, **e.extra)
        resp.headers["Cache-Control"] = "no-store"
        if exp is not None and exp - time.time() < self.auth.max_age / 2:
            set_session_cookie(resp, request, self.auth.issue(), self.auth.max_age)   # sliding renewal
        return resp

    # ---- session

    async def h_session(self, request):
        authed = not self.auth.enabled or self.auth.verify(request.cookies.get(COOKIE, "")) is not None
        return web.json_response({"auth": self.cfg.auth, "authenticated": authed,
                                  "password_set": self.auth.password_set() if self.auth.enabled else True})

    async def h_login(self, request):
        if not self.auth.enabled:
            return web.json_response({"ok": True})
        ip = client_ip(request)
        wait = self.auth.retry_after(ip)
        if wait:
            raise UserError(429, f"Too many attempts — try again in {int(wait)} s.",
                            f"Çok fazla deneme — {int(wait)} sn sonra tekrar dene.",
                            code="rate", retry_after=int(wait))
        data = await read_json(request)
        password = data.get("password")
        ok = await asyncio.get_running_loop().run_in_executor(None, self.auth.check, password)
        if not ok:
            self.auth.record_failure(ip)
            log.warning("failed Settings login from %s", ip)
            await asyncio.sleep(0.4)
            if not self.auth.password_set():
                raise UserError(401, "No desktop password set yet: run kasmvncpasswd -u pi -wo on the Pi.",
                                "Henüz masaüstü şifresi yok: Pi'de kasmvncpasswd -u pi -wo çalıştır.",
                                code="nopassword")
            raise UserError(401, "Wrong password.", "Şifre yanlış.", code="password")
        self.auth.record_success(ip)
        log.info("Settings login from %s", ip)
        resp = web.json_response({"ok": True})
        set_session_cookie(resp, request, self.auth.issue(), self.auth.max_age)
        return resp

    async def h_logout(self, request):
        resp = web.json_response({"ok": True})
        resp.del_cookie(COOKIE, path=cookie_path(request))
        return resp

    # ---- sections

    async def h_bt_get(self, request):
        return web.json_response(await self.bt.state())

    async def h_bt_post(self, request):
        data = await read_json(request)
        ok, msg = await self.bt.action(str(data.get("action", "")), data.get("mac"))
        return web.json_response({"ok": ok, "message": msg, "state": await self.bt.state()})

    async def h_audio_get(self, request):
        return web.json_response(await self.audio.state())

    async def h_audio_post(self, request):
        data = await read_json(request)
        await self.audio.set_default(data.get("sink"))
        return web.json_response({"ok": True, "state": await self.audio.state()})

    async def h_display_get(self, request):
        return web.json_response(await self.display.state())

    async def h_display_post(self, request):
        data = await read_json(request)
        ok, msg = await self.display.switch(data.get("backend"))
        return web.json_response({"ok": ok, "message": msg, "state": await self.display.state()})

    async def h_media_get(self, request):
        return web.json_response(await self.media.state())

    async def h_media_post(self, request):
        data = await read_json(request)
        if data.get("action") == "restart":
            res = await self.media.restart_only(data.get("service"))
        else:
            res = await self.media.save(data.get("service"), data.get("values"))
        res["state"] = await self.media.state()
        return web.json_response(res)

    async def h_system_get(self, request):
        return web.json_response(await self.system.state())

    async def h_system_post(self, request):
        data = await read_json(request)
        await self.system.power(data.get("action"))
        return web.json_response({"ok": True, "pending": self.system.pending})

    async def h_status(self, request):
        return web.json_response({"type": "status", "badge": await self.system.badge(),
                                  "display": self.display.active()})

    async def h_health(self, request):
        return web.json_response({"ok": True})

    def make_app(self) -> web.Application:
        app = web.Application(middlewares=[self.guard], client_max_size=MAX_BODY)
        r = app.router
        r.add_get("/status", self.h_status)
        r.add_get("/healthz", self.h_health)
        r.add_get("/api/session", self.h_session)
        r.add_post("/api/login", self.h_login)
        r.add_post("/api/logout", self.h_logout)
        r.add_get("/api/bluetooth", self.h_bt_get)
        r.add_post("/api/bluetooth", self.h_bt_post)
        r.add_get("/api/audio", self.h_audio_get)
        r.add_post("/api/audio", self.h_audio_post)
        r.add_get("/api/display", self.h_display_get)
        r.add_post("/api/display", self.h_display_post)
        r.add_get("/api/media", self.h_media_get)
        r.add_post("/api/media", self.h_media_post)
        r.add_get("/api/system", self.h_system_get)
        r.add_post("/api/system", self.h_system_post)
        return app


def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(levelname)s %(name)s: %(message)s")
    cfg = Config()
    if cfg.auth == "kasm" and CRYPT is None:
        log.error("no crypt(3) available (libcrypt) — Settings logins will fail")
    log.info("listening on %s:%d (auth: %s)", cfg.bind, cfg.port, cfg.auth)
    # access_log=None: the page and the launcher badge poll every few seconds —
    # not worth a journal line each on an SD card.
    web.run_app(Server(cfg).make_app(), host=cfg.bind, port=cfg.port, print=None, access_log=None)


if __name__ == "__main__":
    main()

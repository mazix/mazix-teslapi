#!/usr/bin/env python3
"""mazix-hdmi-stream — USB HDMI capture → Tesla browser, without VNC.

The capture stick (MS2109 / MS2130 class, plain UVC) already compresses
every frame to JPEG. The module 12 viewer decodes those frames into the X
session and KasmVNC then re-encodes the screen (capped at 854×480). This
service skips both steps and hands the stick's JPEG frames to the browser
unchanged:

    stick ─UVC MJPEG─► ffmpeg -c:v copy (no decode) ─multipart─► this service
          ─WebSocket─► gateway /mx/svc/hdmi/ws ─► Tesla: createImageBitmap → <canvas>

The Pi does no video work, so the car gets the stick's native resolution.
Slow clients never build a backlog: each one always receives the newest
frame and silently skips the ones it missed.

Audio (HDMI_AUDIO):
  bt       default — PipeWire loopback capture source → default sink, i.e.
           the Bluetooth path to the car, exactly like the module 12 viewer
  browser  48 kHz s16 PCM over the same WebSocket → Web Audio in the page
           (lip-sync friendlier than Bluetooth; needs one tap for autoplay)
  off      no audio handling

Endpoints (loopback only; module 15's gateway publishes /mx/svc/hdmi/…):
  GET /ws      WebSocket. Binary: 0x03 + JPEG, 0x02 + PCM (see
               web/common/pcm-player.js). Text: JSON status messages.
               Client → server: {"type": "audio", "enabled": true|false}
  GET /status  JSON for the launcher badge and for debugging.
"""
from __future__ import annotations

import asyncio
import glob
import json
import logging
import os
import re
import shlex
import struct
import subprocess
import time

from aiohttp import WSMsgType, web

log = logging.getLogger("mazix-hdmi-stream")

KIND_AUDIO = b"\x02"
KIND_JPEG = b"\x03"

AUDIO_RATE = 48000
AUDIO_CHANNELS = 2
AUDIO_CHUNK = AUDIO_RATE * AUDIO_CHANNELS * 2 // 50          # 20 ms of s16 stereo
AUDIO_HEADER = KIND_AUDIO + struct.pack("<BIBB", AUDIO_CHANNELS, AUDIO_RATE, 0, 0)

CAPTURE_NAME_RE = re.compile(r"MACROSILICON|USB_Video|HDMI_Capture|MS2109|MS2130", re.I)


def _env_int(env, name, default):
    try:
        return int(env.get(name, default))
    except (TypeError, ValueError):
        return default


class Config:
    def __init__(self, env=None):
        env = os.environ if env is None else env
        self.bind = env.get("HDMI_STREAM_BIND", "127.0.0.1")
        self.port = _env_int(env, "HDMI_STREAM_PORT", 8091)
        self.device = env.get("HDMI_DEV", "auto")
        self.width = _env_int(env, "HDMI_STREAM_W", 1280)
        self.height = _env_int(env, "HDMI_STREAM_H", 720)
        self.fps = _env_int(env, "HDMI_STREAM_FPS", 30)
        self.audio = env.get("HDMI_AUDIO", "bt").strip().lower()
        if self.audio not in ("bt", "browser", "off"):
            self.audio = "bt"
        self.audio_src = env.get("HDMI_AUDIO_SRC", "auto")
        self.idle_stop = float(env.get("HDMI_IDLE_STOP_SEC", "5"))
        self.fix_dht = env.get("HDMI_FIX_DHT", "1") != "0"
        # Replaces the whole ffmpeg input/codec section — for testing without
        # a stick, e.g. "-re -f lavfi -i testsrc2=size=1280x720:rate=30 -c:v mjpeg".
        self.ffmpeg_args = env.get("HDMI_FFMPEG_ARGS", "").strip()


# --------------------------------------------------------------------------
# Multipart JPEG splitting
# --------------------------------------------------------------------------

_CONTENT_LENGTH_RE = re.compile(rb"content-length:\s*(\d+)", re.I)


class MultipartJpegSplitter:
    """Split ffmpeg's `-f mpjpeg` output into JPEG frames.

    ffmpeg writes "--<tag>\\r\\nContent-type: image/jpeg\\r\\nContent-length: N
    \\r\\n\\r\\n<N bytes>\\r\\n" per frame, so frames are cut by length — no
    JPEG marker scanning in Python. Anything that doesn't parse is skipped
    up to the next boundary; parts that aren't JPEG (no SOI) are dropped.
    """

    MAX_HEADER = 4096

    def __init__(self, boundary: bytes = b"--mzx"):
        self.boundary = boundary
        self.buf = bytearray()

    def _skip_to_next_boundary(self) -> bool:
        nxt = self.buf.find(self.boundary, 1)
        if nxt < 0:
            # Keep a tail in case the boundary is split across reads.
            keep = len(self.boundary)
            if len(self.buf) > keep:
                del self.buf[:-keep]
            return False
        del self.buf[:nxt]
        return True

    def feed(self, data: bytes) -> list[bytes]:
        self.buf += data
        frames: list[bytes] = []
        while True:
            hdr_end = self.buf.find(b"\r\n\r\n")
            if hdr_end < 0:
                if len(self.buf) > self.MAX_HEADER and self.buf.find(self.boundary) != 0:
                    if not self._skip_to_next_boundary():
                        break
                    continue
                break
            header = bytes(self.buf[:hdr_end])
            match = _CONTENT_LENGTH_RE.search(header)
            if match is None or self.boundary not in header or hdr_end > self.MAX_HEADER:
                if not self._skip_to_next_boundary():
                    break
                continue
            length = int(match.group(1))
            start = hdr_end + 4
            if len(self.buf) < start + length:
                break
            frame = bytes(self.buf[start:start + length])
            del self.buf[:start + length]
            if frame.startswith(b"\xff\xd8"):
                frames.append(frame)
        return frames


# --------------------------------------------------------------------------
# Fan-out primitives
# --------------------------------------------------------------------------

class LatestValue:
    """Holds only the newest value; waiters always get the latest one."""

    def __init__(self):
        self.seq = 0
        self.value = None
        self._cond = asyncio.Condition()

    async def publish(self, value):
        async with self._cond:
            self.value = value
            self.seq += 1
            self._cond.notify_all()

    async def clear(self):
        async with self._cond:
            self.value = None

    async def next_after(self, seq: int):
        async with self._cond:
            await self._cond.wait_for(lambda: self.seq > seq and self.value is not None)
            return self.seq, self.value


class DropOldestQueue(asyncio.Queue):
    """Bounded queue that discards the oldest item instead of blocking."""

    def put_latest(self, item):
        while True:
            try:
                self.put_nowait(item)
                return
            except asyncio.QueueFull:
                try:
                    self.get_nowait()
                except asyncio.QueueEmpty:
                    pass


# --------------------------------------------------------------------------
# Host helpers (v4l2 / PipeWire)
# --------------------------------------------------------------------------

def _natural_key(path: str):
    m = re.search(r"(\d+)$", path)
    return int(m.group(1)) if m else 0


def find_capture_device(configured: str) -> str | None:
    """Explicit HDMI_DEV wins; otherwise the first /dev/video* offering MJPG.

    The Pi 5's own ISP/codec nodes (/dev/video19+) never list MJPG, so the
    first match is the USB stick.
    """
    if configured and configured != "auto":
        return configured if os.path.exists(configured) else None
    for dev in sorted(glob.glob("/dev/video*"), key=_natural_key):
        try:
            out = subprocess.run(["v4l2-ctl", "-d", dev, "--list-formats"],
                                 capture_output=True, text=True, timeout=3).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        if "MJPG" in out:
            return dev
    return None


def find_audio_source(configured: str) -> str | None:
    if configured and configured != "auto":
        return configured
    try:
        out = subprocess.run(["pactl", "list", "short", "sources"],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    for line in out.splitlines():
        cols = line.split()
        if len(cols) >= 2 and not cols[1].endswith(".monitor") and CAPTURE_NAME_RE.search(cols[1]):
            return cols[1]
    return None


def pactl_load_loopback(source: str) -> str | None:
    try:
        r = subprocess.run(["pactl", "load-module", "module-loopback", f"source={source}",
                            "latency_msec=80", "adjust_time=0"],
                           capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    mid = r.stdout.strip()
    return mid if mid.isdigit() else None


def pactl_unload(module_id: str | None):
    if not module_id:
        return
    try:
        subprocess.run(["pactl", "unload-module", module_id], capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass


# --------------------------------------------------------------------------
# Capture pipeline
# --------------------------------------------------------------------------

class Capture:
    """Runs ffmpeg while at least one client watches; restarts it on failure."""

    def __init__(self, cfg: Config, frames: LatestValue, on_audio):
        self.cfg = cfg
        self.frames = frames
        self.on_audio = on_audio
        self.state = "idle"            # idle | starting | streaming | no_device | error
        self.device: str | None = None
        self.error = ""
        self.fps = 0.0
        self.frame_size = 0
        self._wanted = False
        self._task: asyncio.Task | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._audio_proc: asyncio.subprocess.Process | None = None
        self._loopback_id: str | None = None
        self._stderr_tail: list[str] = []

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def ffmpeg_command(self, device: str | None) -> list[str]:
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin"]
        if self.cfg.ffmpeg_args:
            cmd += shlex.split(self.cfg.ffmpeg_args)
        else:
            cmd += ["-f", "v4l2", "-input_format", "mjpeg",
                    "-video_size", f"{self.cfg.width}x{self.cfg.height}",
                    "-framerate", str(self.cfg.fps), "-i", device,
                    "-an", "-c:v", "copy"]
            if self.cfg.fix_dht:
                # UVC sticks may omit the Huffman tables (AVI1-style MJPEG);
                # browsers need complete JPEGs. Harmless when tables exist.
                cmd += ["-bsf:v", "mjpeg2jpeg"]
        cmd += ["-f", "mpjpeg", "-boundary_tag", "mzx", "pipe:1"]
        return cmd

    def start(self):
        self._wanted = True
        if not self.running:
            self._task = asyncio.create_task(self._run(), name="capture")

    async def stop(self):
        self._wanted = False
        await self._kill(self._proc)
        if self._task:
            try:
                await asyncio.wait_for(self._task, timeout=5)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                self._task.cancel()
            self._task = None
        await self._stop_audio()
        await self.frames.clear()
        self.state, self.fps, self.error = "idle", 0.0, ""

    @staticmethod
    async def _kill(proc):
        if proc is None or proc.returncode is not None:
            return
        try:
            proc.terminate()
            await asyncio.wait_for(proc.wait(), timeout=3)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
        except ProcessLookupError:
            pass

    async def _drain_stderr(self, proc):
        assert proc.stderr is not None
        async for raw in proc.stderr:
            line = raw.decode(errors="replace").strip()
            if line:
                log.warning("ffmpeg: %s", line)
                self._stderr_tail = (self._stderr_tail + [line])[-5:]

    async def _run(self):
        while self._wanted:
            if self.cfg.ffmpeg_args:
                device = "custom"
            else:
                device = await asyncio.to_thread(find_capture_device, self.cfg.device)
            if not device:
                self.state, self.device, self.error = "no_device", None, ""
                await asyncio.sleep(2)
                continue

            self.device, self.state, self.error = device, "starting", ""
            self._stderr_tail = []
            cmd = self.ffmpeg_command(device)
            log.info("starting: %s", " ".join(cmd))
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            except OSError as exc:
                self.state, self.error = "error", f"cannot start ffmpeg: {exc}"
                await asyncio.sleep(3)
                continue
            self._proc = proc
            stderr_task = asyncio.create_task(self._drain_stderr(proc))
            try:
                if self._wanted:            # stop() may have raced the spawn
                    await self._start_audio()
                    await self._pump_frames(proc)
            finally:
                # Also runs on cancellation: never leave ffmpeg orphaned.
                await self._kill(proc)
                rc = await proc.wait()
                await stderr_task
                self._proc = None
                await self._stop_audio()
                await self.frames.clear()
                self.fps = 0.0
            if self._wanted:
                tail = self._stderr_tail[-1] if self._stderr_tail else f"ffmpeg exited ({rc})"
                if "busy" in tail.lower():
                    tail += " — is the HDMI viewer open on the Pi desktop?"
                self.state, self.error = "error", tail
                log.warning("capture stopped: %s; retrying", tail)
                await asyncio.sleep(2)

    async def _pump_frames(self, proc):
        splitter = MultipartJpegSplitter()
        count, t0 = 0, time.monotonic()
        assert proc.stdout is not None
        while self._wanted:
            chunk = await proc.stdout.read(256 * 1024)
            if not chunk:
                break
            for frame in splitter.feed(chunk):
                self.state = "streaming"
                self.frame_size = len(frame)
                count += 1
                await self.frames.publish(frame)
            now = time.monotonic()
            if now - t0 >= 1.0:
                self.fps, count, t0 = count / (now - t0), 0, now

    # ---- audio -----------------------------------------------------------

    async def _start_audio(self):
        mode = self.cfg.audio
        if mode == "off":
            return
        source = await asyncio.to_thread(find_audio_source, self.cfg.audio_src)
        if not source:
            log.info("no capture audio source found (audio=%s)", mode)
            return
        if mode == "bt":
            self._loopback_id = await asyncio.to_thread(pactl_load_loopback, source)
            log.info("audio loopback %s → default sink (module %s)", source, self._loopback_id)
        elif mode == "browser":
            cmd = ["parec", "--raw", "--format=s16le", f"--rate={AUDIO_RATE}",
                   f"--channels={AUDIO_CHANNELS}", "--latency-msec=20", f"--device={source}"]
            try:
                self._audio_proc = await asyncio.create_subprocess_exec(
                    *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            except OSError as exc:
                log.warning("parec failed: %s", exc)
                return
            asyncio.create_task(self._pump_audio(self._audio_proc))
            log.info("audio %s → browser", source)

    async def _pump_audio(self, proc):
        assert proc.stdout is not None
        try:
            while True:
                pcm = await proc.stdout.readexactly(AUDIO_CHUNK)
                self.on_audio(AUDIO_HEADER + pcm)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass

    async def _stop_audio(self):
        if self._loopback_id:
            await asyncio.to_thread(pactl_unload, self._loopback_id)
            self._loopback_id = None
        if self._audio_proc is not None:
            await self._kill(self._audio_proc)
            self._audio_proc = None


# --------------------------------------------------------------------------
# HTTP / WebSocket server
# --------------------------------------------------------------------------

class Client:
    def __init__(self, ws: web.WebSocketResponse):
        self.ws = ws
        self.lock = asyncio.Lock()
        self.audio = False
        self.audio_queue = DropOldestQueue(maxsize=25)     # ≤ 0.5 s of PCM

    async def send_bytes(self, data: bytes):
        async with self.lock:
            await self.ws.send_bytes(data)

    async def send_json(self, obj):
        async with self.lock:
            await self.ws.send_str(json.dumps(obj))


class Server:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.frames = LatestValue()
        self.capture = Capture(cfg, self.frames, self._fan_out_audio)
        self.clients: set[Client] = set()
        self._idle_handle: asyncio.TimerHandle | None = None
        self._device_cache: tuple[float, str | None] = (0.0, None)

    # ---- status ----------------------------------------------------------

    def _idle_device(self) -> str | None:
        if self.cfg.ffmpeg_args:
            return "custom"
        ts, dev = self._device_cache
        if time.monotonic() - ts > 5:
            dev = find_capture_device(self.cfg.device)
            self._device_cache = (time.monotonic(), dev)
        return dev

    def status(self, probe_device=False) -> dict:
        c = self.capture
        state = c.state
        device = c.device
        if state == "idle" and probe_device:
            device = self._idle_device()
            state = "ready" if device else "no_device"
        res = f"{self.cfg.width}×{self.cfg.height}"
        badges = {
            "streaming": ("ok", f"Streaming · {res} · {c.fps:.0f} fps", f"Yayında · {res} · {c.fps:.0f} fps"),
            "starting": ("ok", "Starting…", "Başlıyor…"),
            "ready": ("ok", f"Ready · {device}", f"Hazır · {device}"),
            "idle": ("ok", "Ready", "Hazır"),
            "no_device": ("warn", "No capture stick", "Yakalama kartı takılı değil"),
            "error": ("off", c.error or "Error", c.error or "Hata"),
        }
        level, text, text_tr = badges.get(state, ("warn", state, state))
        return {
            "type": "status",
            "state": state,
            "device": device,
            "error": c.error,
            "fps": round(c.fps, 1),
            "frame_bytes": c.frame_size,
            "requested": {"width": self.cfg.width, "height": self.cfg.height, "fps": self.cfg.fps},
            "audio": self.cfg.audio,
            "clients": len(self.clients),
            "badge": {"level": level, "text": text, "text_tr": text_tr},
        }

    # ---- client lifecycle ------------------------------------------------

    def _client_joined(self):
        if self._idle_handle:
            self._idle_handle.cancel()
            self._idle_handle = None
        self.capture.start()

    def _client_left(self):
        if self.clients:
            return
        loop = asyncio.get_running_loop()
        self._idle_handle = loop.call_later(
            self.cfg.idle_stop, lambda: asyncio.ensure_future(self._stop_if_idle()))

    async def _stop_if_idle(self):
        self._idle_handle = None
        if not self.clients and self.capture.running:
            log.info("no viewers for %.0fs — stopping capture", self.cfg.idle_stop)
            await self.capture.stop()

    def _fan_out_audio(self, packet: bytes):
        for client in self.clients:
            if client.audio:
                client.audio_queue.put_latest(packet)

    async def _video_sender(self, client: Client):
        seq = self.frames.seq - 1 if self.frames.value is not None else self.frames.seq
        while not client.ws.closed:
            seq, frame = await self.frames.next_after(seq)
            await client.send_bytes(KIND_JPEG + frame)

    async def _audio_sender(self, client: Client):
        while not client.ws.closed:
            packet = await client.audio_queue.get()
            await client.send_bytes(packet)

    async def _status_sender(self, client: Client):
        last = None
        while not client.ws.closed:
            st = self.status()
            key = (st["state"], st["error"], st["device"], round(st["fps"]))
            if key != last:
                await client.send_json(st)
                last = key
            await asyncio.sleep(1)

    async def handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=20.0, compress=False, max_msg_size=64 * 1024)
        await ws.prepare(request)
        client = Client(ws)
        self.clients.add(client)
        self._client_joined()
        log.info("viewer connected (%d total)", len(self.clients))
        tasks = [asyncio.create_task(self._video_sender(client)),
                 asyncio.create_task(self._audio_sender(client)),
                 asyncio.create_task(self._status_sender(client))]
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    data = json.loads(msg.data)
                except ValueError:
                    continue
                if isinstance(data, dict) and data.get("type") == "audio":
                    client.audio = bool(data.get("enabled")) and self.cfg.audio == "browser"
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.clients.discard(client)
            log.info("viewer left (%d remaining)", len(self.clients))
            self._client_left()
        return ws

    async def handle_status(self, request: web.Request) -> web.Response:
        st = await asyncio.to_thread(self.status, True)
        return web.json_response(st, headers={"Cache-Control": "no-store"})

    async def on_shutdown(self, app):
        for client in list(self.clients):
            await client.ws.close()
        await self.capture.stop()

    def make_app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/ws", self.handle_ws)
        app.router.add_get("/status", self.handle_status)
        app.on_shutdown.append(self.on_shutdown)
        return app


def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(levelname)s %(name)s: %(message)s")
    cfg = Config()
    log.info("listening on %s:%d (requested %dx%d@%d, audio=%s)",
             cfg.bind, cfg.port, cfg.width, cfg.height, cfg.fps, cfg.audio)
    # access_log=None: the launcher badge polls /status every 4 s — not worth
    # a journal line each on an SD card.
    web.run_app(Server(cfg).make_app(), host=cfg.bind, port=cfg.port, print=None, access_log=None)


if __name__ == "__main__":
    main()

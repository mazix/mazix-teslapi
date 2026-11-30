#!/usr/bin/env python3
"""mazix-youtube — YouTube in the Tesla browser, without the desktop / VNC.

The Pi finds and fetches the video; the car only decodes it. YouTube serves
H.264 in fragmented MP4, so nothing is re-encoded:

    yt-dlp (search, stream URLs + headers)
    ffmpeg -c:v copy  ─MPEG-TS (H.264 + PTS/DTS)─►  TS demuxer ─┐
    ffmpeg AAC → PCM  ─s16le 48 kHz stereo───────►  chunker  ───┼─► WebSocket ─► car:
                                                                 │   WebCodecs → <canvas>,
             page reports its playback position ◄────────────────┘   Web Audio = the clock

Flow control is driven by the page: it reports where its audio clock is
(every 250 ms) and the service sends media up to AHEAD seconds past that
point. ffmpeg runs ahead into a bounded buffer (BUFFER seconds) and then
blocks on its pipes, which pauses the download as well.

A seek restarts ffmpeg at the new time. Video can only start at a keyframe
before it, so every message carries its media timestamp and a "generation"
number; the page drops what belongs to an older generation and does not
show frames before the requested time.

Endpoints (loopback; module 15's gateway publishes /mx/svc/youtube/…):
  GET /ws        WebSocket, see "Wire format" below
  GET /search?q= JSON list of videos (a YouTube URL or id works too)
  GET /history   JSON list of recently played videos with their position
  GET /feed?kind=rec|subs|wl|liked|history   account feeds (signed in only)
  GET /account   sign-in state + the Pi's Chromium profiles
  POST /account/link, /account/unlink   (header X-Mazix: 1)
  GET /status    JSON for the launcher badge

Signing in: log in to YouTube once in the Pi's own Chromium (Desktop tile),
then "Link account" on the page. The cookies are never copied — every
yt-dlp call reads them from that Chromium profile as they are right now.

Wire format, server → page (all little-endian):
  video  0x11 | flags u8 (bit0 keyframe) | gen u16 | pts f64 | dts f64 | Annex-B access unit
  audio  0x12 | channels u8 | gen u16 | rate u32 | media f64 | s16 PCM, interleaved
  text   {"type": "state", "gen", "state", "item", "start", "error", "audio"}
page → server (JSON text):
  {"type": "play", "id", "t"?} {"type": "seek", "t"} {"type": "pause"} {"type": "resume"}
  {"type": "stop"} {"type": "pos", "gen", "t"}
"""
from __future__ import annotations

import asyncio
import collections
import json
import logging
import os
import re
import shlex
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path

from aiohttp import WSMsgType, web

log = logging.getLogger("mazix-youtube")

KIND_VIDEO = 0x11
KIND_AUDIO = 0x12
AUDIO_RATE = 48000
AUDIO_CHANNELS = 2
AUDIO_BYTES_PER_SEC = AUDIO_RATE * AUDIO_CHANNELS * 2
AUDIO_CHUNK = AUDIO_BYTES_PER_SEC // 25            # 40 ms per message

AHEAD = 1.5          # seconds of media the page may hold ahead of its clock
BUFFER = 30.0        # seconds ffmpeg may run ahead of the page before it blocks
HISTORY_MAX = 40

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
URL_ID_RE = re.compile(r"(?:v=|youtu\.be/|/shorts/|/live/|/embed/)([A-Za-z0-9_-]{11})")


def _env_float(env, name, default):
    try:
        return float(env.get(name, default))
    except (TypeError, ValueError):
        return default


class Config:
    def __init__(self, env=None):
        env = os.environ if env is None else env
        self.bind = env.get("YOUTUBE_BIND", "127.0.0.1")
        self.port = int(_env_float(env, "YOUTUBE_PORT", 8094))
        self.max_h = int(_env_float(env, "YOUTUBE_MAX_H", 720))
        self.results = int(_env_float(env, "YOUTUBE_RESULTS", 24))
        self.state_dir = Path(env.get("YOUTUBE_STATE_DIR", Path.home() / ".local/state/mazix"))
        self.ffmpeg = env.get("YOUTUBE_FFMPEG", "ffmpeg")
        # Signing in: the account's cookies are read live from this Chromium
        # (the Pi's own browser, Desktop tile) — see YouTube.link().
        self.chromium_dir = Path(env.get("YOUTUBE_CHROMIUM_DIR", Path.home() / ".config/chromium"))
        self.account_file = Path(env.get("YOUTUBE_ACCOUNT_FILE",
                                         Path.home() / ".config/mazix/youtube-account.json"))
        # Testing without YouTube: every id plays this local file, search returns it.
        self.fake_media = env.get("YOUTUBE_FAKE_MEDIA", "").strip()
        # Development: also serve the repo's web/ under /mx/ (same origin as the API).
        self.dev_web = env.get("YOUTUBE_DEV_WEB", "").strip()

    @property
    def format(self) -> str:
        h = self.max_h
        # H.264 only: that is what the car's WebCodecs decoder is sure to have.
        return (f"bv*[vcodec^=avc1][height<={h}]+ba[acodec^=mp4a]/"
                f"b[vcodec^=avc1][height<={h}]/18")


# --------------------------------------------------------------------------
# MPEG-TS → H.264 access units
# --------------------------------------------------------------------------

def _pes_ts(b: bytes) -> float:
    v = (((b[0] >> 1) & 7) << 30) | (b[1] << 22) | ((b[2] >> 1) << 15) | (b[3] << 7) | (b[4] >> 1)
    return v / 90000.0


class TsVideoDemuxer:
    """Cut ffmpeg's MPEG-TS into (pts, dts, Annex-B access unit) tuples.

    ffmpeg writes one access unit per PES packet. The video PID is the first
    one that starts a PES with a video stream id (0xE0-0xEF); a PES ends where
    the next one on that PID starts (video PES lengths are 0 = unbounded).
    """

    def __init__(self):
        self.buf = bytearray()
        self.pid = None
        self.cur = None            # [pts, dts, bytearray]

    def feed(self, data: bytes) -> list[tuple[float, float, bytes]]:
        self.buf += data
        out: list[tuple[float, float, bytes]] = []
        i = 0
        n = len(self.buf)
        while i + 188 <= n:
            if self.buf[i] != 0x47:
                j = self.buf.find(b"\x47", i + 1)
                if j < 0:
                    i = n
                    break
                i = j
                continue
            self._packet(bytes(self.buf[i:i + 188]), out)
            i += 188
        del self.buf[:i]
        return out

    def finish(self) -> list[tuple[float, float, bytes]]:
        out: list[tuple[float, float, bytes]] = []
        self._flush(out)
        return out

    def _packet(self, p: bytes, out):
        pusi = p[1] & 0x40
        pid = ((p[1] & 0x1F) << 8) | p[2]
        afc = (p[3] >> 4) & 3
        if not afc & 1:
            return
        off = 4 + (1 + p[4] if afc & 2 else 0)
        if off >= 188:
            return
        payload = p[off:]
        if pusi:
            if len(payload) >= 9 and payload[:3] == b"\x00\x00\x01" and 0xE0 <= payload[3] <= 0xEF:
                if self.pid is None:
                    self.pid = pid
                if pid != self.pid:
                    return
                self._flush(out)
                flags2 = payload[7]
                hlen = payload[8]
                pts = _pes_ts(payload[9:14]) if flags2 & 0x80 else None
                dts = _pes_ts(payload[14:19]) if (flags2 & 0xC0) == 0xC0 else pts
                self.cur = [pts, dts, bytearray(payload[9 + hlen:])]
            return
        if pid == self.pid and self.cur is not None:
            self.cur[2] += payload

    def _flush(self, out):
        if self.cur is not None and self.cur[2] and self.cur[0] is not None:
            out.append((self.cur[0], self.cur[1], bytes(self.cur[2])))
        self.cur = None


def is_idr(au: bytes) -> bool:
    """True if the Annex-B access unit contains an IDR slice (NAL type 5)."""
    i = au.find(b"\x00\x00\x01")
    while 0 <= i < len(au) - 3:
        if au[i + 3] & 0x1F == 5:
            return True
        i = au.find(b"\x00\x00\x01", i + 3)
    return False


def video_packet(gen: int, pts: float, dts: float, au: bytes) -> bytes:
    return struct.pack("<BBHdd", KIND_VIDEO, 1 if is_idr(au) else 0, gen & 0xFFFF, pts, dts) + au


def audio_packet(gen: int, media: float, pcm: bytes) -> bytes:
    return struct.pack("<BBHId", KIND_AUDIO, AUDIO_CHANNELS, gen & 0xFFFF, AUDIO_RATE, media) + pcm


# --------------------------------------------------------------------------
# yt-dlp
# --------------------------------------------------------------------------

@dataclass
class Item:
    id: str
    title: str = ""
    channel: str = ""
    duration: float | None = None
    thumb: str = ""
    live: bool = False

    def as_dict(self) -> dict:
        return {"id": self.id, "title": self.title, "channel": self.channel,
                "duration": self.duration, "thumb": self.thumb, "live": self.live}


@dataclass
class Media:
    item: Item
    inputs: list[dict]             # [{"url", "headers", "video": bool, "audio": bool}]
    # YouTube answers 403 to stream URLs fetched before this Unix time
    # (yt-dlp's "Sleeping N seconds as required by the site").
    available_at: float = 0.0
    resolved_at: float = field(default_factory=time.monotonic)


def thumb_url(vid: str) -> str:
    return f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg"


def _item_from_info(info: dict) -> Item:
    vid = info.get("id") or ""
    return Item(
        id=vid,
        title=info.get("title") or "",
        channel=info.get("channel") or info.get("uploader") or "",
        duration=info.get("duration"),
        thumb=thumb_url(vid),
        live=bool(info.get("is_live")),
    )


LOGIN_COOKIES = {"SAPISID", "__Secure-3PAPISID", "__Secure-1PSID", "LOGIN_INFO"}

# Account feeds (yt-dlp keywords); they need a signed-in account.
FEEDS = {
    "rec": ":ytrec",               # Home / recommended
    "subs": ":ytsubs",             # Subscriptions
    "wl": ":ytwatchlater",         # Watch later
    "liked": ":ytfav",             # Liked videos
    "history": ":ythis",           # YouTube watch history
}


class _QuietLogger:
    def debug(self, msg):
        pass

    info = debug

    def warning(self, msg, only_once=False):
        log.debug("yt-dlp: %s", msg)

    def error(self, msg):
        log.debug("yt-dlp: %s", msg)


class NotSignedIn(RuntimeError):
    """No Chromium profile on the Pi has a YouTube login."""


class YouTube:
    """Blocking yt-dlp calls; run them in a thread (asyncio.to_thread)."""

    RESOLVE_TTL = 3 * 3600         # stream URLs live ~6 h

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._cache: dict[str, Media] = {}
        self.account: dict | None = None
        try:
            acc = json.loads(cfg.account_file.read_text())
            if acc.get("profile"):
                self.account = acc
        except (OSError, ValueError):
            pass

    # ---- account (cookies read live from the Pi's Chromium) ----
    #
    # Copies of YouTube cookies stop working once the browser rotates them, so
    # nothing is copied: every yt-dlp call reads the profile's cookie store as
    # it is right now. Linking only records which profile to read.

    def browser_profiles(self) -> list[dict]:
        """Chromium profiles on the Pi and whether each is signed in to YouTube."""
        from yt_dlp.cookies import extract_cookies_from_browser
        names = {}
        try:
            state = json.loads((self.cfg.chromium_dir / "Local State").read_text())
            for pid, info in (state.get("profile", {}).get("info_cache") or {}).items():
                names[pid] = (info.get("name") or pid, float(info.get("active_time") or 0))
        except (OSError, ValueError):
            pass
        out = []
        if not self.cfg.chromium_dir.is_dir():
            return out
        for d in sorted(self.cfg.chromium_dir.iterdir()):
            if not (d / "Cookies").exists() and not (d / "Network" / "Cookies").exists():
                continue
            try:
                jar = extract_cookies_from_browser("chromium", str(d), _QuietLogger())
                signed_in = any(c.name in LOGIN_COOKIES and c.domain.endswith("youtube.com") for c in jar)
            except Exception as e:  # noqa: BLE001
                log.warning("cookies of %s: %s", d.name, e)
                signed_in = False
            name, active = names.get(d.name, (d.name, 0.0))
            out.append({"id": d.name, "name": name, "signed_in": signed_in, "active": active})
        return out

    def link(self) -> dict:
        """Use the most recently active Chromium profile that is signed in to YouTube."""
        profiles = [p for p in self.browser_profiles() if p["signed_in"]]
        if not profiles:
            raise NotSignedIn("no Chromium profile on the Pi is signed in to YouTube")
        best = max(profiles, key=lambda p: p["active"])
        account = {"browser": "chromium", "profile": best["id"], "name": best["name"],
                   "linked_at": int(time.time())}
        # Prove the session works before keeping it.
        with self._ydl(account=account, extract_flat="in_playlist", playlistend=1) as ydl:
            ydl.extract_info(FEEDS["subs"], download=False)
        self.cfg.account_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.cfg.account_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(account))
        os.chmod(tmp, 0o600)
        tmp.replace(self.cfg.account_file)
        self.account = account
        self._cache.clear()
        return account

    def unlink(self):
        self.account = None
        self._cache.clear()
        try:
            self.cfg.account_file.unlink()
        except FileNotFoundError:
            pass

    def feed(self, kind: str, n: int) -> list[dict]:
        if kind not in FEEDS:
            raise ValueError(f"unknown feed {kind!r}")
        if not self.account:
            raise RuntimeError("not signed in")
        with self._ydl(extract_flat="in_playlist", playlistend=n) as ydl:
            info = ydl.extract_info(FEEDS[kind], download=False)
        out = []
        for e in info.get("entries") or []:
            if not e or not e.get("id") or not VIDEO_ID_RE.match(str(e["id"])):
                continue
            if e.get("live_status") == "is_upcoming":
                continue
            out.append(_item_from_info(e).as_dict())
        return out

    @staticmethod
    def available() -> tuple[bool, str]:
        try:
            import yt_dlp  # noqa: F401
            from yt_dlp.version import __version__
            return True, __version__
        except Exception as e:  # noqa: BLE001
            return False, str(e)

    def _ydl(self, account: dict | None = None, **opts):
        import yt_dlp
        base = {"quiet": True, "no_warnings": True, "noplaylist": True, "skip_download": True,
                "socket_timeout": 15, "logger": _QuietLogger()}
        account = account or self.account
        if account:
            profile = str(self.cfg.chromium_dir / account["profile"])
            base["cookiesfrombrowser"] = (account.get("browser", "chromium"), profile, None, None)
        base.update(opts)
        return yt_dlp.YoutubeDL(base)

    def search(self, query: str, n: int) -> list[dict]:
        query = query.strip()
        if self.cfg.fake_media:
            return [Item(id="fakemedia01", title=f"Test video ({query})", channel="maziX",
                         duration=None, thumb="").as_dict()]
        m = URL_ID_RE.search(query)
        vid = m.group(1) if m else (query if VIDEO_ID_RE.match(query) else None)
        if vid:
            with self._ydl() as ydl:
                info = ydl.extract_info(f"https://www.youtube.com/watch?v={vid}", download=False,
                                        process=False)
            return [_item_from_info(info).as_dict()]
        with self._ydl(extract_flat="in_playlist") as ydl:
            info = ydl.extract_info(f"ytsearch{n}:{query}", download=False)
        out = []
        for e in info.get("entries") or []:
            if not e or not e.get("id") or e.get("ie_key") not in (None, "Youtube"):
                continue
            if e.get("live_status") == "is_upcoming":
                continue
            out.append(_item_from_info(e).as_dict())
        return out

    def resolve(self, vid: str, fresh: bool = False) -> Media:
        hit = self._cache.get(vid)
        if hit and not fresh and time.monotonic() - hit.resolved_at < self.RESOLVE_TTL:
            return hit
        if self.cfg.fake_media:
            media = Media(Item(id=vid, title="Test video", channel="maziX", duration=None),
                          [{"url": self.cfg.fake_media, "headers": {}, "video": True, "audio": True}])
            media.item.duration = _probe_duration(self.cfg.fake_media)
            self._cache[vid] = media
            return media
        # Signed in: also mark it watched, so YouTube's history and
        # recommendations know about it.
        with self._ydl(format=self.cfg.format, mark_watched=bool(self.account)) as ydl:
            info = ydl.extract_info(f"https://www.youtube.com/watch?v={vid}", download=False)
        fmts = info.get("requested_formats") or [info]
        inputs = []
        for f in fmts:
            inputs.append({
                "url": f["url"],
                "headers": dict(f.get("http_headers") or {}),
                "video": (f.get("vcodec") or "none") != "none",
                "audio": (f.get("acodec") or "none") != "none",
            })
        media = Media(_item_from_info(info), inputs,
                      available_at=max(float(f.get("available_at") or 0) for f in fmts))
        self._cache[vid] = media
        return media


def _probe_duration(path: str) -> float | None:
    import subprocess
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                              "-of", "default=nw=1:nk=1", path], capture_output=True, text=True,
                             timeout=10).stdout.strip()
        return float(out) if out else None
    except Exception:  # noqa: BLE001
        return None


# --------------------------------------------------------------------------
# ffmpeg pipeline
# --------------------------------------------------------------------------

def ffmpeg_command(cfg: Config, media: Media, start: float, vfd: int, afd: int | None) -> list[str]:
    cmd = [cfg.ffmpeg, "-hide_banner", "-loglevel", "warning", "-nostdin"]
    vin = ain = None
    for idx, inp in enumerate(media.inputs):
        headers = dict(inp["headers"])
        if inp["url"].startswith("http"):
            ua = headers.pop("User-Agent", None)
            if ua:
                cmd += ["-user_agent", ua]
            if headers:
                cmd += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in headers.items())]
            cmd += ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_on_network_error", "1",
                    "-reconnect_delay_max", "10"]
        if start > 0 and not media.item.live:
            cmd += ["-ss", f"{start:.3f}"]
        cmd += ["-i", inp["url"]]
        if inp["video"] and vin is None:
            vin = idx
        if inp["audio"] and ain is None:
            ain = idx
    # Keep the source's timestamps: the page needs real media times.
    cmd += ["-copyts"]
    if vin is not None:
        cmd += ["-map", f"{vin}:v:0", "-c:v", "copy", "-f", "mpegts", "-muxdelay", "0",
                "-muxpreload", "0", "-flush_packets", "1", f"pipe:{vfd}"]
    if ain is not None and afd is not None:
        cmd += ["-map", f"{ain}:a:0", "-ac", str(AUDIO_CHANNELS), "-ar", str(AUDIO_RATE),
                "-f", "s16le", "-flush_packets", "1", f"pipe:{afd}"]
    return cmd


@dataclass
class VideoUnit:
    pts: float
    dts: float
    data: bytes


@dataclass
class AudioChunk:
    media: float
    pcm: bytes


class Pipeline:
    """One ffmpeg run from `start`: fills the session's queues, honours BUFFER."""

    def __init__(self, cfg: Config, media: Media, start: float, session: "Session"):
        self.cfg = cfg
        self.media = media
        self.start = start
        self.session = session
        self.proc: asyncio.subprocess.Process | None = None
        self.tasks: list[asyncio.Task] = []
        self.has_video = any(i["video"] for i in media.inputs)
        self.has_audio = any(i["audio"] for i in media.inputs)
        self.video_done = not self.has_video
        self.audio_done = not self.has_audio
        self.read_video_to = start
        self.read_audio_to = start
        self.stderr_tail: collections.deque[str] = collections.deque(maxlen=8)
        self.returncode: int | None = None

    @property
    def done(self) -> bool:
        return self.video_done and self.audio_done

    async def run(self):
        loop = asyncio.get_running_loop()
        wait = self.media.available_at - time.time()
        if wait > 0:
            log.info("stream URLs valid in %.1f s, waiting", wait)
            await asyncio.sleep(wait + 0.3)
        vr, vw = os.pipe()
        ar, aw = os.pipe() if self.has_audio else (None, None)
        cmd = ffmpeg_command(self.cfg, self.media, self.start, vw, aw)
        log.info("ffmpeg from %.1f s: %s", self.start,
                 " ".join(shlex.quote(c) if not c.startswith("http") else "<url>" for c in cmd))
        try:
            self.proc = await asyncio.create_subprocess_exec(
                *cmd, pass_fds=[fd for fd in (vw, aw) if fd is not None],
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE)
        finally:
            os.close(vw)
            if aw is not None:
                os.close(aw)

        async def reader(fd):
            r = asyncio.StreamReader(limit=1 << 20)
            await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(r), os.fdopen(fd, "rb", 0))
            return r

        self.tasks.append(asyncio.create_task(self._stderr()))
        if self.has_video:
            self.tasks.append(asyncio.create_task(self._pump_video(await reader(vr))))
        else:
            os.close(vr)
        if self.has_audio:
            self.tasks.append(asyncio.create_task(self._pump_audio(await reader(ar))))
        self.returncode = await self.proc.wait()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    async def _stderr(self):
        assert self.proc and self.proc.stderr
        async for line in self.proc.stderr:
            text = line.decode(errors="replace").rstrip()
            if text:
                self.stderr_tail.append(text)
                log.warning("ffmpeg: %s", text)

    async def _throttle(self, read_to: float):
        # Let ffmpeg run at most BUFFER seconds ahead of the page; while we wait,
        # its pipe fills up and it stops downloading.
        while read_to - self.session.client_pos > BUFFER and not self.session.closed:
            await self.session.pos_changed.wait()

    async def _pump_video(self, r: asyncio.StreamReader):
        demux = TsVideoDemuxer()
        try:
            while True:
                data = await r.read(65536)
                units = demux.feed(data) if data else demux.finish()
                for pts, dts, au in units:
                    self.session.push_video(VideoUnit(pts, dts, au))
                    self.read_video_to = max(self.read_video_to, dts)
                if not data:
                    break
                await self._throttle(self.read_video_to)
        finally:
            self.video_done = True
            self.session.wake()

    async def _pump_audio(self, r: asyncio.StreamReader):
        media = self.start
        try:
            while True:
                try:
                    pcm = await r.readexactly(AUDIO_CHUNK)
                except asyncio.IncompleteReadError as e:
                    pcm = e.partial[: len(e.partial) // 4 * 4]
                    if pcm:
                        self.session.push_audio(AudioChunk(media, pcm))
                    break
                self.session.push_audio(AudioChunk(media, pcm))
                media += len(pcm) / AUDIO_BYTES_PER_SEC
                self.read_audio_to = media
                await self._throttle(media)
        finally:
            self.audio_done = True
            self.session.wake()

    async def stop(self):
        if self.proc and self.proc.returncode is None:
            try:
                self.proc.kill()
            except ProcessLookupError:
                pass
        for t in self.tasks:
            t.cancel()
        if self.proc:
            try:
                await asyncio.wait_for(self.proc.wait(), 5)
            except asyncio.TimeoutError:
                pass


# --------------------------------------------------------------------------
# Playback session (one at a time) and history
# --------------------------------------------------------------------------

class History:
    def __init__(self, path: Path):
        self.path = path
        self.items: list[dict] = []
        self._dirty_at = 0.0
        try:
            self.items = json.loads(path.read_text())[:HISTORY_MAX]
        except (OSError, ValueError):
            self.items = []

    def touch(self, item: Item, pos: float):
        entry = {**item.as_dict(), "pos": round(pos, 1), "at": int(time.time())}
        self.items = [entry] + [i for i in self.items if i.get("id") != item.id]
        del self.items[HISTORY_MAX:]
        self.save()

    def update_pos(self, vid: str, pos: float):
        for i in self.items:
            if i.get("id") == vid:
                i["pos"] = round(pos, 1)
                i["at"] = int(time.time())
                break
        if time.monotonic() - self._dirty_at > 10:
            self.save()

    def resume_pos(self, vid: str, duration: float | None) -> float:
        """Start where it was left, unless that was the very start or the end."""
        for i in self.items:
            if i.get("id") == vid:
                pos = float(i.get("pos") or 0)
                if pos < 15 or (duration and pos > duration - 30):
                    return 0.0
                return max(0.0, pos - 3)
        return 0.0

    def save(self):
        self._dirty_at = time.monotonic()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.items, ensure_ascii=False))
            tmp.replace(self.path)
        except OSError as e:
            log.warning("history: %s", e)


class Session:
    """The one playing video: its pipeline, queues, owner page and flow control."""

    def __init__(self, server: "Server"):
        self.server = server
        self.cfg = server.cfg
        self.gen = 0
        self.state = "idle"
        self.error = ""
        self.media: Media | None = None
        self.start = 0.0
        self.client_pos = 0.0
        self.pipeline: Pipeline | None = None
        self.pipe_task: asyncio.Task | None = None
        self.owner: web.WebSocketResponse | None = None
        self.vq: collections.deque[VideoUnit] = collections.deque()
        self.aq: collections.deque[AudioChunk] = collections.deque()
        self.pos_changed = asyncio.Event()
        self._wake = asyncio.Event()
        self.closed = False
        self.paused = False
        self.retries = 0
        self.sender = asyncio.create_task(self._send_loop())

    # ---- state ----

    def state_msg(self) -> dict:
        return {"type": "state", "gen": self.gen, "state": self.state,
                "item": self.media.item.as_dict() if self.media else None,
                "start": self.start, "error": self.error, "code": error_code(self.error),
                "audio": bool(self.pipeline and self.pipeline.has_audio)}

    async def set_state(self, state: str, error: str = ""):
        self.state = state
        self.error = error
        await self.server.broadcast(self.state_msg())

    def wake(self):
        self._wake.set()

    def push_video(self, u: VideoUnit):
        self.vq.append(u)
        self.wake()

    def push_audio(self, c: AudioChunk):
        self.aq.append(c)
        self.wake()

    # ---- commands ----

    async def play(self, owner, vid: str, t: float | None):
        self.owner = owner
        self.paused = False
        self.retries = 0
        self.gen += 1
        gen = self.gen
        self.media = None
        await self._stop_pipeline()
        await self.set_state("resolving")
        try:
            media = await asyncio.to_thread(self.server.yt.resolve, vid)
        except Exception as e:  # noqa: BLE001
            if gen == self.gen:
                log.warning("resolve %s: %s", vid, e)
                await self.set_state("error", _short_error(e))
            return
        if gen != self.gen:
            return
        self.media = media
        if t is None:
            t = self.server.history.resume_pos(vid, media.item.duration)
        self.server.history.touch(media.item, t)
        await self._start(t, gen)

    async def seek(self, t: float):
        if not self.media or self.media.item.live:
            return
        dur = self.media.item.duration
        t = max(0.0, min(float(t), (dur - 1.0) if dur else float(t)))
        self.gen += 1
        await self._start(t, self.gen)

    async def pause(self, paused: bool):
        self.paused = paused
        if self.state in ("playing", "paused", "buffering"):
            await self.set_state("paused" if paused else "playing")

    async def stop(self):
        self.gen += 1
        await self._stop_pipeline()
        if self.media:
            self.server.history.update_pos(self.media.item.id, self.client_pos)
            self.server.history.save()
        self.media = None
        self.owner = None
        await self.set_state("idle")

    def position(self, gen: int, t: float):
        if gen != self.gen:
            return
        self.client_pos = float(t)
        if self.media and self.state in ("playing", "paused"):
            self.server.history.update_pos(self.media.item.id, self.client_pos)
        self.pos_changed.set()
        self.pos_changed.clear()
        self.wake()

    # ---- pipeline ----

    async def _stop_pipeline(self):
        p, task = self.pipeline, self.pipe_task
        self.pipeline = None
        self.pipe_task = None
        self.vq.clear()
        self.aq.clear()
        self.pos_changed.set()          # release throttled readers
        self.pos_changed.clear()
        if p:
            await p.stop()
        if task:
            task.cancel()

    async def _start(self, t: float, gen: int):
        await self._stop_pipeline()
        if gen != self.gen or not self.media:
            return
        self.start = t
        self.client_pos = t
        self.pipeline = Pipeline(self.cfg, self.media, t, self)
        await self.set_state("buffering")
        self.pipe_task = asyncio.create_task(self._run_pipeline(self.pipeline, gen))

    async def _run_pipeline(self, p: Pipeline, gen: int):
        try:
            await p.run()
        except Exception as e:  # noqa: BLE001
            log.exception("pipeline")
            p.stderr_tail.append(str(e))
            p.returncode = -1
        if gen != self.gen or p is not self.pipeline:
            return
        self.wake()
        if p.returncode not in (0, None) and not self.closed:
            tail = " | ".join(p.stderr_tail)
            log.warning("ffmpeg exited %s: %s", p.returncode, tail)
            # Expired / refused stream URL or a dropped connection: re-resolve
            # once or twice and carry on from where the page is.
            if self.retries < 2 and self.media:
                self.retries += 1
                await asyncio.sleep(1.0)
                if gen != self.gen:
                    return
                try:
                    self.media = await asyncio.to_thread(self.server.yt.resolve, self.media.item.id, True)
                except Exception as e:  # noqa: BLE001
                    await self.set_state("error", _short_error(e))
                    return
                self.gen += 1
                await self._start(self.client_pos, self.gen)
                return
            await self.set_state("error", tail or f"ffmpeg exited with {p.returncode}")

    # ---- sending ----

    async def _send_loop(self):
        while not self.closed:
            await self._wake.wait()
            self._wake.clear()
            ws = self.owner
            p = self.pipeline
            if ws is None or ws.closed or p is None:
                continue
            gen = self.gen
            limit = self.client_pos + AHEAD
            try:
                while self.vq and self.vq[0].dts <= limit and gen == self.gen:
                    u = self.vq.popleft()
                    await ws.send_bytes(video_packet(gen, u.pts, u.dts, u.data))
                while self.aq and self.aq[0].media <= limit and gen == self.gen:
                    c = self.aq.popleft()
                    await ws.send_bytes(audio_packet(gen, c.media, c.pcm))
            except (ConnectionResetError, RuntimeError):
                continue
            if gen != self.gen:
                continue
            if self.state == "buffering" and (not p.has_audio or self.client_pos > self.start + 0.05):
                await self.set_state("paused" if self.paused else "playing")
            if p.done and not self.vq and not self.aq and self.state in ("playing", "buffering", "paused") \
                    and p.returncode == 0:
                await self.set_state("ended")
                if self.media:
                    self.server.history.update_pos(self.media.item.id, 0.0)
                    self.server.history.save()

    async def close(self):
        self.closed = True
        await self._stop_pipeline()
        self.sender.cancel()


ERROR_CODES = [
    ("age", re.compile(r"confirm your age|age[- ]restricted|inappropriate for some users", re.I)),
    ("bot_check", re.compile(r"not a bot", re.I)),
    ("login_required", re.compile(r"login details are needed|requires? (?:cookies|login|authentication)|"
                                  r"sign in to|members[- ]only|private video", re.I)),
    ("unavailable", re.compile(r"video unavailable|has been removed|no longer available|"
                               r"not available in your country|this video is unavailable", re.I)),
]


def error_code(e) -> str:
    msg = str(e)
    for code, rx in ERROR_CODES:
        if rx.search(msg):
            return code
    return ""


def _short_error(e: Exception) -> str:
    msg = str(e)
    msg = re.sub(r"\x1b\[[0-9;]*m", "", msg)
    msg = msg.replace("ERROR: ", "")
    msg = re.sub(r"^\[youtube\] [A-Za-z0-9_-]{11}: ", "", msg)
    return msg[:240]


# --------------------------------------------------------------------------
# HTTP / WebSocket server
# --------------------------------------------------------------------------

class Server:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.yt = YouTube(cfg)
        self.history = History(cfg.state_dir / "youtube-history.json")
        self.clients: set[web.WebSocketResponse] = set()
        self.session: Session | None = None
        self._search_cache: dict[str, tuple[float, list]] = {}
        self._feed_cache: dict[str, tuple[float, list]] = {}

    async def broadcast(self, msg: dict):
        text = json.dumps(msg)
        for ws in list(self.clients):
            if not ws.closed:
                try:
                    await ws.send_str(text)
                except (ConnectionResetError, RuntimeError):
                    pass

    def status(self) -> dict:
        ok, version = YouTube.available()
        s = self.session
        if not ok and not self.cfg.fake_media:
            badge = {"level": "off", "text": "yt-dlp missing", "text_tr": "yt-dlp yok"}
        elif s and s.media and s.state in ("playing", "buffering", "resolving"):
            title = s.media.item.title
            badge = {"level": "ok", "text": f"Playing · {title}", "text_tr": f"Oynatılıyor · {title}"}
        elif s and s.media and s.state == "paused":
            title = s.media.item.title
            badge = {"level": "warn", "text": f"Paused · {title}", "text_tr": f"Duraklatıldı · {title}"}
        else:
            badge = {"level": "ok", "text": "Ready", "text_tr": "Hazır"}
        return {"type": "status", "ytdlp": version if ok else None,
                "state": s.state if s else "idle",
                "item": s.media.item.as_dict() if s and s.media else None,
                "max_height": self.cfg.max_h, "account": self.account_info(), "badge": badge}

    def account_info(self) -> dict:
        acc = self.yt.account
        return {"linked": bool(acc), "name": acc.get("name") if acc else None,
                "profile": acc.get("profile") if acc else None}

    async def handle_account(self, request):
        info = self.account_info()
        try:
            info["profiles"] = await asyncio.to_thread(self.yt.browser_profiles)
        except Exception as e:  # noqa: BLE001
            info["profiles"] = []
            info["error"] = _short_error(e)
        return web.json_response(info, headers={"Cache-Control": "no-store"})

    @staticmethod
    def _check_post(request):
        # Same rule as the Settings page: a custom header, so no other site can
        # make the car's browser link or unlink the account.
        if request.headers.get("X-Mazix") != "1":
            raise web.HTTPForbidden(text="missing X-Mazix header")

    async def handle_link(self, request):
        self._check_post(request)
        try:
            await asyncio.to_thread(self.yt.link)
        except Exception as e:  # noqa: BLE001
            log.warning("link: %s", e)
            code = "no_login" if isinstance(e, NotSignedIn) else "session_failed"
            return web.json_response({**self.account_info(), "error": _short_error(e), "code": code},
                                     status=409)
        self._feed_cache.clear()
        self._search_cache.clear()
        log.info("YouTube account linked (Chromium profile %s)", self.yt.account.get("profile"))
        return web.json_response(self.account_info())

    async def handle_unlink(self, request):
        self._check_post(request)
        self.yt.unlink()
        self._feed_cache.clear()
        self._search_cache.clear()
        log.info("YouTube account unlinked")
        return web.json_response(self.account_info())

    async def handle_feed(self, request):
        kind = request.query.get("kind", "subs")
        if kind not in FEEDS:
            return web.json_response({"error": "unknown feed"}, status=400)
        if not self.yt.account:
            return web.json_response({"error": "not signed in"}, status=401)
        hit = self._feed_cache.get(kind)
        if hit and time.monotonic() - hit[0] < 300 and request.query.get("fresh") != "1":
            return web.json_response(hit[1])
        try:
            items = await asyncio.to_thread(self.yt.feed, kind, 36)
        except Exception as e:  # noqa: BLE001
            log.warning("feed %s: %s", kind, e)
            return web.json_response({"error": _short_error(e), "code": error_code(e)}, status=502)
        self._feed_cache[kind] = (time.monotonic(), items)
        return web.json_response(items)

    async def handle_status(self, request):
        return web.json_response(self.status(), headers={"Cache-Control": "no-store"})

    async def handle_history(self, request):
        return web.json_response(self.history.items, headers={"Cache-Control": "no-store"})

    async def handle_search(self, request):
        q = (request.query.get("q") or "").strip()[:200]
        if not q:
            return web.json_response([])
        hit = self._search_cache.get(q.lower())
        if hit and time.monotonic() - hit[0] < 600:
            return web.json_response(hit[1])
        try:
            results = await asyncio.to_thread(self.yt.search, q, self.cfg.results)
        except Exception as e:  # noqa: BLE001
            log.warning("search %r: %s", q, e)
            return web.json_response({"error": _short_error(e), "code": error_code(e)}, status=502)
        self._search_cache[q.lower()] = (time.monotonic(), results)
        return web.json_response(results)

    async def handle_ws(self, request):
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=1 << 16)
        await ws.prepare(request)
        self.clients.add(ws)
        if self.session is None:
            self.session = Session(self)
        await ws.send_str(json.dumps(self.session.state_msg()))
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    m = json.loads(msg.data)
                except ValueError:
                    continue
                await self._command(ws, m)
        finally:
            self.clients.discard(ws)
            s = self.session
            if s and s.owner is ws:
                # The car reloaded or left: keep the stream a moment, then stop.
                asyncio.create_task(self._orphan_check(ws))
        return ws

    async def _command(self, ws, m: dict):
        s = self.session
        kind = m.get("type")
        if kind == "play" and isinstance(m.get("id"), str) and VIDEO_ID_RE.match(m["id"]) or \
                (kind == "play" and self.cfg.fake_media and isinstance(m.get("id"), str)):
            t = m.get("t")
            await s.play(ws, m["id"], float(t) if isinstance(t, (int, float)) else None)
        elif kind == "seek" and isinstance(m.get("t"), (int, float)):
            if s.owner is ws:
                await s.seek(m["t"])
        elif kind in ("pause", "resume"):
            if s.owner is ws:
                await s.pause(kind == "pause")
        elif kind == "stop":
            if s.owner is ws:
                await s.stop()
        elif kind == "pos" and isinstance(m.get("t"), (int, float)) and isinstance(m.get("gen"), int):
            if s.owner is ws:
                s.position(m["gen"], m["t"])

    async def _orphan_check(self, ws):
        await asyncio.sleep(30)
        s = self.session
        if s and s.owner is ws:
            log.info("owner page gone: stopping playback")
            await s.stop()

    async def on_shutdown(self, app):
        if self.session:
            await self.session.close()
        for ws in list(self.clients):
            await ws.close()

    def make_app(self) -> web.Application:
        app = web.Application()
        routes = [web.get("/ws", self.handle_ws), web.get("/status", self.handle_status),
                  web.get("/search", self.handle_search), web.get("/history", self.handle_history),
                  web.get("/feed", self.handle_feed), web.get("/account", self.handle_account),
                  web.post("/account/link", self.handle_link),
                  web.post("/account/unlink", self.handle_unlink)]
        app.router.add_routes(routes)
        if self.cfg.dev_web:
            add_dev_routes(app, self, Path(self.cfg.dev_web))
        app.on_shutdown.append(self.on_shutdown)
        return app


def add_dev_routes(app: web.Application, server: Server, web_dir: Path):
    """Development only: the page and the API under one origin, like the gateway."""
    pre = "/mx/svc/youtube"
    app.router.add_get(pre + "/ws", server.handle_ws)
    app.router.add_get(pre + "/status", server.handle_status)
    app.router.add_get(pre + "/search", server.handle_search)
    app.router.add_get(pre + "/history", server.handle_history)
    app.router.add_get(pre + "/feed", server.handle_feed)
    app.router.add_get(pre + "/account", server.handle_account)
    app.router.add_post(pre + "/account/link", server.handle_link)
    app.router.add_post(pre + "/account/unlink", server.handle_unlink)

    async def static(request):
        rel = request.match_info["path"]
        p = (web_dir / rel).resolve()
        if p.is_dir():
            p = p / "index.html"
        if not str(p).startswith(str(web_dir.resolve())) or not p.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(p, headers={"Cache-Control": "no-store"})

    app.router.add_get("/mx/{path:.*}", static)


def main():
    logging.basicConfig(level=os.environ.get("YOUTUBE_LOG", "INFO"),
                        format="%(levelname)s %(name)s: %(message)s")
    cfg = Config()
    ok, version = YouTube.available()
    log.info("yt-dlp: %s", version if ok else f"NOT AVAILABLE ({version})")
    server = Server(cfg)
    web.run_app(server.make_app(), host=cfg.bind, port=cfg.port, print=None, access_log=None)


if __name__ == "__main__":
    main()

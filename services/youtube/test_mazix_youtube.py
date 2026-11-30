#!/usr/bin/env python3
"""Tests for mazix-youtube. Needs ffmpeg with libx264 + aac (no network).

    python3 -m unittest services/youtube/test_mazix_youtube.py

The end-to-end test runs the real service with YOUTUBE_FAKE_MEDIA (a local
fragmented MP4 like YouTube's), plays it over the WebSocket as the page
would (reporting a real-time clock), seeks, and checks the wire format.
"""
import asyncio
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mazix_youtube as mz  # noqa: E402

HAVE_FFMPEG = shutil.which("ffmpeg") is not None


def make_media(path: Path, seconds=12, gop=48):
    """640x360@24 H.264 (B-frames, 2 s GOP) + 44.1 kHz AAC, fragmented MP4."""
    subprocess.run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", f"testsrc2=size=640x360:rate=24:duration={seconds}",
        "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=44100:duration={seconds}",
        "-c:v", "libx264", "-preset", "ultrafast", "-bf", "2", "-g", str(gop), "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "96k",
        "-movflags", "+frag_keyframe+empty_moov+default_base_moof", str(path),
    ], check=True)


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg missing")
class DemuxTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.mp4 = Path(cls.tmp.name) / "t.mp4"
        make_media(cls.mp4, seconds=6)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def ts_bytes(self, ss=0.0):
        args = ["ffmpeg", "-hide_banner", "-loglevel", "error"]
        if ss:
            args += ["-ss", str(ss)]
        args += ["-i", str(self.mp4), "-copyts", "-map", "0:v:0", "-c:v", "copy", "-f", "mpegts",
                 "-muxdelay", "0", "-muxpreload", "0", "pipe:1"]
        return subprocess.run(args, capture_output=True, check=True).stdout

    def test_all_frames_with_timestamps(self):
        data = self.ts_bytes()
        d = mz.TsVideoDemuxer()
        units = []
        for i in range(0, len(data), 1000):          # odd chunk sizes, like a pipe
            units += d.feed(data[i:i + 1000])
        units += d.finish()
        self.assertEqual(len(units), 6 * 24)
        pts = sorted(u[0] for u in units)
        self.assertAlmostEqual(pts[0], 0.0, delta=0.1)
        self.assertAlmostEqual(pts[-1], 6 - 1 / 24, delta=0.1)
        dts = [u[1] for u in units]
        self.assertEqual(dts, sorted(dts), "decode order")
        keys = [u for u in units if mz.is_idr(u[2])]
        self.assertEqual(len(keys), 3)                 # 6 s / 2 s GOP
        self.assertTrue(units[0][2].startswith(b"\x00\x00\x00\x01") or units[0][2].startswith(b"\x00\x00\x01"))

    def test_seek_starts_at_keyframe_before(self):
        units = mz.TsVideoDemuxer().feed(self.ts_bytes(ss=3.0))
        self.assertTrue(mz.is_idr(units[0][2]))
        # GOP boundary before 3.0 (+ the B-frame composition delay of 2 frames)
        self.assertAlmostEqual(units[0][0], 2.0, delta=0.1)

    def test_packets(self):
        v = mz.video_packet(70000, 1.5, 1.25, b"\x00\x00\x00\x01\x65\x88")
        kind, flags, gen, pts, dts = struct.unpack_from("<BBHdd", v)
        self.assertEqual((kind, flags, gen, pts, dts), (0x11, 1, 70000 & 0xFFFF, 1.5, 1.25))
        a = mz.audio_packet(3, 2.0, b"\x01\x00" * 4)
        kind, ch, gen, rate, media = struct.unpack_from("<BBHId", a)
        self.assertEqual((kind, ch, gen, rate, media), (0x12, 2, 3, 48000, 2.0))
        self.assertEqual(len(a), 16 + 8)


class ConfigTest(unittest.TestCase):
    def test_format_is_h264(self):
        cfg = mz.Config({"YOUTUBE_MAX_H": "480"})
        self.assertIn("vcodec^=avc1", cfg.format)
        self.assertIn("height<=480", cfg.format)

    def test_ffmpeg_command_headers_and_seek(self):
        cfg = mz.Config({})
        media = mz.Media(mz.Item("abcdefghijk"), [
            {"url": "https://v", "headers": {"User-Agent": "UA", "Accept": "*/*"}, "video": True, "audio": False},
            {"url": "https://a", "headers": {}, "video": False, "audio": True},
        ])
        cmd = mz.ffmpeg_command(cfg, media, 12.5, 5, 6)
        self.assertEqual(cmd.count("-ss"), 2)
        self.assertIn("UA", cmd)
        self.assertIn("Accept: */*\r\n", cmd)
        self.assertIn("pipe:5", cmd)
        self.assertIn("pipe:6", cmd)
        # video from input 0 → pipe:5, audio from input 1 → pipe:6
        self.assertLess(cmd.index("0:v:0"), cmd.index("pipe:5"))
        self.assertLess(cmd.index("pipe:5"), cmd.index("1:a:0"))
        self.assertLess(cmd.index("1:a:0"), cmd.index("pipe:6"))


class AccountTest(unittest.TestCase):
    """Account endpoints without a real Google account: the failure paths."""

    def test_account_endpoints(self):
        asyncio.run(self._scenario())

    async def _scenario(self):
        try:
            import yt_dlp  # noqa: F401
        except ImportError:
            self.skipTest("yt-dlp not installed")
        from aiohttp import ClientSession, web
        with tempfile.TemporaryDirectory() as tmp:
            chromium = Path(tmp) / "chromium"
            chromium.mkdir()
            cfg = mz.Config({"YOUTUBE_STATE_DIR": tmp, "YOUTUBE_CHROMIUM_DIR": str(chromium),
                             "YOUTUBE_ACCOUNT_FILE": str(Path(tmp) / "acct.json")})
            server = mz.Server(cfg)
            runner = web.AppRunner(server.make_app())
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            base = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
            try:
                async with ClientSession() as http:
                    async with http.get(f"{base}/account") as r:
                        acc = await r.json()
                    self.assertFalse(acc["linked"])
                    self.assertEqual(acc["profiles"], [])
                    async with http.post(f"{base}/account/link") as r:
                        self.assertEqual(r.status, 403)        # no X-Mazix header
                    async with http.post(f"{base}/account/link", headers={"X-Mazix": "1"}) as r:
                        self.assertEqual(r.status, 409)
                        self.assertIn("signed in", (await r.json())["error"])
                    async with http.get(f"{base}/feed?kind=subs") as r:
                        self.assertEqual(r.status, 401)
                    async with http.get(f"{base}/feed?kind=nope") as r:
                        self.assertEqual(r.status, 400)
                    # A stored link is picked up and removed again.
                    (Path(tmp) / "acct.json").write_text(json.dumps({"browser": "chromium", "profile": "Default", "name": "Work"}))
                    server.yt = mz.YouTube(cfg)
                    async with http.get(f"{base}/status") as r:
                        self.assertTrue((await r.json())["account"]["linked"])
                    async with http.post(f"{base}/account/unlink", headers={"X-Mazix": "1"}) as r:
                        self.assertFalse((await r.json())["linked"])
                    self.assertFalse((Path(tmp) / "acct.json").exists())
            finally:
                await runner.cleanup()


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg missing")
class EndToEndTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.mp4 = Path(cls.tmp.name) / "fake.mp4"
        make_media(cls.mp4, seconds=12)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_play_seek_stop(self):
        asyncio.run(self._scenario())

    async def _scenario(self):
        from aiohttp import ClientSession, WSMsgType, web
        cfg = mz.Config({"YOUTUBE_FAKE_MEDIA": str(self.mp4), "YOUTUBE_STATE_DIR": self.tmp.name})
        server = mz.Server(cfg)
        runner = web.AppRunner(server.make_app())
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        try:
            async with ClientSession() as http:
                async with http.get(f"{base}/search?q=cats") as r:
                    res = await r.json()
                self.assertEqual(res[0]["id"], "fakemedia01")
                async with http.get(f"{base}/status") as r:
                    self.assertIn("badge", await r.json())

                async with http.ws_connect(f"{base}/ws") as ws:
                    first = await ws.receive_json()
                    self.assertEqual(first["state"], "idle")
                    await ws.send_json({"type": "play", "id": "fakemedia01", "t": 0})
                    got = await self._collect(ws, seconds=2.5, start=0.0)
                    self.assertTrue(got["video"], "video arrived")
                    self.assertTrue(got["audio"], "audio arrived")
                    gen = got["gen"]
                    v_pts = [p for g, p, d, k in got["video"] if g == gen]
                    self.assertTrue(got["video"][0][3], "starts with a keyframe")
                    # Flow control: never more than AHEAD past the reported clock.
                    self.assertLessEqual(max(d for g, p, d, k in got["video"]), got["clock"] + mz.AHEAD + 0.1)
                    a_media = [m for g, m, n in got["audio"] if g == gen]
                    self.assertAlmostEqual(a_media[0], 0.0, delta=0.001)
                    gaps = [round(b - a, 4) for a, b in zip(a_media, a_media[1:])]
                    self.assertTrue(all(abs(x - 0.04) < 0.001 for x in gaps), "contiguous 40 ms chunks")
                    self.assertGreater(len(v_pts), 24)
                    self.assertIn("playing", got["states"])

                    await ws.send_json({"type": "seek", "t": 7.0})
                    got2 = await self._collect(ws, seconds=1.5, start=7.0)
                    self.assertGreater(got2["gen"], gen)
                    vids = [x for x in got2["video"] if x[0] == got2["gen"]]
                    auds = [x for x in got2["audio"] if x[0] == got2["gen"]]
                    self.assertTrue(vids[0][3], "seek starts on a keyframe")
                    self.assertAlmostEqual(vids[0][1], 6.0, delta=0.1)     # GOP before 7.0
                    self.assertAlmostEqual(auds[0][1], 7.0, delta=0.001)

                    await ws.send_json({"type": "stop"})
                    for _ in range(20):
                        m = await ws.receive(timeout=5)
                        if m.type == WSMsgType.TEXT and json.loads(m.data).get("state") == "idle":
                            break
                    else:
                        self.fail("no idle after stop")

                async with http.get(f"{base}/history") as r:
                    hist = await r.json()
                self.assertEqual(hist[0]["id"], "fakemedia01")
        finally:
            await runner.cleanup()

    async def _collect(self, ws, seconds, start):
        """Receive like the page: report a real-time clock from `start` every 250 ms."""
        from aiohttp import WSMsgType
        out = {"video": [], "audio": [], "states": [], "gen": None, "clock": start}
        t0 = None
        end = time.monotonic() + seconds + 6
        last_pos = 0.0
        while time.monotonic() < end:
            try:
                m = await ws.receive(timeout=0.25)
            except asyncio.TimeoutError:
                m = None
            if m is not None:
                if m.type == WSMsgType.TEXT:
                    msg = json.loads(m.data)
                    out["states"].append(msg["state"])
                    out["gen"] = msg["gen"]
                elif m.type == WSMsgType.BINARY:
                    b = m.data
                    if b[0] == mz.KIND_VIDEO:
                        _, flags, gen, pts, dts = struct.unpack_from("<BBHdd", b)
                        out["video"].append((gen, pts, dts, bool(flags & 1)))
                    elif b[0] == mz.KIND_AUDIO:
                        _, ch, gen, rate, media = struct.unpack_from("<BBHId", b)
                        out["audio"].append((gen, media, (len(b) - 16) // 4))
                        if t0 is None and gen == out["gen"]:
                            t0 = time.monotonic()       # the page starts its clock
            if t0 is not None:
                if time.monotonic() - t0 > seconds:
                    break
                if time.monotonic() - last_pos > 0.25 and out["gen"] is not None:
                    out["clock"] = start + (time.monotonic() - t0)
                    await ws.send_json({"type": "pos", "gen": out["gen"], "t": out["clock"]})
                    last_pos = time.monotonic()
        return out


if __name__ == "__main__":
    unittest.main()

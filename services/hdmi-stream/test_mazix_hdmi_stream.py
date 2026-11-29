#!/usr/bin/env python3
"""Tests for mazix_hdmi_stream.

    python3 -m unittest services/hdmi-stream/test_mazix_hdmi_stream.py -v

The end-to-end test needs ffmpeg (no capture stick: it feeds the service
a synthetic MJPEG source through HDMI_FFMPEG_ARGS).
"""
import asyncio
import json
import os
import random
import shutil
import socket
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mazix_hdmi_stream as m  # noqa: E402


def fake_jpeg(n: int, size: int = 300) -> bytes:
    body = bytes((n * 7 + i) % 251 for i in range(size))
    return b"\xff\xd8" + body + b"\xff\xd9"


def part(frame: bytes, tag: bytes = b"mzx") -> bytes:
    return (b"--" + tag + b"\r\nContent-type: image/jpeg\r\nContent-length: "
            + str(len(frame)).encode() + b"\r\n\r\n" + frame + b"\r\n")


class SplitterTests(unittest.TestCase):
    def test_whole_stream(self):
        frames = [fake_jpeg(i) for i in range(5)]
        s = m.MultipartJpegSplitter()
        self.assertEqual(s.feed(b"".join(part(f) for f in frames)), frames)

    def test_random_chunking(self):
        rng = random.Random(1)
        frames = [fake_jpeg(i, size=rng.randint(10, 5000)) for i in range(40)]
        stream = b"".join(part(f) for f in frames)
        for _ in range(20):
            s = m.MultipartJpegSplitter()
            out, pos = [], 0
            while pos < len(stream):
                n = rng.randint(1, 3000)
                out += s.feed(stream[pos:pos + n])
                pos += n
            self.assertEqual(out, frames)

    def test_resyncs_after_garbage(self):
        frames = [fake_jpeg(i) for i in range(3)]
        junk = bytes(random.Random(2).randrange(256) for _ in range(9000)).replace(b"--mzx", b"xxxxx")
        s = m.MultipartJpegSplitter()
        out = s.feed(junk + b"".join(part(f) for f in frames))
        self.assertEqual(out, frames)

    def test_drops_non_jpeg_parts(self):
        s = m.MultipartJpegSplitter()
        out = s.feed(part(b"not a jpeg") + part(fake_jpeg(1)))
        self.assertEqual(out, [fake_jpeg(1)])

    def test_waits_for_incomplete_frame(self):
        frame = fake_jpeg(3, size=1000)
        data = part(frame)
        s = m.MultipartJpegSplitter()
        self.assertEqual(s.feed(data[:500]), [])
        self.assertEqual(s.feed(data[500:]), [frame])


class FanOutTests(unittest.IsolatedAsyncioTestCase):
    async def test_latest_value_skips_stale_frames(self):
        lv = m.LatestValue()
        for i in range(5):
            await lv.publish(i)
        seq, val = await asyncio.wait_for(lv.next_after(0), 1)
        self.assertEqual((seq, val), (5, 4))

    async def test_latest_value_waits_after_clear(self):
        lv = m.LatestValue()
        await lv.publish("a")
        await lv.clear()
        waiter = asyncio.create_task(lv.next_after(0))
        await asyncio.sleep(0.05)
        self.assertFalse(waiter.done())
        await lv.publish("b")
        self.assertEqual(await asyncio.wait_for(waiter, 1), (2, "b"))

    async def test_drop_oldest_queue(self):
        q = m.DropOldestQueue(maxsize=2)
        for i in range(5):
            q.put_latest(i)
        self.assertEqual([q.get_nowait(), q.get_nowait()], [3, 4])


class ConfigTests(unittest.TestCase):
    def test_defaults_and_bad_values(self):
        c = m.Config({"HDMI_STREAM_W": "oops", "HDMI_AUDIO": "LOUD"})
        self.assertEqual((c.width, c.height, c.fps, c.audio), (1280, 720, 30, "bt"))

    def test_v4l2_command(self):
        c = m.Config({"HDMI_STREAM_W": "1920", "HDMI_STREAM_H": "1080", "HDMI_STREAM_FPS": "60"})
        cmd = m.Capture(c, None, None).ffmpeg_command("/dev/video0")
        joined = " ".join(cmd)
        self.assertIn("-f v4l2 -input_format mjpeg -video_size 1920x1080 -framerate 60 -i /dev/video0", joined)
        self.assertIn("-c:v copy -bsf:v mjpeg2jpeg -f mpjpeg -boundary_tag mzx pipe:1", joined)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
class EndToEndTests(unittest.IsolatedAsyncioTestCase):
    async def test_stream_status_and_idle_stop(self):
        from aiohttp import ClientSession, WSMsgType, web

        port = free_port()
        cfg = m.Config({
            "HDMI_STREAM_PORT": str(port),
            "HDMI_AUDIO": "off",
            "HDMI_IDLE_STOP_SEC": "0.5",
            "HDMI_FFMPEG_ARGS": "-re -f lavfi -i testsrc2=size=640x360:rate=25 -c:v mjpeg -q:v 6",
        })
        server = m.Server(cfg)
        runner = web.AppRunner(server.make_app())
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", port).start()
        try:
            async with ClientSession() as http:
                async with http.ws_connect(f"http://127.0.0.1:{port}/ws") as ws:
                    first = await ws.receive(timeout=5)
                    self.assertEqual(first.type, WSMsgType.TEXT)
                    self.assertEqual(json.loads(first.data)["type"], "status")
                    jpegs = 0
                    while jpegs < 40:          # > 1 s, so the fps window has filled
                        msg = await ws.receive(timeout=10)
                        if msg.type == WSMsgType.BINARY:
                            self.assertEqual(msg.data[:3], b"\x03\xff\xd8")
                            self.assertEqual(msg.data[-2:], b"\xff\xd9")
                            jpegs += 1
                    async with http.get(f"http://127.0.0.1:{port}/status") as r:
                        st = await r.json()
                    self.assertEqual(st["state"], "streaming")
                    self.assertEqual(st["badge"]["level"], "ok")
                    self.assertGreater(st["fps"], 5)
                # last viewer gone → capture stops after HDMI_IDLE_STOP_SEC
                for _ in range(40):
                    if not server.capture.running:
                        break
                    await asyncio.sleep(0.1)
                self.assertFalse(server.capture.running)
                self.assertEqual(server.capture.state, "idle")
        finally:
            await runner.cleanup()


if __name__ == "__main__":
    unittest.main(verbosity=2)

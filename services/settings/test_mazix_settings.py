#!/usr/bin/env python3
"""Tests for mazix_settings.

    python3 -m unittest services/settings/test_mazix_settings.py -v

No Bluetooth adapter, PipeWire, sudo or tesla-display needed: the HTTP tests
put small fake versions of bluetoothctl, pactl, systemctl, sudo, v4l2-ctl,
vcgencmd, ip and iw first on PATH (they keep their state in a JSON file).
"""
import asyncio
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mazix_settings as m  # noqa: E402

from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

HEADERS = {"X-Mazix": "1"}


def sha256_crypt(password: str, salt: str = "kasm") -> str:
    """KasmVNC 1.4 hashes: crypt(pw, "$5$kasm$"); newer ones use a random salt."""
    if shutil.which("openssl"):
        out = subprocess.run(["openssl", "passwd", "-5", "-salt", salt, password],
                             capture_output=True, text=True, check=True).stdout.strip()
        if m.CRYPT:
            assert m.CRYPT(password, out) == out, "libcrypt and openssl disagree"
        return out
    return m.CRYPT(password, f"$5${salt}$")


# --------------------------------------------------------------------------
# Pure helpers
# --------------------------------------------------------------------------

class KasmpasswdTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.pw = os.path.join(self.tmp, ".kasmpasswd")
        with open(self.pw, "w") as f:
            f.write(f"pi:{sha256_crypt('secret123')}:wo\n"
                    f"viewer:{sha256_crypt('viewonly', 'Zx9')}:r\n"
                    "broken-line-without-fields\n"
                    f"ops:{sha256_crypt('other-pass', 'Q1w2E3r4')}:w\n")
        self.cfg = m.Config({"HOME": self.tmp, "KASMPASSWD_FILE": self.pw})

    @unittest.skipIf(m.CRYPT is None, "no crypt(3)")
    def test_passwords(self):
        a = m.Auth(self.cfg)
        self.assertTrue(a.password_set())
        self.assertTrue(a.check("secret123"))
        self.assertTrue(a.check("other-pass"))          # second writer, random salt
        self.assertFalse(a.check("viewonly"))           # read-only users can't change settings
        self.assertFalse(a.check("secret1234"))
        self.assertFalse(a.check(""))
        self.assertFalse(a.check(None))
        self.assertFalse(a.check("x" * 300))

    def test_parse(self):
        with open(self.pw, "rb") as f:
            entries = m.parse_kasmpasswd(f.read())
        self.assertEqual([(u, p) for u, _h, p in entries], [("pi", "wo"), ("viewer", "r"), ("ops", "w")])

    def test_no_file(self):
        os.unlink(self.pw)
        a = m.Auth(self.cfg)
        self.assertFalse(a.password_set())
        self.assertFalse(a.check("secret123"))

    def test_secret_created_private_and_reused(self):
        a = m.Auth(self.cfg)
        path = self.cfg.secret_file
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(m.Auth(self.cfg).secret, a.secret)

    def test_tokens(self):
        a = m.Auth(self.cfg)
        now = time.time()
        tok = a.issue(now)
        self.assertIsNotNone(a.verify(tok, now))
        self.assertIsNone(a.verify(tok, now + a.max_age + 1))          # expired
        self.assertIsNone(a.verify(tok[:-2] + "AA", now))              # tampered
        self.assertIsNone(a.verify("1.2", now))
        self.assertIsNone(a.verify(None, now))
        exp, nonce, sig = tok.split(".")
        self.assertIsNone(a.verify(f"{int(exp) + 999}.{nonce}.{sig}", now))   # extended expiry
        # A new desktop password logs everyone out.
        with open(self.pw, "a") as f:
            f.write("new:$5$x$y:w\n")
        self.assertIsNone(a.verify(tok, now))
        # A different secret (another Pi) doesn't accept it either.
        b = m.Auth(m.Config({"HOME": self.tmp, "KASMPASSWD_FILE": self.pw,
                             "SETTINGS_SECRET_FILE": os.path.join(self.tmp, "other.secret")}))
        self.assertIsNone(b.verify(a.issue(now), now))

    def test_rate_limit(self):
        a = m.Auth(self.cfg)
        t0 = 1000.0
        for i in range(m.LOGIN_MAX_FAILS):
            self.assertEqual(a.retry_after("10.0.0.2", t0 + i), 0)
            a.record_failure("10.0.0.2", t0 + i)
        self.assertGreater(a.retry_after("10.0.0.2", t0 + 10), 0)
        self.assertEqual(a.retry_after("10.0.0.3", t0 + 10), 0)       # per client
        self.assertEqual(a.retry_after("10.0.0.2", t0 + m.LOGIN_WINDOW_SEC + 5), 0)
        a.record_failure("10.0.0.4", t0)
        a.record_success("10.0.0.4")
        self.assertNotIn("10.0.0.4", a.failures)


BT_SHOW = """\
Controller D8:3A:DD:12:34:56 (public)
\tName: mazixpi
\tAlias: iPhone-Pi
\tClass: 0x00240404
\tPowered: yes
\tPowerState: on
\tDiscoverable: no
\tDiscoverableTimeout: 0x000000b4
\tPairable: yes
\tUUID: Audio Source              (0000110a-0000-1000-8000-00805f9b34fb)
\tDiscovering: no
"""

BT_INFO = """\
Device 4C:FC:AA:01:02:03 (public)
\tName: Tesla Model 3
\tAlias: Tesla Model 3
\tClass: 0x00240408
\tIcon: audio-card
\tPaired: yes
\tBonded: yes
\tTrusted: yes
\tBlocked: no
\tConnected: yes
\tLegacyPairing: no
\tUUID: Audio Sink                (0000110b-0000-1000-8000-00805f9b34fb)
\tUUID: A/V Remote Control        (0000110e-0000-1000-8000-00805f9b34fb)
\tRSSI: 0xffffffc2 (-62)
"""


class BluetoothParseTests(unittest.TestCase):
    def test_devices(self):
        text = ("\x1b[0;94m[bluetooth]\x1b[0m# Device 4C:FC:AA:01:02:03 Tesla Model 3\n"
                "Device aa:bb:cc:dd:ee:ff AA-BB-CC-DD-EE-FF\n"
                "[NEW] Device 11:22:33:44:55:66 Ignored\n"
                "Device 4C:FC:AA:01:02:03 Tesla Model 3\n"
                "Agent registered\n")
        self.assertEqual(m.parse_bt_devices(text),
                         [("4C:FC:AA:01:02:03", "Tesla Model 3"), ("AA:BB:CC:DD:EE:FF", "AA-BB-CC-DD-EE-FF")])

    def test_show(self):
        p = m.parse_bt_props(BT_SHOW)
        self.assertEqual(p["Alias"], "iPhone-Pi")
        self.assertTrue(m.yes(p["Powered"]))
        self.assertFalse(m.yes(p["Discovering"]))

    def test_device_from_info(self):
        d = m.bt_device("4C:FC:AA:01:02:03", "Tesla Model 3", m.parse_bt_props(BT_INFO))
        self.assertEqual(d["name"], "Tesla Model 3")
        self.assertTrue(d["paired"] and d["trusted"] and d["connected"] and d["audio"])
        self.assertEqual(d["rssi"], -62)
        self.assertEqual(m._rssi("-71"), -71)

    def test_unnamed_device(self):
        d = m.bt_device("AA:BB:CC:DD:EE:FF", "AA-BB-CC-DD-EE-FF",
                        {"Alias": "AA-BB-CC-DD-EE-FF", "Paired": "no"})
        self.assertEqual(d["name"], "")

    def test_ok(self):
        self.assertTrue(m.bt_ok(0, "Attempting to pair\nPairing successful\n", "Pairing successful"))
        self.assertTrue(m.bt_ok(1, "Pairing successful", "Pairing successful"))
        self.assertFalse(m.bt_ok(0, "Failed to connect: org.bluez.Error.Failed br-connection-refused", "Connection successful"))
        self.assertFalse(m.bt_ok(0, "Device AA:BB:CC:DD:EE:FF not available", "x"))
        self.assertTrue(m.bt_ok(0, "Changing discoverable on succeeded", "succeeded"))


class AudioParseTests(unittest.TestCase):
    def test_json(self):
        data = [{"index": 55, "name": "bluez_output.4C_FC_AA_01_02_03.1", "description": "Tesla Model 3", "state": "RUNNING"},
                {"index": 40, "name": "alsa_output.platform-107c701400.hdmi.hdmi-stereo",
                 "description": "Built-in Audio Digital Stereo (HDMI)", "state": "SUSPENDED"}]
        sinks = m.parse_sinks_json(json.dumps(data))
        self.assertEqual(sinks[0]["mac"], "4C:FC:AA:01:02:03")
        self.assertTrue(sinks[0]["bluetooth"])
        self.assertFalse(sinks[1]["bluetooth"])
        self.assertEqual(sinks[1]["state"], "suspended")
        self.assertIsNone(m.parse_sinks_json("Connection failure"))

    def test_short(self):
        text = ("40\talsa_output.hdmi-stereo\tPipeWire\ts32le 2ch 48000Hz\tSUSPENDED\n"
                "55\tbluez_sink.4C_FC_AA_01_02_03.a2dp_sink\tPipeWire\ts16le 2ch 48000Hz\tRUNNING\n")
        sinks = m.parse_sinks_short(text)
        self.assertEqual([s["name"] for s in sinks],
                         ["alsa_output.hdmi-stereo", "bluez_sink.4C_FC_AA_01_02_03.a2dp_sink"])
        self.assertEqual(sinks[1]["mac"], "4C:FC:AA:01:02:03")


CONFIG_ENV = """\
# maziX TeslaPI config
HOTSPOT_SSID="PiTesla"
HOTSPOT_PASSWORD="change-me-please"
CARPLAY_W=1280
CARPLAY_H=720
CARPLAY_FPS=30
CARPLAY_AUDIO="pipewire"         # pipewire (= Bluetooth to the car) | browser | both | off
CARPLAY_NAME='maziX'             # name the phone sees when pairing
PI_USER="${USER}"
"""


class EnvFileTests(unittest.TestCase):
    def test_shell_update_keeps_comments_and_quotes(self):
        new = m.update_env_text(CONFIG_ENV, {"CARPLAY_FPS": "60", "CARPLAY_AUDIO": "browser",
                                             "CARPLAY_NAME": "maziX Car", "CARPLAY_DPI": "200"}, shell=True)
        self.assertIn('CARPLAY_FPS=60\n', new)
        self.assertIn('CARPLAY_AUDIO="browser"         # pipewire (= Bluetooth', new)
        self.assertIn("CARPLAY_NAME='maziX Car'             # name the phone", new)
        self.assertIn('PI_USER="${USER}"', new)
        self.assertTrue(new.rstrip().endswith("CARPLAY_DPI=200"))
        self.assertEqual(m.read_env_text(new, shell=True)["CARPLAY_NAME"], "maziX Car")
        # bash agrees with our reading of the file
        out = subprocess.run(["bash", "-c", 'set -a; . /dev/stdin; printf "%s|%s|%s" "$CARPLAY_NAME" "$CARPLAY_AUDIO" "$CARPLAY_DPI"'],
                             input=new, capture_output=True, text=True, env={"USER": "pi", "PATH": os.environ["PATH"]})
        self.assertEqual(out.stdout, "maziX Car|browser|200")

    def test_unchanged_text_round_trips(self):
        self.assertEqual(m.update_env_text(CONFIG_ENV, {"CARPLAY_FPS": "30"}, shell=True), CONFIG_ENV)

    def test_systemd_env_values(self):
        text = "# Generated\nCARPLAY_NAME=maziX Car\nCARPLAY_FPS=30\n"
        self.assertEqual(m.read_env_text(text, shell=False)["CARPLAY_NAME"], "maziX Car")
        new = m.update_env_text(text, {"CARPLAY_NAME": "Road Trip", "CARPLAY_FPS": "60"}, shell=False)
        self.assertEqual(new, '# Generated\nCARPLAY_NAME="Road Trip"\nCARPLAY_FPS=60\n')

    def test_write_keeps_mode(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        p = os.path.join(d, "config.env")
        with open(p, "w") as f:
            f.write("A=1\n")
        os.chmod(p, 0o600)
        m.write_file_keeping_mode(p, "A=2\n")
        self.assertEqual(open(p).read(), "A=2\n")
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)
        self.assertEqual([n for n in os.listdir(d)], ["config.env"])   # no temp files left


V4L2_OUT = """\
ioctl: VIDIOC_ENUM_FMT
\tType: Video Capture

\t[0]: 'MJPG' (Motion-JPEG, compressed)
\t\tSize: Discrete 1920x1080
\t\t\tInterval: Discrete 0.017s (60.000 fps)
\t\t\tInterval: Discrete 0.033s (30.000 fps)
\t\tSize: Discrete 1280x720
\t\t\tInterval: Discrete 0.017s (60.000 fps)
\t\tSize: Discrete 720x480
\t\t\tInterval: Discrete 0.040s (25.000 fps)
\t[1]: 'YUYV' (YUYV 4:2:2)
\t\tSize: Discrete 2560x1440
\t\t\tInterval: Discrete 0.200s (5.000 fps)
"""


class MiscParseTests(unittest.TestCase):
    def test_v4l2(self):
        modes = m.parse_v4l2_formats(V4L2_OUT)
        self.assertEqual(modes, {"1920x1080": {60, 30}, "1280x720": {60}, "720x480": {25}})
        self.assertEqual(m._size_sort(modes), ["1920x1080", "1280x720", "720x480"])
        old = "Index       : 0\nType        : Video Capture\nPixel Format: 'MJPG' (compressed)\n" \
              "Name        : Motion-JPEG\n\tSize: Discrete 640x480\n\t\tInterval: Discrete 0.033s (30.000 fps)\n"
        self.assertEqual(m.parse_v4l2_formats(old), {"640x480": {30}})

    def test_throttled(self):
        t = m.decode_throttled(0x50005)
        self.assertTrue(t["undervoltage_now"] and t["throttled_now"] and t["undervoltage_seen"])
        self.assertFalse(t["capped_now"] or t["temp_limit_seen"])
        self.assertEqual(t["raw"], "0x50005")

    def test_meminfo(self):
        self.assertEqual(m.parse_meminfo("MemTotal:  8000 kB\nMemFree: 1 kB\nMemAvailable: 6000 kB\n"),
                         {"total": 8000 * 1024, "available": 6000 * 1024})

    def test_config_defaults(self):
        c = m.Config({"HOME": "/home/pi", "SETTINGS_AUTH": "bogus", "SETTINGS_PORT": "x"})
        self.assertEqual((c.auth, c.port, c.kasmpasswd), ("kasm", 8093, "/home/pi/.kasmpasswd"))
        self.assertEqual(m.Config({"HOME": "/h", "SETTINGS_AUTH": "OFF"}).auth, "off")


# --------------------------------------------------------------------------
# HTTP API against fake host tools
# --------------------------------------------------------------------------

STUB_COMMON = r'''#!/usr/bin/env python3
import json, os, sys, time
STATE = os.environ["STUB_STATE"]
def load():
    with open(STATE) as f:
        return json.load(f)
def save(s):
    tmp = STATE + ".tmp%d" % os.getpid()
    with open(tmp, "w") as f:
        json.dump(s, f)
    os.replace(tmp, STATE)
def logcall(*parts):
    with open(os.environ["STUB_LOG"], "a") as f:
        f.write(" ".join(parts) + "\n")
args = sys.argv[1:]
'''

STUBS = {
    "bluetoothctl": r'''
logcall("bluetoothctl", *args)
s = load(); bt = s["bt"]
def dev(mac):
    return bt["devices"].get(mac.upper())
if not args:                                   # interactive: the scanner
    for line in sys.stdin:
        cmd = line.strip()
        logcall("bluetoothctl-stdin", cmd)
        s = load(); bt = s["bt"]
        if cmd == "scan on":
            bt["discovering"] = True
            for mac, d in bt.get("discoverable_nearby", {}).items():
                bt["devices"][mac] = d
        elif cmd == "scan off":
            bt["discovering"] = False
        save(s)
        if cmd in ("quit", "exit"):
            break
    sys.exit(0)
c = args[0]
if c == "show":
    print("Controller D8:3A:DD:12:34:56 (public)")
    print("\tAlias: iPhone-Pi")
    print("\tPowered: %s" % ("yes" if bt["powered"] else "no"))
    print("\tDiscoverable: %s" % ("yes" if bt["discoverable"] else "no"))
    print("\tDiscovering: %s" % ("yes" if bt["discovering"] else "no"))
elif c == "devices":
    for mac, d in bt["devices"].items():
        print("Device %s %s" % (mac, d.get("name") or mac.replace(":", "-")))
elif c == "info":
    d = dev(args[1])
    if not d:
        print("Device %s not available" % args[1]); sys.exit(1)
    print("Device %s (public)" % args[1])
    if d.get("name"):
        print("\tName: %s" % d["name"]); print("\tAlias: %s" % d["name"])
    else:
        print("\tAlias: %s" % args[1].replace(":", "-"))
    for k in ("Paired", "Trusted", "Connected"):
        print("\t%s: %s" % (k, "yes" if d.get(k.lower()) else "no"))
    if d.get("audio"):
        print("\tIcon: audio-card")
        print("\tUUID: Audio Sink                (0000110b-0000-1000-8000-00805f9b34fb)")
    if "rssi" in d:
        print("\tRSSI: %d" % d["rssi"])
elif c in ("pair", "trust", "connect", "disconnect", "remove"):
    mac = args[1].upper(); d = dev(mac)
    if not d:
        print("Device %s not available" % mac); sys.exit(1)
    if c == "pair":
        if d.get("refuse"):
            print("Attempting to pair with %s" % mac)
            print("Failed to pair: org.bluez.Error.AuthenticationFailed"); sys.exit(1)
        d["paired"] = True; print("Attempting to pair with %s" % mac); print("Pairing successful")
    elif c == "trust":
        d["trusted"] = True; print("Changing %s trust succeeded" % mac)
    elif c == "connect":
        if not d.get("paired"):
            print("Failed to connect: org.bluez.Error.Failed"); sys.exit(1)
        d["connected"] = True; print("Attempting to connect to %s" % mac); print("Connection successful")
    elif c == "disconnect":
        d["connected"] = False; print("Attempting to disconnect from %s" % mac); print("Successful disconnected")
    elif c == "remove":
        del bt["devices"][mac]; print("Device has been removed")
    save(s)
elif c in ("discoverable", "pairable", "power"):
    if c == "discoverable":
        bt["discoverable"] = args[1] == "on"
    if c == "power":
        bt["powered"] = args[1] == "on"
    save(s); print("Changing %s %s succeeded" % (c, args[1]))
else:
    print("Invalid command"); sys.exit(1)
''',
    "pactl": r'''
logcall("pactl", *args)
s = load(); a = s["audio"]
if args[:3] == ["-f", "json", "list"]:
    if a.get("no_json"):
        print("pactl: unrecognized option '-f'", file=sys.stderr); sys.exit(1)
    print(json.dumps([{"name": n, "description": d, "state": "SUSPENDED"} for n, d in a["sinks"]]))
elif args[:3] == ["list", "short", "sinks"]:
    for i, (n, d) in enumerate(a["sinks"]):
        print("%d\t%s\tPipeWire\ts16le 2ch 48000Hz\tSUSPENDED" % (i + 40, n))
elif args == ["get-default-sink"]:
    print(a["default"])
elif args[0] == "set-default-sink":
    a["default"] = args[1]; save(s)
elif args == ["info"]:
    print("Default Sink: %s" % a["default"])
else:
    sys.exit(1)
''',
    "systemctl": r'''
logcall("systemctl", *args)
s = load()
user = args[:1] == ["--user"]
rest = args[1:] if user else args
if rest[0] == "is-active":
    st = s["units"].get(("user:" if user else "") + rest[1], "inactive")
    print(st); sys.exit(0 if st == "active" else 3)
if rest[0] == "restart":
    fail = s.get("fail_restart")
    if fail == rest[1]:
        print("Job for %s failed." % rest[1]); sys.exit(1)
    sys.exit(0)
if rest[0] in ("reboot", "poweroff"):
    sys.exit(0)
sys.exit(1)
''',
    "sudo": r'''
if args and args[0] == "-n":
    args = args[1:]
if args and args[0] == "-l":
    allowed = os.environ.get("SUDO_STUB_ALLOW", "")
    want = " ".join(os.path.basename(a) if i == 0 else a for i, a in enumerate(args[1:]))
    if want in [x.strip() for x in allowed.split(",") if x.strip()]:
        print(" ".join(args[1:])); sys.exit(0)
    print("Sorry, user pi is not allowed to execute '%s' as root." % " ".join(args[1:])); sys.exit(1)
logcall("sudo", *args)
os.execvp(args[0], args)
''',
    "tesla-display": r'''
logcall("tesla-display", *args)
if args[:1] == ["switch"] and args[1] in ("kasmvnc", "hwaccel"):
    time.sleep(0.2)
    with open(os.environ["DISPLAY_ACTIVE_FILE"], "w") as f:
        f.write(args[1] + "\n")
    print(":443 → :8442  (desktop backend: %s via gateway)" % args[1])
    print("Now active: %s" % args[1])
    sys.exit(0)
print("usage"); sys.exit(1)
''',
    "v4l2-ctl": r'''
if args[:2] == ["-d", "/dev/fakevideo0"]:
    sys.stdout.write(os.environ["V4L2_STUB_OUT"]); sys.exit(0)
print("Cannot open device"); sys.exit(1)
''',
    "vcgencmd": r'''
print("throttled=%s" % load().get("throttled", "0x0"))
''',
    "ip": r'''
if "route" in args:
    print(json.dumps([{"dst": "default", "gateway": "172.20.10.1", "dev": "eth1"}]))
else:
    print(json.dumps([{"ifname": "lo", "addr_info": [{"local": "127.0.0.1"}]},
                      {"ifname": "wlan0", "addr_info": [{"local": "198.51.100.1"}]},
                      {"ifname": "eth1", "addr_info": [{"local": "172.20.10.2"}]}]))
''',
    "iw": r'''
print("Station 4c:fc:aa:01:02:03 (on wlan0)\n\tinactive time:\t10 ms\nStation 11:22:33:44:55:66 (on wlan0)")
''',
}


def initial_state():
    return {
        "bt": {
            "powered": True, "discoverable": False, "discovering": False,
            "devices": {
                "4C:FC:AA:01:02:03": {"name": "Tesla Model 3", "paired": True, "trusted": True,
                                      "connected": True, "audio": True},
                "00:1A:7D:DA:71:13": {"name": "JBL Flip 5", "paired": True, "trusted": False,
                                      "connected": False, "audio": True},
                "AA:BB:CC:DD:EE:FF": {"name": "", "rssi": -80},          # unnamed beacon → hidden
            },
            "discoverable_nearby": {
                "F0:99:B6:00:00:01": {"name": "Pixel 8", "rssi": -55},
                "F0:99:B6:00:00:02": {"name": "Locked speaker", "rssi": -70, "refuse": True},
            },
        },
        "audio": {
            "default": "alsa_output.hdmi-stereo",
            "sinks": [["alsa_output.hdmi-stereo", "Built-in Audio Digital Stereo (HDMI)"],
                      ["bluez_output.4C_FC_AA_01_02_03.1", "Tesla Model 3"]],
        },
        "units": {"user:kasmvnc.service": "active", "nginx.service": "active"},
        "throttled": "0x50005",
    }


class ApiTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp()
        cls.bin = os.path.join(cls.root, "bin")
        os.makedirs(cls.bin)
        for name, body in STUBS.items():
            p = os.path.join(cls.bin, name)
            with open(p, "w") as f:
                f.write(STUB_COMMON + textwrap.dedent(body))
            os.chmod(p, 0o755)
        cls.saved_env = dict(os.environ)
        os.environ["PATH"] = cls.bin + os.pathsep + os.environ["PATH"]

    @classmethod
    def tearDownClass(cls):
        os.environ.clear()
        os.environ.update(cls.saved_env)
        shutil.rmtree(cls.root)

    async def asyncSetUp(self):
        self.home = tempfile.mkdtemp(dir=self.root)
        self.state_file = os.path.join(self.home, "state.json")
        self.log_file = os.path.join(self.home, "calls.log")
        with open(self.state_file, "w") as f:
            json.dump(initial_state(), f)
        open(self.log_file, "w").close()
        self.active_file = os.path.join(self.home, "active")
        with open(self.active_file, "w") as f:
            f.write("kasmvnc\n")
        envdir = os.path.join(self.home, ".config", "mazix")
        os.makedirs(envdir)
        with open(os.path.join(envdir, "hdmi-stream.env"), "w") as f:
            f.write("# Generated by modules/16-hdmi-stream.sh\nHDMI_DEV=/dev/fakevideo0\n"
                    "HDMI_STREAM_W=1280\nHDMI_STREAM_H=720\nHDMI_STREAM_FPS=30\nHDMI_AUDIO=bt\nHDMI_AUDIO_SRC=auto\n")
        with open(os.path.join(envdir, "carplay-bridge.env"), "w") as f:
            f.write("# Generated by modules/17-carplay-bridge.sh\nCARPLAY_W=1280\nCARPLAY_H=720\n"
                    "CARPLAY_FPS=30\nCARPLAY_DPI=160\nCARPLAY_AUDIO=pipewire\nCARPLAY_WIFI=5ghz\n"
                    "CARPLAY_HAND=lhd\nCARPLAY_NAME=maziX\n")
        self.config_env = os.path.join(self.home, "config.env")
        with open(self.config_env, "w") as f:
            f.write(CONFIG_ENV)
        os.chmod(self.config_env, 0o600)
        self.kasmpasswd = os.path.join(self.home, ".kasmpasswd")
        with open(self.kasmpasswd, "w") as f:
            f.write(f"pi:{sha256_crypt('secret123')}:wo\n")
        thermal = os.path.join(self.home, "temp")
        with open(thermal, "w") as f:
            f.write("52300\n")
        os.environ.update({
            "STUB_STATE": self.state_file, "STUB_LOG": self.log_file,
            "DISPLAY_ACTIVE_FILE": self.active_file, "V4L2_STUB_OUT": V4L2_OUT,
            "SUDO_STUB_ALLOW": "",
        })
        self.env = {
            "HOME": self.home,
            "KASMPASSWD_FILE": self.kasmpasswd,
            "MAZIX_CONFIG_ENV": self.config_env,
            "MAZIX_VERSION": "v0.5",
            "HOTSPOT_SSID": "PiTesla",
            "TESLA_DISPLAY": os.path.join(self.bin, "tesla-display"),
            "DISPLAY_ACTIVE_FILE": self.active_file,
            "SYSTEMCTL_PATH": os.path.join(self.bin, "systemctl"),
            "THERMAL_FILE": thermal,
            "HDMI_STATUS_URL": "http://127.0.0.1:9/status",       # nothing listens → "Not running"
            "CARPLAY_STATUS_URL": "http://127.0.0.1:9/status",
            "SETTINGS_BT_SCAN_SEC": "5",
        }
        await self.start(self.env)

    async def start(self, env):
        self.server = m.Server(m.Config(env))
        self.client = TestClient(TestServer(self.server.make_app()))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()

    def calls(self):
        with open(self.log_file) as f:
            return [ln.strip() for ln in f if ln.strip()]

    def state(self):
        with open(self.state_file) as f:
            return json.load(f)

    def edit_state(self, fn):
        s = self.state()
        fn(s)
        with open(self.state_file, "w") as f:
            json.dump(s, f)

    async def login(self, password="secret123", ip=None):
        h = dict(HEADERS)
        if ip:
            h["X-Real-IP"] = ip
        return await self.client.post("/api/login", json={"password": password}, headers=h)

    async def get(self, path):
        r = await self.client.get(path)
        return r.status, await r.json()

    async def post(self, path, body):
        r = await self.client.post(path, json=body, headers=HEADERS)
        return r.status, await r.json()

    # ---- login & guards

    async def test_login_flow(self):
        st, body = await self.get("/api/session")
        self.assertEqual((st, body["authenticated"], body["password_set"]), (200, False, True))
        st, body = await self.get("/api/bluetooth")
        self.assertEqual((st, body["code"]), (401, "login"))
        r = await self.client.post("/api/login", json={"password": "secret123"})   # no X-Mazix
        self.assertEqual(r.status, 403)
        r = await self.login("nope")
        self.assertEqual(r.status, 401)
        self.assertEqual((await r.json())["code"], "password")
        r = await self.login()
        self.assertEqual(r.status, 200)
        morsel = r.cookies[m.COOKIE]
        self.assertTrue(morsel["httponly"])
        self.assertEqual(morsel["samesite"], "Strict")
        self.assertFalse(morsel["secure"])                     # plain http in the test
        st, body = await self.get("/api/session")
        self.assertTrue(body["authenticated"])
        st, _ = await self.get("/api/bluetooth")
        self.assertEqual(st, 200)
        r = await self.client.post("/api/logout", headers=HEADERS)
        self.assertEqual(r.status, 200)
        st, _ = await self.get("/api/bluetooth")
        self.assertEqual(st, 401)

    async def test_cookie_behind_gateway(self):
        r = await self.client.post("/api/login", json={"password": "secret123"},
                                   headers={**HEADERS, "X-Forwarded-Proto": "https",
                                            "X-Forwarded-Prefix": "/mx/svc/settings/"})
        morsel = r.cookies[m.COOKIE]
        self.assertTrue(morsel["secure"])
        self.assertEqual(morsel["path"], "/mx/svc/settings/")

    async def test_rate_limit(self):
        for _ in range(m.LOGIN_MAX_FAILS):
            r = await self.login("bad", ip="198.51.100.23")
            self.assertEqual(r.status, 401)
        r = await self.login("secret123", ip="198.51.100.23")      # even the right one now waits
        self.assertEqual(r.status, 429)
        self.assertGreater((await r.json())["retry_after"], 0)
        r = await self.login("secret123", ip="198.51.100.24")      # other client unaffected
        self.assertEqual(r.status, 200)

    async def test_password_change_logs_out(self):
        await self.login()
        st, _ = await self.get("/api/system")
        self.assertEqual(st, 200)
        with open(self.kasmpasswd, "w") as f:
            f.write(f"pi:{sha256_crypt('new-password', 'R4nd0m')}:wo\n")
        st, _ = await self.get("/api/system")
        self.assertEqual(st, 401)

    async def test_sliding_renewal(self):
        a = self.server.auth
        old = a.issue(time.time() - a.max_age * 0.6)              # 40 % of its life left
        self.client.session.cookie_jar.update_cookies({m.COOKIE: old})
        r = await self.client.get("/api/audio")
        self.assertEqual(r.status, 200)
        self.assertIn(m.COOKIE, r.cookies)
        self.assertNotEqual(r.cookies[m.COOKIE].value, old)
        fresh = a.issue()
        self.client.session.cookie_jar.update_cookies({m.COOKIE: fresh})
        r = await self.client.get("/api/audio")
        self.assertNotIn(m.COOKIE, r.cookies)                     # no churn while it's young

    async def test_auth_off(self):
        await self.client.close()
        await self.start({**self.env, "SETTINGS_AUTH": "off"})
        st, body = await self.get("/api/session")
        self.assertTrue(body["authenticated"])
        st, _ = await self.get("/api/display")
        self.assertEqual(st, 200)
        st, _ = await self.post("/api/audio", {"sink": "nope"})
        self.assertEqual(st, 400)
        r = await self.client.post("/api/audio", json={"sink": "x"})   # still needs X-Mazix
        self.assertEqual(r.status, 403)

    async def test_status_is_public(self):
        st, body = await self.get("/status")
        self.assertEqual(st, 200)
        self.assertEqual(body["badge"]["level"], "warn")          # 0x50005: under-voltage right now
        self.assertEqual(body["badge"]["text"], "Low voltage!")
        self.edit_state(lambda s: s.update(throttled="0x50000"))
        self.server.system._cache.clear()
        st, body = await self.get("/status")
        self.assertEqual(body["badge"]["text"], "52 °C · voltage dipped")
        self.edit_state(lambda s: s.update(throttled="0x0"))
        self.server.system._cache.clear()
        st, body = await self.get("/status")
        self.assertEqual((body["badge"]["level"], body["badge"]["text"]), ("ok", "52 °C"))

    async def test_bad_json(self):
        await self.login()
        r = await self.client.post("/api/audio", data="{nope", headers=HEADERS)
        self.assertEqual(r.status, 400)
        r = await self.client.post("/api/audio", data="[1, 2]", headers=HEADERS)
        self.assertEqual(r.status, 400)
        r = await self.client.post("/api/audio", data="x" * (m.MAX_BODY + 10), headers=HEADERS)
        self.assertEqual(r.status, 413)

    # ---- Bluetooth

    async def test_bluetooth_list(self):
        await self.login()
        st, bt = await self.get("/api/bluetooth")
        self.assertTrue(bt["available"] and bt["powered"])
        self.assertEqual([d["name"] for d in bt["devices"]], ["Tesla Model 3", "JBL Flip 5"])
        self.assertEqual(bt["hidden"], 1)
        self.assertTrue(bt["devices"][0]["connected"])

    async def test_scan_pair_connect_forget(self):
        await self.login()
        st, res = await self.post("/api/bluetooth", {"action": "scan"})
        self.assertTrue(res["ok"] and res["state"]["scanning"])
        for _ in range(40):
            st, bt = await self.get("/api/bluetooth")
            if any(d["name"] == "Pixel 8" for d in bt["devices"]):
                break
            await asyncio.sleep(0.1)
        names = [d["name"] for d in bt["devices"]]
        self.assertIn("Pixel 8", names)
        self.assertEqual(names[:2], ["Tesla Model 3", "JBL Flip 5"])     # connected, paired first
        self.assertLess(names.index("Pixel 8"), names.index("Locked speaker"))   # stronger signal first
        # One tap: pair + trust + connect (and the scan stops first).
        st, res = await self.post("/api/bluetooth", {"action": "connect", "mac": "f0:99:b6:00:00:01"})
        self.assertEqual(st, 200)
        self.assertTrue(res["ok"], res)
        pixel = next(d for d in res["state"]["devices"] if d["mac"] == "F0:99:B6:00:00:01")
        self.assertTrue(pixel["paired"] and pixel["trusted"] and pixel["connected"])
        calls = self.calls()
        seq = [c for c in calls if c.split()[:2] in (["bluetoothctl", "pair"], ["bluetoothctl", "trust"],
                                                      ["bluetoothctl", "connect"])]
        self.assertEqual([c.split()[1] for c in seq], ["pair", "trust", "connect"])
        self.assertIn("bluetoothctl-stdin scan off", calls)
        self.assertLess(calls.index("bluetoothctl-stdin scan off"),
                        next(i for i, c in enumerate(calls) if c.startswith("bluetoothctl pair")))
        # Pairing refused by the device → the message comes back, nothing else is tried.
        st, res = await self.post("/api/bluetooth", {"action": "connect", "mac": "F0:99:B6:00:00:02"})
        self.assertFalse(res["ok"])
        self.assertIn("AuthenticationFailed", res["message"])
        # Disconnect + forget
        st, res = await self.post("/api/bluetooth", {"action": "disconnect", "mac": "4C:FC:AA:01:02:03"})
        self.assertTrue(res["ok"])
        st, res = await self.post("/api/bluetooth", {"action": "forget", "mac": "00:1A:7D:DA:71:13"})
        self.assertTrue(res["ok"])
        self.assertNotIn("00:1A:7D:DA:71:13", [d["mac"] for d in res["state"]["devices"]])

    async def test_paired_untrusted_connect_trusts(self):
        await self.login()
        st, res = await self.post("/api/bluetooth", {"action": "connect", "mac": "00:1A:7D:DA:71:13"})
        self.assertTrue(res["ok"])
        verbs = [c.split()[1] for c in self.calls() if c.startswith("bluetoothctl ") and
                 c.split()[1] in ("pair", "trust", "connect")]
        self.assertEqual(verbs, ["trust", "connect"])                  # already paired: no pair

    async def test_bluetooth_bad_input(self):
        await self.login()
        for body in ({"action": "connect", "mac": "4C:FC:AA:01:02"}, {"action": "connect", "mac": "x;rm -rf /"},
                     {"action": "connect"}, {"action": "explode", "mac": "4C:FC:AA:01:02:03"}):
            st, res = await self.post("/api/bluetooth", body)
            self.assertEqual(st, 400, body)

    async def test_visible_auto_trusts(self):
        await self.login()
        self.server.bt.trust_poll = 0.2
        st, res = await self.post("/api/bluetooth", {"action": "visible"})
        self.assertTrue(res["ok"])
        self.assertTrue(res["state"]["discoverable"])
        self.assertGreater(res["state"]["visible_left"], 0)
        self.assertIn("bluetoothctl discoverable on", self.calls())
        # The car pairs from its side; bt-agent accepted it but nobody trusted it.
        self.edit_state(lambda s: s["bt"]["devices"].update(
            {"5C:00:11:22:33:44": {"name": "Tesla Model Y", "paired": True, "trusted": False}}))
        self.server.bt.visible_until = time.monotonic() + 1.0
        await asyncio.wait_for(self.server.bt._visible_task, 10)
        self.assertEqual(self.server.bt.auto_trusted, ["5C:00:11:22:33:44"])
        devices = self.state()["bt"]["devices"]
        self.assertTrue(devices["5C:00:11:22:33:44"]["trusted"])
        self.assertFalse(devices["00:1A:7D:DA:71:13"]["trusted"])       # paired before: left alone

    async def test_no_adapter(self):
        await self.login()
        saved = os.environ["PATH"]
        os.environ["PATH"] = os.pathsep.join(p for p in saved.split(os.pathsep) if p != self.bin)
        try:
            if shutil.which("bluetoothctl"):
                self.skipTest("a real bluetoothctl is installed")
            st, bt = await self.get("/api/bluetooth")
        finally:
            os.environ["PATH"] = saved
        self.assertFalse(bt["available"])
        self.assertIn("not installed", bt["reason"])

    # ---- audio

    async def test_audio(self):
        await self.login()
        st, a = await self.get("/api/audio")
        self.assertEqual(a["default"], "alsa_output.hdmi-stereo")
        bt = next(s for s in a["sinks"] if s["bluetooth"])
        self.assertEqual((bt["description"], bt["mac"]), ("Tesla Model 3", "4C:FC:AA:01:02:03"))
        st, res = await self.post("/api/audio", {"sink": bt["name"]})
        self.assertEqual(st, 200)
        self.assertEqual(res["state"]["default"], bt["name"])
        self.assertEqual(self.state()["audio"]["default"], bt["name"])
        st, res = await self.post("/api/audio", {"sink": "alsa_output.does-not-exist"})
        self.assertEqual(st, 400)
        self.assertIn("error_tr", res)

    async def test_audio_without_json_support(self):
        await self.login()
        self.edit_state(lambda s: s["audio"].update(no_json=True))
        st, a = await self.get("/api/audio")
        self.assertEqual([s["name"] for s in a["sinks"]],
                         ["alsa_output.hdmi-stereo", "bluez_output.4C_FC_AA_01_02_03.1"])

    # ---- display

    async def test_display_switch(self):
        await self.login()
        st, d = await self.get("/api/display")
        self.assertTrue(d["installed"])
        self.assertEqual(d["active"], "kasmvnc")
        self.assertEqual(d["services"]["kasmvnc"], "active")
        self.assertEqual(d["services"]["x11vnc"], "inactive")
        st, res = await self.post("/api/display", {"backend": "hwaccel"})
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["state"]["active"], "hwaccel")
        self.assertEqual(res["message"], "Now active: hwaccel")
        self.assertIn(f"sudo {self.env['TESLA_DISPLAY']} switch hwaccel", self.calls())
        st, res = await self.post("/api/display", {"backend": "wayland"})
        self.assertEqual(st, 400)

    async def test_display_concurrent_switch_refused(self):
        await self.login()
        first = asyncio.create_task(self.post("/api/display", {"backend": "hwaccel"}))
        await asyncio.sleep(0.08)
        st, res = await self.post("/api/display", {"backend": "kasmvnc"})
        self.assertEqual(st, 409)
        st, res = await first
        self.assertTrue(res["ok"])

    async def test_display_not_installed(self):
        await self.client.close()
        await self.start({**self.env, "TESLA_DISPLAY": "/nonexistent/tesla-display"})
        await self.login()
        st, d = await self.get("/api/display")
        self.assertFalse(d["installed"])
        st, res = await self.post("/api/display", {"backend": "hwaccel"})
        self.assertEqual(st, 409)

    # ---- media

    async def test_media_fields(self):
        await self.login()
        st, md = await self.get("/api/media")
        hdmi, carplay = md["services"]
        self.assertTrue(hdmi["installed"] and carplay["installed"])
        f = {x["key"]: x for x in hdmi["fields"]}
        self.assertEqual([o["value"] for o in f["size"]["options"]], ["1920x1080", "1280x720", "720x480"])
        self.assertEqual(f["size"]["value"], "1280x720")
        self.assertEqual([o["value"] for o in f["HDMI_STREAM_FPS"]["options"]], ["60", "30", "25"])
        self.assertIn("/dev/fakevideo0", f["size"]["hint"])
        self.assertEqual(hdmi["badge"]["level"], "off")                  # service not running here
        cf = {x["key"]: x for x in carplay["fields"]}
        self.assertEqual(cf["CARPLAY_NAME"]["value"], "maziX")
        self.assertEqual(cf["CARPLAY_HAND"]["options"][1]["label_tr"], "Direksiyon sağda")

    async def test_media_save(self):
        await self.login()
        st, res = await self.post("/api/media", {"service": "carplay", "values": {
            "size": "1920x1080", "CARPLAY_FPS": "60", "CARPLAY_NAME": "maziX Car", "CARPLAY_AUDIO": "pipewire"}})
        self.assertEqual(st, 200, res)
        self.assertTrue(res["ok"] and res["changed"] and res["restarted"])
        self.assertEqual(res["updated"], {"CARPLAY_W": "1920", "CARPLAY_H": "1080",
                                          "CARPLAY_FPS": "60", "CARPLAY_NAME": "maziX Car"})
        self.assertEqual(res["config_env"], "updated")
        env = open(os.path.join(self.home, ".config", "mazix", "carplay-bridge.env")).read()
        self.assertIn('CARPLAY_NAME="maziX Car"\n', env)
        self.assertIn("CARPLAY_W=1920\nCARPLAY_H=1080\nCARPLAY_FPS=60\n", env)
        self.assertTrue(env.startswith("# Generated by modules/17"))
        cfg = open(self.config_env).read()
        self.assertIn("CARPLAY_W=1920\n", cfg)
        self.assertIn("CARPLAY_NAME='maziX Car'             # name the phone sees", cfg)
        self.assertIn('HOTSPOT_PASSWORD="change-me-please"', cfg)
        self.assertEqual(stat.S_IMODE(os.stat(self.config_env).st_mode), 0o600)
        self.assertIn("systemctl --user restart mazix-carplay-bridge.service", self.calls())
        f = {x["key"]: x for x in res["state"]["services"][1]["fields"]}
        self.assertEqual((f["size"]["value"], f["CARPLAY_FPS"]["value"]), ("1920x1080", "60"))
        # Same values again → nothing to do, no restart.
        before = len(self.calls())
        st, res = await self.post("/api/media", {"service": "carplay", "values": {"CARPLAY_FPS": "60"}})
        self.assertEqual((res["ok"], res["changed"]), (True, False))
        self.assertFalse([c for c in self.calls()[before:] if "restart" in c])

    async def test_media_validation(self):
        await self.login()
        bad = [
            {"service": "carplay", "values": {"CARPLAY_FPS": "144"}},
            {"service": "carplay", "values": {"CARPLAY_NAME": 'x"; reboot; "'}},
            {"service": "carplay", "values": {"CARPLAY_NAME": "a" * 25}},
            {"service": "carplay", "values": {"CARPLAY_NAME": "$(id)"}},
            {"service": "carplay", "values": {"HOTSPOT_PASSWORD": "pwned"}},
            {"service": "hdmi", "values": {"size": "4096x2160"}},
            {"service": "hdmi", "values": "1280x720"},
        ]
        for body in bad:
            st, res = await self.post("/api/media", body)
            self.assertEqual(st, 400, body)
        st, res = await self.post("/api/media", {"service": "dvd", "values": {}})
        self.assertEqual(st, 404)
        self.assertEqual(open(self.config_env).read(), CONFIG_ENV)          # untouched

    async def test_media_restart_and_failure(self):
        await self.login()
        st, res = await self.post("/api/media", {"service": "hdmi", "action": "restart"})
        self.assertTrue(res["ok"])
        self.assertIn("systemctl --user restart mazix-hdmi-stream.service", self.calls())
        self.edit_state(lambda s: s.update(fail_restart="mazix-hdmi-stream.service"))
        st, res = await self.post("/api/media", {"service": "hdmi", "values": {"HDMI_AUDIO": "browser"}})
        self.assertEqual(st, 200)
        self.assertFalse(res["ok"])
        self.assertTrue(res["changed"])
        self.assertIn("failed", res["message"])

    async def test_media_not_installed(self):
        os.unlink(os.path.join(self.home, ".config", "mazix", "hdmi-stream.env"))
        await self.login()
        st, md = await self.get("/api/media")
        self.assertFalse(md["services"][0]["installed"])
        st, res = await self.post("/api/media", {"service": "hdmi", "action": "restart"})
        self.assertEqual(st, 409)

    async def test_config_env_read_only(self):
        await self.login()
        os.chmod(self.config_env, 0o400)
        if os.access(self.config_env, os.W_OK):
            self.skipTest("running as root: file permissions don't apply")
        st, res = await self.post("/api/media", {"service": "carplay", "values": {"CARPLAY_DPI": "200"}})
        self.assertTrue(res["ok"])
        self.assertEqual(res["config_env"], "read-only")

    # ---- system

    async def test_system_info(self):
        await self.login()
        st, s = await self.get("/api/system")
        self.assertEqual(s["version"], "v0.5")
        self.assertEqual(s["temperature"], 52.3)
        self.assertTrue(s["throttled"]["undervoltage_now"])
        self.assertEqual(s["network"]["upstream"], "eth1")
        self.assertEqual(s["network"]["clients"], 2)
        self.assertEqual(s["network"]["ssid"], "PiTesla")
        self.assertIn({"iface": "wlan0", "ip": "198.51.100.1"}, s["network"]["addresses"])
        self.assertNotIn("127.0.0.1", [a["ip"] for a in s["network"]["addresses"]])

    async def test_power_needs_sudo_rule(self):
        await self.login()
        st, res = await self.post("/api/system", {"action": "reboot"})
        self.assertEqual(st, 403)
        self.assertIsNone(self.server.system.pending)
        os.environ["SUDO_STUB_ALLOW"] = "systemctl reboot, systemctl poweroff"
        st, res = await self.post("/api/system", {"action": "reboot"})
        self.assertEqual((st, res["pending"]), (200, "reboot"))
        self.assertFalse([c for c in self.calls() if c.endswith("systemctl reboot")])   # not yet
        st, res = await self.post("/api/system", {"action": "poweroff"})
        self.assertEqual(st, 409)
        await asyncio.wait_for(self.server.system._power_task, 5)
        self.assertIn(f"sudo {self.env['SYSTEMCTL_PATH']} reboot", self.calls())
        st, res = await self.post("/api/system", {"action": "format-disk"})
        self.assertEqual(st, 400)


if __name__ == "__main__":
    unittest.main()

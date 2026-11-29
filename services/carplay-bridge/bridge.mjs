#!/usr/bin/env node
// mazix-carplay-bridge — Carlinkit dongle → Tesla browser, no re-encoding.
//
// Module 13 runs node-CarPlay's web app in a Chromium kiosk *on the Pi*:
// the Pi decodes the dongle's H.264 with software WebGL inside Xvnc and
// KasmVNC re-encodes the screen (capped at 854×480) for the car. This bridge
// instead drives the dongle from Node (node-carplay's Node driver) and
// forwards the H.264 access units untouched; the car's browser decodes them
// with WebCodecs, in hardware where available, and draws to a <canvas>.
//
//   dongle ─USB─► CarplayNode ─H.264 AUs─► WebSocket ─► Tesla: VideoDecoder → <canvas>
//          ◄──────── touch (normalised x/y) ◄──────────────── pointer events
//   PCM ─► pacat → default PipeWire sink (Bluetooth to the car)   and/or
//        └► WebSocket → Web Audio in the page                     (CARPLAY_AUDIO)
//
// HTTP (loopback; module 15's gateway publishes /mx/svc/carplay/…):
//   GET /status   JSON for the launcher badge and debugging
//   GET /ws       WebSocket. Server → client binary: 0x01 flags AnnexB (flags
//                 bit0 = keyframe), 0x02 PCM (web/common/pcm-player.js);
//                 text: JSON status. Client → server JSON:
//                 {type:"touch", action:"down|move|up", x, y}  (0..1 of the video)
//                 {type:"key", key:"home|siri|back|playOrPause|next|prev|…"}
//                 {type:"keyframe"}  {type:"audio", enabled:bool}
//
// CARPLAY_DEMO_FILE=/path/to/file.h264 replays a raw Annex-B file instead of
// opening the dongle — handy for checking the car side without hardware.
import http from 'node:http';
import { readFileSync } from 'node:fs';
import { WebSocketServer } from 'ws';
import { VideoFanout } from './lib/fanout.mjs';
import { PipewireOut, audioPacket } from './lib/audio.mjs';
import { NAL, splitAccessUnits, hasNalType } from './lib/h264.js';

const env = process.env;
const int = (v, d) => (Number.isFinite(parseInt(v, 10)) ? parseInt(v, 10) : d);

const cfg = {
  bind: env.CARPLAY_BIND || '127.0.0.1',
  port: int(env.CARPLAY_PORT, 8092),
  width: int(env.CARPLAY_W, 1280),
  height: int(env.CARPLAY_H, 720),
  fps: int(env.CARPLAY_FPS, 30),
  dpi: int(env.CARPLAY_DPI, 160),
  audio: ['pipewire', 'browser', 'both', 'off'].includes((env.CARPLAY_AUDIO || '').toLowerCase())
    ? env.CARPLAY_AUDIO.toLowerCase() : 'pipewire',
  wifi: env.CARPLAY_WIFI === '2.4ghz' ? '2.4ghz' : '5ghz',
  hand: (env.CARPLAY_HAND || '').toLowerCase() === 'rhd' ? 1 : 0,
  mic: env.CARPLAY_MIC === 'box' ? 'box' : 'os',
  boxName: env.CARPLAY_NAME || 'maziX',
  demoFile: env.CARPLAY_DEMO_FILE || '',
};

const log = (...a) => console.log('[bridge]', ...a);
const TOUCH = { down: 14, move: 15, up: 16 };          // node-carplay TouchAction
const KEYS = new Set(['home', 'siri', 'back', 'left', 'right', 'selectDown', 'selectUp',
  'up', 'down', 'play', 'pause', 'playOrPause', 'next', 'prev', 'acceptPhone', 'rejectPhone']);
const PHONE = { 1: 'Android mirror', 3: 'CarPlay', 4: 'iPhone mirror', 5: 'Android Auto', 6: 'HiCar' };

const state = {
  dongle: cfg.demoFile ? 'demo' : 'searching',   // searching | ready | demo
  phone: false,
  phoneType: null,
  videoSize: null,
  fps: 0,
  lastVideo: 0,
};

// ---------------------------------------------------------------------------
// Source: dongle (default) or demo file
// ---------------------------------------------------------------------------

let source = null;   // { requestKeyframe(), sendTouch(a,x,y), sendKey(k), stop() }

const fanout = new VideoFanout({ requestKeyframe: () => source?.requestKeyframe() });
const pipewire = (cfg.audio === 'pipewire' || cfg.audio === 'both') ? new PipewireOut() : null;
const browserAudio = cfg.audio === 'browser' || cfg.audio === 'both';
const clients = new Set();

let frameCount = 0;
setInterval(() => {
  state.fps = frameCount / 2;
  frameCount = 0;
}, 2000).unref();

function onVideo(data) {
  const au = new Uint8Array(data.buffer, data.byteOffset, data.byteLength);
  fanout.push(au);
  frameCount += 1;
  state.lastVideo = Date.now();
}

function onAudio(msg, decodeTypeMap) {
  if (!msg.data || !msg.data.length) return;
  const fmt = decodeTypeMap[msg.decodeType];
  if (!fmt) return;
  pipewire?.write(`${msg.audioType}-${msg.decodeType}`, fmt, msg.data);
  if (!browserAudio) return;
  let packet = null;
  for (const c of clients) {
    if (!c.audio || c.ws.bufferedAmount > 512 * 1024) continue;
    packet ??= audioPacket({ channels: fmt.channel, sampleRate: fmt.frequency, streamId: msg.audioType, pcm: msg.data });
    c.ws.send(packet);
  }
}

async function startDongle() {
  // Loaded lazily so demo mode and tests don't need libusb.
  const lib = await import('node-carplay/node');
  const CarplayNode = lib.default;
  const { SendCommand, SendTouch, Plugged, decodeTypeMap } = lib;

  const carplay = new CarplayNode({
    width: cfg.width, height: cfg.height, fps: cfg.fps, dpi: cfg.dpi,
    boxName: cfg.boxName, hand: cfg.hand, wifiType: cfg.wifi, micType: cfg.mic,
    audioTransferMode: false,
  });

  // Any message from the driver means the dongle is up. CarplayNode doesn't
  // forward the phone type, so read it here too.
  carplay.dongleDriver.on('message', (m) => {
    let changed = false;
    if (state.dongle !== 'ready') { state.dongle = 'ready'; changed = true; }
    if (m instanceof Plugged && m.phoneType != null) {
      state.phoneType = PHONE[m.phoneType] || `type ${m.phoneType}`;
      changed = true;
    }
    if (changed) broadcastStatus();
  });

  let restarting = false;
  const restart = () => {
    if (restarting) return;
    restarting = true;
    state.dongle = 'searching';
    state.phone = false;
    broadcastStatus();
    setTimeout(async () => {
      try { await carplay.stop(); } catch (_) { /* already closed */ }
      restarting = false;
      carplay.start().catch((e) => log('start failed:', e?.message || e));
    }, 3000);
  };

  carplay.onmessage = ({ type, message }) => {
    switch (type) {
      case 'video':
        if (message.width && message.height) state.videoSize = { width: message.width, height: message.height };
        onVideo(message.data);
        break;
      case 'audio':
        onAudio(message, decodeTypeMap);
        break;
      case 'plugged':
        state.phone = true;
        broadcastStatus();
        fanout.askKeyframe(true);
        break;
      case 'unplugged':
        state.phone = false;
        state.phoneType = null;
        broadcastStatus();
        break;
      case 'failure':
        log('dongle failure — restarting');
        restart();
        break;
      default:
        break;
    }
  };

  log(`waiting for dongle (${cfg.width}x${cfg.height}@${cfg.fps}, dpi ${cfg.dpi}, audio=${cfg.audio})`);
  carplay.start().catch((e) => { log('start failed:', e?.message || e); restart(); });

  return {
    requestKeyframe: () => carplay.dongleDriver.send(new SendCommand('frame')).catch(() => {}),
    sendTouch: (action, x, y) => carplay.dongleDriver.send(new SendTouch(x, y, action)).catch(() => {}),
    sendKey: (key) => carplay.dongleDriver.send(new SendCommand(key)).catch(() => {}),
    stop: () => carplay.stop(),
  };
}

function startDemo(file) {
  const units = splitAccessUnits(new Uint8Array(readFileSync(file)));
  const keyIdx = units.map((u, i) => (hasNalType(u, NAL.IDR) ? i : -1)).filter((i) => i >= 0);
  if (!units.length || !keyIdx.length) throw new Error(`${file}: no H.264 keyframes found`);
  let i = 0;
  state.phone = true;
  state.phoneType = 'Demo';
  log(`demo: ${units.length} access units from ${file} at ${cfg.fps} fps`);
  const timer = setInterval(() => {
    const au = units[i];
    i = (i + 1) % units.length;
    fanout.push(au);
    frameCount += 1;
    state.lastVideo = Date.now();
  }, 1000 / cfg.fps);
  return {
    requestKeyframe: () => { i = keyIdx.find((k) => k >= i) ?? keyIdx[0]; },
    sendTouch: (action, x, y) => log(`demo touch ${action} ${x.toFixed(3)},${y.toFixed(3)}`),
    sendKey: (key) => log(`demo key ${key}`),
    stop: () => clearInterval(timer),
  };
}

// ---------------------------------------------------------------------------
// Status
// ---------------------------------------------------------------------------

function status() {
  let badge;
  if (state.dongle === 'searching') badge = { level: 'warn', text: 'Dongle not found', text_tr: 'Dongle takılı değil' };
  else if (!state.phone) badge = { level: 'warn', text: 'Waiting for phone', text_tr: 'Telefon bekleniyor' };
  else {
    const what = state.phoneType || 'Phone';
    badge = { level: 'ok', text: `Connected · ${what}`, text_tr: `Bağlı · ${what}` };
  }
  return {
    type: 'status',
    dongle: state.dongle,
    phone: state.phone,
    phoneType: state.phoneType,
    video: state.videoSize,
    fps: state.fps,
    receiving: Date.now() - state.lastVideo < 2000,
    requested: { width: cfg.width, height: cfg.height, fps: cfg.fps },
    audio: cfg.audio,
    boxName: cfg.boxName,
    viewers: clients.size,
    badge,
  };
}

function broadcastStatus() {
  const msg = JSON.stringify(status());
  for (const c of clients) if (c.ws.readyState === 1) c.ws.send(msg);
}

// ---------------------------------------------------------------------------
// HTTP + WebSocket
// ---------------------------------------------------------------------------

const VIDEO_KEY = Buffer.from([0x01, 0x01]);
const VIDEO_DELTA = Buffer.from([0x01, 0x00]);

function handleClientMessage(client, raw) {
  let msg;
  try { msg = JSON.parse(raw); } catch (_) { return; }
  if (!msg || typeof msg !== 'object') return;
  switch (msg.type) {
    case 'touch': {
      const action = TOUCH[msg.action];
      const x = Number(msg.x);
      const y = Number(msg.y);
      if (!action || !(x >= 0 && x <= 1 && y >= 0 && y <= 1)) return;
      source?.sendTouch(action, x, y);
      break;
    }
    case 'key':
      if (KEYS.has(msg.key)) source?.sendKey(msg.key);
      break;
    case 'keyframe':
      fanout.resync(client);
      break;
    case 'audio':
      client.audio = browserAudio && !!msg.enabled;
      break;
    default:
      break;
  }
}

function createServer() {
  const server = http.createServer((req, res) => {
    if (req.method === 'GET' && req.url.split('?')[0] === '/status') {
      res.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
      res.end(JSON.stringify(status()));
      return;
    }
    res.writeHead(404, { 'Content-Type': 'text/plain' });
    res.end('not found\n');
  });

  const wss = new WebSocketServer({ server, path: '/ws', perMessageDeflate: false, maxPayload: 64 * 1024 });
  wss.on('connection', (ws) => {
    const client = {
      ws,
      audio: false,
      needKey: true,
      bufferedAmount: () => ws.bufferedAmount,
      sendVideo: (u8, key) => {
        if (ws.readyState !== 1) return;
        ws.send(Buffer.concat([key ? VIDEO_KEY : VIDEO_DELTA, Buffer.from(u8.buffer, u8.byteOffset, u8.byteLength)]));
      },
    };
    clients.add(client);
    fanout.add(client);
    ws.send(JSON.stringify(status()));
    log(`viewer connected (${clients.size})`);
    ws.on('message', (data, isBinary) => { if (!isBinary) handleClientMessage(client, data.toString()); });
    ws.on('close', () => {
      clients.delete(client);
      fanout.remove(client);
      log(`viewer left (${clients.size})`);
    });
    ws.on('error', () => {});
  });
  // Keep idle connections honest through NAT/sleep.
  const ping = setInterval(() => wss.clients.forEach((ws) => { try { ws.ping(); } catch (_) { /* closed */ } }), 20000);
  ping.unref();
  return server;
}

async function main() {
  source = cfg.demoFile ? startDemo(cfg.demoFile) : await startDongle();
  const server = createServer();
  server.listen(cfg.port, cfg.bind, () => log(`listening on ${cfg.bind}:${cfg.port}`));

  let stopping = false;
  const shutdown = async (sig) => {
    if (stopping) return;
    stopping = true;
    log(`${sig}: releasing the dongle`);
    setTimeout(() => process.exit(0), 4000).unref();
    try { await source?.stop(); } catch (_) { /* ignore */ }
    pipewire?.close();
    server.close();
    process.exit(0);
  };
  process.on('SIGTERM', () => shutdown('SIGTERM'));
  process.on('SIGINT', () => shutdown('SIGINT'));
}

main().catch((err) => {
  console.error('[bridge] fatal:', err);
  process.exit(1);
});

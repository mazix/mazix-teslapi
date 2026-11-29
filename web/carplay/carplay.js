// maziX TeslaPI — CarPlay / Android Auto page.
//
// mazix-carplay-bridge forwards the dongle's H.264 untouched; this page
// decodes it with WebCodecs (hardware where the car has it) and paints the
// frames straight onto a <canvas> as they come out of the decoder — no
// <video> element, no buffering. Touches are sent back as 0..1 coordinates
// of the video picture.
import {
  t, StatusOverlay, wireFullscreen, reconnectingSocket, fitRect, syncCanvasSize, RateMeter,
} from '../common/mx.js';
import { PcmPlayer, parseAudioPacket, AUDIO_KIND } from '../common/pcm-player.js';
import { NAL, nalUnits, avcCodecString } from '../common/h264.js';

const KIND_VIDEO = 0x01;
const FRAME_US = 33_333;

const S = {
  en: {
    no_webcodecs: "This browser can't decode the CarPlay video",
    no_webcodecs_detail: 'WebCodecs is missing — use the Desktop tile (CarPlay kiosk on the Pi) instead.',
    no_dongle: 'Plug in the CarPlay dongle',
    no_dongle_detail: "Carlinkit CPC200-CCPA on the Pi's USB. If the CarPlay kiosk is open on the Pi desktop, close it.",
    no_phone: 'Connect your phone',
    no_phone_detail: 'Pair with “{name}” over Bluetooth / Wi-Fi once; afterwards CarPlay starts by itself.',
    starting: 'Starting {what}…',
    unsupported: 'Video format not supported by this browser',
    hint: 'Menu: tap the black border or tap with two fingers',
  },
  tr: {
    no_webcodecs: 'Bu tarayıcı CarPlay görüntüsünü çözemiyor',
    no_webcodecs_detail: "WebCodecs yok — bunun yerine Masaüstü kutucuğunu (Pi'deki CarPlay kiosk) kullan.",
    no_dongle: 'CarPlay dongle\'ını tak',
    no_dongle_detail: "Pi'nin USB'sine Carlinkit CPC200-CCPA. Pi masaüstünde CarPlay kiosk açıksa kapat.",
    no_phone: 'Telefonunu bağla',
    no_phone_detail: '“{name}” ile bir kez Bluetooth / Wi-Fi üzerinden eşleş; sonrasında CarPlay kendiliğinden açılır.',
    starting: '{what} başlıyor…',
    unsupported: 'Video biçimi bu tarayıcıda desteklenmiyor',
    hint: 'Menü: siyah kenara ya da iki parmakla dokun',
  },
};
const tt = (k, v) => t(k, v, S);
document.querySelectorAll('[data-t]').forEach((el) => { el.textContent = tt(el.dataset.t); });

const stage = document.getElementById('stage');
const canvas = document.getElementById('video');
const ctx = canvas.getContext('2d', { alpha: false, desynchronized: true });
const bar = document.getElementById('bar');
const stats = document.getElementById('stats');
const hint = document.getElementById('hint');
const unlockBtn = document.getElementById('unlock');
const overlay = new StatusOverlay(document.getElementById('status'));

document.getElementById('home').addEventListener('click', () => { location.href = '/mx/'; });
wireFullscreen(document.getElementById('fullscreen'));

// The menu bar would cover part of the CarPlay UI, so it only shows at start
// and on demand (tap in the letterbox, or a second finger).
let barTimer = null;
function showBar(ms = 4000) {
  bar.classList.remove('mx-hidden');
  clearTimeout(barTimer);
  barTimer = setTimeout(() => bar.classList.add('mx-hidden'), ms);
}
showBar(6000);
hint.textContent = tt('hint');
setTimeout(() => hint.classList.add('mx-gone'), 7000);

// ---------------------------------------------------------------------------
// Video
// ---------------------------------------------------------------------------

const meter = new RateMeter();
let decoder = null;
let codec = '';
let waitingKey = true;
let ts = 0;
let content = null;          // video rect inside the canvas (device pixels)
let videoW = 0;
let videoH = 0;
let gotFrame = false;
let failures = 0;
let lastStatus = null;
let sock = null;

function paint(frame) {
  const resized = syncCanvasSize(canvas);
  if (resized || frame.displayWidth !== videoW || frame.displayHeight !== videoH) {
    videoW = frame.displayWidth;
    videoH = frame.displayHeight;
    ctx.fillStyle = '#000';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
  }
  content = fitRect(videoW, videoH, canvas.width, canvas.height);
  ctx.drawImage(frame, content.x, content.y, content.w, content.h);
}

function onFrame(frame) {
  try { paint(frame); } finally { frame.close(); }
  meter.tick();
  failures = 0;
  if (!gotFrame) { gotFrame = true; overlay.hide(); }
}

function resetDecoder() {
  try { if (decoder && decoder.state !== 'closed') decoder.close(); } catch (_) { /* ignore */ }
  decoder = null;
  codec = '';
  waitingKey = true;
}

function onDecoderError(err) {
  console.warn('[carplay] decoder error', err);
  resetDecoder();
  failures += 1;
  if (failures >= 3) {
    overlay.show(tt('unsupported'), String(err?.message || err), { spinner: false });
    return;                    // stop asking: it will just fail again
  }
  sock?.sendJson({ type: 'keyframe' });
}

function configure(newCodec) {
  if (!decoder || decoder.state === 'closed') {
    decoder = new VideoDecoder({ output: onFrame, error: onDecoderError });
  }
  decoder.configure({ codec: newCodec, optimizeForLatency: true });
  codec = newCodec;
}

function onVideo(buf) {
  const key = (new Uint8Array(buf, 1, 1)[0] & 1) === 1;
  if (waitingKey && !key) return;
  const au = new Uint8Array(buf, 2);
  if (key) {
    const sps = nalUnits(au).find((n) => n.type === NAL.SPS);
    const c = sps ? avcCodecString(au.subarray(sps.start, sps.end)) : null;
    if (c && (c !== codec || !decoder || decoder.state !== 'configured')) {
      try {
        configure(c);
      } catch (err) {
        overlay.show(tt('unsupported'), `${c}: ${err.message}`, { spinner: false });
        return;
      }
    }
  }
  if (!decoder || decoder.state !== 'configured') { waitingKey = true; return; }
  if (!key && decoder.decodeQueueSize > 6) {
    // The car can't keep up: drop to the next IDR instead of lagging.
    waitingKey = true;
    sock?.sendJson({ type: 'keyframe' });
    return;
  }
  decoder.decode(new EncodedVideoChunk({ type: key ? 'key' : 'delta', timestamp: ts, data: au }));
  ts += FRAME_US;
  waitingKey = false;
}

// ---------------------------------------------------------------------------
// Touch → dongle
// ---------------------------------------------------------------------------

const clamp01 = (v) => Math.min(1, Math.max(0, v));
let activePointer = null;
let lastMove = 0;

function toVideo(e) {
  if (!content) return null;
  const rect = canvas.getBoundingClientRect();
  const px = (e.clientX - rect.left) * (canvas.width / rect.width);
  const py = (e.clientY - rect.top) * (canvas.height / rect.height);
  return { x: (px - content.x) / content.w, y: (py - content.y) / content.h };
}

function sendTouch(action, p) {
  sock?.sendJson({ type: 'touch', action, x: clamp01(p.x), y: clamp01(p.y) });
}

stage.addEventListener('pointerdown', (e) => {
  if (e.target !== canvas) return;
  if (!e.isPrimary || activePointer !== null) { showBar(); return; }
  const p = toVideo(e);
  if (!p || p.x < 0 || p.x > 1 || p.y < 0 || p.y > 1) { showBar(); return; }
  activePointer = e.pointerId;
  canvas.setPointerCapture(e.pointerId);
  sendTouch('down', p);
});
canvas.addEventListener('pointermove', (e) => {
  if (e.pointerId !== activePointer) return;
  const now = performance.now();
  if (now - lastMove < 16) return;
  lastMove = now;
  const p = toVideo(e);
  if (p) sendTouch('move', p);
});
const endTouch = (e) => {
  if (e.pointerId !== activePointer) return;
  activePointer = null;
  const p = toVideo(e);
  if (p) sendTouch('up', p);
};
canvas.addEventListener('pointerup', endTouch);
canvas.addEventListener('pointercancel', endTouch);

// ---------------------------------------------------------------------------
// Status, audio, connection
// ---------------------------------------------------------------------------

const player = new PcmPlayer();

function showStatus(st) {
  lastStatus = st;
  unlockBtn.hidden = !(st.audio === 'browser' || st.audio === 'both') || player.running;
  if (st.dongle === 'searching') {
    gotFrame = false;
    overlay.show(tt('no_dongle'), tt('no_dongle_detail'));
  } else if (!st.phone) {
    gotFrame = false;
    overlay.show(tt('no_phone'), tt('no_phone_detail', { name: st.boxName || 'maziX' }));
  } else if (!gotFrame) {
    overlay.show(tt('starting', { what: st.phoneType || 'CarPlay' }));
  }
}

function connect() {
  resetDecoder();
  sock = reconnectingSocket('/mx/svc/carplay/ws', {
    onopen: () => {
      resetDecoder();
      if (player.running) sock.sendJson({ type: 'audio', enabled: true });
    },
    onmessage: (ev) => {
      if (typeof ev.data === 'string') {
        try { showStatus(JSON.parse(ev.data)); } catch (_) { /* ignore */ }
        return;
      }
      const kind = new Uint8Array(ev.data, 0, 1)[0];
      if (kind === KIND_VIDEO) onVideo(ev.data);
      else if (kind === AUDIO_KIND) player.push(parseAudioPacket(ev.data));
    },
    onclose: () => {
      gotFrame = false;
      overlay.show(t('reconnecting'), t('offline_detail', { unit: 'mazix-carplay-bridge' }));
    },
  });
}

unlockBtn.addEventListener('click', async () => {
  if (await player.unlock()) {
    unlockBtn.hidden = true;
    sock?.sendJson({ type: 'audio', enabled: true });
  }
});

if (!('VideoDecoder' in window) || !('EncodedVideoChunk' in window)) {
  overlay.show(tt('no_webcodecs'), tt('no_webcodecs_detail'), { spinner: false });
} else {
  overlay.show(t('connecting'));
  connect();
  // Release the stream while the page is in the background.
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) { sock?.close(); sock = null; resetDecoder(); } else if (!sock) connect();
  });
}

setInterval(() => {
  if (!gotFrame) { stats.hidden = true; return; }
  stats.hidden = false;
  stats.textContent = `${videoW}×${videoH} · ${meter.fps.toFixed(0)} fps${lastStatus?.phoneType ? ` · ${lastStatus.phoneType}` : ''}`;
}, 1000);

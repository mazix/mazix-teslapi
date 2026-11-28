// maziX TeslaPI — HDMI capture page.
//
// Receives the capture stick's own JPEG frames from mazix-hdmi-stream and
// paints them on a <canvas>. Only the newest frame is ever decoded: if the
// car's browser falls behind, older frames are skipped instead of queued,
// so latency stays flat.
import {
  t, StatusOverlay, autoHide, wireFullscreen, reconnectingSocket,
  fitRect, syncCanvasSize, RateMeter,
} from '../common/mx.js';
import { PcmPlayer, parseAudioPacket, AUDIO_KIND } from '../common/pcm-player.js';

const KIND_JPEG = 0x03;

const S = {
  en: {
    starting: 'Starting capture…',
    no_device: 'Plug in the HDMI capture stick',
    no_device_detail: 'MS2109 / MS2130 USB stick on the Pi, with an HDMI source connected.',
    waiting: 'Waiting for the HDMI picture…',
    waiting_detail: 'Is the source powered on and sending a signal?',
    error: 'Capture error',
    audio_bt: '🔊 Bluetooth',
  },
  tr: {
    starting: 'Yakalama başlıyor…',
    no_device: 'HDMI yakalama kartını tak',
    no_device_detail: "Pi'ye MS2109 / MS2130 USB kart, ucunda çalışan bir HDMI kaynak.",
    waiting: 'HDMI görüntüsü bekleniyor…',
    waiting_detail: 'Kaynak açık ve sinyal veriyor mu?',
    error: 'Yakalama hatası',
    audio_bt: '🔊 Bluetooth',
  },
};
const tt = (k, v) => t(k, v, S);
document.querySelectorAll('[data-t]').forEach((el) => { el.textContent = tt(el.dataset.t); });

const stage = document.getElementById('stage');
const canvas = document.getElementById('video');
const ctx = canvas.getContext('2d', { alpha: false, desynchronized: true });
const overlay = new StatusOverlay(document.getElementById('status'));
const stats = document.getElementById('stats');
const audioPill = document.getElementById('audio-pill');
const unlockBtn = document.getElementById('unlock');

document.getElementById('home').addEventListener('click', () => { location.href = '/mx/'; });
wireFullscreen(document.getElementById('fullscreen'));
autoHide(document.getElementById('bar'), stage);

const meter = new RateMeter();
const player = new PcmPlayer();
let gotFrame = false;
let pending = null;      // newest JPEG not yet decoded
let decoding = false;
let lastSize = '';

overlay.show(t('connecting'));

function paint(bitmap) {
  const resized = syncCanvasSize(canvas);
  const size = `${bitmap.width}x${bitmap.height}`;
  if (resized || size !== lastSize) {
    ctx.fillStyle = '#000';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    lastSize = size;
  }
  const r = fitRect(bitmap.width, bitmap.height, canvas.width, canvas.height);
  ctx.drawImage(bitmap, r.x, r.y, r.w, r.h);
}

async function pump() {
  if (decoding || !pending) return;
  decoding = true;
  const jpeg = pending;
  pending = null;
  try {
    const bitmap = await createImageBitmap(new Blob([jpeg], { type: 'image/jpeg' }));
    paint(bitmap);
    bitmap.close();
    if (!gotFrame) { gotFrame = true; overlay.hide(); }
  } catch (_) {
    // A damaged frame (USB hiccup): skip it, the next one is a full picture.
  }
  decoding = false;
  if (pending) pump();
}

function showState(st) {
  if (st.audio === 'browser') {
    unlockBtn.hidden = player.running;
    audioPill.hidden = true;
  } else {
    unlockBtn.hidden = true;
    audioPill.hidden = st.audio !== 'bt';
    audioPill.textContent = tt('audio_bt');
  }
  if (st.state === 'streaming') {
    if (!gotFrame) overlay.show(tt('waiting'), tt('waiting_detail'));
    return;
  }
  gotFrame = false;
  if (st.state === 'no_device') overlay.show(tt('no_device'), tt('no_device_detail'), { spinner: false });
  else if (st.state === 'error') overlay.show(tt('error'), st.error || '', { spinner: true });
  else overlay.show(tt('starting'));
}

let sock = null;
function connect() {
  sock = reconnectingSocket('/mx/svc/hdmi/ws', {
    onopen: () => { if (player.running) sock.sendJson({ type: 'audio', enabled: true }); },
    onmessage: (ev) => {
      if (typeof ev.data === 'string') {
        try { showState(JSON.parse(ev.data)); } catch (_) { /* ignore */ }
        return;
      }
      const kind = new Uint8Array(ev.data, 0, 1)[0];
      if (kind === KIND_JPEG) {
        pending = new Uint8Array(ev.data, 1);
        meter.tick(ev.data.byteLength);
        pump();
      } else if (kind === AUDIO_KIND) {
        player.push(parseAudioPacket(ev.data));
      }
    },
    onclose: () => {
      gotFrame = false;
      overlay.show(t('reconnecting'), t('offline_detail', { unit: 'mazix-hdmi-stream' }));
    },
  });
}
connect();

unlockBtn.addEventListener('click', async () => {
  if (await player.unlock()) {
    unlockBtn.hidden = true;
    sock?.sendJson({ type: 'audio', enabled: true });
  }
});

// Don't keep the stick busy for a page nobody is looking at.
document.addEventListener('visibilitychange', () => {
  if (document.hidden) { sock?.close(); sock = null; } else if (!sock) connect();
});

setInterval(() => {
  if (!gotFrame) { stats.hidden = true; return; }
  stats.hidden = false;
  const mbps = (meter.kbps / 1000).toFixed(1);
  stats.textContent = `${lastSize.replace('x', '×')} · ${meter.fps.toFixed(0)} fps · ${mbps} Mb/s`;
}, 1000);

window.addEventListener('resize', () => { lastSize = ''; });

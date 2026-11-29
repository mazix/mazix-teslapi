// maziX TeslaPI — small shared helpers for the launcher and media pages.
// Plain ES module, no build step: the Tesla browser is a recent Chromium.

const LANG = (navigator.language || 'en').toLowerCase().startsWith('tr') ? 'tr' : 'en';

const STRINGS = {
  en: {
    home: 'Home',
    fullscreen: 'Fullscreen',
    sound_on: 'Tap for sound',
    connecting: 'Connecting…',
    reconnecting: 'Connection lost — reconnecting…',
    offline: 'Service is not running',
    offline_detail: 'Check it on the Pi with: systemctl --user status {unit}',
  },
  tr: {
    home: 'Ana ekran',
    fullscreen: 'Tam ekran',
    sound_on: 'Ses için dokun',
    connecting: 'Bağlanıyor…',
    reconnecting: 'Bağlantı koptu — yeniden bağlanıyor…',
    offline: 'Servis çalışmıyor',
    offline_detail: "Pi'de kontrol et: systemctl --user status {unit}",
  },
};

export const lang = LANG;

/** Translate `key`, falling back to English, with {name} substitutions. */
export function t(key, vars = {}, extra = null) {
  const table = { ...STRINGS.en, ...(extra?.en || {}), ...(LANG === 'tr' ? { ...STRINGS.tr, ...(extra?.tr || {}) } : {}) };
  let s = table[key] ?? key;
  for (const [k, v] of Object.entries(vars)) s = s.replaceAll(`{${k}}`, String(v));
  return s;
}

/** Largest rect with the source aspect ratio that fits inside dst (letterbox). */
export function fitRect(srcW, srcH, dstW, dstH) {
  if (!srcW || !srcH) return { x: 0, y: 0, w: dstW, h: dstH };
  const scale = Math.min(dstW / srcW, dstH / srcH);
  const w = Math.round(srcW * scale);
  const h = Math.round(srcH * scale);
  return { x: Math.floor((dstW - w) / 2), y: Math.floor((dstH - h) / 2), w, h };
}

/** Keep the canvas backing store at device-pixel size. Returns true if it changed. */
export function syncCanvasSize(canvas) {
  const dpr = window.devicePixelRatio || 1;
  const w = Math.max(1, Math.round(canvas.clientWidth * dpr));
  const h = Math.max(1, Math.round(canvas.clientHeight * dpr));
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
    return true;
  }
  return false;
}

/** Same-origin WebSocket URL for a gateway path like "/mx/svc/hdmi/ws". */
export function wsUrl(path) {
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${proto}//${location.host}${path}`;
}

/**
 * WebSocket with automatic reconnect (1s → 5s backoff).
 * handlers: { onopen(ws), onmessage(ev), onclose() }
 */
export function reconnectingSocket(path, handlers) {
  let ws = null;
  let delay = 1000;
  let stopped = false;

  const open = () => {
    if (stopped) return;
    ws = new WebSocket(wsUrl(path));
    ws.binaryType = 'arraybuffer';
    ws.onopen = () => { delay = 1000; handlers.onopen?.(ws); };
    ws.onmessage = (ev) => handlers.onmessage?.(ev);
    ws.onclose = () => {
      handlers.onclose?.();
      if (!stopped) setTimeout(open, delay);
      delay = Math.min(delay * 1.6, 5000);
    };
    ws.onerror = () => { try { ws.close(); } catch (_) { /* ignore */ } };
  };
  open();

  return {
    send(data) { if (ws && ws.readyState === WebSocket.OPEN) ws.send(data); },
    sendJson(obj) { this.send(JSON.stringify(obj)); },
    close() { stopped = true; try { ws?.close(); } catch (_) { /* ignore */ } },
  };
}

/** Centered status overlay: spinner + title + detail. */
export class StatusOverlay {
  constructor(root) {
    this.root = root;
    this.root.classList.add('mx-status');
    this.root.innerHTML =
      '<div class="mx-spinner"></div><div class="mx-status-title"></div><div class="mx-status-detail"></div>';
    this.spinner = this.root.querySelector('.mx-spinner');
    this.title = this.root.querySelector('.mx-status-title');
    this.detail = this.root.querySelector('.mx-status-detail');
  }
  show(title, detail = '', { spinner = true } = {}) {
    this.title.textContent = title;
    this.detail.textContent = detail;
    this.spinner.hidden = !spinner;
    this.root.hidden = false;
  }
  hide() { this.root.hidden = true; }
}

/** Fade a control bar out after `ms` without touches; any pointer brings it back. */
export function autoHide(bar, stage, ms = 3500) {
  let timer = null;
  const poke = () => {
    bar.classList.remove('mx-hidden');
    clearTimeout(timer);
    timer = setTimeout(() => bar.classList.add('mx-hidden'), ms);
  };
  stage.addEventListener('pointerdown', poke, { passive: true });
  stage.addEventListener('pointermove', poke, { passive: true });
  poke();
  return poke;
}

/** Wire a button to toggle document fullscreen (hidden if unsupported). */
export function wireFullscreen(button) {
  const el = document.documentElement;
  if (!el.requestFullscreen) { button.hidden = true; return; }
  button.addEventListener('click', () => {
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    else el.requestFullscreen().catch(() => {});
  });
}

/** Rolling frames-per-second counter. */
export class RateMeter {
  constructor() { this.n = 0; this.bytes = 0; this.t0 = performance.now(); this.fps = 0; this.kbps = 0; }
  tick(bytes = 0) {
    this.n += 1;
    this.bytes += bytes;
    const dt = performance.now() - this.t0;
    if (dt >= 1000) {
      this.fps = (this.n * 1000) / dt;
      this.kbps = (this.bytes * 8) / dt;
      this.n = 0; this.bytes = 0; this.t0 = performance.now();
    }
  }
}

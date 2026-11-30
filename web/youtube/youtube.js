// maziX TeslaPI — YouTube page.
//
// mazix-youtube (on the Pi) finds the video and streams YouTube's own H.264
// (untouched) plus 48 kHz PCM over a WebSocket. This page is the player:
//   - the clock is the audio output (Web Audio), so picture and sound stay
//     in step; without audio a performance.now() clock stands in
//   - video access units are decoded with WebCodecs just ahead of the clock
//     and each frame is painted on the <canvas> when its time comes
//   - every 250 ms the page tells the Pi where its clock is; the Pi only
//     sends ~1.5 s ahead of that (flow control lives on the Pi)
// Messages carry a generation number: after a seek, everything older is
// dropped, and frames before the requested time (the keyframe run-up) are
// decoded but never shown.
import {
  t, lang, StatusOverlay, reconnectingSocket, fitRect, syncCanvasSize, wireFullscreen,
} from '../common/mx.js';
import { NAL, nalUnits, avcCodecString } from '../common/h264.js';

const API = '/mx/svc/youtube';
const KIND_VIDEO = 0x11;
const KIND_AUDIO = 0x12;
const START_LEAD = 0.12;       // s from "ready" to the first sample
const MAX_PENDING = 6;         // decoded-but-unshown frames + decoder queue
const DECODE_AHEAD = 1.0;      // s: don't decode further ahead than this

const S = {
  en: {
    search: 'Search YouTube',
    recent: 'Recently watched',
    results: 'Results for “{q}”',
    empty_recent: 'Search for something to watch.',
    no_results: 'Nothing found.',
    searching: 'Searching…',
    search_failed: 'Search failed',
    resolving: 'Opening…',
    buffering: 'Loading…',
    ended: 'Finished',
    error: "Can't play this video",
    stopped: 'Playback stopped',
    no_webcodecs: "This browser can't decode the video",
    no_webcodecs_detail: 'WebCodecs is missing in this browser.',
    unsupported: 'Video format not supported by this browser',
    live: 'LIVE',
    feed_rec: 'Home',
    feed_subs: 'Subscriptions',
    feed_wl: 'Watch later',
    feed_liked: 'Liked',
    feed_history: 'History',
    feed_local: 'On this Pi',
    feed_failed: "Couldn't load",
    loading: 'Loading…',
    empty_feed: 'Nothing here yet.',
    account: 'YouTube account',
    linked_as: 'Linked: {name} (profile of the Pi’s browser)',
    not_linked: 'Not linked — you are watching without an account.',
    step1: 'Go back to the home screen and open Desktop.',
    step2: 'In Chromium, open youtube.com and sign in.',
    step3: 'Close the YouTube tab (don’t sign out).',
    step4: 'Come back here and tap “Link account”.',
    link: 'Link account',
    unlink: 'Unlink',
    close: 'Close',
    checking: 'Checking…',
    link_failed: "Couldn't link",
    age: 'YouTube wants to confirm your age for this video — link an adult account (person button).',
    bot_check: 'YouTube asks to confirm this is not a bot — linking your account usually fixes it.',
    login_required: 'YouTube needs a signed-in account for this. If you linked one, sign in again on the Pi’s desktop (youtube.com) and link it again.',
    unavailable: 'This video is not available.',
    no_login: 'No profile of the Pi’s Chromium is signed in to YouTube yet — follow the steps above. If you just signed in, close Chromium on the Pi and try again (it saves cookies with a short delay).',
    session_failed: 'Found the sign-in, but YouTube refused it. Open youtube.com once more on the Pi’s desktop, then try again.',
    acct_note: 'The Pi uses the account through its browser’s session (yt-dlp). YouTube may restrict accounts used this way, so a second account is the safer choice. Unlinking does not sign the Pi’s browser out.',
  },
  tr: {
    search: "YouTube'da ara",
    recent: 'Son izlenenler',
    results: '“{q}” için sonuçlar',
    empty_recent: 'İzlemek için bir şey ara.',
    no_results: 'Sonuç bulunamadı.',
    searching: 'Aranıyor…',
    search_failed: 'Arama başarısız',
    resolving: 'Açılıyor…',
    buffering: 'Yükleniyor…',
    ended: 'Bitti',
    error: 'Bu video oynatılamıyor',
    stopped: 'Oynatma durdu',
    no_webcodecs: 'Bu tarayıcı videoyu çözemiyor',
    no_webcodecs_detail: 'Bu tarayıcıda WebCodecs yok.',
    unsupported: 'Video biçimi bu tarayıcıda desteklenmiyor',
    live: 'CANLI',
    feed_rec: 'Ana sayfa',
    feed_subs: 'Abonelikler',
    feed_wl: 'Daha sonra izle',
    feed_liked: 'Beğenilenler',
    feed_history: 'Geçmiş',
    feed_local: "Bu Pi'de",
    feed_failed: 'Yüklenemedi',
    loading: 'Yükleniyor…',
    empty_feed: 'Burada henüz bir şey yok.',
    account: 'YouTube hesabı',
    linked_as: "Bağlı: {name} (Pi'deki tarayıcı profili)",
    not_linked: 'Bağlı değil — hesapsız izliyorsun.',
    step1: "Ana ekrana dön ve Masaüstü'nü aç.",
    step2: "Chromium'da youtube.com'a gir ve hesabınla oturum aç.",
    step3: 'YouTube sekmesini kapat (oturumu kapatma).',
    step4: 'Buraya dön ve “Hesabı bağla”ya dokun.',
    link: 'Hesabı bağla',
    unlink: 'Bağlantıyı kaldır',
    close: 'Kapat',
    checking: 'Kontrol ediliyor…',
    link_failed: 'Bağlanamadı',
    age: 'YouTube bu video için yaş doğrulaması istiyor — yetişkin bir hesap bağla (kişi düğmesi).',
    bot_check: 'YouTube bot olmadığını doğrulamak istiyor — hesabını bağlamak genelde çözer.',
    login_required: "YouTube bunun için giriş yapılmış bir hesap istiyor. Hesap bağlıysa Pi masaüstünde youtube.com'da tekrar giriş yap ve yeniden bağla.",
    unavailable: 'Bu video kullanılamıyor.',
    no_login: "Pi'deki Chromium'da YouTube'a giriş yapılmış bir profil yok — yukarıdaki adımları izle. Az önce giriş yaptıysan Pi'deki Chromium'u kapatıp tekrar dene (çerezleri kısa bir gecikmeyle kaydediyor).",
    session_failed: "Giriş bulundu ama YouTube kabul etmedi. Pi masaüstünde youtube.com'u bir kez daha aç, sonra tekrar dene.",
    acct_note: "Pi hesabı kendi tarayıcısının oturumuyla kullanır (yt-dlp). YouTube bu şekilde kullanılan hesapları kısıtlayabilir; ikinci bir hesap daha güvenli. Bağlantıyı kaldırmak Pi'deki tarayıcının oturumunu kapatmaz.",
  },
};
const tt = (k, v) => t(k, v, S);
document.documentElement.lang = lang;
document.querySelectorAll('[data-t]').forEach((el) => { el.textContent = tt(el.dataset.t); });

const $ = (id) => document.getElementById(id);
const browse = $('browse');
const playerEl = $('player');
const grid = $('grid');
const msg = $('msg');
const sectionTitle = $('section-title');
const q = $('q');
q.placeholder = tt('search');

function fmtTime(s) {
  if (!Number.isFinite(s) || s < 0) s = 0;
  s = Math.floor(s);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = String(s % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`;
}

// ===========================================================================
// Browse
// ===========================================================================

function showMessage(text, spinner = false) {
  msg.hidden = !text;
  msg.replaceChildren();
  if (spinner) {
    const sp = document.createElement('div');
    sp.className = 'mx-spinner';
    msg.append(sp);
  }
  msg.append(document.createTextNode(text || ''));
}

function card(item) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'card';
  const th = document.createElement('div');
  th.className = 'thumb';
  if (item.thumb) {
    const img = document.createElement('img');
    img.loading = 'lazy';
    img.alt = '';
    img.src = item.thumb;
    img.onerror = () => img.remove();
    th.append(img);
  }
  if (item.live || item.duration) {
    const len = document.createElement('span');
    len.className = item.live ? 'len live' : 'len';
    len.textContent = item.live ? tt('live') : fmtTime(item.duration);
    th.append(len);
  }
  if (item.pos && item.duration) {
    const seen = document.createElement('div');
    seen.className = 'seen';
    const bar = document.createElement('i');
    bar.style.width = `${Math.min(100, (100 * item.pos) / item.duration).toFixed(1)}%`;
    seen.append(bar);
    th.append(seen);
  }
  const title = document.createElement('div');
  title.className = 'title';
  title.textContent = item.title || item.id;
  const ch = document.createElement('div');
  ch.className = 'ch';
  ch.textContent = item.channel || '';
  b.append(th, title, ch);
  b.addEventListener('click', () => openPlayer(item));
  return b;
}

function render(items) {
  grid.replaceChildren(...items.map(card));
}

const KNOWN_CODES = ['age', 'bot_check', 'login_required', 'unavailable'];
const explain = (code, raw) => (KNOWN_CODES.includes(code) ? tt(code) : raw);

async function getJson(url) {
  const r = await fetch(url, { cache: 'no-store' });
  const body = await r.json().catch(() => null);
  if (!r.ok) throw new Error(explain(body?.code, body?.error || `HTTP ${r.status}`));
  return body;
}

// Home: account feeds as chips when an account is linked, else what was
// watched on this Pi.
const chips = $('chips');
const FEEDS = ['rec', 'subs', 'wl', 'liked', 'history', 'local'];
let account = { linked: false };
let feedKind = 'subs';           // shown when linked; without an account it's always 'local'
try { feedKind = localStorage.getItem('mx-yt-feed') || feedKind; } catch (_) { /* ignore */ }
let feedSeq = 0;

function renderChips() {
  chips.hidden = !account.linked;
  if (!account.linked) return;
  chips.replaceChildren(...FEEDS.map((k) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = k === feedKind && !q.value.trim() ? 'chip on' : 'chip';
    b.textContent = tt(`feed_${k}`);
    b.addEventListener('click', () => {
      q.value = '';
      feedKind = k;
      try { localStorage.setItem('mx-yt-feed', k); } catch (_) { /* ignore */ }
      loadHome();
    });
    return b;
  }));
}

async function loadHome() {
  const kind = account.linked ? feedKind : 'local';
  renderChips();
  const seq = ++feedSeq;
  sectionTitle.textContent = kind === 'local' ? tt('recent') : tt(`feed_${kind}`);
  render([]);
  showMessage(tt('loading'), true);
  try {
    const items = await getJson(kind === 'local' ? `${API}/history` : `${API}/feed?kind=${kind}`);
    if (seq !== feedSeq) return;
    render(items);
    showMessage(items.length ? '' : tt(kind === 'local' ? 'empty_recent' : 'empty_feed'));
  } catch (err) {
    if (seq !== feedSeq) return;
    render([]);
    showMessage(kind === 'local' ? tt('empty_recent') : `${tt('feed_failed')}: ${err.message}`);
  }
}
const loadRecent = loadHome;

// ---------- account sheet ----------

const sheet = $('acct-sheet');
const acctBtn = $('acct-btn');
const acctAction = $('acct-action');
const acctErr = $('acct-err');
$('acct-title').textContent = tt('account');
$('acct-close').textContent = tt('close');
$('acct-note').textContent = tt('acct_note');

function paintAccount() {
  acctBtn.classList.toggle('linked', !!account.linked);
  $('acct-state').textContent = account.linked
    ? tt('linked_as', { name: account.name || account.profile || '?' }) : tt('not_linked');
  const steps = $('acct-steps');
  steps.hidden = !!account.linked;
  steps.replaceChildren(...['step1', 'step2', 'step3', 'step4'].map((k) => {
    const li = document.createElement('li');
    li.textContent = tt(k);
    return li;
  }));
  acctAction.textContent = account.linked ? tt('unlink') : tt('link');
  acctAction.classList.toggle('primary', !account.linked);
}

async function refreshAccount() {
  try {
    const r = await fetch(`${API}/status`, { cache: 'no-store' });
    account = (await r.json()).account || { linked: false };
  } catch (_) { /* keep the last known state */ }
  paintAccount();
}

acctBtn.addEventListener('click', () => {
  acctErr.hidden = true;
  paintAccount();
  sheet.hidden = false;
});
$('acct-close').addEventListener('click', () => { sheet.hidden = true; });
sheet.addEventListener('click', (e) => { if (e.target === sheet) sheet.hidden = true; });
acctAction.addEventListener('click', async () => {
  const unlink = !!account.linked;
  acctAction.disabled = true;
  acctErr.hidden = true;
  const label = acctAction.textContent;
  acctAction.textContent = tt('checking');
  try {
    const r = await fetch(`${API}/account/${unlink ? 'unlink' : 'link'}`, { method: 'POST', headers: { 'X-Mazix': '1' } });
    const body = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(body.code ? `${tt(body.code)} (${body.error})` : (body.error || `HTTP ${r.status}`));
    account = body;
    if (!unlink) feedKind = 'subs';
    sheet.hidden = true;
    loadHome();
  } catch (err) {
    acctErr.textContent = `${tt('link_failed')}: ${err.message}`;
    acctErr.hidden = false;
    acctAction.textContent = label;
  } finally {
    acctAction.disabled = false;
    paintAccount();
  }
});

let searchSeq = 0;
$('search-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const query = q.value.trim();
  q.blur();                             // put the car's keyboard away
  if (!query) { loadRecent(); return; }
  const seq = ++searchSeq;
  feedSeq += 1;                         // a feed still loading must not overwrite results
  renderChips();
  sectionTitle.textContent = tt('results', { q: query });
  render([]);
  showMessage(tt('searching'), true);
  try {
    const items = await getJson(`${API}/search?q=${encodeURIComponent(query)}`);
    if (seq !== searchSeq) return;
    render(items);
    showMessage(items.length ? '' : tt('no_results'));
  } catch (err) {
    if (seq !== searchSeq) return;
    showMessage(`${tt('search_failed')}: ${err.message}`);
  }
});

// ===========================================================================
// Player engine
// ===========================================================================

const canvas = $('video');
const ctx2d = canvas.getContext('2d', { alpha: false });
const overlay = new StatusOverlay($('status'));
const controls = $('controls');

let sock = null;
let actx = null;                // AudioContext, unlocked by the tap that opened the player
let gain = null;

let item = null;                // what we asked to play
let serverState = 'idle';
let gen = -1;
let startMedia = 0;
let hasAudio = false;
let genAt = 0;

let started = false;
let paused = false;
let pausedMedia = 0;
let anchor = null;              // { ctxTime, media } (audio clock) | { perf, media }
let audioPending = [];          // chunks received before the clock started
let sources = [];               // scheduled AudioBufferSourceNodes
let lastMedia = 0;              // end of the newest media received

let decoder = null;
let codec = '';
let waitingKey = true;
let auQueue = [];
let frames = [];                // decoded, in presentation order, not shown yet
let shown = null;               // the frame on the canvas (kept for repaints)
let decodeFailures = 0;
let raf = 0;
let painted = 0;                // frames shown (stats)

function ensureAudio() {
  // Called from the tap that starts playback (autoplay policy).
  if (!actx) {
    try {
      actx = new AudioContext({ latencyHint: 'playback', sampleRate: 48000 });
    } catch (_) {
      actx = new AudioContext({ latencyHint: 'playback' });
    }
    gain = actx.createGain();
    gain.connect(actx.destination);
  }
  if (actx.state !== 'running') actx.resume().catch(() => {});
}

const audioOk = () => !!actx && actx.state === 'running';

function heardCtxTime() {
  // The context time whose sound is leaving the speakers right now.
  const ts = actx.getOutputTimestamp?.();
  if (ts && ts.contextTime > 0 && ts.performanceTime > 0) {
    return ts.contextTime + (performance.now() - ts.performanceTime) / 1000;
  }
  return actx.currentTime - (actx.outputLatency || actx.baseLatency || 0);
}

function mediaNow() {
  if (!started || !anchor) return startMedia;
  if (paused) return pausedMedia;
  if (anchor.ctxTime !== undefined) return anchor.media + (heardCtxTime() - anchor.ctxTime);
  return anchor.media + (performance.now() / 1000 - anchor.perf);
}

function resetDecoder() {
  try { if (decoder && decoder.state !== 'closed') decoder.close(); } catch (_) { /* ignore */ }
  decoder = null;
  codec = '';
  waitingKey = true;
}

/** Forget everything of the previous generation (seek, new video, stop). */
function resetPlayback(start) {
  resetDecoder();
  for (const s of sources) { try { s.stop(); } catch (_) { /* ignore */ } }
  sources = [];
  audioPending = [];
  auQueue = [];
  frames.forEach((f) => f.close());
  frames = [];
  started = false;
  anchor = null;
  startMedia = start;
  lastMedia = start;
  genAt = performance.now();
  decodeFailures = 0;
  if (paused && actx && actx.state === 'suspended') actx.resume().catch(() => {});
  paused = false;
  updatePlayButton();
}

function configure(c) {
  if (!decoder || decoder.state === 'closed') {
    decoder = new VideoDecoder({ output: onFrame, error: onDecoderError });
  }
  decoder.configure({ codec: c });
  codec = c;
}

function onDecoderError(err) {
  console.warn('[youtube] decoder error', err);
  resetDecoder();
  decodeFailures += 1;
  if (decodeFailures >= 3) overlay.show(tt('unsupported'), String(err?.message || err), { spinner: false });
}

function onFrame(frame) {
  // The keyframe run-up before a seek point is decoded but never shown.
  if (frame.timestamp < (startMedia - 0.04) * 1e6) { frame.close(); return; }
  frames.push(frame);
}

function feed() {
  while (auQueue.length) {
    const au = auQueue[0];
    if (waitingKey && !au.key) { auQueue.shift(); continue; }
    if (au.key) {
      const sps = nalUnits(au.data).find((n) => n.type === NAL.SPS);
      const c = sps ? avcCodecString(au.data.subarray(sps.start, sps.end)) : null;
      if (c && (c !== codec || !decoder || decoder.state !== 'configured')) {
        try {
          configure(c);
        } catch (err) {
          overlay.show(tt('unsupported'), `${c}: ${err.message}`, { spinner: false });
          auQueue = [];
          return;
        }
      }
    }
    if (!decoder || decoder.state !== 'configured') { waitingKey = true; auQueue.shift(); continue; }
    if (frames.length + decoder.decodeQueueSize >= MAX_PENDING) return;
    if (started && au.dts > mediaNow() + DECODE_AHEAD) return;
    auQueue.shift();
    try {
      decoder.decode(new EncodedVideoChunk({
        type: au.key ? 'key' : 'delta', timestamp: Math.round(au.pts * 1e6), data: au.data,
      }));
      waitingKey = false;
    } catch (err) {
      onDecoderError(err);
      return;
    }
  }
}

function scheduleAudio(chunk) {
  const { media, channels, rate, pcm } = chunk;
  const n = Math.floor(pcm.length / channels);
  if (!n) return;
  const buf = actx.createBuffer(channels, n, rate);
  for (let c = 0; c < channels; c++) {
    const out = buf.getChannelData(c);
    for (let i = 0, j = c; i < n; i++, j += channels) out[i] = pcm[j] / 32768;
  }
  let when = anchor.ctxTime + (media - anchor.media);
  const now = actx.currentTime;
  if (when < now + 0.02) {
    // Late (the network stalled): move the clock instead of skipping sound;
    // the picture follows the same clock, so both pause together.
    const shift = now + 0.15 - when;
    anchor.ctxTime += shift;
    when += shift;
  }
  const src = actx.createBufferSource();
  src.buffer = buf;
  src.connect(gain);
  src.start(when);
  src.onended = () => { sources = sources.filter((s) => s !== src); };
  sources.push(src);
}

function bufferedAudio() {
  return audioPending.reduce((a, c) => a + c.pcm.length / c.channels / c.rate, 0);
}

function tryStart() {
  if (started || gen < 0 || !['buffering', 'playing', 'paused', 'ended'].includes(serverState)) return;
  const useAudio = hasAudio && audioOk();
  const audioReady = !useAudio || bufferedAudio() >= 0.25;
  const videoReady = frames.length > 0;
  const late = performance.now() - genAt > 8000 && (frames.length || audioPending.length);
  if (!(audioReady && videoReady) && !late) return;
  if (useAudio && audioPending.length) {
    anchor = { ctxTime: actx.currentTime + START_LEAD, media: audioPending[0].media };
    started = true;
    audioPending.forEach(scheduleAudio);
    audioPending = [];
  } else {
    anchor = { perf: performance.now() / 1000 + START_LEAD, media: startMedia };
    started = true;
  }
  overlay.hide();
  if (serverState === 'paused') setPaused(true, false);
  sendPos();
}

function onVideo(buf) {
  const dv = new DataView(buf);
  const g = dv.getUint16(2, true);
  if (g !== (gen & 0xffff)) return;
  const pts = dv.getFloat64(4, true);
  const dts = dv.getFloat64(12, true);
  auQueue.push({ key: (dv.getUint8(1) & 1) === 1, pts, dts, data: new Uint8Array(buf, 20) });
  lastMedia = Math.max(lastMedia, pts);
  feed();
}

function onAudio(buf) {
  const dv = new DataView(buf);
  const g = dv.getUint16(2, true);
  if (g !== (gen & 0xffff)) return;
  const channels = dv.getUint8(1);
  const rate = dv.getUint32(4, true);
  const media = dv.getFloat64(8, true);
  const pcm = new Int16Array(buf.slice(16));
  const chunk = { media, channels, rate, pcm };
  lastMedia = Math.max(lastMedia, media + pcm.length / channels / rate);
  if (!audioOk()) return;                 // no sound possible: the video clock runs alone
  if (started && anchor?.ctxTime !== undefined) scheduleAudio(chunk);
  else audioPending.push(chunk);
}

function paint(frame) {
  syncCanvasSize(canvas);
  const r = fitRect(frame.displayWidth, frame.displayHeight, canvas.width, canvas.height);
  ctx2d.fillStyle = '#000';
  ctx2d.fillRect(0, 0, canvas.width, canvas.height);
  ctx2d.drawImage(frame, r.x, r.y, r.w, r.h);
}

let uiTick = 0;
function tick() {
  raf = requestAnimationFrame(tick);
  feed();
  tryStart();
  if (started && !paused) {
    const now = mediaNow() * 1e6 + 8000;
    let pick = null;
    while (frames.length && frames[0].timestamp <= now) {
      if (pick) pick.close();
      pick = frames.shift();
    }
    if (pick) {
      paint(pick);
      painted += 1;
      shown?.close();
      shown = pick;
      feed();
    }
  }
  if (performance.now() - uiTick > 250) {
    uiTick = performance.now();
    updateTimeUi();
    if (serverState === 'ended' && started && !auQueue.length && !frames.length && mediaNow() >= lastMedia - 0.05) {
      overlay.show(tt('ended'), '', { spinner: false });
      setPaused(true, false);
      showControls(true);
    }
  }
}

function sendPos() {
  if (gen < 0) return;
  sock?.sendJson({ type: 'pos', gen, t: mediaNow() });
}
setInterval(() => { if (!playerEl.hidden) sendPos(); }, 250);

function onState(st) {
  if (st.gen !== gen) {
    gen = st.gen;
    resetPlayback(st.start || 0);
  }
  if (!started && st.state === 'buffering') {
    // "resolving" carried the previous start; the stream begins here.
    startMedia = st.start || 0;
    lastMedia = startMedia;
  }
  serverState = st.state;
  hasAudio = !!st.audio;
  if (playerEl.hidden) return;
  if (st.item && item && st.item.id === item.id) setTitle(st.item);
  if (st.state === 'resolving') overlay.show(tt('resolving'));
  else if (st.state === 'buffering' && !started) overlay.show(tt('buffering'));
  else if (st.state === 'error') { overlay.show(tt('error'), explain(st.code, st.error || ''), { spinner: false }); showControls(true); }
  else if (st.state === 'idle' && item) { overlay.show(tt('stopped'), '', { spinner: false }); showControls(true); }
}

function connect() {
  sock = reconnectingSocket(`${API}/ws`, {
    onopen: () => {
      // (Re)connected while watching: carry on from where the picture is.
      if (!playerEl.hidden && item) {
        const tNow = started ? mediaNow() : item.t ?? null;
        sock.sendJson({ type: 'play', id: item.id, t: tNow });
      }
    },
    onmessage: (ev) => {
      if (typeof ev.data === 'string') {
        try { onState(JSON.parse(ev.data)); } catch (_) { /* ignore */ }
        return;
      }
      const kind = new Uint8Array(ev.data, 0, 1)[0];
      if (kind === KIND_VIDEO) onVideo(ev.data);
      else if (kind === KIND_AUDIO) onAudio(ev.data);
    },
    onclose: () => { if (!playerEl.hidden) overlay.show(t('reconnecting')); },
  });
}

// ===========================================================================
// Player UI
// ===========================================================================

const seekEl = $('seek');
const fill = $('fill');
const knob = $('knob');
let dragging = null;            // seconds under the finger while dragging

function setTitle(it) {
  $('title').textContent = it.title || it.id;
  $('channel').textContent = it.channel || '';
  item.duration = it.duration ?? item.duration;
  item.live = it.live ?? item.live;
  seekEl.classList.toggle('live', !!item.live);
}

function duration() { return item?.duration || 0; }

function updateTimeUi() {
  if (playerEl.hidden || !item) return;
  const cur = dragging ?? mediaNow();
  const d = duration();
  $('cur').textContent = fmtTime(cur);
  $('dur').textContent = item.live ? tt('live') : fmtTime(d);
  const pct = d ? Math.min(100, Math.max(0, (100 * cur) / d)) : 0;
  fill.style.width = `${pct}%`;
  knob.style.left = `${pct}%`;
}

function updatePlayButton() {
  controls.classList.toggle('playing', !paused);
}

function setPaused(p, tell = true) {
  if (p === paused) return;
  if (p) {
    pausedMedia = mediaNow();
    paused = true;
    if (actx && anchor?.ctxTime !== undefined) actx.suspend().catch(() => {});
  } else {
    paused = false;
    if (anchor?.perf !== undefined) anchor = { perf: performance.now() / 1000, media: pausedMedia };
    if (actx) actx.resume().catch(() => {});
  }
  updatePlayButton();
  if (tell) sock?.sendJson({ type: p ? 'pause' : 'resume' });
  showControls(true);
}

function seekTo(sec) {
  if (!item || item.live) return;
  const d = duration();
  const target = Math.max(0, d ? Math.min(sec, d - 1) : sec);
  overlay.show(tt('buffering'));
  sock?.sendJson({ type: 'seek', t: target });
  showControls(true);
}

let hideTimer = 0;
function showControls(stay = false) {
  controls.classList.remove('hide');
  clearTimeout(hideTimer);
  if (!stay && !paused) hideTimer = setTimeout(() => controls.classList.add('hide'), 3500);
}

$('stage').addEventListener('pointerdown', (e) => {
  if (controls.classList.contains('hide')) {
    e.preventDefault();
    showControls();
  } else if (e.target === controls || e.target.classList?.contains('ctl-mid')) {
    controls.classList.add('hide');
  } else {
    showControls();
  }
});

$('playpause').addEventListener('click', () => {
  ensureAudio();
  if (serverState === 'ended' && !auQueue.length && !frames.length) { seekTo(0); setPaused(false, false); return; }
  setPaused(!paused);
});
$('rew').addEventListener('click', () => seekTo(mediaNow() - 10));
$('fwd').addEventListener('click', () => seekTo(mediaNow() + 10));
$('back').addEventListener('click', closePlayer);
wireFullscreen($('fullscreen'));

function seekFromEvent(e) {
  const r = seekEl.querySelector('.track').getBoundingClientRect();
  const x = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
  return x * duration();
}
seekEl.addEventListener('pointerdown', (e) => {
  if (!duration()) return;
  seekEl.setPointerCapture(e.pointerId);
  dragging = seekFromEvent(e);
  updateTimeUi();
  showControls(true);
});
seekEl.addEventListener('pointermove', (e) => {
  if (dragging === null) return;
  dragging = seekFromEvent(e);
  updateTimeUi();
});
const endDrag = (e) => {
  if (dragging === null) return;
  const target = seekFromEvent(e);
  dragging = null;
  seekTo(target);
};
seekEl.addEventListener('pointerup', endDrag);
seekEl.addEventListener('pointercancel', () => { dragging = null; });

function openPlayer(it) {
  if (!('VideoDecoder' in window) || !('EncodedVideoChunk' in window)) {
    showMessage(`${tt('no_webcodecs')} — ${tt('no_webcodecs_detail')}`);
    return;
  }
  ensureAudio();                       // inside the tap: unlocks sound
  item = { ...it, t: it.pos ? null : 0 };
  browse.hidden = true;
  playerEl.hidden = false;
  setTitle(item);
  ctx2d.fillStyle = '#000';
  syncCanvasSize(canvas);
  ctx2d.fillRect(0, 0, canvas.width, canvas.height);
  overlay.show(tt('resolving'));
  resetPlayback(0);
  gen = -1;
  showControls();
  history.pushState({ player: true }, '');
  if (!sock) connect();
  // t: null = resume where it was left (the Pi keeps the history).
  sock.sendJson({ type: 'play', id: item.id, t: item.t });
  if (!raf) raf = requestAnimationFrame(tick);
}

function closePlayer(fromHistory = false) {
  if (playerEl.hidden) return;
  sock?.sendJson({ type: 'stop' });
  resetPlayback(0);
  shown?.close();
  shown = null;
  gen = -1;
  item = null;
  cancelAnimationFrame(raf);
  raf = 0;
  if (actx && actx.state === 'running') actx.suspend().catch(() => {});
  playerEl.hidden = true;
  browse.hidden = false;
  if (fromHistory !== true && history.state?.player) history.back();
  if (!q.value.trim()) loadRecent();
}
window.addEventListener('popstate', () => closePlayer(true));

// Repaint the current frame when the screen size changes while paused.
new ResizeObserver(() => { if (shown && !playerEl.hidden) paint(shown); }).observe(canvas);

// Debugging from the console / tests: window.mxYoutube.stats()
window.mxYoutube = {
  stats: () => ({
    gen, serverState, started, paused, media: mediaNow(), startMedia, lastMedia, painted,
    queued: auQueue.length, frames: frames.length, codec, audio: audioOk(),
    clock: anchor ? (anchor.ctxTime !== undefined ? 'audio' : 'perf') : null,
  }),
};

connect();
refreshAccount().then(loadHome);

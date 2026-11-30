// maziX TeslaPI — home launcher.
//
// Tiles come from /mx/tiles/ (nginx JSON autoindex of the registry
// directory). Each installed module drops one JSON file there:
//   { "id", "title", "title_tr"?, "subtitle"?, "subtitle_tr"?, "href",
//     "icon", "order"?, "status"? }
// "status" is a URL returning { "badge": { "level": "ok|warn|off", "text", "text_tr"? } }.
//
// The hero (the car photo) is a plain <img>; hero.js may take it over with a
// three.js canvas and occasional glitches. It is loaded on its own and may
// fail in any way (no three.js, no WebGL, no photo) without touching the
// tiles, the clock or the badges.
import { t, lang } from './common/mx.js';

const S = {
  en: { none: 'No apps installed yet — run ./install.sh on the Pi.', offline: 'Not running' },
  tr: { none: "Henüz uygulama kurulu değil — Pi'de ./install.sh çalıştır.", offline: 'Çalışmıyor' },
};
const tt = (k) => t(k, {}, S);
const pick = (obj, key) => (lang === 'tr' && obj[`${key}_tr`]) || obj[key] || '';
const locale = lang === 'tr' ? 'tr-TR' : undefined;

const dock = document.getElementById('dock');
document.documentElement.lang = lang;
document.getElementById('host').textContent = location.host;

// ---------- clock + date ----------

const clockEl = document.getElementById('clock');
const dateEl = document.getElementById('date');
// 12-hour locales read "9:41 PM", 24-hour ones "21:41" / "09:05".
const h12 = new Intl.DateTimeFormat(locale, { hour: 'numeric' }).resolvedOptions().hourCycle?.startsWith('h1');
const timeFmt = new Intl.DateTimeFormat(locale, { hour: h12 ? 'numeric' : '2-digit', minute: '2-digit' });
const dateFmt = new Intl.DateTimeFormat(locale, { weekday: 'long', day: 'numeric', month: 'long' });
let clockTimer = 0;

function tickClock() {
  const d = new Date();
  const parts = timeFmt.formatToParts(d);
  const main = parts.filter((p) => p.type !== 'dayPeriod').map((p) => p.value).join('').trim();
  const period = parts.find((p) => p.type === 'dayPeriod');
  clockEl.textContent = main;
  if (period) {
    const span = document.createElement('span');
    span.className = 'ampm';
    span.textContent = period.value;
    clockEl.append(span);
  }
  dateEl.textContent = dateFmt.format(d);
  // Next tick just after the minute turns (no 1 s polling all day).
  clearTimeout(clockTimer);
  clockTimer = setTimeout(tickClock, 60_250 - (d.getSeconds() * 1000 + d.getMilliseconds()));
}
tickClock();
document.addEventListener('visibilitychange', () => { if (!document.hidden) tickClock(); });

// ---------- tiles ----------

async function fetchJson(url) {
  const r = await fetch(url, { cache: 'no-store' });
  if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`);
  return r.json();
}

async function loadTiles() {
  const listing = await fetchJson('/mx/tiles/');
  const files = listing.filter((e) => e.type === 'file' && e.name.endsWith('.json'));
  const tiles = await Promise.all(
    files.map((f) => fetchJson(`/mx/tiles/${encodeURIComponent(f.name)}`).catch(() => null)),
  );
  return tiles.filter((x) => x && x.href).sort((a, b) => (a.order ?? 50) - (b.order ?? 50));
}

function el(tag, className, text) {
  const e = document.createElement(tag);
  e.className = className;
  if (text) e.textContent = text;
  return e;
}

function renderTile(tile) {
  const a = el('a', 'tile');
  a.href = tile.href;
  const img = el('img', 'tile-icon');
  img.src = tile.icon || '/mx/icons/mazix.svg';
  img.alt = '';
  img.draggable = false;
  const text = el('span', 'tile-text');
  text.append(el('span', 'tile-title', pick(tile, 'title')));
  const sub = pick(tile, 'subtitle');
  if (sub) text.append(el('span', 'tile-sub', sub));
  if (tile.status) {
    tile._badge = el('span', 'badge');
    text.append(tile._badge);
  }
  a.append(img, text);
  return a;
}

/** Touch the DOM only when the badge changed: a parked car polls all day. */
function setBadge(badge, level, text) {
  const cls = `badge ${level}`.trim();
  if (badge.className !== cls) badge.className = cls;
  if (badge.textContent !== text) badge.textContent = text;
}

async function refreshBadge(tile) {
  if (!tile._badge) return;
  try {
    const st = await fetchJson(tile.status);
    const b = st.badge || {};
    setBadge(tile._badge, b.level || '', pick(b, 'text'));
  } catch (_) {
    setBadge(tile._badge, 'off', tt('offline'));
  }
}

/** Balanced rows: 8 tiles that fit 6 per row become 4 + 4, not 6 + 2. */
function layoutDock() {
  const n = dock.querySelectorAll('.tile').length;
  if (!n) return;
  const cs = getComputedStyle(dock);
  const width = dock.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
  const gap = parseFloat(cs.columnGap) || 0;
  const min = parseFloat(cs.getPropertyValue('--tile-min')) || 290;
  const perRow = Math.max(1, Math.floor((width + gap) / (min + gap)));
  const rows = Math.ceil(n / perRow);
  dock.style.setProperty('--cols', String(Math.ceil(n / rows)));
}
window.addEventListener('resize', layoutDock);

async function main() {
  let tiles = [];
  try {
    tiles = await loadTiles();
  } catch (err) {
    console.error(err);
  }
  dock.replaceChildren();
  if (!tiles.length) {
    dock.append(el('div', 'empty', tt('none')));
    return;
  }
  for (const tile of tiles) dock.append(renderTile(tile));
  layoutDock();
  const refreshAll = () => { if (!document.hidden) tiles.forEach(refreshBadge); };
  refreshAll();
  setInterval(refreshAll, 4000);
  document.addEventListener('visibilitychange', refreshAll);
}

main();

// ---------- hero ----------

const hero = document.getElementById('hero');
const heroImg = document.getElementById('hero-img');
const params = new URLSearchParams(location.search);

/**
 * Tell the Pi how the hero came up: the car's browser has no devtools, so this
 * is the only way to see a failure there. A GET to /mx/diag (nginx answers
 * 204 and writes it to its access log; grep the log for "/mx/diag").
 */
function report(ev, data = {}) {
  try {
    const q = new URLSearchParams({
      ev,
      dpr: String(window.devicePixelRatio || 1),
      vp: `${innerWidth}x${innerHeight}`,
      ...Object.fromEntries(Object.entries(data).map(([k, v]) => [k, String(v).slice(0, 200)])),
    });
    fetch(`/mx/diag?${q}`, { cache: 'no-store', keepalive: true }).catch(() => {});
  } catch (_) { /* never let diagnostics break the page */ }
}

/** Give up on WebGL: show the plain photo now (CSS fades it in). */
function staticHero(why) {
  hero.classList.add('static');
  if (why) console.warn(`hero: showing the static photo (${why})`);
  report('static', { why: why || 'requested' });
}

// One health report a few seconds after load: which path won and whether
// the car is actually visible (catches a hidden photo as well as a dead canvas).
setTimeout(() => {
  const cs = getComputedStyle(heroImg);
  const cv = hero.querySelector('canvas');
  report('health', {
    cls: hero.className,
    img: `${heroImg.naturalWidth}x${heroImg.naturalHeight} op=${cs.opacity} vis=${cs.visibility}`,
    canvas: cv ? `${cv.width}x${cv.height} op=${getComputedStyle(cv).opacity}` : 'none',
    gl: window.mxHero?.stats ? `frames=${mxHero.stats.frames} luma=${mxHero.stats.probe ?? '?'}` : 'none',
  });
}, 6000);

/**
 * Fade the photo's outer edge to black, exactly like hero.js's shader does
 * (--hero-feather × the photo's shorter side), so the plain <img> can never
 * show a hard edge on the black page either. The mask is positioned on the
 * object-fit: contain rect, which only JS knows. (The img's own box is the
 * hero widened by --hero-zoom, see launcher.css.)
 */
function featherHeroImg() {
  const { width: w, height: h } = heroImg.getBoundingClientRect();
  const iw = heroImg.naturalWidth;
  const ih = heroImg.naturalHeight;
  if (!w || !h || !iw || !ih) return;
  const s = Math.min(w / iw, h / ih);
  const rw = iw * s;
  const rh = ih * s;
  const x = (w - rw) / 2;
  const y = (h - rh) / 2;
  const share = parseFloat(getComputedStyle(hero).getPropertyValue('--hero-feather')) || 0;
  const f = Math.max(0.5, share * Math.min(rw, rh));
  const px = (v) => `${v.toFixed(2)}px`;
  const mask = `linear-gradient(to right, transparent ${px(x)}, #000 ${px(x + f)}, #000 ${px(x + rw - f)}, transparent ${px(x + rw)}), `
    + `linear-gradient(to bottom, transparent ${px(y)}, #000 ${px(y + f)}, #000 ${px(y + rh - f)}, transparent ${px(y + rh)})`;
  const st = heroImg.style;
  st.setProperty('-webkit-mask-image', mask);
  st.setProperty('-webkit-mask-composite', 'source-in');
  st.setProperty('mask-image', mask);
  st.setProperty('mask-composite', 'intersect');
}
if (heroImg.complete) featherHeroImg();
heroImg.addEventListener('load', featherHeroImg);
new ResizeObserver(featherHeroImg).observe(hero);
// A missing photo must not show the browser's broken-image frame. (It may
// have failed before this module ran: complete + no size = broken.)
const noPhoto = () => hero.classList.add('no-photo');
heroImg.addEventListener('error', noPhoto);
if (heroImg.complete && !heroImg.naturalWidth) noPhoto();

const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;
if (params.get('hero') === 'img') {
  staticHero();
} else if (reduceMotion) {
  staticHero();               // a still photo: no need for three.js at all
} else {
  import('./hero.js')
    .then((m) => m.startHero({ root: hero, img: heroImg, params, report }))
    .catch((err) => staticHero(err?.message || String(err)));
}

// The lockup glitches along with each hero burst (CSS in launcher.css).
const brand = document.getElementById('brand');
let brandTimer = 0;
window.addEventListener('mx-glitch', (ev) => {
  const { duration = 300, strength = 0.5 } = ev.detail || {};
  brand.style.setProperty('--gd', `${Math.round(duration)}ms`);
  // Offsets × --gk: ≤ ~4 px on a normal burst, ≤ 6 px on the strongest.
  brand.style.setProperty('--gk', (0.45 + 0.55 * strength).toFixed(2));
  brand.classList.remove('glitching');
  void brand.offsetWidth;     // restart the animation on back-to-back bursts
  brand.classList.add('glitching');
  clearTimeout(brandTimer);
  brandTimer = setTimeout(() => brand.classList.remove('glitching'), duration + 50);
});

// maziX TeslaPI — home launcher.
//
// Tiles come from /mx/tiles/ (nginx JSON autoindex of the registry
// directory). Each installed module drops one JSON file there:
//   { "id", "title", "title_tr"?, "subtitle"?, "subtitle_tr"?, "href",
//     "icon", "order"?, "status"? }
// "status" is a URL returning { "badge": { "level": "ok|warn|off", "text", "text_tr"? } }.
import { t, lang } from './common/mx.js';

const S = {
  en: { sub: 'Pick an app', none: 'No apps installed yet — run ./install.sh on the Pi.', offline: 'Not running' },
  tr: { sub: 'Bir uygulama seç', none: "Henüz uygulama kurulu değil — Pi'de ./install.sh çalıştır.", offline: 'Çalışmıyor' },
};
const tt = (k) => t(k, {}, S);
const pick = (obj, key) => (lang === 'tr' && obj[`${key}_tr`]) || obj[key] || '';

const grid = document.getElementById('grid');
document.getElementById('sub').textContent = tt('sub');
document.getElementById('host').textContent = location.host;

function tickClock() {
  const d = new Date();
  document.getElementById('clock').textContent =
    d.toLocaleTimeString(lang === 'tr' ? 'tr-TR' : undefined, { hour: '2-digit', minute: '2-digit' });
}
tickClock();
setInterval(tickClock, 10_000);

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

function renderTile(tile) {
  const a = document.createElement('a');
  a.className = 'tile';
  a.href = tile.href;
  const img = document.createElement('img');
  img.src = tile.icon || '/mx/icons/mazix.svg';
  img.alt = '';
  const title = document.createElement('div');
  title.className = 'title';
  title.textContent = pick(tile, 'title');
  const sub = document.createElement('div');
  sub.className = 'subtitle';
  sub.textContent = pick(tile, 'subtitle');
  a.append(img, title, sub);
  if (tile.status) {
    const badge = document.createElement('div');
    badge.className = 'badge';
    a.append(badge);
    tile._badge = badge;
  }
  return a;
}

async function refreshBadge(tile) {
  if (!tile._badge) return;
  try {
    const st = await fetchJson(tile.status);
    const b = st.badge || {};
    tile._badge.className = `badge ${b.level || ''}`;
    tile._badge.textContent = pick(b, 'text');
  } catch (_) {
    tile._badge.className = 'badge off';
    tile._badge.textContent = tt('offline');
  }
}

async function main() {
  let tiles = [];
  try {
    tiles = await loadTiles();
  } catch (err) {
    console.error(err);
  }
  grid.replaceChildren();
  if (!tiles.length) {
    const p = document.createElement('div');
    p.className = 'empty';
    p.textContent = tt('none');
    grid.append(p);
    return;
  }
  for (const tile of tiles) grid.append(renderTile(tile));
  const refreshAll = () => tiles.forEach(refreshBadge);
  refreshAll();
  setInterval(refreshAll, 4000);
}

main();

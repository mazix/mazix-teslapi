// maziX TeslaPI — Settings page (the launcher's Settings tile).
//
// Talks to mazix-settings (services/settings) through the gateway at
// /mx/svc/settings/api/…. Unlock = the desktop (KasmVNC) password; the
// service then keeps the car logged in with an HttpOnly cookie.
// Replaces the Tk "maziX TeslaPI Settings" window of the Pi's desktop.
import { t, lang } from '../common/mx.js';

const API = '/mx/svc/settings/api';

const S = {
  en: {
    title: 'Settings',
    tab_bluetooth: 'Bluetooth & sound', tab_display: 'Desktop', tab_media: 'CarPlay & HDMI', tab_system: 'System',
    login_title: 'Settings are locked',
    login_text: 'Enter the desktop password — the same one the Desktop tile (KasmVNC) asks for.',
    unlock: 'Unlock', lock: 'Lock settings',
    net_error: 'No answer from the Pi.',
    svc_down: 'The settings service is not running (systemctl --user status mazix-settings).',
    failed: 'That did not work.', cancel: 'Cancel',
    // Bluetooth
    bt_title: 'Bluetooth', bt_lead: 'The car sees the Pi as “{alias}”.',
    scan: 'Scan', scanning: 'Scanning… {s} s · Stop',
    visible: 'Make visible', visible_on: 'Visible · {t}',
    visible_hint: 'Visible now: on the car open Bluetooth → Add new device and pick “{alias}”.',
    bt_off: 'Bluetooth is turned off.', turn_on: 'Turn on',
    bt_missing: 'Bluetooth is not available: {why}',
    no_devices: 'No devices yet. Tap Scan, or make the Pi visible and add it from the car’s Bluetooth menu.',
    hidden_n: '{n} devices without a name are hidden.', hidden_1: 'One device without a name is hidden.',
    connected: 'Connected', paired: 'Paired', not_paired: 'Not paired', signal: 'signal {db} dBm',
    sound_out: 'Sound output', sound_here: 'Play sound here',
    connect: 'Connect', pair_connect: 'Pair & connect', disconnect: 'Disconnect', forget: 'Forget',
    connecting: 'Connecting…', working: 'Working…', connected_to: 'Connected to {name}.',
    forget_q: 'Forget {name}?', forget_text: 'It has to be paired again before it can connect.',
    // sound
    audio_title: 'Sound output', audio_lead: 'Where the Pi’s sound goes — usually Bluetooth to the car.',
    audio_missing: 'PipeWire is not answering (pactl).', no_sinks: 'No sound outputs found.',
    sound_set: 'Sound now goes to {name}.',
    // desktop
    display_title: 'Remote desktop', display_lead: 'What the Desktop tile opens. The choice stays after a reboot.',
    kasm_title: 'KasmVNC', kasm_text: 'Smooth video in the browser, software rendering. Best for watching.',
    hw_title: 'Accelerated', hw_text: 'GPU-accelerated desktop (V3D) for IDEs, CAD and WebGL, shown through noVNC.',
    active: 'Active', switch: 'Switch', switching: 'Switching…', switched: 'Desktop switched to {name}.',
    switch_q: 'Switch the desktop to {name}?',
    switch_text: 'The remote desktop restarts, which takes a few seconds. CarPlay and HDMI keep running.',
    hw_missing: 'Not installed (./install.sh 11-hwaccel-display).',
    running: 'running', stopped: 'stopped', failed_state: 'failed', gateway: 'Gateway',
    // CarPlay & HDMI
    not_installed: 'Not installed — ./install.sh {module}',
    save_restart: 'Save & restart', restart: 'Restart', restarting: 'Restarting…',
    saved: 'Saved — {name} restarted.', saved_nocfg: '(config.env not updated: {why})',
    restarted: '{name} restarted.',
    note_hdmi: 'Saving restarts the HDMI stream; an open HDMI page reconnects by itself.',
    note_carplay: 'Saving restarts the CarPlay bridge; the phone reconnects in a few seconds.',
    // system
    sys_title: 'System', version: 'Version', hostname: 'Name', uptime: 'Running for', temp: 'Temperature',
    power: 'Power supply', power_ok: 'OK', power_low_now: 'Under-voltage right now!',
    power_low_seen: 'Voltage dipped since boot', power_unknown: '—', throttled_now: 'slowed down',
    memory: 'Memory in use', storage: 'Storage', free: '{n} free', hotspot: 'Hotspot', devices_n: '{n} devices',
    internet: 'Internet via', addresses: 'Addresses',
    actions_title: 'Power', reboot: 'Restart Pi', poweroff: 'Power off',
    reboot_q: 'Restart the Pi?', reboot_text: 'CarPlay, HDMI and the desktop go away for about a minute.',
    poweroff_q: 'Power off the Pi?', poweroff_text: 'It stays off until its power is unplugged and plugged back in.',
    rebooting: 'Restarting… this page comes back by itself.', powering_off: 'Powering off. You can close this page.',
    project: 'Project on GitHub',
  },
  tr: {
    title: 'Ayarlar',
    tab_bluetooth: 'Bluetooth ve ses', tab_display: 'Masaüstü', tab_media: 'CarPlay ve HDMI', tab_system: 'Sistem',
    login_title: 'Ayarlar kilitli',
    login_text: 'Masaüstü şifresini gir — Masaüstü kutucuğunun (KasmVNC) sorduğu şifreyle aynı.',
    unlock: 'Kilidi aç', lock: 'Ayarları kilitle',
    net_error: "Pi'den yanıt yok.",
    svc_down: 'Ayar servisi çalışmıyor (systemctl --user status mazix-settings).',
    failed: 'Olmadı.', cancel: 'Vazgeç',
    bt_title: 'Bluetooth', bt_lead: 'Araç Pi\'yi “{alias}” olarak görür.',
    scan: 'Ara', scanning: 'Aranıyor… {s} sn · Durdur',
    visible: 'Görünür yap', visible_on: 'Görünür · {t}',
    visible_hint: 'Şu an görünür: araçta Bluetooth → Yeni cihaz ekle\'yi aç ve “{alias}” seç.',
    bt_off: 'Bluetooth kapalı.', turn_on: 'Aç',
    bt_missing: 'Bluetooth kullanılamıyor: {why}',
    no_devices: 'Henüz cihaz yok. Ara\'ya dokun ya da Pi\'yi görünür yapıp aracın Bluetooth menüsünden ekle.',
    hidden_n: 'Adı olmayan {n} cihaz gizlendi.', hidden_1: 'Adı olmayan 1 cihaz gizlendi.',
    connected: 'Bağlı', paired: 'Eşleşmiş', not_paired: 'Eşleşmemiş', signal: 'sinyal {db} dBm',
    sound_out: 'Ses çıkışı', sound_here: 'Ses buradan çalsın',
    connect: 'Bağlan', pair_connect: 'Eşleştir ve bağlan', disconnect: 'Bağlantıyı kes', forget: 'Unut',
    connecting: 'Bağlanıyor…', working: 'İşleniyor…', connected_to: '{name} bağlandı.',
    forget_q: '{name} unutulsun mu?', forget_text: 'Yeniden bağlanabilmesi için tekrar eşleştirmen gerekir.',
    audio_title: 'Ses çıkışı', audio_lead: "Pi'nin sesi nereye gidecek — genelde Bluetooth ile araca.",
    audio_missing: 'PipeWire yanıt vermiyor (pactl).', no_sinks: 'Ses çıkışı bulunamadı.',
    sound_set: 'Ses artık {name} üzerinden çalıyor.',
    display_title: 'Uzak masaüstü', display_lead: 'Masaüstü kutucuğunun açtığı ekran. Seçim yeniden başlatmadan sonra da kalır.',
    kasm_title: 'KasmVNC', kasm_text: 'Tarayıcıda akıcı video, yazılımsal çizim. İzlemek için en iyisi.',
    hw_title: 'Hızlandırılmış', hw_text: 'IDE, CAD ve WebGL için GPU (V3D) hızlandırmalı masaüstü, noVNC ile.',
    active: 'Etkin', switch: 'Geç', switching: 'Geçiliyor…', switched: 'Masaüstü {name} oldu.',
    switch_q: 'Masaüstü {name} olsun mu?',
    switch_text: 'Uzak masaüstü birkaç saniyeliğine yeniden başlar. CarPlay ve HDMI çalışmaya devam eder.',
    hw_missing: 'Kurulu değil (./install.sh 11-hwaccel-display).',
    running: 'çalışıyor', stopped: 'durdu', failed_state: 'hata', gateway: 'Ağ geçidi',
    not_installed: 'Kurulu değil — ./install.sh {module}',
    save_restart: 'Kaydet ve yeniden başlat', restart: 'Yeniden başlat', restarting: 'Yeniden başlıyor…',
    saved: 'Kaydedildi — {name} yeniden başladı.', saved_nocfg: '(config.env güncellenmedi: {why})',
    restarted: '{name} yeniden başladı.',
    note_hdmi: 'Kaydedince HDMI yayını yeniden başlar; açık HDMI sayfası kendiliğinden bağlanır.',
    note_carplay: 'Kaydedince CarPlay köprüsü yeniden başlar; telefon birkaç saniyede yeniden bağlanır.',
    sys_title: 'Sistem', version: 'Sürüm', hostname: 'Ad', uptime: 'Çalışma süresi', temp: 'Sıcaklık',
    power: 'Güç kaynağı', power_ok: 'Normal', power_low_now: 'Şu an düşük voltaj!',
    power_low_seen: 'Açılıştan beri voltaj düştü', power_unknown: '—', throttled_now: 'yavaşlatıldı',
    memory: 'Kullanılan bellek', storage: 'Depolama', free: '{n} boş', hotspot: 'Hotspot', devices_n: '{n} cihaz',
    internet: 'İnternet', addresses: 'Adresler',
    actions_title: 'Güç', reboot: "Pi'yi yeniden başlat", poweroff: 'Kapat',
    reboot_q: "Pi yeniden başlatılsın mı?", reboot_text: 'CarPlay, HDMI ve masaüstü yaklaşık bir dakika gider.',
    poweroff_q: 'Pi kapatılsın mı?', poweroff_text: 'Güç kablosu çıkarılıp takılana kadar kapalı kalır.',
    rebooting: 'Yeniden başlıyor… bu sayfa kendiliğinden geri gelir.', powering_off: 'Kapanıyor. Bu sayfayı kapatabilirsin.',
    project: "GitHub'daki proje",
  },
};
const tt = (key, vars = {}) => t(key, vars, S);
const pick = (obj, key) => (obj && ((lang === 'tr' && obj[`${key}_tr`]) || obj[key])) || '';

// ---------------------------------------------------------------- icons

const svg = (body) =>
  `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
const ICON = {
  bluetooth: svg('<path d="M7 7l10 10-5 5V2l5 5L7 17"/>'),
  monitor: svg('<rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8M12 17v4"/>'),
  media: svg('<rect x="2" y="4" width="20" height="16" rx="3"/><path d="M10 9l5 3-5 3z"/>'),
  chip: svg('<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>'),
  car: svg('<path d="M3 13l2.2-5.2A2 2 0 0 1 7 6.6h10a2 2 0 0 1 1.8 1.2L21 13v5a1 1 0 0 1-1 1h-2a1 1 0 0 1-1-1v-1H7v1a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z"/><path d="M3 13h18"/><circle cx="7.5" cy="15.5" r=".6"/><circle cx="16.5" cy="15.5" r=".6"/>'),
  speaker: svg('<path d="M11 5L6 9H2v6h4l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M19 5a10 10 0 0 1 0 14"/>'),
  headphones: svg('<path d="M3 18v-6a9 9 0 0 1 18 0v6"/><path d="M21 19a2 2 0 0 1-2 2h-1v-6h3zM3 19a2 2 0 0 0 2 2h1v-6H3z"/>'),
  phone: svg('<rect x="7" y="2" width="10" height="20" rx="2"/><path d="M11 18h2"/>'),
  laptop: svg('<rect x="4" y="5" width="16" height="11" rx="1.5"/><path d="M2 19h20"/>'),
  search: svg('<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/>'),
  eye: svg('<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>'),
  lock: svg('<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>'),
  power: svg('<path d="M12 2v10"/><path d="M18.4 6.6a9 9 0 1 1-12.8 0"/>'),
  restart: svg('<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>'),
  film: svg('<rect x="2" y="4" width="20" height="16" rx="2"/><path d="M7 4v16M17 4v16M2 9h5M2 15h5M17 9h5M17 15h5"/>'),
  bolt: svg('<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>'),
  hdmi: svg('<path d="M2 8h20v5l-3 3H5l-3-3z"/><path d="M7 11.5h10"/>'),
  carplay: svg('<rect x="3" y="3" width="18" height="18" rx="5"/><path d="M8 16l4-8 4 8M9.5 13h5"/>'),
};

// ---------------------------------------------------------------- DOM + helpers

function h(tag, props = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'html') el.innerHTML = v;                 // only ever our own ICON strings
    else if (k === 'dataset') Object.assign(el.dataset, v);
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat(3)) {
    if (kid == null || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const spin = () => h('span', { class: 'spin' });
const icon = (name) => h('span', { class: 'ic', html: ICON[name] });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const join = (parts, sep) => parts.flatMap((p, i) => (i ? [sep, p] : [p]));

function fmtBytes(n) {
  if (n == null) return '—';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i += 1; }
  const s = n >= 10 || i === 0 ? String(Math.round(n)) : n.toFixed(1);
  return `${lang === 'tr' ? s.replace('.', ',') : s} ${units[i]}`;
}

function fmtUptime(sec) {
  if (sec == null) return '—';
  const d = Math.floor(sec / 86400);
  const hrs = Math.floor((sec % 86400) / 3600);
  const min = Math.floor((sec % 3600) / 60);
  const u = lang === 'tr' ? { d: 'g', h: 'sa', m: 'dk' } : { d: 'd', h: 'h', m: 'min' };
  if (d) return `${d} ${u.d} ${hrs} ${u.h}`;
  if (hrs) return `${hrs} ${u.h} ${min} ${u.m}`;
  return `${min} ${u.m}`;
}

const mmss = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;

// ---------------------------------------------------------------- API

class ApiError extends Error {
  constructor(status, message, data) {
    super(message);
    this.status = status;
    this.data = data || {};
  }
}

// Bumped around every change (POST). A poll that was already on its way
// when something changed carries older news than the change's own answer,
// so loaders drop their result if this moved meanwhile.
let changes = 0;

async function api(path, body) {
  const init = { cache: 'no-store', credentials: 'same-origin' };
  if (body !== undefined) {
    init.method = 'POST';
    init.headers = { 'Content-Type': 'application/json', 'X-Mazix': '1' };
    init.body = JSON.stringify(body);
    changes += 1;
  }
  let res;
  try {
    res = await fetch(API + path, init);
  } catch (_) {
    throw new ApiError(0, tt('net_error'));
  } finally {
    if (body !== undefined) changes += 1;
  }
  let data = null;
  try { data = await res.json(); } catch (_) { /* nginx error page */ }
  if (res.status === 401 && data && data.code === 'login') {
    lock();
    throw new ApiError(401, tt('login_title'), data);
  }
  if (!res.ok) {
    if (!data && res.status >= 502) throw new ApiError(res.status, tt('svc_down'));
    throw new ApiError(res.status, pick(data, 'error') || `HTTP ${res.status}`, data);
  }
  return data;
}

// ---------------------------------------------------------------- toast + dialogs

const toastEl = document.getElementById('toast');
let toastTimer = null;
function toast(message, kind = 'ok') {
  toastEl.textContent = message;
  toastEl.className = `toast ${kind}`;
  toastEl.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toastEl.hidden = true; }, kind === 'error' ? 6000 : 3500);
}

function confirmBox(title, text, okLabel, danger = false) {
  const modal = document.getElementById('modal');
  const ok = document.getElementById('modal-ok');
  const cancel = document.getElementById('modal-cancel');
  document.getElementById('modal-title').textContent = title;
  document.getElementById('modal-text').textContent = text;
  ok.textContent = okLabel;
  ok.className = `btn ${danger ? 'danger' : 'primary'}`;
  cancel.textContent = tt('cancel');
  modal.hidden = false;
  return new Promise((resolve) => {
    const done = (v) => {
      modal.hidden = true;
      ok.onclick = cancel.onclick = modal.onclick = null;
      resolve(v);
    };
    ok.onclick = () => done(true);
    cancel.onclick = () => done(false);
    modal.onclick = (ev) => { if (ev.target === modal) done(false); };
  });
}

function curtain(text, spinning) {
  document.getElementById('curtain-text').textContent = text;
  document.getElementById('curtain-spin').hidden = !spinning;
  document.getElementById('curtain').hidden = false;
}

// ---------------------------------------------------------------- tabs + polling

const TABS = [
  { id: 'bluetooth', icon: 'bluetooth' },
  { id: 'display', icon: 'monitor' },
  { id: 'media', icon: 'media' },
  { id: 'system', icon: 'chip' },
];
const panels = Object.fromEntries([...document.querySelectorAll('[data-panel]')].map((el) => [el.dataset.panel, el]));
const tabsEl = document.getElementById('tabs');
let current = null;
let timer = null;
let running = false;
let session = { auth: 'kasm' };

function renderTabs() {
  tabsEl.replaceChildren(...TABS.map((tab) => h('button', {
    type: 'button', role: 'tab', 'aria-selected': String(tab.id === current),
    onclick: () => { location.hash = tab.id; },
  }, h('span', { html: ICON[tab.icon], style: 'display:contents' }), tt(`tab_${tab.id}`))));
}

function show(tab) {
  if (!SECTIONS[tab]) tab = 'bluetooth';
  current = tab;
  for (const [id, el] of Object.entries(panels)) el.hidden = id !== tab;
  renderTabs();
  if (running) refresh();
}

async function refresh() {
  clearTimeout(timer);
  if (!running || document.hidden) return;
  const tab = current;
  const sec = SECTIONS[tab];
  try {
    await sec.load();
  } catch (e) {
    if (e.status === 401) return;
    sec.fail?.(e);
  }
  if (running && tab === current) timer = setTimeout(refresh, sec.every());
}
const soon = (ms = 400) => { clearTimeout(timer); if (running) timer = setTimeout(refresh, ms); };

function panelError(tab, e) {
  if (panels[tab].childElementCount) { toast(e.message, 'error'); return; }
  panels[tab].replaceChildren(h('div', { class: 'card' }, h('p', { class: 'bad-text' }, e.message)));
}

// ---------------------------------------------------------------- Bluetooth & sound

const bt = { state: null, audio: null, busy: new Set() };

function deviceIcon(d) {
  if (/tesla|model\s?[3sxy]\b|cybertruck/i.test(d.name)) return 'car';
  if ((d.icon || '').startsWith('audio-headphones') || (d.icon || '').startsWith('audio-headset')) return 'headphones';
  if (d.audio) return 'speaker';
  if ((d.icon || '').startsWith('phone')) return 'phone';
  if ((d.icon || '').startsWith('computer')) return 'laptop';
  return 'bluetooth';
}

const sinkFor = (mac) => (bt.audio?.sinks || []).find((s) => s.mac === mac);

function btBusy() { return bt.busy.size > 0 || !!bt.state?.busy; }

function actButton(d, action, kind = '', label = null) {
  const key = `${d.mac}:${action}`;
  const busyHere = bt.busy.has(key) || (bt.state.busy && bt.state.busy.mac === d.mac && bt.state.busy.action === action);
  return h('button', {
    class: `btn ${kind}`, type: 'button', disabled: btBusy(),
    onclick: () => btAction(action, d.mac, d.name || d.mac),
  }, busyHere ? [spin(), tt(action === 'connect' ? 'connecting' : 'working')] : (label || tt(action)));
}

function deviceRow(d) {
  const sink = d.connected ? sinkFor(d.mac) : null;
  const status = [];
  if (d.connected) status.push(h('span', { class: 'ok-text' }, tt('connected')));
  else status.push(tt(d.paired ? 'paired' : 'not_paired'));
  if (sink?.default) status.push(h('span', { class: 'ok-text' }, tt('sound_out')));
  if (!d.paired && d.rssi != null) status.push(tt('signal', { db: d.rssi }));
  const acts = h('div', { class: 'acts' });
  if (d.connected) {
    if (sink && !sink.default) {
      acts.append(h('button', { class: 'btn primary', type: 'button', onclick: () => setSink(sink) },
        h('span', { html: ICON.speaker, style: 'display:contents' }), tt('sound_here')));
    }
    acts.append(actButton(d, 'disconnect'), actButton(d, 'forget'));
  } else if (d.paired) {
    acts.append(actButton(d, 'connect', 'primary'), actButton(d, 'forget'));
  } else {
    acts.append(actButton(d, 'connect', 'primary', tt('pair_connect')));
  }
  return h('div', { class: `device${d.connected ? ' connected' : ''}` },
    icon(deviceIcon(d)),
    h('div', { class: 'meta' }, h('div', { class: 'name' }, d.name || d.mac), h('div', { class: 'sub' }, join(status, ' · '))),
    acts);
}

function bluetoothCard() {
  const b = bt.state;
  const card = h('section', { class: 'card' });
  const head = h('div', { class: 'card-head' }, icon('bluetooth'), h('h2', {}, tt('bt_title')), h('span', { class: 'grow' }));
  card.append(head);
  if (!b.available) {
    card.append(h('p', { class: 'warn-text' }, tt('bt_missing', { why: b.reason || '?' })));
    return card;
  }
  if (!b.powered) {
    head.append(h('button', { class: 'btn primary', type: 'button', onclick: () => btAction('power-on') }, tt('turn_on')));
    card.append(h('p', { class: 'warn-text' }, tt('bt_off')));
    return card;
  }
  head.append(
    b.scanning
      ? h('button', { class: 'btn', type: 'button', onclick: () => btAction('stop-scan') }, spin(), tt('scanning', { s: b.scan_left }))
      : h('button', { class: 'btn primary', type: 'button', onclick: () => btAction('scan') },
        h('span', { html: ICON.search, style: 'display:contents' }), tt('scan')),
    b.visible_left > 0
      ? h('button', { class: 'btn', type: 'button', disabled: true }, tt('visible_on', { t: mmss(b.visible_left) }))
      : h('button', { class: 'btn', type: 'button', onclick: () => btAction('visible') },
        h('span', { html: ICON.eye, style: 'display:contents' }), tt('visible')),
  );
  card.append(h('p', { class: 'lead' }, tt('bt_lead', { alias: b.alias || 'Pi' })));
  if (b.visible_left > 0) card.append(h('div', { class: 'hint-box' }, tt('visible_hint', { alias: b.alias || 'Pi' })));
  const list = h('div', { class: 'devices' }, b.devices.map(deviceRow));
  if (!b.devices.length) list.append(h('p', { class: 'note' }, tt('no_devices')));
  card.append(list);
  if (b.hidden) card.append(h('p', { class: 'note' }, tt(b.hidden === 1 ? 'hidden_1' : 'hidden_n', { n: b.hidden })));
  return card;
}

function audioCard() {
  const a = bt.audio;
  const card = h('section', { class: 'card' },
    h('div', { class: 'card-head' }, icon('speaker'), h('h2', {}, tt('audio_title'))),
    h('p', { class: 'lead' }, tt('audio_lead')));
  if (!a || !a.available) {
    card.append(h('p', { class: 'warn-text' }, tt('audio_missing')));
    return card;
  }
  if (!a.sinks.length) {
    card.append(h('p', { class: 'note' }, tt('no_sinks')));
    return card;
  }
  card.append(h('div', { class: 'choices' }, a.sinks.map((s) => h('button', {
    class: 'choice', type: 'button', 'aria-pressed': String(!!s.default),
    onclick: () => { if (!s.default) setSink(s); },
  }, h('span', { class: 'dot' }), h('span', { class: 'grow' }, s.description || s.name),
  s.bluetooth ? h('span', { class: 'tag' }, 'Bluetooth') : null))));
  return card;
}

function renderBluetooth() {
  if (!bt.state) return;
  panels.bluetooth.replaceChildren(bluetoothCard(), audioCard());
}

async function loadBluetooth() {
  const seen = changes;
  const [state, audio] = await Promise.all([
    api('/bluetooth'),
    api('/audio').catch((e) => (e.status === 401 ? Promise.reject(e) : { available: false })),
  ]);
  if (seen !== changes) return;
  bt.state = state;
  bt.audio = audio;
  renderBluetooth();
}

async function btAction(action, mac, name) {
  if (action === 'forget' && !(await confirmBox(tt('forget_q', { name }), tt('forget_text'), tt('forget'), true))) return;
  const key = `${mac || ''}:${action}`;
  bt.busy.add(key);
  renderBluetooth();
  try {
    const res = await api('/bluetooth', mac ? { action, mac } : { action });
    bt.state = res.state;
    if (!res.ok) toast(res.message || tt('failed'), 'error');
    else if (action === 'connect') toast(tt('connected_to', { name }));
  } catch (e) {
    if (e.status !== 401) toast(e.message, 'error');
  } finally {
    bt.busy.delete(key);
    renderBluetooth();
    soon(action === 'connect' ? 300 : 800);    // sinks appear a moment after a connect
  }
}

async function setSink(sink) {
  try {
    const res = await api('/audio', { sink: sink.name });
    bt.audio = res.state;
    renderBluetooth();
    toast(tt('sound_set', { name: sink.description || sink.name }));
  } catch (e) {
    if (e.status !== 401) toast(e.message, 'error');
  }
}

// ---------------------------------------------------------------- Desktop

const disp = { state: null, pending: null };
const BACKENDS = [
  { id: 'kasmvnc', title: () => tt('kasm_title'), text: () => tt('kasm_text'), icon: 'film' },
  { id: 'hwaccel', title: () => tt('hw_title'), text: () => tt('hw_text'), icon: 'bolt' },
];

function stateWord(st) {
  if (st === 'active') return tt('running');
  if (st === 'failed') return tt('failed_state');
  if (st === 'inactive') return tt('stopped');
  return st || '?';
}

function renderDisplay() {
  const d = disp.state;
  if (!d) return;
  const options = h('div', { class: 'options' }, BACKENDS.map((o) => {
    const active = d.active === o.id;
    const missing = o.id === 'hwaccel' && !d.installed;
    let action;
    if (active) action = h('span', { class: 'state ok' }, tt('active'));
    else if (missing) action = h('span', { class: 'note' }, tt('hw_missing'));
    else {
      action = h('button', {
        class: 'btn primary', type: 'button', disabled: !!disp.pending || d.switching,
        onclick: () => switchDisplay(o),
      }, disp.pending === o.id || (d.switching && !disp.pending) ? [spin(), tt('switching')] : tt('switch'));
    }
    return h('div', { class: `option${active ? ' active' : ''}${missing ? ' unavailable' : ''}` },
      icon(o.icon), h('h3', {}, o.title()), h('p', {}, o.text()), action);
  }));
  const s = d.services || {};
  const rows = [['KasmVNC', s.kasmvnc]];
  if (d.installed) rows.push(['x11vnc', s.x11vnc], ['noVNC', s.websockify]);
  rows.push([tt('gateway'), s.gateway]);
  const chips = h('div', { class: 'chips' }, rows.map(([n, st]) =>
    h('span', { class: `chip ${st === 'active' ? 'ok' : st === 'failed' ? 'bad' : ''}` }, `${n}: ${stateWord(st)}`)));
  panels.display.replaceChildren(h('section', { class: 'card' },
    h('div', { class: 'card-head' }, icon('monitor'), h('h2', {}, tt('display_title'))),
    h('p', { class: 'lead' }, tt('display_lead')),
    options, chips));
}

async function loadDisplay() {
  const seen = changes;
  const state = await api('/display');
  if (seen !== changes) return;
  disp.state = state;
  renderDisplay();
}

async function switchDisplay(o) {
  if (!(await confirmBox(tt('switch_q', { name: o.title() }), tt('switch_text'), tt('switch')))) return;
  disp.pending = o.id;
  renderDisplay();
  try {
    const res = await api('/display', { backend: o.id });
    disp.state = res.state;
    if (res.ok) toast(tt('switched', { name: o.title() }));
    else toast(res.message || tt('failed'), 'error');
  } catch (e) {
    if (e.status === 0 || e.status >= 502) {
      // nginx reloads during a switch; a dropped answer usually still means it worked
      await sleep(3000);
      try {
        disp.state = await api('/display');
        if (disp.state.active === o.id) toast(tt('switched', { name: o.title() }));
        else toast(e.message, 'error');
      } catch (_) { toast(e.message, 'error'); }
    } else if (e.status !== 401) {
      toast(e.message, 'error');
    }
  } finally {
    disp.pending = null;
    renderDisplay();
  }
}

// ---------------------------------------------------------------- CarPlay & HDMI

const media = { state: null, drafts: {}, busy: {} };
const MODULES = { hdmi: '16-hdmi-stream', carplay: '17-carplay-bridge' };

function setBadge(el, badge) {
  el.className = `state ${badge?.level || ''}`;
  el.textContent = pick(badge, 'text');
}

function fieldControl(f, current, setValue) {
  if (f.type === 'text') {
    const input = h('input', { type: 'text', maxlength: f.maxlength || 64, autocomplete: 'off', spellcheck: 'false' });
    input.value = current;
    input.addEventListener('input', () => setValue(input.value.trim()));
    return input;
  }
  if (f.options.length <= 6) {
    const seg = h('div', { class: 'seg', role: 'group' });
    const mark = (v) => { for (const b of seg.children) b.setAttribute('aria-pressed', String(b.dataset.v === v)); };
    for (const o of f.options) {
      seg.append(h('button', { type: 'button', dataset: { v: o.value }, onclick: () => { setValue(o.value); mark(o.value); } },
        pick(o, 'label')));
    }
    mark(current);
    return seg;
  }
  const sel = h('select', {}, f.options.map((o) => h('option', { value: o.value }, pick(o, 'label'))));
  sel.value = current;
  sel.addEventListener('change', () => setValue(sel.value));
  return sel;
}

function mediaCard(svc) {
  const badge = h('span', { class: 'state' });
  setBadge(badge, svc.badge);
  const card = h('section', { class: 'card', dataset: { svc: svc.id } },
    h('div', { class: 'card-head' }, icon(svc.id === 'hdmi' ? 'hdmi' : 'carplay'), h('h2', {}, pick(svc, 'title')),
      h('span', { class: 'grow' }), svc.installed ? badge : null));
  card._badge = badge;
  if (!svc.installed) {
    card.append(h('p', { class: 'note' }, tt('not_installed', { module: MODULES[svc.id] })));
    return card;
  }
  const draft = media.drafts[svc.id] || (media.drafts[svc.id] = {});
  const busy = media.busy[svc.id];
  const save = h('button', { class: 'btn primary', type: 'button', onclick: () => saveMedia(svc) },
    busy === 'save' ? [spin(), tt('restarting')] : tt('save_restart'));
  const restart = h('button', { class: 'btn', type: 'button', onclick: () => restartMedia(svc) },
    busy === 'restart' ? [spin(), tt('restarting')] : [h('span', { html: ICON.restart, style: 'display:contents' }), tt('restart')]);
  const sync = () => {
    save.disabled = !!busy || !Object.keys(draft).length;
    restart.disabled = !!busy;
  };
  for (const f of svc.fields) {
    const value = f.key in draft ? draft[f.key] : f.value;
    const control = fieldControl(f, value, (v) => {
      if (v === f.value) delete draft[f.key];
      else draft[f.key] = v;
      sync();
    });
    card.append(h('div', { class: 'field' }, h('label', {}, pick(f, 'label')), control,
      f.hint ? h('div', { class: 'hint' }, pick(f, 'hint')) : null));
  }
  card.append(h('div', { class: 'card-foot' }, h('span', { class: 'note' }, tt(`note_${svc.id}`)), save, restart));
  sync();
  return card;
}

function renderMedia() {
  if (!media.state) return;
  const existing = new Map([...panels.media.querySelectorAll('[data-svc]')].map((el) => [el.dataset.svc, el]));
  panels.media.replaceChildren(...media.state.services.map((svc) => {
    const old = existing.get(svc.id);
    const editing = Object.keys(media.drafts[svc.id] || {}).length || old?.contains(document.activeElement);
    if (old && editing && !media.busy[svc.id] && old._badge) {
      setBadge(old._badge, svc.badge);           // keep unsaved edits; refresh only the status
      return old;
    }
    return mediaCard(svc);
  }));
}

async function loadMedia() {
  const seen = changes;
  const state = await api('/media');
  if (seen !== changes) return;
  media.state = state;
  renderMedia();
}

async function saveMedia(svc) {
  const values = { ...(media.drafts[svc.id] || {}) };
  if (!Object.keys(values).length) return;
  media.busy[svc.id] = 'save';
  renderMedia();
  try {
    const res = await api('/media', { service: svc.id, values });
    media.drafts[svc.id] = {};
    media.state = res.state;
    if (res.ok) {
      let msg = tt('saved', { name: pick(svc, 'title') });
      if (res.config_env && !['updated', 'unchanged'].includes(res.config_env)) msg += ` ${tt('saved_nocfg', { why: res.config_env })}`;
      toast(msg);
    } else {
      toast(res.message || tt('failed'), 'error');
    }
  } catch (e) {
    if (e.status !== 401) toast(e.message, 'error');      // drafts stay, so the value can be fixed
  } finally {
    delete media.busy[svc.id];
    renderMedia();
  }
}

async function restartMedia(svc) {
  media.busy[svc.id] = 'restart';
  renderMedia();
  try {
    const res = await api('/media', { service: svc.id, action: 'restart' });
    media.state = res.state;
    toast(res.ok ? tt('restarted', { name: pick(svc, 'title') }) : (res.message || tt('failed')), res.ok ? 'ok' : 'error');
  } catch (e) {
    if (e.status !== 401) toast(e.message, 'error');
  } finally {
    delete media.busy[svc.id];
    renderMedia();
  }
}

// ---------------------------------------------------------------- System

const sys = { state: null };

function kv(label, value, cls = '') {
  return h('div', { class: 'kv-item' }, h('div', { class: 'k' }, label), h('div', { class: `v ${cls}` }, value));
}

function renderSystem() {
  const s = sys.state;
  if (!s) return;
  const thr = s.throttled;
  let power = tt('power_unknown');
  let powerCls = '';
  if (thr) {
    if (thr.undervoltage_now) { power = tt('power_low_now'); powerCls = 'bad-text'; }
    else if (thr.undervoltage_seen) { power = tt('power_low_seen'); powerCls = 'warn-text'; }
    else power = tt('power_ok');
    if (thr.throttled_now || thr.capped_now) power += ` · ${tt('throttled_now')}`;
  }
  const temp = s.temperature;
  const net = s.network || {};
  const mem = s.memory?.total ? `${fmtBytes(s.memory.total - (s.memory.available || 0))} / ${fmtBytes(s.memory.total)}` : '—';
  let hotspot = net.ssid || '—';
  if (net.ssid && net.clients != null) hotspot += ` · ${tt('devices_n', { n: net.clients })}`;
  const info = h('section', { class: 'card' },
    h('div', { class: 'card-head' }, icon('chip'), h('h2', {}, tt('sys_title'))),
    h('div', { class: 'kv' },
      kv(tt('version'), s.version || '—'),
      kv(tt('hostname'), s.hostname || '—'),
      kv(tt('uptime'), fmtUptime(s.uptime)),
      kv(tt('temp'), temp != null ? `${Math.round(temp)} °C` : '—', temp >= 80 ? 'bad-text' : temp >= 70 ? 'warn-text' : ''),
      kv(tt('power'), power, powerCls),
      kv(tt('memory'), mem),
      kv(tt('storage'), s.disk ? tt('free', { n: fmtBytes(s.disk.free) }) : '—'),
      kv(tt('hotspot'), hotspot),
      kv(tt('internet'), net.upstream || '—'),
      kv(tt('addresses'), (net.addresses || []).map((a) => `${a.iface} ${a.ip}`).join(' · ') || '—')));
  const actions = h('div', { class: 'actions' },
    h('button', { class: 'btn', type: 'button', onclick: () => powerAction('reboot') },
      h('span', { html: ICON.restart, style: 'display:contents' }), tt('reboot')),
    h('button', { class: 'btn danger', type: 'button', onclick: () => powerAction('poweroff') },
      h('span', { html: ICON.power, style: 'display:contents' }), tt('poweroff')),
    session.auth !== 'off'
      ? h('button', { class: 'btn', type: 'button', onclick: logout }, h('span', { html: ICON.lock, style: 'display:contents' }), tt('lock'))
      : null,
    s.repo ? h('a', { class: 'btn', href: s.repo, target: '_blank', rel: 'noopener' }, tt('project')) : null);
  panels.system.replaceChildren(info, h('section', { class: 'card' },
    h('div', { class: 'card-head' }, icon('power'), h('h2', {}, tt('actions_title'))), actions));
}

async function loadSystem() {
  sys.state = await api('/system');
  renderSystem();
}

async function powerAction(action) {
  const reboot = action === 'reboot';
  if (!(await confirmBox(tt(reboot ? 'reboot_q' : 'poweroff_q'), tt(reboot ? 'reboot_text' : 'poweroff_text'),
    tt(reboot ? 'reboot' : 'poweroff'), true))) return;
  try {
    await api('/system', { action });
  } catch (e) {
    if (e.status !== 401) toast(e.message, 'error');
    return;
  }
  running = false;
  clearTimeout(timer);
  curtain(tt(reboot ? 'rebooting' : 'powering_off'), reboot);
  if (!reboot) return;
  await sleep(20000);                       // the Pi (and its hotspot) are going down
  for (;;) {
    try {
      const r = await fetch('/mx/svc/settings/healthz', { cache: 'no-store' });
      if (r.ok) { location.reload(); return; }
    } catch (_) { /* still booting */ }
    await sleep(3000);
  }
}

// ---------------------------------------------------------------- login

const loginEl = document.getElementById('login');
const passwordEl = document.getElementById('password');
const loginError = document.getElementById('login-error');
document.getElementById('login-ic').innerHTML = ICON.lock;

function lock() {
  running = false;
  clearTimeout(timer);
  loginEl.hidden = false;
  passwordEl.value = '';
  setTimeout(() => passwordEl.focus(), 50);
}

document.getElementById('login-form').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  const submit = document.getElementById('login-submit');
  submit.disabled = true;
  loginError.hidden = true;
  try {
    await api('/login', { password: passwordEl.value });
    loginEl.hidden = true;
    passwordEl.value = '';
    start();
  } catch (e) {
    loginError.textContent = e.message;
    loginError.hidden = false;
    passwordEl.select();
  } finally {
    submit.disabled = false;
  }
});

async function logout() {
  try { await api('/logout', {}); } catch (_) { /* cookie is gone either way */ }
  lock();
}

// ---------------------------------------------------------------- boot

const SECTIONS = {
  bluetooth: {
    load: loadBluetooth,
    every: () => (bt.state && (bt.state.scanning || bt.state.visible_left > 0 || bt.state.busy) ? 1500 : 5000),
    fail: (e) => panelError('bluetooth', e),
  },
  display: { load: loadDisplay, every: () => (disp.state?.switching ? 2000 : 8000), fail: (e) => panelError('display', e) },
  media: { load: loadMedia, every: () => 6000, fail: (e) => panelError('media', e) },
  system: { load: loadSystem, every: () => 10000, fail: (e) => panelError('system', e) },
};

function start() {
  running = true;
  show(location.hash.slice(1) || current || 'bluetooth');
}

function tickClock() {
  document.getElementById('clock').textContent =
    new Date().toLocaleTimeString(lang === 'tr' ? 'tr-TR' : undefined, { hour: '2-digit', minute: '2-digit' });
}

async function boot() {
  document.documentElement.lang = lang;
  document.title = `${tt('title')} · maziX TeslaPI`;
  for (const el of document.querySelectorAll('[data-t]')) el.textContent = tt(el.dataset.t);
  tickClock();
  setInterval(tickClock, 10_000);
  current = location.hash.slice(1) || 'bluetooth';
  show(current);
  window.addEventListener('hashchange', () => show(location.hash.slice(1)));
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
  for (;;) {
    try {
      session = await api('/session');
      break;
    } catch (e) {
      panelError(current, e);
      await sleep(4000);
    }
  }
  if (session.authenticated) start();
  else lock();
}

boot();

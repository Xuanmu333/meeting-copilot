/* Meeting Copilot — front-end (vanilla JS, no framework) */
'use strict';

// =====================================================================
// Utilities
// =====================================================================
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const pad2 = (n) => String(n).padStart(2, '0');

function hms(sec) {
  sec = Math.max(0, Math.floor(sec || 0));
  return [Math.floor(sec / 3600), Math.floor((sec % 3600) / 60), sec % 60].map(pad2).join(':');
}
function ms(sec) {
  sec = Math.max(0, Math.floor(sec || 0));
  return pad2(Math.floor(sec / 60)) + ':' + pad2(sec % 60);
}
function fmtDur(sec) {
  sec = Math.max(0, Math.round(sec || 0));
  if (sec < 60) return sec + ' sec';
  const h = Math.floor(sec / 3600), m = Math.round((sec % 3600) / 60);
  return h ? `${h}h ${pad2(m)}m` : `${m} min`;
}
function clockOf(sec, base) {
  const d = new Date(base + (sec || 0) * 1000);
  return d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', second: '2-digit' });
}
function parseTs(s) {
  if (!s) return null;
  const d = new Date(String(s).replace(' ', 'T'));
  return isNaN(d) ? null : d;
}
function fmtDate(s, opts) {
  const d = s instanceof Date ? s : parseTs(s);
  if (!d) return s || '—';
  return d.toLocaleDateString('en-US', Object.assign({ month: 'short', day: 'numeric', year: 'numeric' }, opts || {}));
}
function fmtTime(s) {
  const d = s instanceof Date ? s : parseTs(s);
  return d ? d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' }) : '';
}
function fmtDateTime(s) {
  const d = parseTs(s);
  return d ? `${fmtDate(d)} · ${fmtTime(d)}` : (s || '—');
}
function dayGroup(s) {
  const d = parseTs(s);
  if (!d) return 'Earlier';
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const that = new Date(d); that.setHours(0, 0, 0, 0);
  const diff = Math.round((today - that) / 86400000);
  if (diff <= 0) return 'Today';
  if (diff === 1) return 'Yesterday';
  if (diff < 7) return 'Previous 7 days';
  if (diff < 31) return 'Previous 30 days';
  return d.toLocaleDateString('en-US', { month: 'long', year: 'numeric' });
}
function formatBytes(n) {
  if (!n) return '0 B';
  if (n < 1024) return n + ' B';
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
  return (n / (1024 * 1024)).toFixed(1) + ' MB';
}
function debounce(fn, wait) {
  let t;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), wait); };
}

function toast(msg, isErr) {
  const el = document.createElement('div');
  el.className = 'toast' + (isErr ? ' err' : '');
  el.textContent = msg;
  $('#toast').appendChild(el);
  setTimeout(() => el.remove(), isErr ? 5200 : 2800);
}

async function api(path, body) {
  const opt = body === undefined
    ? { method: 'GET' }
    : body instanceof File
      ? { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body }
      : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  const r = await fetch(path, opt);
  let data = {};
  try { data = await r.json(); } catch (e) { /* not JSON */ }
  if (!r.ok || data.ok === false) throw new Error(data.error || `Request failed (${r.status})`);
  return data;
}

async function copyText(text) {
  try { await navigator.clipboard.writeText(text); }
  catch (e) {
    const ta = document.createElement('textarea');
    ta.value = text; document.body.appendChild(ta); ta.select();
    document.execCommand('copy'); ta.remove();
  }
}

function readFileAsBase64(file) {
  return new Promise((resolve, reject) => {
    const fr = new FileReader();
    fr.onload = () => {
      const res = String(fr.result || '');
      const idx = res.indexOf(',');
      resolve(idx >= 0 ? res.slice(idx + 1) : res);
    };
    fr.onerror = () => reject(new Error('Could not read the file'));
    fr.readAsDataURL(file);
  });
}

// =====================================================================
// Display mappings (stored data may be Chinese — show English labels)
// =====================================================================
const STATUS_CANON = { 'Not started': '未开始', 'In progress': '进行中', 'Done': '已完成' };
const STATUS_LABEL = { '未开始': 'Not started', '进行中': 'In progress', '已完成': 'Done' };
const statusCanon = (s) => STATUS_CANON[s] || (STATUS_LABEL[s] ? s : '未开始');
const statusLabel = (s) => STATUS_LABEL[s] || s || 'Not started';
const statusTone = (s) => ({ '已完成': 'ok', 'Done': 'ok', '未开始': '', 'Not started': '' }[s] ?? 'accent');
const TAG_LABEL = { '会议': 'Meeting', '导入': 'Imported' };
const KIND_LABEL = { '资料': 'Document', '邮件': 'Email', 'Teams 聊天': 'Teams chat' };
const SOURCE_LABEL = { '本机录音': 'Local recording', '本地导入': 'Imported' };
const SPEAKER_LABEL = { '资料原文': 'Source text' };
const ENGINE_LABEL = {
  'qwen3-asr-1.7b': 'Qwen3-ASR 1.7B', 'qwen3-asr-0.6b': 'Qwen3-ASR 0.6B', sensevoice: 'SenseVoice', whisper: 'Whisper', paraformer: 'Paraformer',
};
const WIKI_KIND_LABEL = { question: 'Questioning methods', case: 'Problems & solutions', person: "People's approaches" };
function langLabel(code) {
  if (code === 'zh') return 'Chinese (Mandarin)';
  if (code === 'en') return 'English';
  return 'Auto-detect';
}
const tagLabel = (t) => TAG_LABEL[t] || t;
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
function speakerLabel(s) {
  const n = String(s ?? '');
  if (SPEAKER_LABEL[n]) return SPEAKER_LABEL[n];
  if (n.endsWith('?')) return 'Unconfirmed speaker';
  if (n === '我') return 'Me';
  if (n === '主持人') return 'Host';
  const m = n.match(/^远端\s*(.*)$/);
  return m ? ('Speaker ' + m[1]).trim() : n;
}
// Older recordings were saved with Chinese default titles (e.g. "会议 12-11 07:14").
function displayTitle(t) {
  const n = String(t ?? '');
  const m = n.match(/^(会议|导入音频)\s+(\d{1,2})-(\d{1,2})\s+(\d{1,2}:\d{2})$/);
  if (!m) return n;
  return `${m[1] === '会议' ? 'Meeting' : 'Imported audio'} ${MONTHS[Number(m[2]) - 1] || m[2]} ${Number(m[3])}, ${m[4]}`;
}

// =====================================================================
// Icons (Lucide-style strokes)
// =====================================================================
const svg = (d) => `<svg viewBox="0 0 24 24">${d}</svg>`;
const ICON = {
  doc: svg('<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13h6M9 17h4"/>'),
  cal: svg('<rect x="3" y="4" width="18" height="17" rx="2"/><path d="M3 9h18M8 2v4M16 2v4"/>'),
  clock: svg('<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>'),
  users: svg('<circle cx="9" cy="8" r="3.2"/><path d="M3 20a6 6 0 0 1 12 0"/><circle cx="17.5" cy="9" r="2.4"/><path d="M16 14.2A5 5 0 0 1 21 19"/>'),
  user: svg('<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>'),
  lang: svg('<path d="M4 5h9M8.5 3v2M6 9c1.5 3 4 5 7 6M11 9c-1.5 3-4 5-7 6M13 21l4-9 4 9M14.5 18h5"/>'),
  spark: svg('<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/><path d="M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z"/>'),
  list: svg('<path d="M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01"/>'),
  check: svg('<path d="M20 6 9 17l-5-5"/>'),
  checkCircle: svg('<circle cx="12" cy="12" r="9"/><path d="m8.5 12 2.5 2.5 4.5-5"/>'),
  warn: svg('<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/>'),
  chev: svg('<path d="m9 6 6 6-6 6"/>'),
  chevDown: svg('<path d="m6 9 6 6 6-6"/>'),
  edit: svg('<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>'),
  refresh: svg('<path d="M21 12a9 9 0 1 1-2.6-6.4L21 8"/><path d="M21 3v5h-5"/>'),
  copy: svg('<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>'),
  down: svg('<path d="M12 3v12M7 10l5 5 5-5"/><path d="M5 21h14"/>'),
  upload: svg('<path d="M12 15V3M7 8l5-5 5 5"/><path d="M20 15v4a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-4"/>'),
  mail: svg('<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/>'),
  ppt: svg('<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>'),
  task: svg('<path d="M9 11l3 3 8-8"/><path d="M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9"/>'),
  chat: svg('<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1.1-4.6A8 8 0 1 1 21 12z"/>'),
  mic: svg('<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>'),
  micOff: svg('<path d="M2 2l20 20"/><path d="M9 9v2a3 3 0 0 0 5.1 2.1M15 9.3V6a3 3 0 0 0-5.9-.7"/><path d="M19 11a7 7 0 0 1-1.2 3.9M5 11a7 7 0 0 0 10.6 6M12 18v3"/>'),
  play: svg('<path d="M7 4v16l13-8z"/>'),
  pause: svg('<path d="M9 6v12M15 6v12"/>'),
  trash: svg('<path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6M10 11v6M14 11v6"/>'),
  info: svg('<circle cx="12" cy="12" r="9"/><path d="M12 16v-4M12 8h.01"/>'),
  shield: svg('<path d="M12 3 4 6v6c0 5 3.4 8.4 8 9 4.6-.6 8-4 8-9V6z"/>'),
  gear: svg('<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06A1.65 1.65 0 0 0 4.68 15a1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 4.68a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>'),
  cc: svg('<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 13h3M7 16h6M14 13h3"/>'),
  folder: svg('<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>'),
  more: svg('<circle cx="5" cy="12" r="1.2"/><circle cx="12" cy="12" r="1.2"/><circle cx="19" cy="12" r="1.2"/>'),
  plus: svg('<path d="M12 5v14M5 12h14"/>'),
  search: svg('<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>'),
  home: svg('<path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>'),
  book: svg('<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20V3H6.5A2.5 2.5 0 0 0 4 5.5z"/><path d="M4 19.5A2.5 2.5 0 0 0 6.5 22H20v-5"/>'),
  wave: svg('<path d="M3 12h2M7 8v8M11 5v14M15 8v8M19 11v2M21 12h0"/>'),
  sound: svg('<path d="M11 5 6 9H2v6h4l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M19 5a10 10 0 0 1 0 14"/>'),
  cpu: svg('<rect x="5" y="5" width="14" height="14" rx="2"/><rect x="9" y="9" width="6" height="6"/><path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/>'),
  flag: svg('<path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z"/>'),
  sliders: svg('<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>'),
  x: svg('<path d="M18 6 6 18M6 6l12 12"/>'),
  paperclip: svg('<path d="m21 11-8.6 8.6a5 5 0 0 1-7-7L14 4a3.5 3.5 0 0 1 5 5l-8.6 8.6a2 2 0 0 1-2.8-2.8L15.5 7"/>'),
  send: svg('<path d="M22 2 11 13"/><path d="M22 2 15 22l-4-9-9-4z"/>'),
  bolt: svg('<path d="M13 2 3 14h9l-1 8 10-12h-9z"/>'),
  hash: svg('<path d="M4 9h16M4 15h16M10 3 8 21M16 3l-2 18"/>'),
  archive: svg('<rect x="2" y="3" width="20" height="5" rx="1"/><path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8M10 12h4"/>'),
};

const AV_COLORS = ['#5b57e6', '#e5484d', '#0d9488', '#d97706', '#2563eb', '#c026d3', '#16a34a', '#0891b2'];
function avatarColor(name) {
  let h = 0;
  for (const ch of String(name || '')) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return AV_COLORS[h % AV_COLORS.length];
}
function initials(name) {
  const n = String(name || '').trim();
  if (!n || n === '—') return '—';
  const parts = n.replace(/_/g, ' ').split(/\s+/).filter(Boolean);
  if (parts.length >= 2 && parts.slice(0, 2).every((p) => /^[A-Za-z?]/.test(p))) {
    return (parts[0][0] + parts[1][0]).toUpperCase();
  }
  return /^[A-Za-z]/.test(n) ? n.slice(0, 2).toUpperCase() : n.slice(0, 1);
}
function avatar(name, color, cls = '') {
  return `<span class="avatar ${cls}" style="--av:${esc(color || avatarColor(name))}">${esc(initials(speakerLabel(name)))}</span>`;
}
function avatarStack(speakers, max = 4) {
  const list = speakers || [];
  return `<span class="avatar-stack">${list.slice(0, max).map((s) => avatar(s.name, s.color, 'sm')).join('')}${
    list.length > max ? `<span class="more">+${list.length - max}</span>` : ''}</span>`;
}
function emptyState(icon, title, text, actionHtml = '') {
  return `<div class="empty"><div class="empty-ico">${ICON[icon] || ICON.info}</div><b>${esc(title)}</b>${
    text ? `<p>${esc(text)}</p>` : ''}${actionHtml}</div>`;
}

// =====================================================================
// State
// =====================================================================
const S = {
  view: 'live',
  platform: 'win32',
  models: null,
  llm: { enabled: false, model: '' },
  realtimeBackend: '',
  asr: { backend: 'sensevoice', language: 'auto' },
  ui: { font_size: 15, auto_summary: true },
  devices: { loopbacks: [], mics: [], default_sys: null, default_mic: null },
  live: null,
  utts: [],
  since: 0,
  base: Date.now(),
  onlyMarked: false,
  liveSearch: '',
  _uttRenderKey: '',
  sessions: [],
  trashCount: 0,
  histQuery: '',
  histSort: 'recent',
  notesId: null,
  notesDetail: null,
  notesTab: 'summary',
  notesSearch: '',
  wikiJump: null,
  settings: null,
  settingsDraft: {},
  setTab: 'ai',
  kbTab: 'ask',
  kbHits: [],
  kbHistory: [],
  wikiStatus: null,
  wikiActivity: null,
  pollTimer: null,
  probeTimer: null,
  settingsProbeTimer: null,
  settingsProbeId: null,
  processing: new Set(),
  busy: false,
};

function stopSettingsProbe() {
  if (S.settingsProbeTimer) { clearInterval(S.settingsProbeTimer); S.settingsProbeTimer = null; }
  if (S.settingsProbeId) {
    api('/api/devices/probe/stop', { id: S.settingsProbeId }).catch(() => {});
    S.settingsProbeId = null;
  }
}

// =====================================================================
// Navigation, breadcrumbs, chrome
// =====================================================================
const VIEWS = ['live', 'notes', 'history', 'kb', 'settings'];

function showView(v, skipHash) {
  if (!VIEWS.includes(v)) v = 'live';
  if (S.view === 'settings' && v !== 'settings') stopSettingsProbe();
  S.view = v;
  closeMenu();
  $('#content').scrollTop = 0;
  const section = v === 'notes' ? 'history' : v;
  $$('.nav-item[data-view]').forEach((n) => {
    const on = n.dataset.view === section;
    n.classList.toggle('active', on);
    if (on) n.setAttribute('aria-current', 'page'); else n.removeAttribute('aria-current');
  });
  $$('.view').forEach((s) => s.classList.toggle('hidden', s.id !== 'view-' + v));
  const hash = v === 'notes' && S.notesId ? 'notes:' + S.notesId : v;
  if (!skipHash && location.hash.slice(1) !== hash) history.replaceState(null, '', '#' + hash);
  clearTimeout(S.wikiTimer);
  if (v === 'notes') loadNotes();
  if (v === 'history') loadHistory();
  if (v === 'settings') loadSettings();
  if (v === 'kb') {
    const ks = $('#kbSearch');
    if (ks && ks.hasAttribute('readonly')) ks.value = '';
    const kq = $('#kbQuestion');
    if (kq && kq.hasAttribute('readonly')) kq.value = '';
    $('#wikiSources').open = false;
    delete $('#wikiSourceList').dataset.loaded;
    loadWiki();
    renderChatWelcome();
  }
  if (v === 'live') { startProbe(); renderHome(); } else stopProbe();
  renderChrome();
  renderRecent();
}

function openMeeting(id, opts = {}) {
  S.notesId = id;
  S.notesTab = opts.tab || 'summary';
  S.notesSearch = '';
  if (opts.jump) S.wikiJump = opts.jump;
  if (S.view === 'notes') { history.replaceState(null, '', '#notes:' + id); loadNotes(); renderRecent(); } else showView('notes');
}

function renderChrome() {
  const crumbs = [];
  const st = S.live;
  if (S.view === 'live') {
    crumbs.push(['Home', '#live']);
    if (st && st.recording) crumbs.push(['Live meeting']);
    else if (st && (st.post.running || st.post.done)) crumbs.push(['Processing']);
  } else if (S.view === 'history') crumbs.push(['Meetings']);
  else if (S.view === 'notes') {
    crumbs.push(['Meetings', '#history']);
    crumbs.push([S.notesDetail && S.notesDetail.id === S.notesId ? displayTitle(S.notesDetail.title) : 'Meeting']);
  } else if (S.view === 'kb') crumbs.push(['Knowledge']);
  else if (S.view === 'settings') crumbs.push(['Settings']);
  $('#crumbs').innerHTML = crumbs.map(([label, href], i) => {
    const last = i === crumbs.length - 1;
    return (i ? '<span class="sep">/</span>' : '') +
      (last || !href ? `<span class="${last ? 'cur' : ''}">${esc(label)}</span>` : `<a href="${href}">${esc(label)}</a>`);
  }).join('');

  const recording = !!(st && st.recording);
  $('#navLiveDot').classList.toggle('hidden', !recording);
  const ind = $('#recIndicator');
  ind.classList.toggle('hidden', !recording || S.view === 'live');
  if (recording) $('#recIndicatorText').textContent = (st.paused ? 'Paused · ' : 'Recording · ') + hms(st.elapsed);
  $('#topStatus').textContent = S.view === 'live' && !st ? (S.llm.enabled ? '' : '') : '';
}

function renderRecent() {
  const box = $('#recentList');
  const list = (S.sessions || []).slice(0, 7);
  box.innerHTML = list.map((s) => `
    <button class="recent-item ${S.view === 'notes' && s.id === S.notesId ? 'active' : ''}" data-id="${esc(s.id)}" type="button" title="${esc(displayTitle(s.title))}">
      <span class="ri-dot ${s.has_summary ? 'ok' : ''}"></span><span>${esc(displayTitle(s.title))}</span>
    </button>`).join('') || '<div class="recent-empty">No meetings yet</div>';
  $$('.recent-item', box).forEach((b) => (b.onclick = () => openMeeting(b.dataset.id)));
  $('#navMeetingCount').textContent = S.sessions.length || '';
}

function renderSystemCard() {
  const models = S.models;
  const engineOk = models ? models.ready : false;
  const engineName = ENGINE_LABEL[S.realtimeBackend] || ENGINE_LABEL[S.asr.backend] || 'Local engine';
  $('#sysEngineDot').className = 'sdot ' + (models ? (engineOk ? 'ok' : 'warn') : '');
  $('#sysEngine').textContent = models ? (engineOk ? 'Speech models ready' : 'Speech models missing') : 'Checking speech engine…';
  $('#sysAiDot').className = 'sdot ' + (S.llm.enabled ? 'ok' : 'warn');
  $('#sysAi').textContent = S.llm.enabled ? 'AI model configured' : 'AI model not configured';
  $('#engineBadge').textContent = engineName;
}

function wikiBusy(activity) {
  return ['queued', 'indexing', 'learning', 'writing', 'retry'].includes(activity?.state);
}

function syncWikiActivity(activity) {
  const previous = S.wikiActivity;
  if (['state', 'mode', 'session_id', 'title'].every(k => previous?.[k] === activity?.[k])) return;
  S.wikiActivity = activity;
  const box = $('#wikiActivity');
  const { state, mode, title, session_id } = activity || {};
  const learn = mode === 'learn';
  const label = {
    queued: learn ? 'Knowledge update queued' : 'Indexing queued',
    indexing: 'Indexing locally…', learning: 'AI knowledge update…',
    writing: 'Saving to Knowledge…', retry: 'Update failed · retrying',
    unconfigured: 'AI setup needed for summaries',
    done: learn ? 'Knowledge updated' : 'Local index updated',
  }[state];
  box.classList.toggle('hidden', !label);
  if (!label) { box.textContent = ''; box.title = ''; return; }
  const source = displayTitle(title || session_id);
  const details = learn ? 'Questioning methods, problem-solving approaches and people’s reasoning' : 'Local indexing';
  box.title = [source, details].filter(Boolean).join(' · ');
  const tone = state === 'done' ? 'complete' : state === 'retry' ? 'retry' : '';
  const counts = activity.counts;
  const summary = counts ? `Questions ${counts.question} · Solutions ${counts.case} · People ${counts.person}`
    : 'Questions · Solutions · People';
  box.innerHTML = `<b class="${tone}">${label}</b><span>${esc(source)}</span>` +
    (learn ? `<small>${esc(summary)}</small>` : '');
  if (state === 'done' && wikiBusy(previous)) toast([label, source].filter(Boolean).join(' · '));
}

// =====================================================================
// Home (idle dashboard)
// =====================================================================
function greeting() {
  const h = new Date().getHours();
  return h < 5 ? 'Working late' : h < 12 ? 'Good morning' : h < 18 ? 'Good afternoon' : 'Good evening';
}

function renderModelBanner() {
  const el = $('#modelBanner');
  if (!S.models || S.models.ready) { el.classList.add('hidden'); el.innerHTML = ''; return; }
  const missing = (S.models.missing || []).join(', ') || 'speech or speaker models';
  el.classList.remove('hidden');
  el.innerHTML = `${ICON.warn}<div><b>Local speech models are not installed.</b> Missing: ${esc(missing)}. You can still record, but live and post-meeting transcription need <code>python setup_models.py</code>.</div>`;
}

function renderHome() {
  $('#homeGreeting').textContent = greeting();
  $('#homeDate').textContent = new Date().toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric' });
  renderReadiness();
}

function renderReadiness() {
  const items = [];
  const mics = S.devices.mics || [], loops = S.devices.loopbacks || [];
  const micSel = $('#selMic').value;
  const micName = (mics.find((d) => d.id === micSel) || mics[0] || {}).name;
  items.push(mics.length
    ? ['ok', 'Microphone', micName || 'Detected']
    : ['warn', 'Microphone', 'No microphone detected. Connect a headset and refresh.']);
  items.push(loops.length
    ? ['ok', 'System audio', `${loops.length} loopback device${loops.length > 1 ? 's' : ''} available`]
    : ['off', 'System audio', S.platform === 'darwin'
      ? 'Not available on macOS by default. Install BlackHole to capture remote audio.'
      : 'No loopback device found. Enable Stereo Mix to capture remote audio.']);
  const engine = ENGINE_LABEL[S.realtimeBackend] || 'Local engine';
  items.push(!S.models ? ['off', 'Speech models', 'Checking…'] : S.models.ready
    ? ['ok', 'Speech models', `${engine} and speaker models ready`]
    : ['warn', 'Speech models', `Missing ${(S.models.missing || []).length} model(s). Run python setup_models.py`]);
  items.push(S.llm.enabled
    ? ['ok', 'AI model', S.llm.model || 'Connected']
    : ['warn', 'AI model', 'Not configured. <a href="#settings">Connect a provider</a> for notes and copilot.']);
  const ready = items.filter((i) => i[0] === 'ok').length;
  const badge = $('#readyBadge');
  badge.textContent = `${ready}/${items.length} ready`;
  badge.className = 'badge ' + (ready === items.length ? 'ok' : 'warn');
  $('#readinessList').innerHTML = items.map(([tone, title, text]) => `
    <li><span class="ck-ico ${tone}">${tone === 'ok' ? ICON.check : tone === 'warn' ? '<svg viewBox="0 0 24 24"><path d="M12 7v6M12 17h.01"/></svg>' : '<svg viewBox="0 0 24 24"><path d="M6 12h12"/></svg>'}</span>
      <span class="ck-text"><b>${esc(title)}</b><span>${title === 'AI model' && tone === 'warn' ? text : esc(text)}</span></span></li>`).join('');
}

async function loadKbMini() {
  try {
    const w = await api('/api/wiki');
    S.wikiStatus = w;
    const modeLabel = { off: 'Off', local: 'Local index', learn: 'Auto-summarize' }[w.mode] || w.mode;
    $('#kbMini').innerHTML = `
      <div class="km-row"><span>Indexing</span><b>${esc(modeLabel)}</b></div>
      <div class="km-row"><span>Meetings indexed</span><b>${w.meetings || 0}</b></div>
      <div class="km-row"><span>Documents</span><b>${w.materials || 0}</b></div>
      <button class="btn secondary sm" type="button" id="kbMiniAsk">${ICON.chat} Ask your meetings</button>`;
    $('#kbMiniAsk').onclick = () => { S.kbTab = 'ask'; showView('kb'); };
  } catch (e) {
    $('#kbMini').innerHTML = '<div class="muted sm">Knowledge base unavailable.</div>';
  }
}

// ---- devices & level probes
function fillDevices() {
  const selSys = $('#selSys'), selMic = $('#selMic');
  const sysOpts = S.devices.loopbacks.map((d) => `<option value="${esc(d.id)}">${esc(d.name)}</option>`);
  sysOpts.push(`<option value="__none__">${S.devices.loopbacks.length ? 'Don’t record system audio' : 'No loopback device — microphone only'}</option>`);
  selSys.innerHTML = sysOpts.join('');
  const micOpts = S.devices.mics.map((d) => `<option value="${esc(d.id)}">${esc(d.name)}</option>`);
  micOpts.push(`<option value="__none__">${S.devices.mics.length ? 'Don’t record microphone' : 'No microphone found'}</option>`);
  selMic.innerHTML = micOpts.join('');

  if (S.devices.default_sys && S.devices.loopbacks.some((d) => d.id === S.devices.default_sys)) selSys.value = S.devices.default_sys;
  if (S.devices.default_mic && S.devices.mics.some((d) => d.id === S.devices.default_mic)) selMic.value = S.devices.default_mic;

  $('#hintSys').textContent = S.devices.loopbacks.length
    ? 'Pick a loopback device. Playing the test sound should move the level bar.'
    : S.platform === 'darwin'
      ? 'macOS has no built-in loopback. Install BlackHole to capture remote audio, or record the microphone only.'
      : 'No loopback device detected. Enable Stereo Mix in your sound settings.';
  $('#btnPlayTest').classList.toggle('hidden', !S.devices.loopbacks.length);

  const chip = $('#micChip');
  if (!S.devices.mics.length) {
    chip.textContent = 'Not detected'; chip.className = 'badge warn';
    $('#hintMic').innerHTML = 'No microphone available. Connect a headset, then <a class="link" href="#" id="btnRescan">rescan devices</a>.';
    const b = $('#btnRescan');
    if (b) b.onclick = async (e) => { e.preventDefault(); await refreshDevices(); toast('Device list refreshed'); };
  } else {
    chip.innerHTML = '<span class="bdot"></span>Connected'; chip.className = 'badge ok';
    $('#hintMic').textContent = 'Speak into your microphone — the level bar should move.';
  }
}

async function refreshDevices() {
  const d = await api('/api/devices');
  S.devices = { loopbacks: d.loopbacks, mics: d.mics, default_sys: d.default_sys, default_mic: d.default_mic };
  fillDevices();
  startProbe();
  renderReadiness();
}

function startProbe() {
  stopProbe();
  if (S.view !== 'live' || S.live) return;
  const sysId = $('#selSys').value, micId = $('#selMic').value;
  if (sysId && sysId !== '__none__') api('/api/devices/probe/start', { id: sysId }).catch(() => {});
  if (micId && micId !== '__none__' && micId !== sysId) api('/api/devices/probe/start', { id: micId }).catch(() => {});
  S.probeTimer = setInterval(pollProbe, 180);
}
function stopProbe() {
  if (S.probeTimer) { clearInterval(S.probeTimer); S.probeTimer = null; }
  api('/api/devices/probe/stop', {}).catch(() => {});
}
async function pollProbe() {
  const sysId = $('#selSys').value, micId = $('#selMic').value;
  try {
    const [a, b] = await Promise.all([
      (sysId && sysId !== '__none__') ? api('/api/devices/probe/level?id=' + encodeURIComponent(sysId)) : null,
      (micId && micId !== '__none__') ? api('/api/devices/probe/level?id=' + encodeURIComponent(micId)) : null,
    ]);
    $('#meterSys').style.width = a ? Math.round((a.level || 0) * 100) + '%' : '0%';
    $('#meterMic').style.width = b ? Math.round((b.level || 0) * 100) + '%' : '0%';
  } catch (e) { /* ignore */ }
}

function defaultTitle() {
  const n = new Date();
  return `Meeting ${n.toLocaleDateString('en-US', { month: 'short', day: 'numeric' })}, ${pad2(n.getHours())}:${pad2(n.getMinutes())}`;
}

async function startMeeting() {
  if (S.busy) return;
  const btn = $('#btnStart');
  S.busy = true; btn.disabled = true;
  $('#startMsg').textContent = 'Starting… the first run loads the speech model (about 10 s).';
  try {
    stopProbe();
    const res = await api('/api/session/start', {
      title: $('#startTitle').value.trim(), sys_id: $('#selSys').value, mic_id: $('#selMic').value,
      realtime: $('#optRealtime').checked, live_insights: $('#optInsights').checked,
      review_topic: $('#startTopic').value.trim(),
    });
    S.live = res.state;
    S.liveSearch = $('#liveSearch').value = '';
    S.onlyMarked = false;
    $('#btnFilterMarked').classList.remove('on');
    S.utts = []; S.since = 0; S._uttRenderKey = '';
    S.base = Date.now() - (S.live.elapsed || 0) * 1000;
    $('#startMsg').textContent = '';
    if (S.view !== 'live') showView('live');
    renderLive();
    startPolling();
  } catch (e) {
    toast(e.message, true);
    $('#startMsg').textContent = '';
    startProbe();
  } finally {
    S.busy = false; btn.disabled = false;
  }
}

// =====================================================================
// Live session: polling & rendering
// =====================================================================
function startPolling() {
  stopPolling();
  const tick = async () => {
    const timer = S.pollTimer;
    await pollState();
    if (timer !== S.pollTimer) return;
    S.pollTimer = setTimeout(tick, (S.live && S.live.recording) ? 700 : 2500);
  };
  S.pollTimer = setTimeout(tick, 0);
}
function stopPolling() {
  if (S.pollTimer) { clearTimeout(S.pollTimer); S.pollTimer = null; }
}

async function pollState() {
  try {
    const since = S.since, before = S.live;
    const res = await api('/api/state?since=' + since);
    if (since !== S.since || before !== S.live) return;
    syncWikiActivity(res.wiki_activity);
    if (res.processing) syncProcessing(res.processing);
    if (!res.state) {
      if (S.live) { S.live = null; S.utts = []; S.since = 0; renderLive(); }
      return;
    }
    const st = res.state;
    S.live = st;
    if (before && before.id !== st.id) {
      S.utts = []; S.since = 0; S._uttRenderKey = '';
      const full = await api('/api/state?since=0');
      if (S.live !== st) return;
      if (full.state?.id === st.id) {
        S.live = full.state;
        S.utts = full.state.utterances || [];
        S.since = S.utts.length;
      }
    } else if (st.utterances && st.utterances.length) {
      S.utts = S.utts.concat(st.utterances);
      S.since += st.utterances.length;
    }
    if (st.recording) S.base = Date.now() - (st.elapsed || 0) * 1000;
    renderLive();
  } catch (e) { /* keep UI alive on transient errors */ }
}

function renderLive() {
  const st = S.live;
  const idle = $('#live-idle'), run = $('#live-running'), done = $('#live-done');
  if (!st?.recording && references) {
    references = null;
    $('#liveReferences').replaceChildren();
  }
  if (!st) {
    idle.classList.remove('hidden'); run.classList.add('hidden'); done.classList.add('hidden');
    renderChrome();
    return;
  }
  const recording = st.recording;
  const post = st.post.running || st.post.done;
  idle.classList.toggle('hidden', recording || post);
  run.classList.toggle('hidden', !recording);
  done.classList.toggle('hidden', recording || !post);
  if (recording) renderRunning(st);
  else if (post) renderDone(st);
  renderChrome();
}

function renderRunning(st) {
  $('#liveTitle').textContent = displayTitle(st.title);
  const pill = $('#livePill');
  pill.className = 'sb-status' + (st.paused ? ' paused' : '');
  pill.querySelector('b').textContent = st.paused ? 'Paused' : 'Recording';
  $('#liveTimer').textContent = hms(st.elapsed);
  $('#liveLang').textContent = langLabel(st.language || (S.asr && S.asr.language));
  $('#barState').textContent = st.status || 'Listening…';

  const sysLv = st.tracks && st.tracks.sys ? st.tracks.sys.level : 0;
  const micLv = st.tracks && st.tracks.mic ? st.tracks.mic.level : 0;
  const lv = st.paused ? 0 : Math.max(sysLv, micLv);
  const wave = $('#liveWave');
  if (!wave.children.length) wave.innerHTML = Array.from({ length: 22 }, () => '<i></i>').join('');
  $$('#liveWave i').forEach((bar, i) => {
    const k = Math.abs(Math.sin((i + 1) * 0.9 + st.elapsed * 3));
    bar.style.height = Math.max(3, Math.round(lv * 18 * (0.45 + 0.55 * k))) + 'px';
  });

  $('#liveWarnings').innerHTML = (st.warnings || []).map((w) =>
    `<div class="warn-bar">${ICON.warn}<span>${esc(w)}</span></div>`).join('');

  renderTranscript(st);
  renderReview(st);
  renderReferences(st);

  const dev = st.tracks && (st.tracks.sys || st.tracks.mic);
  $('#barDevice').textContent = dev ? dev.name : 'No audio source';
  $('#icoPause').innerHTML = st.paused ? '<path d="M7 4v16l13-8z"/>' : '<path d="M9 6v12M15 6v12"/>';
  $('#lblPause').textContent = st.paused ? 'Resume' : 'Pause';
  const hasMic = !!(st.tracks && st.tracks.mic);
  const micBtn = $('#btnMicToggle');
  micBtn.disabled = !hasMic;
  micBtn.classList.toggle('muted', !!st.mic_muted);
  micBtn.classList.toggle('on', hasMic && !st.mic_muted);
  $('#icoMic').innerHTML = st.mic_muted
    ? '<path d="M2 2l20 20"/><path d="M9 9v2a3 3 0 0 0 5.1 2.1M15 9.3V6a3 3 0 0 0-5.9-.7"/><path d="M19 11a7 7 0 0 1-1.2 3.9M5 11a7 7 0 0 0 10.6 6M12 18v3"/>'
    : '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>';
  $('#lblMicToggle').textContent = !hasMic ? 'No mic' : st.mic_muted ? 'Muted' : 'Mic on';
}

function liveSpeakerTurns() {
  const turns = [];
  let previousSpeaker, turn;
  for (const u of S.utts) {
    if (u.speaker !== previousSpeaker) turn = null;
    previousSpeaker = u.speaker;
    if (S.onlyMarked && !u.marked) continue;
    if (!turn) { turn = { speaker: u.speaker, t: u.t, text: '', marked: false }; turns.push(turn); }
    const text = u.text.trim();
    if (/[a-z0-9,.!?]$/i.test(turn.text) && /^[a-z0-9]/i.test(text)) turn.text += ' ';
    turn.text += text;
    if (u.marked) turn.marked = true;
  }
  const q = S.liveSearch.trim().toLowerCase();
  return q ? turns.filter((u) => u.text.toLowerCase().includes(q) || String(u.speaker).toLowerCase().includes(q)) : turns;
}

function renderTranscript(st) {
  const body = $('#transcriptBody');
  const selection = window.getSelection();
  if (selection && !selection.isCollapsed && body.contains(selection.anchorNode)) return;
  const spkByLabel = {};
  (st.speakers || []).forEach((s) => { spkByLabel[s.label] = s; });
  const spkSig = (st.speakers || []).map((s) => `${s.label}:${s.name}:${s.role}:${s.color}`).join('|');
  const markSig = S.utts.filter((u) => u.marked).length;
  const key = `${st.id}|${S.utts.length}|${markSig}|${spkSig}|${S.liveSearch}|${S.onlyMarked}|${st.realtime_ready}`;
  let follow = false;
  if (key !== S._uttRenderKey) {
    S._uttRenderKey = key;
    follow = body.scrollHeight - body.scrollTop - body.clientHeight <= 40;
    const prevTop = body.scrollTop;
    const turns = liveSpeakerTurns();
    body.innerHTML = turns.map((u) => {
      const sp = spkByLabel[u.speaker] || { name: u.speaker, color: avatarColor(u.speaker) };
      const role = sp.role === '主持人' ? 'Host' : sp.role;
      return `<article class="turn ${u.marked ? 'marked' : ''}">
        ${avatar(sp.name, sp.color)}
        <div><header><strong>${esc(speakerLabel(sp.name))}</strong>${role ? `<span class="role">${esc(role)}</span>` : ''}
          ${u.marked ? `<span class="mark-flag">${ICON.flag.replace('<svg', '<svg style="width:10px;height:10px"')}Bookmark</span>` : ''}
          <time>${clockOf(u.t, S.base)}</time></header>
        <div class="utt-text">${esc(u.text)}</div></div></article>`;
    }).join('') || (S.liveSearch || S.onlyMarked
      ? emptyState('search', 'Nothing matches', S.onlyMarked ? 'No bookmarks yet. Use “Bookmark” to flag key moments.' : 'Try a different search term.')
      : emptyState('wave', st.realtime_ready ? 'Listening…' : 'Loading speech model…',
        st.realtime_ready ? 'The transcript appears here as people speak.' : 'This takes a few seconds on the first run.'));
    if (!follow) body.scrollTop = prevTop;
  }

  if (follow) body.scrollTop = body.scrollHeight;
}

function referenceCard(hit, conflict) {
  const links = hit.sources.map(r => {
    const position = r.paragraph ? 'Paragraph ' + r.paragraph : speakerLabel(r.speaker) + ' · ' + hms(r.start);
    return `<button type="button" class="answer-source" data-id="${esc(r.id)}" data-start="${Number(r.start)}">
      ${esc(displayTitle(r.title))} ↗<small>${esc(fmtDate(r.date))} · ${esc(position)}</small></button>`;
  });
  return `<article class="answer-card"><div class="q-label">${conflict ? '' : 'A · '}${hit.kind === 'case' ? 'Cited excerpt' : 'Source excerpt'}</div>
    <p>${esc(hit.text)}</p>${links[0]}${links.length > 1 ? `<details><summary>More sources (${links.length - 1})</summary>${links.slice(1).join('')}</details>` : ''}
  </article>`;
}

let references;
const referenceNotice = {
  waiting: 'Waiting for a clear topic in the conversation.',
  ambiguous: 'Which project is this about? Lock a project above to narrow the search.',
  insufficient: 'No direct evidence for this question in the selected sources.',
  unverified: 'Could not verify the answer. Select Refresh to try again.',
  conflict: 'Sources conflict. Check the original records before drawing a conclusion.',
};

function showReferenceTurn(state, question, hits, project, status) {
  const box = $('#liveReferences');
  const key = JSON.stringify([project.toLowerCase(), question.toLowerCase().replace(/\s+/g, ' ').replace(/[?？]+$/, '').trim()]);
  const previous = state.turns.get(key);
  const conflict = status === 'conflict';
  const notice = referenceNotice[status] || (!hits.length && 'No close match in the selected sources.');
  const html = `<div class="q-label answer-project">Project · ${esc(project || 'Unspecified')}</div>
    <div class="answer-question"><strong>Q</strong><span>${esc(question)}</span></div>
    ${notice ? `<p class="pane-status${conflict ? ' answer-conflict' : ''}">${esc(notice)}</p>` : ''}
    ${hits.map(hit => referenceCard(hit, conflict)).join('')}`;
  if (previous?.html === html) {
    previous.hits = hits;
    return;
  }
  const follow = box.clientHeight && box.scrollHeight - box.scrollTop - box.clientHeight <= 32;
  const node = previous?.node || document.createElement('section');
  node.className = 'answer-turn';
  node.innerHTML = html;
  state.turns.set(key, { node, html, question, hits, project, status });
  if (!previous) {
    state.status.before(node);
    if (follow) box.scrollTop = node.offsetTop - 14;
  }
}

// A new index revision may add sources or revoke evidence behind a saved answer.
function filterReferenceTurns(state, meetings) {
  const allowed = new Map(meetings.filter(m => m.included).map(m => [m.id, m.stamp]));
  for (const [id, turn] of state.turns) {
    const hits = turn.hits.filter(hit => hit.depends &&
      Object.entries(hit.depends).every(([sid, stamp]) => allowed.get(sid) === stamp));
    if (hits.length === turn.hits.length) continue;
    if (hits.length) showReferenceTurn(state, turn.question, hits, turn.project, turn.status);
    else { turn.node.remove(); state.turns.delete(id); }
  }
}

function referenceSummary(st) {
  return JSON.stringify([st.insights?.knowledge_question, st.insights?.question_count]);
}

async function renderReferences(st, manual = false, lock) {
  if (!st?.recording) return;
  const box = $('#liveReferences'), button = $('#refreshReferences');
  const review = st.review || {};
  const field = $('#referenceProject');
  const off = review.knowledge_mode === 'off';
  $('#referenceProjectForm').classList.toggle('hidden', off || review.knowledge_mode === 'unavailable');
  const key = JSON.stringify([st.id, review.knowledge_mode, review.knowledge_scope]);
  const revision = review.knowledge_revision;
  const selected = lock ?? (references?.session === st.id ? references.project : '');
  if (review.knowledge_mode === 'unavailable') {
    references = { session: st.id, project: selected };
    button.classList.add('hidden');
    box.textContent = 'Knowledge settings unavailable. Check the knowledge base folder.';
    return;
  }
  const retry = references?.retryAt && (manual || Date.now() >= references.retryAt);
  if (references?.key !== key || references.revision !== revision || retry || lock !== undefined) {
    const prior = references?.key === key ? references : null;
    const status = prior?.status || document.createElement('p');
    const state = references = { key, revision, status, project: selected, session: st.id,
      turns: prior?.turns || new Map(), count: 0, next: 0 };
    if (!prior || lock !== undefined) {
      field.value = selected;
      field.readOnly = !!selected;
      field.placeholder = 'Auto';
      $('#referenceMode').textContent = selected ? 'Auto' : 'Lock';
    }
    button.classList.toggle('hidden', off);
    if (off) {
      box.innerHTML = '<p class="pane-status">Find related answers in past meetings and imported documents. Local indexing works without an AI model.</p><button type="button" class="btn secondary sm" id="enableIndex">Enable local index</button>';
      return;
    }
    if (!prior) {
      status.className = 'pane-status';
      box.replaceChildren(status);
    }
    if (state.turns.size && (prior.revision !== revision || prior.retryAt || prior.checking)) {
      state.checking = state.busy = button.disabled = true;
      box.classList.add('checking-sources');
      const sources = await api('/api/wiki/sources').catch(() => null);
      if (state !== references) return;
      state.checking = state.busy = button.disabled = false;
      if (!Array.isArray(sources?.meetings)) {
        state.retryAt = Date.now() + 15000;
        box.classList.add('sources-unavailable');
        status.textContent = 'Could not verify knowledge sources. Select Refresh to retry.';
        return;
      }
      filterReferenceTurns(state, sources.meetings);
    }
    box.classList.remove('checking-sources', 'sources-unavailable');
    status.textContent = state.turns.size ? '' : review.auto
      ? 'The current discussion will appear as a question with answers from your sources.'
      : 'Auto-refresh is off. Select Refresh to check the latest discussion.';
  }
  const state = references;
  if (off || state.busy || state.retryAt) return;
  button.disabled = !st.utterance_total;
  if (!st.utterance_total || (!manual && (!review.auto || st.paused || (review.configured && st.insights_running)))) return;
  // The AI summary can arrive after the local lookup, without another utterance.
  const summary = referenceSummary(st);
  if (!manual && summary === state.summary && (st.utterance_total === state.count || Date.now() < state.next)) return;
  state.summary = summary;
  state.busy = button.disabled = true;
  state.next = Date.now() + 15000;
  if (!state.turns.size) state.status.textContent = 'Checking knowledge…';
  try {
    const result = await api('/api/session/references', { session_id: st.id, project: state.project });
    if (state !== references || state.summary !== summary || S.live?.id !== st.id || !S.live.recording || result.scope !== review.knowledge_scope) return;
    if (referenceSummary(S.live) !== summary) {
      state.status.textContent = review.auto ? 'Checking the latest question…' : 'Discussion changed. Select Refresh to check the latest question.';
      return;
    }
    state.count = result.count;
    const question = result.question?.trim();
    const project = result.project?.trim() || '';
    if (state.project && state.project !== project) {
      state.status.textContent = referenceNotice.unverified;
      return;
    }
    if (!state.project) field.placeholder = project ? 'Auto · ' + project : 'Auto';
    if (!question || result.status === 'waiting') {
      state.status.textContent = referenceNotice[result.status] || referenceNotice.waiting;
      return;
    }
    state.status.textContent = '';
    const hits = !result.status || ['matched', 'conflict'].includes(result.status) ? result.hits : [];
    showReferenceTurn(state, question, hits, project, result.status);
  } catch (e) {
    if (state === references && state.summary === summary) {
      state.status.textContent = 'Knowledge lookup unavailable. Select Refresh to try again.';
      state.count = st.utterance_total;
    }
  } finally { if (state === references) state.busy = button.disabled = false; }
}

function renderReview(st) {
  const review = st.review || {};
  const field = $('#reviewScope');
  const topic = review.topic || '';
  const detected = !topic && st.insights && st.insights.detected_topic;
  $('#reviewTopicLabel').textContent = topic ? '· ' + topic : detected ? '· detected: ' + st.insights.detected_topic : '';
  if (field.dataset.session !== st.id || field.dataset.applied !== topic) {
    field.value = topic; field.dataset.session = st.id; field.dataset.applied = topic;
  }
  const waiting = !S.utts.length ? 'Waiting for the first transcript segment.' : 'No follow-up questions right now.';
  const status = !st.review ? 'Restart the app to load the copilot.'
    : !review.configured ? 'Connect an AI model in Settings to suggest questions.'
    : review.error || (st.insights_running ? 'Thinking about what to ask next…'
      : review.auto ? 'Suggestions refresh as the conversation evolves.' : 'Auto-refresh is off — use Refresh to update.');
  $('#reviewStatus').textContent = status;
  $('#reviewStatus').classList.toggle('err', !!(st.review && review.error));
  $('#btnReviewRefresh').disabled = !review.configured || !S.utts.length || st.insights_running;
  const ins = st.insights || {};
  for (const [id, questions, empty] of [
    ['#reviewGeneral', ins.general_questions, waiting],
    ['#reviewScoped', ins.topic_questions, topic ? waiting : 'Questions appear when a clear topic emerges — or set one above.'],
  ]) {
    const box = $(id);
    const html = questions && questions.length
      ? '<ol>' + questions.map((q) => `<li><span>${esc(q)}</span></li>`).join('') + '</ol>'
      : `<p>${esc(empty)}</p>`;
    if (box._rendered !== html) { box.innerHTML = html; box._rendered = html; }
  }
}

function renderDone(st) {
  const p = st.post || {};
  const steps = ['Saving the recording', 'Identifying speakers', 'Refining the transcript', 'Generating meeting notes'];
  const prog = String(p.progress || '').toLowerCase();
  let idx = 1;
  if (/sav/.test(prog)) idx = 0;
  else if (/speech engine|transcri|refin|hotword/.test(prog)) idx = 2;
  else if (/note|summar|minutes/.test(prog)) idx = 3;
  if (p.done) idx = steps.length;
  $('#doneSteps').innerHTML = steps.map((s, i) => `
    <li class="${i < idx ? 'done' : i === idx ? 'cur' : ''}"><span class="st-ico">${i < idx ? ICON.check : ''}</span>${esc(s)}</li>`).join('');
  const icon = $('#doneIcon');
  if (p.running) {
    $('#doneTitle').textContent = 'Processing in the background';
    $('#doneMsg').textContent = p.progress || 'Working…';
    const windows = prog.match(/(\d+)\/(\d+) voice windows/);
    const withinStep = windows ? 20 * Number(windows[1]) / Number(windows[2])
      : /grouping speakers|matching speakers/.test(prog) ? 22 : 0;
    $('#doneProgress').style.width = Math.min(92, 18 + idx * 24 + withinStep) + '%';
    icon.className = 'done-icon spin';
    icon.innerHTML = ICON.refresh;
  } else {
    $('#doneProgress').style.width = '100%';
    icon.className = 'done-icon ok';
    icon.innerHTML = ICON.check;
    $('#doneTitle').textContent = p.error ? 'Finished with warnings' : p.notes_generated ? 'Your notes are ready' : 'Your transcript is ready';
    $('#doneMsg').textContent = p.error || (p.notes_generated ? 'Transcript and meeting notes have been generated.' : p.progress);
    if (p.done && p.warning) $('#doneMsg').textContent += ' ' + p.warning;
  }
  $('#btnViewNotes').textContent = p.running ? 'View progress in Meetings' : 'Open meeting notes';
}

// ---- live speaker management
function speakerButton(label, name, color) {
  return `<button type="button" class="voice-avatar" data-voice="${esc(label)}" title="Listen and identify" aria-label="Identify ${esc(name)}">${avatar(name, color)}</button>`;
}

function manageVoices(meeting, live, selected) {
  const speakers = meeting.speakers.map(s => ({ ...s, key: live ? s.label : s.name }));
  if (!speakers.length) return toast('No speakers yet');
  const base = live ? '/api/session' : '/api/sessions/' + encodeURIComponent(meeting.id);
  openModal(`<h3>Identify speakers</h3>
    <p class="modal-sub">Check the sample for one clear voice. Renaming alone only changes this meeting. Regenerate existing notes to update names.</p>
    <select id="voicePick" aria-label="Speaker">${speakers.map(s => `<option value="${esc(s.key)}">${esc(speakerLabel(s.name))} · ${ms(s.seconds)}</option>`).join('')}</select>
    <div id="voicePanel"></div>
    <div class="modal-foot"><button class="btn secondary" id="mCancel">Cancel</button><button class="btn primary" id="mOk">Save</button></div>`);
  const pick = $('#voicePick'), panel = $('#voicePanel'), save = $('#mOk');
  if (selected) pick.value = selected;
  $('#mCancel').onclick = closeModal;
  function show(offset = 0) {
    const label = pick.value, original = speakers.find(s => s.key === label);
    const name = offset ? $('#voiceEdit').value : speakerLabel(original.name);
    panel.innerHTML = `<div class="voice-sample">Finding clear speech…</div>
      <label>Display name<input id="voiceEdit" type="text" maxlength="64" value="${esc(name)}"></label>
      <label>Merge into<select id="voiceMerge"><option value="">Keep separate</option>
      ${speakers.filter(s => s.key !== label).map(s => `<option value="${esc(s.key)}">${esc(speakerLabel(s.name))}</option>`).join('')}</select></label>
      <div class="voice-permission"></div>`;
    const sample = $('.voice-sample', panel), permission = $('.voice-permission', panel);
    const input = $('#voiceEdit'), merge = $('#voiceMerge');
    let clip;
    merge.onchange = () => {
      input.disabled = permission.hidden = !!merge.value;
      save.textContent = merge.value ? 'Merge' : $('#voiceOptIn')?.checked ? 'Save voiceprint' : 'Save for this meeting';
    };
    merge.onchange();
    api('/api/voices/preview', { id: meeting.id, live, label, offset }).then(result => {
      if (!sample.isConnected) return;
      clip = result;
      sample.innerHTML = `<audio controls preload="metadata" src="data:audio/wav;base64,${clip.audio}"></audio>
        ${clip.multiple ? '<button class="btn secondary sm" id="voiceNext">Another sample</button>' : ''}
        ${clip.suggestion ? `<button class="btn secondary sm" id="voiceHint">Possibly ${esc(clip.suggestion)} · Use name</button>` : ''}`;
      if (clip.multiple) $('#voiceNext').onclick = () => show(offset + 1);
      if (clip.suggestion) $('#voiceHint').onclick = () => { if (!merge.value) input.value = clip.suggestion; };
      if (!clip.enough) permission.textContent = 'Future recognition needs 5 seconds of clear speech. Try another sample or upload a WAV in Settings → Speakers.';
      else {
        permission.innerHTML = `<label><input type="checkbox" id="voiceOptIn"> <b>Recognize this person in future meetings</b><br>
          This person agreed to save or update their voiceprint on this device.
          ${clip.enabled ? '' : 'This also turns on matching for all saved voices.'}
          Matched names may reach the configured AI.</label>`;
        $('#voiceOptIn').onchange = merge.onchange;
      }
    }).catch(e => { sample.textContent = e.message; });
    save.onclick = async () => {
      const name = input.value.trim(), dst = merge.value;
      const enroll = !dst && $('#voiceOptIn')?.checked;
      if (!dst && !name) return toast('Enter a name', true);
      if (enroll && name === speakerLabel(label) && /^(Speaker\b|Mic\b|Me$)/.test(name))
        return toast('Enter the person’s name first', true);
      if (dst && !confirm('Merge all turns into the selected speaker for this meeting?')) return;
      save.disabled = pick.disabled = true;
      try {
        if (enroll) {
          await api('/api/voices/enroll', { name, audio: clip.audio, consent: true, enable_identification: !clip.enabled });
          permission.textContent = 'Voiceprint saved locally.';
        }
        if (dst || name !== speakerLabel(original.name)) {
          const r = await api(base + '/speaker/' + (dst ? 'merge' : 'rename'),
            dst ? { src: label, dst } : { label, name });
          if (live) {
            S.utts = r.state.utterances;
            S.since = S.utts.length;
            S.live = r.state;
            renderLive();
          } else loadNotes(meeting.id);
        }
        if (panel.isConnected) closeModal();
        toast(enroll ? 'Voiceprint saved for future meetings' : 'Speaker updated for this meeting only');
      } catch (e) { toast(e.message, true); }
      finally { save.disabled = pick.disabled = false; }
    };
  }
  pick.onchange = () => show();
  show();
}


// =====================================================================
// Meetings (history list)
// =====================================================================
async function refreshSessions() {
  try {
    const list = await api('/api/sessions');
    S.sessions = list.sessions;
    renderRecent();
  } catch (e) { /* ignore */ }
}

async function loadHistory() {
  try {
    const [res, tr] = await Promise.all([
      api('/api/sessions?q=' + encodeURIComponent(S.histQuery) + '&sort=' + S.histSort),
      api('/api/trash').catch(() => ({ items: [] })),
    ]);
    if (!S.histQuery) S.sessions = res.sessions;
    S.trashCount = (tr.items || []).length;
    $('#trashBadge').textContent = S.trashCount || '';
    renderHistoryList(res.sessions);
    renderRecent();
  } catch (e) { toast(e.message, true); }
}

function renderHistoryList(list) {
  const total = list.length;
  $('#histCount').textContent = S.histQuery
    ? `${total} meeting${total === 1 ? '' : 's'} match “${S.histQuery}”`
    : `${total} meeting${total === 1 ? '' : 's'} · recorded and imported`;
  let html = '', group = null;
  for (const s of list) {
    if (S.histSort === 'recent') {
      const g = dayGroup(s.started_at);
      if (g !== group) { group = g; html += `<div class="mt-group">${esc(g)}</div>`; }
    }
    const badges = [];
    if (s.processing) badges.push('<span class="badge">Processing…</span>');
    else if (s.processing_error) badges.push('<span class="badge warn">Check notes</span>');
    else if (s.has_summary) badges.push('<span class="badge ok"><span class="bdot"></span>Notes ready</span>');
    else if (s.has_transcript) badges.push('<span class="badge">Transcript</span>');
    else badges.push('<span class="badge warn">No transcript</span>');
    if (s.attachment_count) badges.push(`<span class="badge">${ICON.paperclip.replace('<svg', '<svg style="width:11px;height:11px"')}${s.attachment_count}</span>`);
    html += `<button class="mt-row" data-id="${esc(s.id)}" type="button">
      <span class="mt-title"><span class="ri-ico">${s.source === 'Imported' ? ICON.upload : ICON.wave}</span>
        <span style="min-width:0"><b>${esc(displayTitle(s.title))}</b><small>${esc(s.preview || (s.tags || []).map(tagLabel).join(' · ') || '—')}</small></span></span>
      <span class="mt-cell hide-sm">${esc(fmtDate(s.started_at))}<small>${esc(fmtTime(s.started_at))}</small></span>
      <span class="mt-cell hide-sm">${esc(fmtDur(s.duration))}</span>
      <span class="mt-cell hide-sm">${s.speakers && s.speakers.length ? avatarStack(s.speakers) : '<span class="muted">—</span>'}</span>
      <span class="mt-status">${badges.join('')}</span>
      <span class="chev">${ICON.chev}</span>
    </button>`;
  }
  $('#histList').innerHTML = html || (S.histQuery
    ? emptyState('search', 'No matching meetings', 'Try another keyword, speaker name or title.')
    : emptyState('cal', 'No meetings yet', 'Record a meeting from Home, or import an existing audio file.',
      '<button class="btn primary sm" id="emptyImport">Import audio</button>'));
  $$('#histList .mt-row').forEach((el) => (el.onclick = () => openMeeting(el.dataset.id)));
  const ei = $('#emptyImport');
  if (ei) ei.onclick = openImportModal;
}

// =====================================================================
// Meeting detail
// =====================================================================
async function loadNotes(id) {
  if (id) S.notesId = id;
  if (!S.sessions.length) await refreshSessions();
  if (!S.notesId) S.notesId = S.sessions[0] && S.sessions[0].id;
  if (!S.notesId) {
    $('#notesWrap').innerHTML = `<div class="card">${emptyState('cal', 'No meetings yet', 'Start a meeting or import audio to see notes here.')}</div>`;
    renderChrome();
    return;
  }
  const wanted = S.notesId;
  if (!S.notesDetail || S.notesDetail.id !== wanted) {
    $('#notesWrap').innerHTML = '<div class="skeleton" style="height:80px"></div><div class="skeleton" style="height:360px"></div>';
  }
  try {
    const res = await api('/api/sessions/' + encodeURIComponent(wanted));
    if (S.notesId !== res.session.id) return;
    S.notesDetail = res.session;
    renderNotes();
    renderChrome();
    renderRecent();
    if (res.session.job?.running) S.processing.add(res.session.id);
  } catch (e) {
    $('#notesWrap').innerHTML = `<div class="card">${emptyState('warn', 'Couldn’t open this meeting', e.message)}</div>`;
  }
}

function speakerColorMap(d) {
  const map = {};
  (d.speakers || []).forEach((s) => { map[s.name] = s.color; });
  return map;
}

function summaryHtml(d) {
  const s = d.summary;
  if (!s) {
    const running = d.job && d.job.running;
    return `<section class="card">${emptyState('spark', running ? 'Generating notes…' : 'No notes yet',
      running ? 'You can start another meeting while this one finishes.'
        : S.llm.enabled ? 'Generate structured notes — overview, topics, action items, decisions and risks.'
          : 'Connect an AI model in Settings to generate notes from the transcript.',
      running ? '' : S.llm.enabled
        ? `<button class="btn primary sm" id="emptyRegen">${ICON.spark} Generate notes</button>`
        : '<a class="btn primary sm" href="#settings">Connect an AI model</a>')}</section>`;
  }
  const topics = (s.topics || []).map((t, i) => `
    <div class="topic"><div class="topic-no">${i + 1}</div>
      <div><div class="topic-title">${esc(t.title)}</div><div class="topic-detail">${esc(t.detail)}</div></div></div>`).join('');
  const actions = (s.actions || []).length ? `<div class="table-wrap"><table class="data"><thead><tr>
      <th class="num">#</th><th>Task</th><th style="width:170px">Owner</th><th style="width:130px">Due</th><th style="width:120px">Status</th></tr></thead><tbody>
      ${s.actions.map((a, i) => `<tr><td class="num">${i + 1}</td><td>${esc(a.task)}</td>
        <td><span class="owner-cell">${a.owner && a.owner !== '—' ? avatar(a.owner, null, 'sm') : ''}<span>${esc(a.owner && a.owner !== '—' ? a.owner : 'Unassigned')}</span></span></td>
        <td class="muted">${esc(a.due && a.due !== '—' ? a.due : '—')}</td>
        <td><span class="badge ${statusTone(a.status)}">${esc(statusLabel(a.status))}</span></td></tr>`).join('')}
      </tbody></table></div>` : '<div class="hl-empty">No action items were identified.</div>';
  const bullets = (arr, empty) => (arr || []).length
    ? '<ul class="bullets">' + arr.map((x) => `<li><span>${esc(x)}</span></li>`).join('') + '</ul>'
    : `<div class="hl-empty">${empty}</div>`;
  const participants = (s.participants || []).filter((p) => (p.points || []).length);
  const markers = d.markers || [];
  const hasAudio = !!(d.audio && d.audio.length);
  const markersCard = markers.length ? `<section class="card section-card">
      <div class="sec-title">${ICON.flag} Highlighted moments <span class="count">${markers.length}</span></div>
      <div class="marker-list">${markers.map((m) => {
        const near = (d.utterances || []).find((u) => Math.abs(Number(u.start || 0) - Number(m.t || 0)) <= 8);
        return `<button type="button" class="marker-chip" data-seek="${Number(m.t || 0)}" ${hasAudio ? 'title="Play from this moment"' : ''}>
          ${ICON.flag}<time>${hms(m.t)}</time>${near ? `<span>${esc(near.text)}</span>` : ''}</button>`;
      }).join('')}</div>
    </section>` : '';
  return `
    <section class="card section-card">
      <div class="sec-title">${ICON.spark} Overview</div>
      <div class="overview">${esc(s.overview || 'No overview.')}</div>
    </section>
    ${markersCard}
    <section class="card section-card">
      <div class="sec-title">${ICON.list} Key topics <span class="count">${(s.topics || []).length}</span></div>
      ${topics || '<div class="hl-empty">No topics.</div>'}
    </section>
    <section class="card section-card">
      <div class="sec-title">${ICON.task} Action items <span class="count">${(s.actions || []).length}</span>
        <span class="spacer"></span>${(s.actions || []).length ? `<button class="btn ghost xs" id="btnCopyCsv">${ICON.copy} Copy as CSV</button>` : ''}</div>
      ${actions}
    </section>
    <div class="two-col">
      <section class="list-card ok"><div class="sec-title">${ICON.checkCircle} Decisions</div>${bullets(s.decisions, 'No decisions recorded.')}</section>
      <section class="list-card warn"><div class="sec-title">${ICON.warn} Risks &amp; open issues</div>${bullets(s.risks, 'No risks recorded.')}</section>
    </div>
    ${participants.length ? `<section class="card section-card">
      <div class="sec-title">${ICON.users} Participant highlights</div>
      ${participants.map((p) => `<div class="participant">${avatar(p.name, speakerColorMap(d)[p.name], 'lg')}
        <div><b>${esc(speakerLabel(p.name))}</b><span class="role">${esc(p.role === '主持人' ? 'Host' : p.role === '参会人' ? 'Participant' : p.role || '')}</span>
        ${bullets(p.points, '')}</div></div>`).join('')}
    </section>` : ''}
    ${s.generated_at ? `<div class="muted sm" style="text-align:right">Generated ${esc(fmtDateTime(s.generated_at))}</div>` : ''}`;
}

function transcriptHtml(utts, q, clickable, colors) {
  const kw = (q || '').trim().toLowerCase();
  const list = kw ? utts.filter((u) => u.text.toLowerCase().includes(kw) || String(u.speaker).toLowerCase().includes(kw)) : utts;
  if (!list.length) return kw ? emptyState('search', 'No matches', 'Try a different word or phrase.')
    : emptyState('doc', 'No transcript', 'This meeting has no transcript yet. Use “Re-transcribe” from the menu.');
  const re = kw ? new RegExp(kw.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi') : null;
  return list.map((u) => {
    const name = speakerLabel(u.speaker);
    const text = re ? esc(u.text).replace(re, (m) => `<mark>${m}</mark>`) : esc(u.text);
    return `<div class="tx-row ${clickable ? 'clickable' : ''}" data-start="${Number(u.start || 0)}" ${clickable ? 'title="Play from here"' : ''}>
      <div class="tx-time">${hms(u.start)}</div>${avatar(name, (colors || {})[u.speaker])}
      <div><div class="tx-name">${esc(name)}</div><div class="tx-text">${text}</div></div></div>`;
  }).join('');
}

function bindTranscriptSeek(containerSel, audioSel) {
  $$(containerSel + ' .tx-row.clickable').forEach((row) => {
    row.onclick = () => {
      if (window.getSelection && String(window.getSelection()).trim()) return;
      const audio = $(audioSel);
      if (!audio) return;
      audio.currentTime = Number(row.dataset.start || 0);
      audio.play().catch(() => {});
    };
  });
}

function bindReplace(button, container, live) {
  button.onmousedown = e => e.preventDefault(); // Keep the selected text until click.
  button.onclick = () => {
    const meeting = live ? S.live : S.notesDetail;
    if (!meeting) return;
    const selection = window.getSelection();
    const selected = selection && $(container).contains(selection.anchorNode) &&
      $(container).contains(selection.focusNode) ? selection.toString().trim() : '';
    const term = selected || (live ? S.liveSearch : S.notesSearch).trim();
    selection?.removeAllRanges();
    openModal(`<h3>Replace in transcript</h3>
      <p class="modal-sub">Replace all exact, case-sensitive matches in this meeting. ${live
        ? 'This includes new speech and post-meeting refinement.'
        : 'Regenerate existing notes separately to update them.'}</p>
      <label class="field"><span class="field-label">Recognized as</span>
        <input id="replaceOld" maxlength="128" value="${esc(term)}"></label>
      <label class="field"><span class="field-label">Replace with</span>
        <input id="replaceNew" maxlength="128"></label>
      <label><input type="checkbox" id="rememberTerm" checked> Remember for future meetings and audio imports</label>
      <div class="modal-foot"><span id="matchCount" class="left muted sm" aria-live="polite"></span>
        <button class="btn secondary" id="mCancel">Cancel</button>
        <button class="btn primary" id="mOk">Replace all</button></div>`);
    const from = $('#replaceOld'), to = $('#replaceNew'), save = $('#mOk');
    from.oninput = to.oninput = () => {
      const old = from.value.trim(), words = live ? S.utts : meeting.utterances;
      const count = old ? words.reduce((n, u) => n + u.text.split(old).length - 1, 0) : 0;
      $('#matchCount').textContent = old ? (count === 1 ? '1 match' : count + ' matches') : '';
      save.disabled = !count || !to.value.trim() || old === to.value.trim();
    };
    from.oninput();
    (term ? to : from).focus();
    $('#mCancel').onclick = closeModal;
    save.onclick = async () => {
      save.disabled = true;
      const remember = $('#rememberTerm').checked;
      try {
        const r = await api('/api/sessions/' + encodeURIComponent(meeting.id) + '/replace',
          { old: from.value.trim(), new: to.value.trim(), remember, live });
        if (save.isConnected) closeModal();
        if (live && S.live?.id === meeting.id && S.live.recording) {
          S.live = r.state;
          S.utts = r.state.utterances;
          S.since = S.utts.length;
          S._uttRenderKey = S.liveSearch = $('#liveSearch').value = '';
          if (references) references.summary = null;
          renderLive();
        } else if (!live && S.notesDetail?.id === meeting.id) {
          S.notesDetail = r.session;
          S.notesSearch = '';
          renderNotes();
        }
        toast('Replaced ' + r.count + (remember ? ' · Rule saved in Speech & transcription' : ' · This meeting only'));
      } catch (e) { toast(e.message, true); save.disabled = false; }
    };
  };
}

function slidesHtml(d) {
  const s = d.summary;
  if (!s) return `<section class="card">${emptyState('ppt', 'No slides yet', 'Slides are built from the meeting notes. Generate notes first.')}</section>`;
  const slides = [
    { t: displayTitle(d.title), sub: `${fmtDate(d.started_at)} · ${fmtDur(d.duration)} · ${d.speaker_count} speaker${d.speaker_count === 1 ? '' : 's'}`, body: s.overview },
    ...(s.topics || []).slice(0, 6).map((t, i) => ({ t: `Topic ${i + 1}: ${t.title}`, body: t.detail })),
    { t: 'Action items', body: (s.actions || []).map((a) => `• ${a.task} (${a.owner} · ${a.due})`).join('\n') || 'None' },
    { t: 'Decisions & risks', body: [...(s.decisions || []).map((x) => '✓ ' + x), ...(s.risks || []).map((x) => '! ' + x)].join('\n') || 'None' },
  ];
  return `<section class="card section-card">
    <div class="sec-title">${ICON.ppt} Summary slides <span class="count">${slides.length}</span></div>
    ${slides.map((sl, i) => `<div class="slide-card"><div class="slide-no">Slide ${i + 1} of ${slides.length}</div>
      <h3>${esc(sl.t)}</h3>${sl.sub ? `<div class="slide-sub">${esc(sl.sub)}</div>` : ''}
      <div class="slide-body">${esc(sl.body || '')}</div></div>`).join('')}
  </section>`;
}

function speakersTabHtml(d) {
  const sp = d.speakers || [];
  const parts = (d.summary && d.summary.participants) || [];
  return `<section class="card section-card">
    <div class="sec-title">${ICON.users} Talk time <span class="count">${sp.length}</span><span class="spacer"></span>
      <button class="btn secondary sm" id="btnHistSpk">${ICON.edit} Identify or merge</button></div>
    ${sp.length ? `<div class="talkbar" style="margin-bottom:14px">${sp.map((s) => `<i style="width:${s.percent}%;background:${esc(s.color)}"></i>`).join('')}</div>
    <div class="speaker-list">${sp.map((s) => `<div class="speaker-row">${speakerButton(s.name, s.name, s.color)}
      <div style="min-width:0"><div class="spk-name">${esc(speakerLabel(s.name))}</div><div class="spk-sub">${s.count} segment${s.count === 1 ? '' : 's'}</div></div>
      <div class="spk-stat"><b>${s.percent}%</b>${ms(s.seconds)}</div></div>`).join('')}</div>`
      : emptyState('users', 'No speakers', 'Speakers are identified once the meeting is transcribed.')}
  </section>
  ${parts.length ? `<section class="card section-card"><div class="sec-title">${ICON.chat} What each person said</div>
    ${parts.map((p) => `<div class="participant">${avatar(p.name, speakerColorMap(d)[p.name], 'lg')}<div><b>${esc(speakerLabel(p.name))}</b>
      <ul class="bullets" style="margin-top:6px">${(p.points || []).map((x) => `<li><span>${esc(x)}</span></li>`).join('')}</ul></div></div>`).join('')}
  </section>` : ''}`;
}

function detailsTabHtml(d) {
  return `<section class="card section-card">
    <div class="sec-title">${ICON.info} Meeting details<span class="spacer"></span>
      <button class="btn secondary sm" id="btnOpenDir">${ICON.folder} Open folder</button></div>
    <dl class="kv">
      <dt>Title</dt><dd>${esc(displayTitle(d.title))}</dd>
      <dt>Started</dt><dd>${esc(fmtDateTime(d.started_at))}</dd>
      <dt>Duration</dt><dd>${esc(fmtDur(d.duration))} (${ms(d.duration)})</dd>
      <dt>Speakers</dt><dd>${esc((d.speakers || []).map((s) => speakerLabel(s.name)).join(', ') || '—')}</dd>
      <dt>Segments</dt><dd>${d.utterance_count}</dd>
      <dt>Language</dt><dd>${esc(langLabel(d.language))}</dd>
      <dt>Source</dt><dd>${esc(SOURCE_LABEL[d.source] || d.source || '—')}</dd>
      <dt>Devices</dt><dd>${esc((d.devices || []).join(', ') || '—')}</dd>
      <dt>Tags</dt><dd>${esc((d.tags || []).map(tagLabel).join(', ') || '—')}</dd>
      <dt>Location</dt><dd class="mono sm">${esc(d.dir)}</dd>
    </dl></section>`;
}

function renderNotes() {
  const d = S.notesDetail;
  if (!d) return;
  const hasAudio = !!(d.audio && d.audio.length);
  const colors = speakerColorMap(d);
  const tabs = [
    ['summary', 'Summary'], ['transcript', 'Transcript', d.utterance_count], ['speakers', 'Speakers', d.speaker_count],
    ['slides', 'Slides'], ['details', 'Details'],
  ];
  if (!tabs.some((t) => t[0] === S.notesTab)) S.notesTab = 'summary';
  let body = '';
  if (S.notesTab === 'summary') body = summaryHtml(d);
  else if (S.notesTab === 'transcript') body = `<section class="card section-card">
      <div class="toolbar" style="margin-bottom:10px">
        <div class="search-field grow"><svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>
          <input id="notesSearch" placeholder="Search this transcript" value="${esc(S.notesSearch)}"/></div>
        <button class="btn secondary sm" id="btnNotesReplace" ${d.job?.running ? 'disabled title="Wait for processing to finish"' : 'title="Select a term or enter it manually"'}>${ICON.edit} Replace</button>
        ${hasAudio ? '<span class="muted sm">Click any line to play from that moment</span>' : ''}
      </div>
      <div id="notesTranscript">${transcriptHtml(d.utterances || [], S.notesSearch, hasAudio, colors)}</div></section>`;
  else if (S.notesTab === 'speakers') body = speakersTabHtml(d);
  else if (S.notesTab === 'slides') body = slidesHtml(d);
  else body = detailsTabHtml(d);

  const pending = d.pending_notes;
  const resume = pending ? `<div class="callout info">Notes incomplete · ${pending.completed} of ${pending.total} parts saved. Transcript retained. <button class="btn secondary sm" id="retryNotes">Resume notes</button></div>` : '';
  const warning = d.job?.error || d.job?.warning;
  const job = d.job?.running
    ? `<div class="callout info" style="margin:0">${ICON.refresh}<div><b>Processing…</b> <span id="jobProgress">${esc(d.job.progress || '')}</span></div></div>`
    : (warning ? `<div class="callout warn">${esc(warning)}</div>` : '') + resume;

  $('#notesWrap').innerHTML = `
    <div class="md-head">
      <div style="min-width:0">
        <div class="md-title-row"><h1>${esc(displayTitle(d.title))}</h1>${d.has_summary ? '<span class="badge ok"><span class="bdot"></span>Notes ready</span>' : ''}</div>
        <div class="md-meta">
          <span>${ICON.cal}${esc(fmtDateTime(d.started_at))}</span>
          <span>${ICON.clock}${esc(fmtDur(d.duration))}</span>
          <span>${ICON.users}${d.speaker_count} speaker${d.speaker_count === 1 ? '' : 's'}</span>
          <span>${ICON.lang}${esc(langLabel(d.language))}</span>
          ${d.source ? `<span>${ICON.wave}${esc(SOURCE_LABEL[d.source] || d.source)}</span>` : ''}
        </div>
      </div>
      <div class="md-actions">
        <button class="btn secondary" id="btnNotesShare">${ICON.copy} Copy notes</button>
        <button class="btn secondary" id="btnNotesExport" type="button" ${d.summary_md?.trim() || d.has_summary ? 'title="Download Markdown (.md)"' : 'disabled title="Generate notes first"'}>${ICON.down} Export</button>
        <button class="btn primary" id="btnAskMeeting">${ICON.chat} Ask AI</button>
        <button class="icon-btn bordered" id="btnNotesMore" title="More actions">${ICON.more}</button>
      </div>
    </div>
    ${job}
    <div class="tabs">${tabs.map(([k, n, c]) => `<button class="tab ${S.notesTab === k ? 'active' : ''}" data-ntab="${k}">${n}${c ? `<span class="tab-count">${c}</span>` : ''}</button>`).join('')}</div>
    <div class="md-grid">
      <div class="md-main">${body}</div>
      <aside class="md-side">
        <section class="card side-card">
          <h4>${ICON.play} Recording</h4>
          ${hasAudio ? `<div class="player">
            ${d.audio.length > 1 ? `<select id="notesAudioSel" class="input sm">${d.audio.map((a) => `<option value="${esc(a.url)}">${esc(a.name)}</option>`).join('')}</select>` : `<div class="muted sm">${esc(d.audio[0].name)}</div>`}
            <audio id="notesAudio" controls preload="metadata" src="${esc(d.audio[0].url)}"></audio></div>`
            : '<div class="muted sm">No audio file for this meeting.</div>'}
        </section>
        <section class="card side-card">
          <h4>${ICON.spark} AI actions</h4>
          <div class="action-list">
            <button class="action-row" data-act="email"><span class="ar-ico">${ICON.mail}</span><span>Draft recap email<small>Summary for stakeholders</small></span>${ICON.chev.replace('<svg', '<svg class="chev"')}</button>
            <button class="action-row" data-act="ask"><span class="ar-ico">${ICON.chat}</span><span>Ask about this meeting<small>Answers cite the transcript</small></span>${ICON.chev.replace('<svg', '<svg class="chev"')}</button>
            <button class="action-row" data-act="tasks"><span class="ar-ico">${ICON.copy}</span><span>Copy action items<small>CSV for your task tracker</small></span>${ICON.chev.replace('<svg', '<svg class="chev"')}</button>
          </div>
        </section>
        <section class="card side-card">
          <h4>${ICON.paperclip} Attachments <span class="muted">${(d.attachments || []).length}</span><span class="spacer"></span>
            <button class="btn ghost xs" id="btnAttach">${ICON.plus} Add</button></h4>
          <input type="file" id="attachFileInput" hidden />
          <div>${(d.attachments || []).map((a) => `<div class="attach-row">
            <a href="${esc(a.url)}" target="_blank">${esc(a.name)}</a>
            <span class="inline" style="display:flex;align-items:center;gap:6px"><span class="muted sm">${formatBytes(a.size)}</span>
            <button class="icon-btn a-rm" data-name="${esc(a.name)}" title="Remove">${ICON.trash}</button></span></div>`).join('')
            || '<div class="muted sm">Attach slides, documents or images related to this meeting.</div>'}</div>
        </section>
      </aside>
    </div>`;

  $$('[data-ntab]').forEach((b) => (b.onclick = () => { S.notesTab = b.dataset.ntab; renderNotes(); }));
  $('#btnNotesShare').onclick = async () => {
    await copyText(d.summary_md || JSON.stringify(d.summary || {}, null, 2));
    toast('Notes copied to clipboard');
  };
  $('#btnNotesExport').onclick = () => exportAs(d.id);
  $('#btnAskMeeting').onclick = () => openAskModal(d);
  $('#btnNotesMore').onclick = (e) => openMenu(e.currentTarget, [
    { label: 'Edit notes', icon: 'edit', onClick: openEditSummary, disabled: !d.summary },
    { label: d.summary ? 'Regenerate notes' : 'Generate notes', icon: 'spark', onClick: () => regenerate(d) },
    { label: 'Re-transcribe audio', icon: 'refresh', onClick: () => reprocess(d) },
    { sep: true },
    { label: 'Rename meeting', icon: 'edit', onClick: () => renameMeeting(d) },
    { label: 'Identify or merge speakers', icon: 'users', onClick: () => manageVoices(d, false) },
    { label: 'Open in folder', icon: 'folder', onClick: () => openFolder(d) },
    { sep: true },
    { label: 'Move to trash', icon: 'trash', danger: true, onClick: () => deleteMeeting(d) },
  ]);
  if ($('#retryNotes')) $('#retryNotes').onclick = () => regenerate(d);
  const er = $('#emptyRegen'); if (er) er.onclick = () => regenerate(d);
  const csv = $('#btnCopyCsv'); if (csv) csv.onclick = () => notesAction('tasks', d);
  $$('.speaker-list [data-voice]').forEach(b => {
    b.onclick = () => manageVoices(d, false, b.dataset.voice);
  });
  $$('.marker-chip[data-seek]').forEach((chip) => {
    chip.onclick = () => {
      const audio = $('#notesAudio');
      if (!audio) return;
      audio.currentTime = Number(chip.dataset.seek || 0);
      audio.play().catch(() => {});
    };
  });
  const hs = $('#btnHistSpk'); if (hs) hs.onclick = () => manageVoices(d, false);
  const od = $('#btnOpenDir'); if (od) od.onclick = () => openFolder(d);
  const ns = $('#notesSearch');
  if (ns) bindReplace($('#btnNotesReplace'), '#notesTranscript', false);
  if (ns) ns.oninput = () => {
    S.notesSearch = ns.value;
    $('#notesTranscript').innerHTML = transcriptHtml(d.utterances || [], S.notesSearch, hasAudio, colors);
    if (hasAudio) bindTranscriptSeek('#notesTranscript', '#notesAudio');
  };
  if (hasAudio) bindTranscriptSeek('#notesTranscript', '#notesAudio');
  const asel = $('#notesAudioSel');
  if (asel) asel.onchange = () => { $('#notesAudio').src = asel.value; };
  $$('.action-row').forEach((b) => (b.onclick = () => notesAction(b.dataset.act, d)));

  $('#btnAttach').onclick = () => $('#attachFileInput').click();
  $('#attachFileInput').onchange = async (ev) => {
    const f = ev.target.files && ev.target.files[0];
    if (!f) return;
    try {
      toast('Uploading attachment…');
      const r = await api(`/api/sessions/${encodeURIComponent(d.id)}/attachments`, { name: f.name, content_base64: await readFileAsBase64(f) });
      S.notesDetail = r.session; renderNotes(); toast('Attachment added');
    } catch (e) { toast(e.message, true); }
  };
  $$('.a-rm').forEach((btn) => (btn.onclick = async () => {
    try {
      const r = await api(`/api/sessions/${encodeURIComponent(d.id)}/attachments/delete`, { name: btn.dataset.name });
      S.notesDetail = r.session; renderNotes(); toast('Attachment removed');
    } catch (e) { toast(e.message, true); }
  }));

  if (S.wikiJump && S.wikiJump.id === d.id) {
    if (S.notesTab !== 'transcript') { S.notesTab = 'transcript'; renderNotes(); return; }
    const row = $$('#notesTranscript .tx-row').find((el) => Math.abs(Number(el.dataset.start) - Number(S.wikiJump.start)) < 0.01);
    if (row) { row.scrollIntoView({ block: 'center' }); row.classList.add('cited'); }
    S.wikiJump = null;
  }
}

function exportAs(id) {
  const a = document.createElement('a');
  a.href = `/api/sessions/${encodeURIComponent(id)}/export?format=md`;
  a.download = '';
  document.body.appendChild(a);
  a.click();
  a.remove();
}
function openFolder(d) { api(`/api/sessions/${encodeURIComponent(d.id)}/open-folder`, {}).catch((e) => toast(e.message, true)); }

// Track every background job in the lightweight state poll. A long transcript
// is fetched again only when its open detail page needs the finished result.
function syncProcessing(progress) {
  const running = new Set(Object.keys(progress));
  if ([...S.processing].some(id => !running.has(id))) {
    if (S.view === 'history') loadHistory();
    else refreshSessions();
  }
  S.processing = running;
  const d = S.notesDetail;
  if (S.view !== 'notes' || d?.id !== S.notesId || !d?.job?.running) return;
  if (!running.has(d.id)) { loadNotes(); return; }
  d.job.progress = progress[d.id];
  const label = $('#jobProgress');
  if (label) label.textContent = d.job.progress;
}

async function regenerate(d) {
  try {
    await api(`/api/sessions/${encodeURIComponent(d.id)}/regenerate`, {});
    toast('Generating notes…');
    loadNotes(d.id);
    S.processing.add(d.id);
  } catch (e) { toast(e.message, true); }
}

async function reprocess(d) {
  const ok = await confirmDialog({
    title: 'Re-transcribe this meeting?',
    body: 'The audio is transcribed again with the current speech settings and the notes are regenerated. Existing transcript edits will be replaced.',
    okText: 'Re-transcribe',
  });
  if (!ok) return;
  try {
    await api(`/api/sessions/${encodeURIComponent(d.id)}/process`, { summary: true, correct: true });
    toast('Re-transcribing and generating notes…');
    loadNotes(d.id);
    S.processing.add(d.id);
  } catch (e) { toast(e.message, true); }
}

function renameMeeting(d) {
  openModal(`<h3>Rename meeting</h3>
    <div class="field"><span class="field-label">Title</span><input id="rnInput" value="${esc(displayTitle(d.title))}"/></div>
    <div class="modal-foot"><button class="btn secondary" id="mCancel">Cancel</button><button class="btn primary" id="mOk">Save</button></div>`);
  const input = $('#rnInput'); input.focus(); input.select();
  $('#mCancel').onclick = closeModal;
  const save = async () => {
    const title = input.value.trim();
    if (!title) return;
    try {
      await api(`/api/sessions/${encodeURIComponent(d.id)}/rename`, { title });
      closeModal(); toast('Meeting renamed');
      await refreshSessions(); loadNotes(d.id);
    } catch (e) { toast(e.message, true); }
  };
  $('#mOk').onclick = save;
  input.onkeydown = (e) => { if (e.key === 'Enter') save(); };
}

async function deleteMeeting(d) {
  const ok = await confirmDialog({
    title: 'Move this meeting to trash?',
    body: 'The recording, transcript and notes move to recordings/.trash. You can restore them from Trash on the Meetings page.',
    okText: 'Move to trash', danger: true,
  });
  if (!ok) return;
  try {
    await api(`/api/sessions/${encodeURIComponent(d.id)}/delete`, {});
    toast('Moved to trash');
    S.notesId = null; S.notesDetail = null;
    await refreshSessions();
    showView('history');
  } catch (e) { toast(e.message, true); }
}

function notesAction(act, d) {
  if (act === 'ask') { openAskModal(d); return; }
  if (act === 'tasks') {
    const rows = (d.summary && d.summary.actions) || [];
    if (!rows.length) { toast('No action items to copy'); return; }
    const csv = '\uFEFFTask,Owner,Due,Status\n' +
      rows.map((a) => [a.task, a.owner, a.due, statusLabel(a.status)].map((x) => `"${String(x).replace(/"/g, '""')}"`).join(',')).join('\n');
    copyText(csv);
    toast(`${rows.length} action item${rows.length === 1 ? '' : 's'} copied as CSV`);
    return;
  }
  if (act === 'email') {
    openModal(`<h3>Drafting recap email…</h3><p class="modal-sub">The AI is writing a summary for stakeholders. This usually takes 10–30 seconds.</p>
      <div class="skeleton" style="height:180px"></div>`);
    api(`/api/sessions/${encodeURIComponent(d.id)}/email`, {}).then((r) => {
      openModal(`<h3>Recap email</h3><p class="modal-sub">Review and edit before sending.</p><pre>${esc(r.text)}</pre>
        <div class="modal-foot"><button class="btn secondary" id="mOk">Close</button><button class="btn primary" id="mCopy">${ICON.copy} Copy</button></div>`, 'lg');
      $('#mOk').onclick = closeModal;
      $('#mCopy').onclick = () => { copyText(r.text); toast('Email copied'); };
    }).catch((e) => {
      openModal(`<h3>Couldn’t draft the email</h3><p class="modal-sub">${esc(e.message)}</p>
        <div class="modal-foot"><button class="btn primary" id="mOk">Close</button></div>`);
      $('#mOk').onclick = closeModal;
    });
  }
}

function openAskModal(d) {
  const history = [];
  const draw = () => {
    $('#askChat').innerHTML = history.map((h) => `<div class="bubble ${h.role === 'user' ? 'q' : 'a'}${h.pending ? ' thinking' : ''}">${esc(h.content)}</div>`).join('') ||
      `<div class="chat-welcome"><div class="cw-ico">${ICON.chat}</div><p>Ask anything about “${esc(displayTitle(d.title))}”. Answers are grounded in the transcript and notes.</p>
       <div class="suggestions">${['What were the key decisions?', 'Who owns the next steps?', 'What risks were raised?'].map((q) => `<button class="suggestion" type="button">${q}</button>`).join('')}</div></div>`;
    $$('#askChat .suggestion').forEach((b) => (b.onclick = () => { $('#askInput').value = b.textContent; go(); }));
    const c = $('#askChat'); c.scrollTop = c.scrollHeight;
  };
  const go = async () => {
    const q = $('#askInput').value.trim();
    if (!q) return;
    $('#askInput').value = '';
    const prior = history.filter((h) => !h.pending).map(({ role, content }) => ({ role, content }));
    history.push({ role: 'user', content: q }, { role: 'assistant', content: 'Thinking…', pending: true });
    draw();
    try {
      const r = await api(`/api/sessions/${encodeURIComponent(d.id)}/ask`, { question: q, history: prior });
      Object.assign(history[history.length - 1], { content: r.text, pending: false });
    } catch (e) { Object.assign(history[history.length - 1], { content: 'Error: ' + e.message, pending: false }); }
    draw();
  };
  openModal(`<h3>Ask about this meeting</h3>
    <div class="kb-chat" id="askChat" style="height:46vh;padding:16px 4px"></div>
    <div class="inline-form" style="margin-top:12px"><input id="askInput" placeholder="e.g. Who is responsible for data maintenance?"/>
      <button class="btn primary" id="askGo">${ICON.send} Ask</button></div>
    <div class="modal-foot"><button class="btn secondary" id="mOk">Close</button></div>`, 'lg');
  $('#mOk').onclick = closeModal;
  $('#askGo').onclick = go;
  $('#askInput').onkeydown = (ev) => { if (ev.key === 'Enter') go(); };
  $('#askInput').focus();
  draw();
}

function openEditSummary() {
  const d = S.notesDetail;
  const s = d.summary || { overview: '', topics: [], actions: [], decisions: [], risks: [] };
  const actions = (s.actions || []).map((a) => ({ ...a, status: statusCanon(a.status) }));
  const actionRow = (a, i) => `<div class="edit-action" data-i="${i}">
      <input type="text" class="a-task" value="${esc(a.task)}" placeholder="Task"/>
      <input type="text" class="a-owner" value="${esc(a.owner === '—' ? '' : a.owner)}" placeholder="Owner"/>
      <input type="text" class="a-due" value="${esc(a.due === '—' ? '' : a.due)}" placeholder="Due"/>
      <select class="a-status">${[['未开始', 'Not started'], ['进行中', 'In progress'], ['已完成', 'Done']].map(([v, l]) =>
        `<option value="${v}" ${a.status === v ? 'selected' : ''}>${l}</option>`).join('')}</select>
      <button class="icon-btn a-del" title="Remove" type="button">${ICON.trash}</button></div>`;
  openModal(`<h3>Edit meeting notes</h3><p class="modal-sub">Changes are saved to summary.json and summary.md.</p>
    <div class="field"><span class="field-label">Overview</span><textarea id="eOverview" rows="4">${esc(s.overview || '')}</textarea></div>
    <div class="field"><span class="field-label">Key topics <em>one per line · Title | details</em></span>
      <textarea id="eTopics" rows="4">${esc((s.topics || []).map((t) => `${t.title} | ${t.detail}`).join('\n'))}</textarea></div>
    <div class="form-grid">
      <div class="field"><span class="field-label">Decisions <em>one per line</em></span><textarea id="eDecisions" rows="4">${esc((s.decisions || []).join('\n'))}</textarea></div>
      <div class="field"><span class="field-label">Risks &amp; issues <em>one per line</em></span><textarea id="eRisks" rows="4">${esc((s.risks || []).join('\n'))}</textarea></div>
    </div>
    <div class="field"><span class="field-label">Action items</span>
      <div id="eActions">${actions.map(actionRow).join('')}</div>
      <button class="btn ghost sm" id="eAddAction" type="button" style="align-self:flex-start">${ICON.plus} Add action item</button></div>
    <div class="modal-foot"><button class="btn secondary" id="mCancel">Cancel</button><button class="btn primary" id="mOk">Save changes</button></div>`, 'lg');
  const sync = () => {
    actions.length = 0;
    $$('#eActions [data-i]').forEach((row) => actions.push({
      task: $('.a-task', row).value, owner: $('.a-owner', row).value, due: $('.a-due', row).value, status: $('.a-status', row).value,
    }));
  };
  const redraw = () => { $('#eActions').innerHTML = actions.map(actionRow).join(''); bind(); };
  const bind = () => $$('.a-del').forEach((b) => (b.onclick = () => { sync(); actions.splice(Number(b.closest('[data-i]').dataset.i), 1); redraw(); }));
  bind();
  $('#eAddAction').onclick = () => { sync(); actions.push({ task: '', owner: '', due: '', status: '未开始' }); redraw(); };
  $('#mCancel').onclick = closeModal;
  $('#mOk').onclick = async () => {
    const lines = (id) => $(id).value.split('\n').map((l) => l.trim()).filter(Boolean);
    const next = {
      overview: $('#eOverview').value.trim(),
      topics: lines('#eTopics').map((l) => {
        const p = l.split(/\s*[|｜]\s*/);
        return { title: (p[0] || '').trim(), detail: p.slice(1).join(' | ').trim() };
      }),
      decisions: lines('#eDecisions'),
      risks: lines('#eRisks'),
      actions: $$('#eActions [data-i]').map((row) => ({
        task: $('.a-task', row).value.trim(),
        owner: $('.a-owner', row).value.trim() || '—',
        due: $('.a-due', row).value.trim() || '—',
        status: $('.a-status', row).value,
      })).filter((a) => a.task),
      participants: s.participants || [],
    };
    try {
      const r = await api(`/api/sessions/${encodeURIComponent(d.id)}/summary/edit`, { summary: next });
      S.notesDetail = r.session; closeModal(); renderNotes(); toast('Notes saved');
    } catch (e) { toast(e.message, true); }
  };
}



// =====================================================================
// Trash & import
// =====================================================================
async function openTrashModal() {
  const render = async () => {
    const r = await api('/api/trash');
    const items = r.items || [];
    S.trashCount = items.length;
    $('#trashBadge').textContent = S.trashCount || '';
    openModal(`<h3>Trash</h3>
      <p class="modal-sub">Deleted meetings are kept in recordings/.trash until you remove them permanently.</p>
      <div>${items.map((it) => `<div class="trash-row">
          <div><b>${esc(it.title)}</b><div class="muted sm">Deleted ${esc(fmtDateTime(it.deleted_at))}</div></div>
          <div style="display:flex;gap:6px"><button class="btn secondary sm t-restore" data-id="${esc(it.id)}">Restore</button>
            <button class="btn danger-ghost sm t-purge" data-id="${esc(it.id)}">Delete forever</button></div>
        </div>`).join('') || emptyState('archive', 'Trash is empty', 'Meetings you delete appear here.')}</div>
      <div class="modal-foot">${items.length ? '<button class="btn danger-ghost left" id="mEmpty">Empty trash</button>' : ''}
        <button class="btn secondary" id="mOk">Close</button></div>`);
    $('#mOk').onclick = closeModal;
    const emp = $('#mEmpty');
    if (emp) emp.onclick = async () => {
      const ok = await confirmDialog({ title: 'Empty trash?', body: 'All meetings in the trash are permanently deleted. This can’t be undone.', okText: 'Empty trash', danger: true });
      if (!ok) return render();
      await api('/api/trash/empty', {}); toast('Trash emptied'); render();
    };
    $$('.t-restore').forEach((b) => (b.onclick = async () => {
      try { await api(`/api/trash/${encodeURIComponent(b.dataset.id)}/restore`, {}); toast('Meeting restored'); await loadHistory(); render(); }
      catch (e) { toast(e.message, true); }
    }));
    $$('.t-purge').forEach((b) => (b.onclick = async () => {
      try { await api(`/api/trash/${encodeURIComponent(b.dataset.id)}/purge`, {}); toast('Permanently deleted'); render(); }
      catch (e) { toast(e.message, true); }
    }));
  };
  render().catch((e) => toast(e.message, true));
}

function openImportModal() {
  openModal(`<h3>Import audio</h3>
    <p class="modal-sub">16-bit WAV, MP3, M4A or OGG · up to 4 GiB. Formats other than WAV require FFmpeg. Transcribed meetings are included when knowledge indexing is enabled.</p>
    <div class="field"><span class="field-label">Audio file</span><input id="impFile" type="file" accept=".wav,.mp3,.m4a,.ogg" /></div>
    <div class="field"><span class="field-label">Meeting title <em>defaults to the file name</em></span><input id="impTitle" type="text" placeholder="e.g. Project retrospective" /></div>
    <label class="check"><input type="checkbox" id="impAutoProcess" checked /> Transcribe now and generate notes if enabled</label>
    <div class="modal-foot"><button class="btn secondary" id="mCancel">Cancel</button><button class="btn primary" id="mOk">${ICON.upload} Import</button></div>`);
  $('#mCancel').onclick = closeModal;
  $('#mOk').onclick = async () => {
    const f = $('#impFile').files && $('#impFile').files[0];
    if (!f) return toast('Choose an audio file first', true);
    if (!f.size || f.size > 4 * 1024 ** 3) return toast('Choose a non-empty file up to 4 GiB', true);
    const btn = $('#mOk');
    btn.disabled = true; btn.textContent = 'Importing…';
    try {
      const process = $('#impAutoProcess').checked;
      const query = new URLSearchParams({ title: $('#impTitle').value.trim(), filename: f.name, process: process ? '1' : '0' });
      const r = await api('/api/sessions/import?' + query, f);
      closeModal();
      toast(process ? 'Imported — transcribing in the background…' : 'Audio imported');
      await refreshSessions();
      openMeeting(r.session.id, { tab: process ? 'summary' : 'details' });
      if (process) S.processing.add(r.session.id);
    } catch (e) {
      toast(e.message, true);
      btn.disabled = false; btn.innerHTML = `${ICON.upload} Import`;
    }
  };
}

// =====================================================================
// Knowledge
// =====================================================================
function showKbTab(tab) {
  S.kbTab = tab;
  $$('#kbTabs .tab').forEach((t) => t.classList.toggle('active', t.dataset.kbtab === tab));
  $$('.kb-pane').forEach((p) => p.classList.toggle('hidden', p.dataset.kbpane !== tab));
  if (tab === 'search' && !S.kbHits.length && !$('#kbHits').children.length) {
    $('#kbHits').innerHTML = emptyState('search', 'Search your knowledge', 'Find knowledge pages and original quotes. Click a result to open the source.');
  }
}

async function loadWiki() {
  try {
    const w = await api('/api/wiki');
    if (S.view !== 'kb') return;
    if (!S.wikiStatus || S.wikiStatus.mode !== w.mode || !$('#wikiModeCards input:checked')) {
      $('#wikiMode').value = w.mode;
      $$('#wikiModeCards input').forEach((r) => { r.checked = r.value === w.mode; });
    }
    if (S.wikiStatus && S.wikiStatus.scope !== w.scope) {
      S.kbHistory = []; S.kbHits = [];
      $('#kbChat').replaceChildren(); $('#kbHits').replaceChildren();
      renderChatWelcome();
    }
    S.wikiStatus = w;
    $('#wikiStatus').textContent = w.mode === 'off' ? 'Indexing is off'
      : [w.engine, w.busy ? 'Updating…' : `${w.meetings} meeting${w.meetings === 1 ? '' : 's'} · ${w.materials || 0} document${w.materials === 1 ? '' : 's'}`, w.note].filter(Boolean).join(' · ');
    const progress = w.learning;
    $('#wikiLearning').classList.toggle('hidden', !progress);
    if (progress) {
      const enabled = w.mode === 'learn';
      $('#wikiLearnState').textContent = enabled
        ? [progress.state, `${progress.completed} of ${progress.total} sources`].filter(Boolean).join(' · ')
        : `${progress.state}. Switch to Auto-summarize to extract knowledge.`;
      for (const button of $$('#wikiLearnKinds button')) {
        const kind = button.dataset.kind;
        button.querySelector('span').textContent = enabled ? progress.counts[kind] : '—';
        button.disabled = !enabled || !progress.counts[kind];
        button.onclick = () => { $('#wikiKind').value = kind; $('#kbSearch').value = ''; showKbTab('search'); kbSearch(); };
      }
      $('#wikiLearnTime').textContent = progress.last_success
        ? 'Last summarized ' + new Date(progress.last_success * 1000).toLocaleString('en-US')
        : enabled ? 'No summaries generated for the selected sources yet.' : '';
      if (enabled && progress.without_cards) {
        $('#wikiLearnTime').textContent += ' · Sources with no extracted knowledge: ' + progress.without_cards;
      }
      if (enabled && w.meetings && progress.completed && !progress.counts.person) {
        $('#wikiLearnTime').textContent += ' · To attribute approaches, identify speakers in Meetings → Speakers. Only supported observations are saved.';
      }
    }
    if (w.mode !== 'off') S.wikiTimer = setTimeout(loadWiki, 4000);
  } catch (e) { toast(e.message, true); }
}

function renderChatWelcome() {
  const chat = $('#kbChat');
  if (chat.children.length && !chat.querySelector('.chat-welcome')) return;
  chat.innerHTML = `<div class="chat-welcome"><div class="cw-ico">${ICON.spark}</div>
    <h3>Ask your meetings</h3>
    <p>Answers cite relevant knowledge pages and original quotes, and fall back to your most recent meetings.</p>
    <div class="suggestions">${['What risks were raised last week?', 'Summarize decisions about the launch', 'Which questions keep coming up?', 'What did we agree on pricing?']
      .map((q) => `<button class="suggestion" type="button">${q}</button>`).join('')}</div></div>`;
  $$('#kbChat .suggestion').forEach((b) => (b.onclick = () => { $('#kbQuestion').value = b.textContent; kbAsk(); }));
}

async function kbSearch() {
  const q = $('#kbSearch').value.trim();
  const kind = $('#wikiKind').value;
  const scope = S.wikiStatus && S.wikiStatus.scope;
  try {
    let hits = [];
    const mode = S.wikiStatus && S.wikiStatus.mode;
    if (mode !== 'off') hits = (await api('/api/wiki/search', { query: q, kind })).hits;
    if (!hits.length && q && !kind && mode === 'off') hits = (await api('/api/kb/search', { q })).hits;
    if (scope !== (S.wikiStatus && S.wikiStatus.scope)) return;
    S.kbHits = hits;
    $('#kbHits').innerHTML = hits.length ? hits.map((h) => `
      <article class="kb-hit">
        ${h.finding ? `<strong>${esc(h.topic)}</strong><div class="finding">${esc(h.finding)}</div>` : ''}
        ${(h.evidence || [h]).map((r) => `<button class="wiki-source" data-id="${esc(r.session_id || h.session_id)}" data-start="${Number(r.start)}">
          <span class="h">${esc(r.title || h.title)} · ${esc(speakerLabel(r.speaker))} · ${r.paragraph ? 'Paragraph ' + Number(r.paragraph) : hms(r.start)}</span>
          <span class="t">${esc(r.text)}</span></button>`).join('')}
      </article>`).join('') : emptyState('search', 'No results', mode === 'off' && kind ? 'Turn on indexing in “Sources & indexing” to search knowledge pages.' : 'Try different keywords.');
    $$('.wiki-source').forEach((el) => (el.onclick = () => {
      if (el.dataset.id.startsWith('material-')) { readMaterial(el.dataset.id); return; }
      openMeeting(el.dataset.id, { tab: 'transcript', jump: { id: el.dataset.id, start: Number(el.dataset.start) } });
    }));
  } catch (e) { toast(e.message, true); }
}

async function kbAsk() {
  const q = $('#kbQuestion').value.trim();
  if (!q) return;
  const chat = $('#kbChat');
  const w = chat.querySelector('.chat-welcome'); if (w) w.remove();
  const qEl = document.createElement('div'); qEl.className = 'bubble q'; qEl.textContent = q;
  const aEl = document.createElement('div'); aEl.className = 'bubble a thinking'; aEl.textContent = 'Thinking…';
  chat.append(qEl, aEl);
  chat.scrollTop = chat.scrollHeight;
  $('#kbQuestion').value = '';
  const hist = S.kbHistory.slice(-6);
  const scope = S.wikiStatus && S.wikiStatus.scope;
  try {
    const r = await api('/api/kb/ask', { question: q, history: hist, scope });
    aEl.classList.remove('thinking');
    if ((S.wikiStatus && S.wikiStatus.scope) !== r.scope) { aEl.textContent = 'The knowledge scope changed — please ask again.'; clearTimeout(S.wikiTimer); loadWiki(); return; }
    aEl.textContent = r.text;
    S.kbHistory.push({ role: 'user', content: q }, { role: 'assistant', content: r.text });
  } catch (e) {
    aEl.classList.remove('thinking');
    aEl.textContent = 'Error: ' + e.message;
  }
  chat.scrollTop = chat.scrollHeight;
}

// =====================================================================
// Settings
// =====================================================================
const SET_TABS = [
  ['ai', 'AI model', 'spark'],
  ['voice', 'Speech & transcription', 'mic'],
  ['speakers', 'Speakers', 'users'],
  ['output', 'Display & notes', 'doc'],
  ['privacy', 'Data & privacy', 'shield'],
];

async function loadSettings() {
  try {
    const r = await api('/api/settings');
    if (S.view !== 'settings') return;
    S.settings = r.settings;
    S.settingsDraft = {};
    const d = await api('/api/devices').catch(() => ({ loopbacks: [], mics: [] }));
    if (S.view !== 'settings') return;
    S.devices = { loopbacks: d.loopbacks, mics: d.mics, default_sys: d.default_sys, default_mic: d.default_mic };
    renderSettings();
  } catch (e) { toast(e.message, true); }
}

function mergePatch(dst, src) {
  for (const [k, v] of Object.entries(src || {})) {
    if (k !== 'replacements' && v && typeof v === 'object' && !Array.isArray(v)) {
      dst[k] = Object.assign({}, dst[k] || {}, v);
    } else if (v !== undefined) {
      dst[k] = v;
    }
  }
  return dst;
}

function collectTabPatch() {
  const patch = {};
  const val = (id) => { const e = $('#' + id); return e ? e.value : undefined; };
  const chk = (id) => { const e = $('#' + id); return e ? e.checked : undefined; };
  if ($('#sModel') && S.settings) {
    patch.llm = {
      ...llmDraft(), note_chars: Number(val('sNoteChars')), custom_prompt: val('sCustom'),
      live_insights: chk('sLiveIns'), auto_actions: chk('sAutoActions'),
      auto_issues: chk('sAutoIssues'), correct_terms: chk('sCorrect'),
    };
  }
  if ($('#sBackend')) {
    patch.asr = { backend: val('sBackend'), language: val('sLang'), cpu_threads: Number(val('sThreads')) };
    patch.asr.cloud_refine = val('sRefinement') === 'gpt';
    if (patch.asr.cloud_refine && val('sTranscriptionKey')) patch.asr.session_key = val('sTranscriptionKey');
    patch.realtime = { enabled: chk('sRealtime'), backend: val('sLiveBackend'), max_segment_seconds: Number(val('sMaxSeg')) };
    patch.audio = { sample_rate: Number(val('sRate')) };
    patch.hotwords = (S.hotwords || []).slice();
    patch.replacements = Object.fromEntries(S.replacements);
    if (val('sSysDev')) { S.devices.default_sys = val('sSysDev'); localStorage.setItem('dev_sys', val('sSysDev')); }
    if (val('sMicDev')) { S.devices.default_mic = val('sMicDev'); localStorage.setItem('dev_mic', val('sMicDev')); }
  }
  if ($('#sMicLabel')) {
    patch.speakers = { mic_label: val('sMicLabel'), remote_prefix: val('sRemotePrefix') };
    patch.realtime = Object.assign(patch.realtime || {}, { speaker_threshold: Number(val('sSpkThr')) });
    patch.diarization = { recognize_profiles: chk('sProfiles'), community: chk('sCommunity'), diarize_mic: chk('sDiarMic') };
  }
  if ($('#sFont')) {
    patch.ui = { font_size: Number(val('sFont')), auto_summary: chk('sAutoSum') };
    patch.llm = { detail: ['concise', 'standard', 'detailed'][Number(val('sDetail'))], output_language: val('sOutLang') };
    patch.audio = { output_dir: val('sOutDir') };
  }
  return patch;
}

function stashSettingsTab() {
  if (!S.settings) return;
  const cur = collectTabPatch();
  mergePatch(S.settingsDraft, cur);
  if (cur.llm) {
    Object.assign(S.settings.llm, cur.llm);
    const pv = cur.llm.provider && S.settings.llm.providers && S.settings.llm.providers[cur.llm.provider];
    if (pv) {
      if (cur.llm.model !== undefined) pv.model = cur.llm.model;
      if (cur.llm.base_url !== undefined) pv.base_url = cur.llm.base_url;
      if (cur.llm.proxy !== undefined) pv.proxy = cur.llm.proxy;
    }
  }
  for (const sec of ['asr', 'realtime', 'audio', 'speakers', 'diarization', 'ui']) {
    if (cur[sec]) Object.assign(S.settings[sec] || (S.settings[sec] = {}), cur[sec]);
  }
  if (cur.hotwords) S.settings.hotwords = cur.hotwords.slice();
  if (cur.replacements) S.settings.replacements = cur.replacements;
}

const sw = (id, on) => `<label class="switch"><input type="checkbox" id="${id}" ${on ? 'checked' : ''}><span></span></label>`;
const srow = (label, sub, control, opts = {}) => `<div class="row ${opts.top ? 'top' : ''} ${opts.cls || ''}" ${opts.id ? `id="${opts.id}"` : ''}>
  <label class="row-label" ${opts.for ? `for="${opts.for}"` : ''}>${label}${sub ? `<small>${sub}</small>` : ''}</label>
  <div class="row-control ${opts.end ? 'end' : ''}">${control}</div></div>`;
const panel = (title, sub, rows) => `<section class="card panel"><div class="panel-hd"><h3>${title}</h3>${sub ? `<p>${sub}</p>` : ''}</div>${rows}</section>`;
const opt = (v, label, cur) => `<option value="${esc(v)}" ${String(cur) === String(v) ? 'selected' : ''}>${esc(label)}</option>`;

function modelsHtml(ms) {
  if (!ms || !ms.items) return '<span class="muted">Unknown</span>';
  return `<div class="model-list">${ms.items.map((it) => `
    <div class="model-row"><span>${esc(it.label)}${it.required ? '' : ' <span class="muted sm">optional</span>'}</span>
      <span class="badge ${it.exists ? 'ok' : (it.required ? 'warn' : '')}">${it.exists ? 'Installed' : 'Missing'}</span></div>`).join('')}</div>`;
}

function bindVoiceLibrary() {
  const list = $('#voiceList');
  function show({ profiles }) {
    list.innerHTML = profiles.map(p => srow(esc(p.name), p.samples + ' sample(s)' +
      (p.model !== S.settings.diarization.embedding ? ' · Different model. Delete and enroll again to match.' : ''),
      `<button type="button" class="btn secondary sm" data-profile="${esc(p.id)}">Delete</button>`)).join('')
      || '<p class="muted sm">No saved voices. Open a meeting → Speakers → Identify or merge to save a sample with consent.</p>';
  }
  api('/api/voices/list', {}).then(show).catch(e => toast(e.message, true));
  list.onclick = async e => {
    const id = e.target.dataset.profile;
    if (!id || !confirm('Delete this voiceprint? Existing meeting text keeps its names.')) return;
    try { show(await api('/api/voices/delete', { id })); }
    catch (err) { toast(err.message, true); }
  };
  if (!$('#voiceEnroll')) return;
  $('#voiceEnroll').onclick = async e => {
    const name = $('#voiceName').value.trim();
    const file = $('#voiceFile').files[0];
    if (!name || !file || !$('#voiceConsent').checked || file.size > 8 * 1024 ** 2)
      return toast('Enter a name, choose a WAV under 8 MB and confirm consent.', true);
    const button = e.currentTarget;
    button.disabled = true;
    try {
      const audio = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result.split(',')[1]);
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(file);
      });
      show(await api('/api/voices/enroll', { name, audio, consent: true }));
      $('#voiceConsent').checked = false;
      $('#voiceName').value = $('#voiceFile').value = '';
      toast('Local voice profile saved');
    } catch (err) { toast(err.message, true); }
    finally { button.disabled = false; }
  };
}

function renderSettings() {
  stopSettingsProbe();
  const st = S.settings;
  const nav = $('#settingsNav');
  nav.innerHTML = SET_TABS.map(([key, label, ic]) =>
    `<button type="button" class="snav" data-stab="${key}" aria-pressed="${key === S.setTab}">${ICON[ic]}${label}</button>`).join('');
  nav.onclick = (e) => {
    const b = e.target.closest('[data-stab]');
    if (!b || S.setTab === b.dataset.stab) return;
    stashSettingsTab();
    S.setTab = b.dataset.stab;
    renderSettings();
  };
  $('#saveBar').classList.toggle('hidden', S.setTab === 'privacy');
  $('#btnSaveSettings').onclick = () => saveSettings(false);
  const main = $('#settingsMain');

  if (S.setTab === 'ai') {
    if (!st.llm.providers) { main.innerHTML = panel('AI model', 'Restart Meeting Copilot to use the new AI model settings.', ''); return; }
    const providers = Object.entries(st.llm.providers);
    main.innerHTML = panel('Model provider', 'Used for meeting notes, the live copilot and knowledge summarization.',
      srow('Provider', 'Pick a hosted provider or your company gateway.', `
        <div style="width:100%"><div class="provider-grid" id="providerGrid">${providers.map(([id, p]) =>
          `<button type="button" class="provider" data-pv="${esc(id)}"><span class="pv-ico">${esc(initials(p.label))}</span><span>${esc(p.label)}</span></button>`).join('')}</div>
        <select id="sProvider" class="hidden">${providers.map(([id, p]) => opt(id, p.label, st.llm.provider)).join('')}</select></div>`, { top: true, cls: 'stack' }) +
      srow('Gateway URL', 'OpenAI-compatible endpoint.', '<input id="sBaseUrl" class="input" placeholder="https://gateway.example.com/v1"/>', { id: 'sGatewayRow', for: 'sBaseUrl' }) +
      srow('Model', 'Use the API model ID from your provider, or load available IDs.', `<div style="width:100%;max-width:440px">
        <div class="inline-form"><input id="sModel" class="input" type="text" list="sModelList" name="llm_model_id" autocomplete="off" spellcheck="false" placeholder="e.g. deepseek-flash or gpt-4.1-mini"/>
          <button class="btn secondary sm" id="btnFetchModels" type="button" title="Fetch supported model IDs from provider">Load models</button></div>
        <datalist id="sModelList"></datalist>
        <div class="model-chips" id="sModelChips"></div></div>`, { top: true, for: 'sModel' }) +
      srow('API key', '<span id="sKeyTarget"></span>', '<input id="sApiKey" class="input" type="password" name="llm_token_secret" autocomplete="off" spellcheck="false"/>', { for: 'sApiKey' }) +
      srow('Notes batch size', 'Transcript characters per request. Use smaller batches for short-context models.', `<input type="number" class="input" id="sNoteChars" min="512" max="24000" value="${esc(st.llm.note_chars || 3200)}"/>`) +
      srow('Network proxy', 'Only if your network requires one.', '<input id="sProxy" class="input" placeholder="http://host:3128"/>', { id: 'sProxyRow', for: 'sProxy' }) +
      srow('Connection', 'Tests question generation with a short example.', `<button class="btn secondary sm" id="btnTestLLM" type="button">${ICON.bolt} Test connection</button><span class="test-state" id="llmState" role="status"></span>`)) +
      panel('Meeting assistant', 'Control what the AI does during and after meetings.',
        srow('Live copilot questions', 'Sends recent transcript text to suggest follow-up questions during meetings.', sw('sLiveIns', st.llm.live_insights), { end: true, for: 'sLiveIns' }) +
        srow('Extract action items', 'Identify tasks, owners and due dates.', sw('sAutoActions', st.llm.auto_actions), { end: true, for: 'sAutoActions' }) +
        srow('Flag risks & issues', 'Surface open questions and risks.', sw('sAutoIssues', st.llm.auto_issues), { end: true, for: 'sAutoIssues' }) +
        srow('Hot-word correction', 'Use AI to fix homophones based on your hot-word list.', sw('sCorrect', st.llm.correct_terms), { end: true, for: 'sCorrect' }) +
        srow('Custom instructions', 'Extra guidance for meeting notes.', `<textarea id="sCustom" class="input" rows="3" placeholder="e.g. Emphasize deadlines and owners">${esc(st.llm.custom_prompt)}</textarea>`, { top: true, for: 'sCustom' }));
    const provider = $('#sProvider'), model = $('#sModel'), message = $('#llmState');
    let revision = 0;
    const selectProvider = () => {
      const p = st.llm.providers[provider.value];
      $$('#providerGrid .provider').forEach((b) => b.classList.toggle('active', b.dataset.pv === provider.value));
      $('#sGatewayRow').classList.toggle('hidden', provider.value !== 'custom');
      $('#sProxyRow').classList.toggle('hidden', provider.value !== 'custom');
      $('#sBaseUrl').value = p.base_url;
      $('#sProxy').value = p.proxy;
      $('#sProxy').placeholder = p.has_proxy && !p.proxy ? 'Configured — leave blank to keep' : 'http://host:3128';
      const draft = S.settingsDraft.llm;
      $('#sApiKey').value = draft?.provider === provider.value && draft.base_url === p.base_url ? draft.api_key || '' : '';
      let host = '';
      try { host = new URL(p.base_url).hostname; } catch (e) { /* custom */ }
      $('#sKeyTarget').textContent = provider.value === 'custom' ? 'Provided by your gateway administrator.' : host ? `Official endpoint · ${host}` : '';
      $('#sApiKey').placeholder = p.has_key ? 'Configured — leave blank to keep' : 'Paste the API key for this provider';
      model.value = p.model || '';
      $('#sModelList').innerHTML = '';
      $('#sModelChips').innerHTML = '';
      message.textContent = ''; message.className = 'test-state';
      revision++;
    };
    provider.value = st.llm.provider;
    selectProvider();
    $$('#providerGrid .provider').forEach((b) => (b.onclick = () => { if (provider.value !== b.dataset.pv) { provider.value = b.dataset.pv; selectProvider(); } }));
    for (const input of [model, $('#sApiKey'), $('#sBaseUrl'), $('#sProxy')]) {
      input.addEventListener('input', () => {
        revision++;
        if (input.id === 'sBaseUrl') {
          $('#sApiKey').value = '';
          $('#sModelList').innerHTML = $('#sModelChips').innerHTML = '';
        }
        message.textContent = '';
        $$('#sModelChips .model-chip').forEach((c) => c.classList.toggle('active', c.dataset.m === model.value.trim()));
      });
    }
    $('#btnFetchModels').onclick = async () => {
      const btn = $('#btnFetchModels'), ticket = revision;
      btn.disabled = true; btn.textContent = 'Loading…';
      try {
        const r = await api('/api/llm/models', llmDraft());
        if (!btn.isConnected || ticket !== revision) return;
        const ids = (r.models || []).slice(0, 24);
        $('#sModelList').innerHTML = ids.map((id) => `<option value="${esc(id)}"></option>`).join('');
        $('#sModelChips').innerHTML = ids.map((id) =>
          `<button type="button" class="model-chip ${id === model.value.trim() ? 'active' : ''}" data-m="${esc(id)}">${esc(id)}</button>`).join('');
        $$('#sModelChips .model-chip').forEach((c) => (c.onclick = () => {
          model.value = c.dataset.m;
          revision++; message.textContent = '';
          $$('#sModelChips .model-chip').forEach((x) => x.classList.toggle('active', x === c));
        }));
        if (!ids.length) toast('Provider returned an empty model list');
      } catch (e) { if (btn.isConnected && ticket === revision) toast(e.message, true); }
      finally { btn.disabled = false; btn.textContent = 'Load models'; }
    };
    $('#btnTestLLM').onclick = async () => {
      if (!model.value.trim()) { message.textContent = 'Enter a model name first'; message.className = 'test-state err'; model.focus(); return; }
      const ticket = ++revision;
      message.textContent = 'Testing…'; message.className = 'test-state';
      try {
        const r = await api('/api/llm/test', llmDraft());
        if (ticket !== revision) return;
        message.textContent = `Questions OK · ${r.seconds}s`; message.className = 'test-state ok';
      } catch (e) { if (ticket === revision) { message.textContent = e.message; message.className = 'test-state err'; } }
    };
  } else if (S.setTab === 'voice') {
    const rt = st.realtime.backend;
    main.innerHTML = panel('Audio devices', 'Defaults for new meetings. You can still change them on Home.',
      srow('Microphone', 'The level bar should move when you speak.', `<div style="width:100%;max-width:440px">
        <select id="sMicDev" class="input">${S.devices.mics.map((d) => opt(d.id, d.name)).join('') || '<option value="">No microphone found</option>'}</select>
        <div class="meter"><div class="meter-fill" id="sMicMeter"></div></div></div>`, { for: 'sMicDev' }) +
      srow('System audio', 'Usually the loopback of your default speakers.', `<select id="sSysDev" class="input">${S.devices.loopbacks.map((d) => opt(d.id, d.name)).join('') || '<option value="">No loopback device</option>'}</select>`, { for: 'sSysDev' }) +
      srow('Sample rate', '', `<select id="sRate" class="input">${opt(48000, '48 kHz (recommended)', st.audio.sample_rate)}${opt(44100, '44.1 kHz', st.audio.sample_rate)}</select>`, { for: 'sRate' })) +
      panel('Recognition', 'Choose the speech engines used during and after meetings.',
        srow('Live transcription', 'Show captions while recording.', sw('sRealtime', st.realtime.enabled), { end: true, for: 'sRealtime' }) +
        srow('Live engine', 'Runs locally while the meeting is in progress.', `<select id="sLiveBackend" class="input">
          ${opt('qwen3-asr-0.6b', 'Qwen3-ASR 0.6B', rt)}${opt('sensevoice', 'SenseVoice', rt)}
          ${opt('whisper', 'Whisper — English & multilingual (downloads on first use)', rt)}${opt('paraformer', 'Paraformer — Chinese', rt)}</select>`, { for: 'sLiveBackend' }) +
        srow('Post-meeting engine', 'Re-transcribes the full recording for accuracy.', `<select id="sBackend" class="input">
          ${opt('qwen3-asr-1.7b', 'Qwen3-ASR 1.7B · run setup_models.py --large first', st.asr.backend)}
          ${opt('qwen3-asr-0.6b', 'Qwen3-ASR 0.6B', st.asr.backend)}
          ${opt('sensevoice', 'SenseVoice — recommended for Chinese & mixed speech', st.asr.backend)}
          ${opt('paraformer', 'Paraformer — Chinese only', st.asr.backend)}
          ${opt('whisper', 'Whisper large-v3-turbo — strongest for English, slower', st.asr.backend)}</select>`, { for: 'sBackend' }) +
        srow('Language', '', `<select id="sLang" class="input">${opt('auto', 'Auto-detect', st.asr.language)}${opt('zh', 'Chinese (Mandarin)', st.asr.language)}${opt('en', 'English', st.asr.language)}</select>`, { for: 'sLang' }) +
        srow('Cloud refinement', 'GPT Transcribe sends speech segments to OpenAI after the meeting (billed per use). The local transcript is kept if it fails.', `<select id="sRefinement" class="input">
          <option value="local">Local models only</option>
          <option value="gpt" ${st.asr.cloud_refine === undefined ? 'disabled' : ''} ${st.asr.cloud_refine ? 'selected' : ''}>GPT Transcribe (${st.asr.cloud_refine === undefined ? 'restart required' : 'cloud'})</option></select>`, { top: true, for: 'sRefinement' }) +
        srow('OpenAI API key', 'Kept for this session only. For permanent use set OPENAI_API_KEY.', `<input type="password" class="input" name="asr_token_secret" autocomplete="off" spellcheck="false" id="sTranscriptionKey" placeholder="${st.asr.has_transcription_key ? 'Configured — leave blank to keep' : 'sk-…'}">`, { id: 'transcriptionKeyRow', cls: st.asr.cloud_refine ? '' : 'hidden', for: 'sTranscriptionKey' }) +
        srow('Hot words', 'Hints for Qwen and Whisper. AI correction sends this list to the configured model. Import one term per cell or use a “hotword” column.', `<div class="vocabulary">
          <div class="hotwords-box" id="hwBox"></div>
          <div class="inline-form"><input id="hwInput" class="input sm" placeholder="Add a hot word"/><button class="btn secondary sm" id="hwAdd" type="button">Add</button></div>
          <div class="inline-form"><input type="file" id="hwFile" hidden accept=".csv,text/csv"/>
            <button class="btn secondary sm" id="hwImport" type="button">${ICON.upload} Import CSV</button>
            <span class="muted sm" id="hwCount" aria-live="polite"></span></div></div>`, { top: true }) +
        srow('Auto-replace', 'Apply exact, case-sensitive corrections to live speech, refined transcripts and imported audio. You can also select text in a transcript and click Replace.', `<div class="vocabulary">
          <div id="ruleList" class="hotwords-box"></div>
          <div class="inline-form"><input class="input sm" id="ruleOld" maxlength="128" placeholder="Heard" aria-label="Heard"/>
            → <input class="input sm" id="ruleNew" maxlength="128" placeholder="Correct" aria-label="Correct"/>
            <button type="button" class="btn secondary sm" id="addRule">Add</button></div></div>`, { top: true })) +
      panel('Local models', 'Speech and speaker models stored on this device.',
        srow('Status', 'Missing models? Run <span class="mono">python setup_models.py</span>.', `<div style="width:100%"><div id="settingsModels">${modelsHtml(st.info && st.info.models)}</div>
          <button class="btn secondary sm" id="btnRecheckModels" type="button" style="margin-top:10px">${ICON.refresh} Check again</button></div>`, { top: true }) +
        srow('CPU threads', 'More threads are faster but use more resources.', `<input id="sThreads" class="input" type="number" min="2" max="32" value="${esc(st.asr.cpu_threads)}" style="max-width:120px"/>`, { for: 'sThreads' }) +
        srow('Max segment length', 'Longer segments are split automatically.', `<input id="sMaxSeg" class="input" type="number" min="4" max="20" value="${esc(st.realtime.max_segment_seconds)}" style="max-width:120px"/><span class="muted sm">seconds</span>`, { for: 'sMaxSeg' }));
    for (const [select, stored, fallback] of [[$('#sSysDev'), 'dev_sys', S.devices.default_sys], [$('#sMicDev'), 'dev_mic', S.devices.default_mic]]) {
      const saved = localStorage.getItem(stored);
      if (saved && [...select.options].some((o) => o.value === saved)) select.value = saved;
      else if (fallback) select.value = fallback;
    }
    $('#sRefinement').onchange = (e) => $('#transcriptionKeyRow').classList.toggle('hidden', e.target.value !== 'gpt');
    S.hotwords = (st.hotwords || []).slice();
    const drawHw = () => {
      $('#hwCount').textContent = S.hotwords.length + ' total · UTF-8 or GB18030 · 1 MB';
      $('#hwBox').innerHTML = S.hotwords.map((w, i) => `<span class="hw">${esc(w)}<button data-i="${i}" type="button" title="Remove">×</button></span>`).join('') ||
        '<span class="muted sm" style="padding:4px">No hot words yet</span>';
      $$('#hwBox button').forEach((b) => (b.onclick = () => { S.hotwords.splice(Number(b.dataset.i), 1); drawHw(); }));
    };
    drawHw();
    const addHw = () => {
      const v = $('#hwInput').value.trim();
      if (v && !S.hotwords.includes(v)) { S.hotwords.push(v); drawHw(); }
      $('#hwInput').value = '';
    };
    $('#hwAdd').onclick = addHw;
    $('#hwInput').onkeydown = (e) => { if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); addHw(); } };
    const picker = $('#hwFile');
    $('#hwImport').onclick = () => picker.click();
    picker.onchange = async () => {
      const file = picker.files[0];
      picker.value = '';
      if (!file) return;
      if (!/\.csv$/i.test(file.name) || !file.size || file.size > 1024**2)
        return toast('Choose a non-empty CSV file up to 1 MB.', true);
      try {
        const result = await api('/api/hotwords/preview', file);
        if (!picker.isConnected) return;
        const before = S.hotwords.length;
        S.hotwords = [...new Set([...S.hotwords, ...result.hotwords])];
        drawHw();
        const added = S.hotwords.length - before;
        toast(!added ? 'No new hot words' :
          `Added ${added} hot word${added === 1 ? '' : 's'}. Review and save settings to apply.`);
      } catch (e) { toast(e.message, true); }
    };
    S.replacements = new Map(Object.entries(st.replacements || {}));
    const drawRules = () => {
      $('#ruleList').innerHTML = [...S.replacements].map(([old, replacement]) =>
        `<span class="hw">${esc(old)} → ${esc(replacement)}<button type="button" data-old="${esc(old)}" title="Remove">×</button></span>`
      ).join('') || '<span class="muted sm">No saved corrections</span>';
    };
    drawRules();
    $('#ruleList').onclick = e => {
      if (S.replacements.delete(e.target.dataset.old)) drawRules();
    };
    $('#addRule').onclick = () => {
      const old = $('#ruleOld').value.trim(), replacement = $('#ruleNew').value.trim();
      if (!old || !replacement || old === replacement) return toast('Enter two different terms.', true);
      S.replacements.set(old, replacement);
      $('#ruleOld').value = $('#ruleNew').value = '';
      drawRules();
    };
    $('#btnRecheckModels').onclick = async () => {
      try {
        const r = await api('/api/models/status');
        S.models = r.models;
        if (S.settings && S.settings.info) S.settings.info.models = r.models;
        $('#settingsModels').innerHTML = modelsHtml(r.models);
        renderModelBanner(); renderSystemCard();
        toast(r.models.ready ? 'All required models are installed' : 'Some models are still missing', !r.models.ready);
      } catch (e) { toast(e.message, true); }
    };
    const probeMic = async () => {
      stopSettingsProbe();
      const id = $('#sMicDev').value;
      if (!id) return;
      S.settingsProbeId = id;
      await api('/api/devices/probe/start', { id }).catch(() => {});
      S.settingsProbeTimer = setInterval(async () => {
        if (!$('#sMicMeter')) { stopSettingsProbe(); return; }
        try {
          const r = await api('/api/devices/probe/level?id=' + encodeURIComponent(id));
          $('#sMicMeter').style.width = Math.round((r.level || 0) * 100) + '%';
        } catch (e) { stopSettingsProbe(); }
      }, 200);
    };
    probeMic();
    $('#sMicDev').onchange = probeMic;
  } else if (S.setTab === 'speakers') {
    main.innerHTML = panel('Speaker identification', 'Remote voices are separated automatically. Enable microphone separation for shared meeting rooms.',
      srow('Your name', 'Used for a personal microphone when no saved voice matches.', `<input id="sMicLabel" class="input" value="${esc(st.speakers.mic_label)}"/>`, { for: 'sMicLabel' }) +
      srow('Remote speaker prefix', 'Remote speakers are named prefix A, prefix B, …', `<input id="sRemotePrefix" class="input" value="${esc(st.speakers.remote_prefix)}"/>`, { for: 'sRemotePrefix' }) +
      srow('Separation threshold', 'Higher values split voices into more speakers.', `<div class="range-row"><span>Loose</span>
        <input type="range" id="sSpkThr" min="0.3" max="0.8" step="0.05" value="${esc(st.realtime.speaker_threshold)}"/><span>Strict</span><b id="sSpkThrV">${esc(st.realtime.speaker_threshold)}</b></div>`, { for: 'sSpkThr' }) +
      srow('Community-1', 'Optional offline separation. Requires pyannote.audio 4 and a local model.', sw('sCommunity', st.diarization.community)) +
      srow('Separate voices on the microphone', 'Turn on when several people share one microphone.', sw('sDiarMic', st.diarization.diarize_mic), { end: true, for: 'sDiarMic' })) +
      panel('Local voice library', `${esc(st.diarization.embedding)} · ${st.diarization.vad ? 'Silero VAD' : 'Energy detection'}`,
        srow('Identify enrolled speakers', 'Save to enable for new meetings. Matched names appear in transcripts and may reach configured AI services.', sw('sProfiles', st.diarization.recognize_profiles)) +
        `<div id="voiceList"></div>` +
        (st.diarization.recognize_profiles ? srow('Enroll or add a sample', 'Use 5–45 seconds of one person speaking, PCM 16-bit WAV. Only the voiceprint is stored locally.',
          `<div style="display:grid;gap:10px;min-width:0"><input class="input" id="voiceName" placeholder="Unique display name" maxlength="64"/>
          <input id="voiceFile" type="file" accept=".wav" style="max-width:100%"/>
          <label><input type="checkbox" id="voiceConsent"/> This speaker consented to storage and cross-meeting recognition.</label>
          <button class="btn secondary" type="button" id="voiceEnroll">Save voiceprint</button></div>`) : '')) +
      panel('Recording meeting apps', 'Remote audio is captured from the system output — no meeting-app integration is needed.',
        srow('Microsoft Teams', 'Pick the loopback of the output device Teams plays to.', '<span class="badge">System loopback</span>', { end: true }) +
        srow('Zoom · Tencent Meeting · Google Meet', 'Anything you can hear through your speakers can be recorded.', '<span class="badge">System loopback</span>', { end: true }) +
        srow('Bluetooth headsets', 'Some headset microphones must be enabled in your OS sound settings first.', '<span class="badge warn">Check manually</span>', { end: true }));
    bindVoiceLibrary();
    $('#sSpkThr').oninput = (e) => { $('#sSpkThrV').textContent = e.target.value; };
  } else if (S.setTab === 'output') {
    main.innerHTML = panel('Live display', '',
      srow('Transcript text size', '', `<div class="range-row"><span>Small</span>
        <input type="range" id="sFont" min="13" max="20" step="1" value="${esc(st.ui.font_size || 15)}"/><span>Large</span><b id="sFontV">${esc(st.ui.font_size || 15)}</b></div>`, { for: 'sFont' })) +
      panel('Meeting notes', '',
        srow('Generate notes automatically', 'Create notes as soon as a meeting ends.', sw('sAutoSum', st.ui.auto_summary !== false), { end: true, for: 'sAutoSum' }) +
        srow('Level of detail', '', `<div class="range-row"><span>Concise</span>
          <input type="range" id="sDetail" min="0" max="2" step="1" value="${Math.max(0, ['concise', 'standard', 'detailed'].indexOf(st.llm.detail))}"/><span>Detailed</span></div>`, { for: 'sDetail' }) +
        srow('Notes language', '', `<select id="sOutLang" class="input">${opt('auto', 'Match the transcript', st.llm.output_language)}${opt('en', 'English', st.llm.output_language)}${opt('zh', 'Simplified Chinese', st.llm.output_language)}</select>`, { for: 'sOutLang' }) +
        srow('Storage folder', 'Relative to the app folder, or an absolute path.', `<input id="sOutDir" class="input mono" value="${esc(st.audio.output_dir)}"/>`, { for: 'sOutDir' }));
    $('#sFont').oninput = (e) => { $('#sFontV').textContent = e.target.value; document.documentElement.style.setProperty('--utt-font', e.target.value + 'px'); };
  } else if (S.setTab === 'privacy') {
    main.innerHTML = panel('Data & privacy', 'Recordings and live captions stay on this device.',
      srow('Speech processing', '', `<span class="badge ${st.asr.cloud_refine ? 'warn' : 'ok'}">${st.asr.cloud_refine ? 'Local live recognition · OpenAI refinement' : 'Local recognition & speaker separation'}</span>`) +
      srow('Text processing', 'Notes and live questions send transcript text to this endpoint.', `<span class="mono sm" style="overflow-wrap:anywhere">${esc(st.llm.base_url || 'Not configured')}</span>`, { top: true }) +
      srow('Recordings folder', '', `<span class="mono sm" style="overflow-wrap:anywhere">${esc(st.info.output_dir_abs)}</span>`, { top: true }) +
      srow('Stored meetings', 'Deleted meetings go to recordings/.trash.', `<span>${st.info.session_count} meetings · ${st.info.trash_count || 0} in trash</span>`)) +
      panel('About', '',
        srow('Version', '', '<span>Meeting Copilot 1.2</span>') +
        srow('Live engine', '', `<span>${esc(ENGINE_LABEL[st.realtime.backend] || st.realtime.backend || st.asr.backend)}</span>`) +
        srow('Speaker separation', '', '<span>pyannote-segmentation-3.0 + 3D-Speaker ERES2Net</span>') +
        srow('Models on disk', '', `<span>${st.info.models_size_gb} GB</span>`) +
        srow('Python', '', `<span class="mono">${esc(st.info.python)}</span>`) +
        srow('Platform', '', `<span class="mono">${esc(st.info.platform || S.platform)}</span>`));
  }
}

function llmDraft() {
  const provider = $('#sProvider').value;
  const saved = S.settings.llm.providers[provider];
  const proxy = $('#sProxy').value.trim();
  return {
    provider, model: $('#sModel').value.trim(),
    base_url: $('#sBaseUrl').value.trim(), api_key: $('#sApiKey').value || undefined,
    proxy: saved.has_proxy && !saved.proxy && !proxy ? undefined : proxy,
  };
}

async function saveSettings(silent) {
  const patch = mergePatch(mergePatch({}, S.settingsDraft), collectTabPatch());
  try {
    const r = await api('/api/settings', { settings: patch });
    S.settings = r.settings;
    S.settingsDraft = {};
    S.ui = r.settings.ui || S.ui;
    S.asr = r.settings.asr || S.asr;
    S.realtimeBackend = (r.settings.realtime && r.settings.realtime.backend) || S.realtimeBackend;
    S.llm = { enabled: !!r.settings.llm.enabled, model: r.settings.llm.model, live_insights: r.settings.llm.live_insights };
    if (patch.realtime?.enabled !== undefined) $('#optRealtime').checked = r.settings.realtime.enabled;
    if (patch.llm?.live_insights !== undefined) $('#optInsights').checked = S.llm.live_insights;
    if (r.settings.info && r.settings.info.models) { S.models = r.settings.info.models; renderModelBanner(); }
    applyFont();
    renderSystemCard();
    if (!silent) { toast('Settings saved'); renderSettings(); }
    return true;
  } catch (e) { toast('Couldn’t save: ' + e.message, true); return false; }
}

function applyFont() {
  const fs = (S.settings && S.settings.ui && S.settings.ui.font_size) || (S.ui && S.ui.font_size) || 15;
  document.documentElement.style.setProperty('--utt-font', fs + 'px');
}

// =====================================================================
// Modal, confirm, menu, command palette
// =====================================================================
function openModal(html, size) {
  closeMenu();
  $('#modalRoot').innerHTML = `<div class="modal-mask"><div class="modal ${size || ''}" role="dialog" aria-modal="true">${html}</div></div>`;
  $('.modal-mask').onmousedown = (e) => { if (e.target.classList.contains('modal-mask')) closeModal(); };
}
function closeModal() { $('#modalRoot').innerHTML = ''; }

function confirmDialog({ title, body, okText = 'Confirm', danger = false }) {
  return new Promise((resolve) => {
    openModal(`<h3>${esc(title)}</h3><p class="modal-sub">${esc(body)}</p>
      <div class="modal-foot"><button class="btn secondary" id="cfNo">Cancel</button>
      <button class="btn ${danger ? 'danger' : 'primary'}" id="cfYes">${esc(okText)}</button></div>`);
    $('#cfNo').onclick = () => { closeModal(); resolve(false); };
    $('#cfYes').onclick = () => { closeModal(); resolve(true); };
    $('#cfYes').focus();
  });
}

function openMenu(anchor, items) {
  closeMenu();
  const root = $('#menuRoot');
  root.innerHTML = `<div class="menu" role="menu">${items.map((it, i) => it.sep ? '<hr>' :
    `<button type="button" data-i="${i}" class="${it.danger ? 'danger' : ''}" ${it.disabled ? 'disabled style="opacity:.45;cursor:not-allowed"' : ''}>${ICON[it.icon] || ''}${esc(it.label)}</button>`).join('')}</div>`;
  const menu = root.firstElementChild;
  const r = anchor.getBoundingClientRect();
  const w = Math.max(220, menu.offsetWidth);
  menu.style.left = Math.max(8, Math.min(window.innerWidth - w - 8, r.right - w)) + 'px';
  const h = menu.offsetHeight;
  menu.style.top = (r.bottom + 6 + h > window.innerHeight ? r.top - h - 6 : r.bottom + 6) + 'px';
  $$('button[data-i]', menu).forEach((b) => (b.onclick = () => {
    const it = items[Number(b.dataset.i)];
    if (it.disabled) return;
    closeMenu(); it.onClick && it.onClick();
  }));
  setTimeout(() => document.addEventListener('mousedown', menuOutside), 0);
}
function menuOutside(e) { if (!e.target.closest('.menu')) closeMenu(); }
function closeMenu() {
  $('#menuRoot').innerHTML = '';
  document.removeEventListener('mousedown', menuOutside);
}

function openPalette() {
  closeMenu();
  const nav = [
    { group: 'Actions', label: 'New meeting', icon: 'mic', hint: 'N', run: goNewMeeting },
    { group: 'Actions', label: 'Import audio', icon: 'upload', run: openImportModal },
    { group: 'Actions', label: 'Upload documents to Knowledge', icon: 'book', run: () => { showView('kb'); if (typeof openUploadModal === 'function') openUploadModal(); else $('#wikiFiles').click(); } },
    { group: 'Navigate', label: 'Home', icon: 'home', run: () => showView('live') },
    { group: 'Navigate', label: 'Meetings', icon: 'cal', run: () => showView('history') },
    { group: 'Navigate', label: 'Knowledge', icon: 'book', run: () => showView('kb') },
    { group: 'Navigate', label: 'Settings', icon: 'gear', run: () => showView('settings') },
  ];
  $('#modalRoot').innerHTML = `<div class="modal-mask palette-mask"><div class="palette" role="dialog" aria-label="Command palette">
    <div class="palette-input">${ICON.search}<input id="palInput" placeholder="Search meetings and commands…" autocomplete="off"/><kbd>Esc</kbd></div>
    <div class="palette-list" id="palList"></div>
    <div class="palette-foot"><span><kbd>↑</kbd> <kbd>↓</kbd> to navigate</span><span><kbd>Enter</kbd> to open</span><span><kbd>Esc</kbd> to close</span></div>
  </div></div>`;
  $('.palette-mask').onmousedown = (e) => { if (e.target.classList.contains('palette-mask')) closeModal(); };
  let items = [], sel = 0;
  const draw = () => {
    const q = $('#palInput').value.trim().toLowerCase();
    const meetings = (S.sessions || []).filter((s) => !q || s.title.toLowerCase().includes(q) || (s.preview || '').toLowerCase().includes(q))
      .slice(0, q ? 8 : 5).map((s) => ({ group: 'Meetings', label: displayTitle(s.title), icon: 'wave', hint: fmtDate(s.started_at), run: () => openMeeting(s.id) }));
    const cmds = nav.filter((n) => !q || n.label.toLowerCase().includes(q));
    items = q ? [...meetings, ...cmds] : [...cmds, ...meetings];
    sel = Math.min(sel, Math.max(0, items.length - 1));
    let group = null;
    $('#palList').innerHTML = items.map((it, i) => {
      const head = it.group !== group ? `<div class="pal-group">${esc(it.group)}</div>` : '';
      group = it.group;
      return `${head}<button class="pal-item ${i === sel ? 'sel' : ''}" data-i="${i}" type="button"><span class="pi-ico">${ICON[it.icon]}</span>
        <span>${esc(it.label)}</span>${it.hint ? `<small>${esc(it.hint)}</small>` : ''}</button>`;
    }).join('') || '<div class="empty-hint">No results</div>';
    $$('#palList .pal-item').forEach((b) => {
      b.onmousemove = () => { if (sel !== Number(b.dataset.i)) { sel = Number(b.dataset.i); draw(); } };
      b.onclick = () => run(Number(b.dataset.i));
    });
    const cur = $('#palList .pal-item.sel'); if (cur) cur.scrollIntoView({ block: 'nearest' });
  };
  const run = (i) => { const it = items[i]; if (!it) return; closeModal(); it.run(); };
  const input = $('#palInput');
  input.oninput = () => { sel = 0; draw(); };
  input.onkeydown = (e) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); sel = Math.min(items.length - 1, sel + 1); draw(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); sel = Math.max(0, sel - 1); draw(); }
    else if (e.key === 'Enter') { e.preventDefault(); run(sel); }
  };
  draw();
  input.focus();
}

async function goNewMeeting() {
  if (S.live && S.live.recording) { showView('live'); return; }
  if (S.busy) return;
  if (S.live) {
    const id = S.live.id;
    S.busy = true;
    try { await api('/api/session/new', { session_id: id }); }
    catch (e) { toast(e.message, true); return; }
    finally { S.busy = false; }
    if (S.live && S.live.id !== id) return;
    showView('live');
    S.live = null; S.utts = []; S.since = 0;
    $('#startTopic').value = '';
    $('#startTitle').value = defaultTitle();
    renderLive();
    refreshDevices().catch(startProbe);
    startPolling();
  } else showView('live');
  setTimeout(() => { const t = $('#startTitle'); t.focus(); t.select(); }, 50);
}

function showHelp() {
  openModal(`<h3>Help &amp; shortcuts</h3><p class="modal-sub">Everything you need to run a great meeting with Meeting Copilot.</p>
    <div class="help-grid">
      <ol class="help-steps">
        <li><span><b>Check your audio.</b> On Home, make sure the microphone and system-audio level bars move.</span></li>
        <li><span><b>Start recording.</b> Live captions, suggested questions and answers from your knowledge base appear side by side. Use <b>Bookmark</b> for key moments.</span></li>
        <li><span><b>End the meeting.</b> Processing continues in the background. Start another meeting immediately and check progress in Meetings.</span></li>
        <li><span><b>Follow up.</b> Open the meeting in <b>Meetings</b> to review action items, identify speakers, export Markdown or draft a recap email.</span></li>
      </ol>
      <div>
        <div class="q-label" style="margin-bottom:10px">Keyboard shortcuts</div>
        <div class="shortcut-list">
          <div><span>Command palette</span><span><kbd>⌘</kbd> <kbd>K</kbd></span></div>
          <div><span>New meeting</span><kbd>N</kbd></div>
          <div><span>Help</span><kbd>?</kbd></div>
          <div><span>Close dialog</span><kbd>Esc</kbd></div>
        </div>
        <div class="callout info" style="margin:16px 0 0">${ICON.info}<div>Bluetooth or USB headset missing? Enable it in your operating system’s sound settings first.</div></div>
      </div>
    </div>
    <div class="modal-foot"><button class="btn primary" id="mOk">Got it</button></div>`, 'lg');
  $('#mOk').onclick = closeModal;
}

// =====================================================================
// Init
// =====================================================================
function warnBeforeUnload(event) {
  if (!S.live?.recording && !S.processing.size && !wikiBusy(S.wikiActivity)) return;
  event.preventDefault();
  event.returnValue = true;
}

function confirmQuit(recording, processing, activity) {
  const warnings = [];
  if (recording) warnings.push('Recording will stop and the audio will be saved. The transcript and notes may be incomplete.');
  if (processing) warnings.push('Meeting processing is unfinished. You can retry from Meetings.');
  if (wikiBusy(activity)) {
    const source = displayTitle(activity.title || activity.session_id);
    warnings.push(`The knowledge update${source ? ' for “' + source + '”' : ''} is unfinished.`);
  }
  return confirmDialog({
    title: 'Quit Meeting Copilot?',
    body: warnings.length ? warnings.join(' ') + ' Keep the app open to finish.' : 'The local service will stop.',
    okText: warnings.length ? 'Quit anyway' : 'Quit', danger: true,
  });
}

async function quitApp() {
  const live = S.live;
  const pending = !!(live?.recording || S.processing.size || wikiBusy(S.wikiActivity));
  if (!await confirmQuit(live?.recording, S.processing.size, S.wikiActivity)) return;
  try {
    if (live?.recording) await api('/api/session/stop', { session_id: live.id });
    let result = await api('/api/quit', { confirm: pending });
    if (result.confirmation_required) {
      syncWikiActivity(result.wiki_activity);
      if (!await confirmQuit(false, result.processing?.length, result.wiki_activity)) return;
      result = await api('/api/quit', { confirm: true });
    }
    if (!result.ok || result.confirmation_required) return toast('Quit was not confirmed. Please try again.', true);
    window.removeEventListener('beforeunload', warnBeforeUnload);
    stopPolling();
    clearInterval(S.probeTimer);
    clearInterval(S.settingsProbeTimer);
    clearTimeout(S.wikiTimer);
    document.body.innerHTML = '<div style="display:grid;place-items:center;height:100vh;color:#85858e;font:14px var(--font)">Meeting Copilot has quit. You can close this window.</div>';
  } catch (e) { toast(e.message, true); }
}

async function init() {
  window.addEventListener('beforeunload', warnBeforeUnload);
  window.addEventListener('hashchange', () => {
    const h = location.hash.slice(1);
    if (h.startsWith('notes:')) { const id = decodeURIComponent(h.slice(6)); if (id !== S.notesId || S.view !== 'notes') openMeeting(id); return; }
    if (VIEWS.includes(h) && h !== S.view) showView(h, true);
  });
  document.addEventListener('keydown', (e) => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement && document.activeElement.tagName);
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); openPalette(); return; }
    if (e.key === 'Escape') { if ($('#menuRoot').innerHTML) closeMenu(); else if ($('#modalRoot').innerHTML) closeModal(); return; }
    if (typing || e.metaKey || e.ctrlKey || e.altKey || $('#modalRoot').innerHTML) return;
    if (e.key === 'n' || e.key === 'N') { e.preventDefault(); goNewMeeting(); }
    else if (e.key === '?') { e.preventDefault(); showHelp(); }
  });

  $('#btnHelp').onclick = showHelp;
  $('#btnPalette').onclick = openPalette;
  $('#btnNewFromNav').onclick = goNewMeeting;
  $('#recIndicator').onclick = () => showView('live');
  $('#btnQuit').onclick = quitApp;

  $('#btnStart').onclick = startMeeting;
  $('#startTitle').onkeydown = (e) => { if (e.key === 'Enter') startMeeting(); };
  $('#btnImportAudio').onclick = openImportModal;
  $('#btnPlayTest').onclick = async () => { await api('/api/devices/play-test', {}).catch(() => {}); toast('Playing test sound — watch the system audio level'); };
  $('#selSys').onchange = () => { startProbe(); };
  $('#selMic').onchange = () => { startProbe(); renderReadiness(); };

  async function requestReview(topic) {
    const id = S.live && S.live.id;
    try {
      const r = await api('/api/session/insights/refresh', { session_id: id, topic });
      if (S.live && S.live.id === id && r.state.id === id) { S.live = r.state; renderReview(r.state); }
    } catch (e) { toast(e.message, true); }
  }
  $('#btnReviewRefresh').onclick = () => requestReview();
  $('#reviewScopeForm').onsubmit = (e) => { e.preventDefault(); if (S.live) requestReview($('#reviewScope').value.trim()); };
  $('#refreshReferences').onclick = () => renderReferences(S.live, true);
  $('#referenceProjectForm').onsubmit = e => {
    e.preventDefault();
    const field = $('#referenceProject');
    if (field.readOnly || field.value.trim()) renderReferences(S.live, true, field.readOnly ? '' : field.value.trim());
  };
  $('#liveReferences').onclick = async e => {
    if (e.target.id === 'enableIndex') {
      e.target.disabled = true;
      try { await api('/api/wiki/mode', { mode: 'local' }); }
      catch (err) { e.target.disabled = false; toast(err.message, true); }
      return;
    }
    const source = e.target.closest('.answer-source');
    if (!source) return;
    const { id, start } = source.dataset;
    if (id.startsWith('material-')) readMaterial(id);
    else openMeeting(id, { tab: 'transcript', jump: { id, start: Number(start) } });
  };
  $$('#liveSwitch .seg').forEach(t => t.onclick = () => {
    $('.live-grid').dataset.column = t.dataset.column;
    $$('#liveSwitch .seg').forEach(b => b.classList.toggle('active', b === t));
    if (t.dataset.column === 'transcript') $('#transcriptBody').scrollTop = $('#transcriptBody').scrollHeight;
  });

  $('#btnStop').onclick = async () => {
    if (!S.live?.recording || S.busy) return;
    const id = S.live.id;
    const ok = await confirmDialog({ title: 'End this meeting?', body: 'Recording stops and Meeting Copilot will refine the transcript and generate notes.', okText: 'End meeting', danger: true });
    if (!ok || S.live?.id !== id) return;
    S.busy = $('#btnStop').disabled = true;
    try {
      const r = await api('/api/session/stop', { session_id: id });
      if (S.live?.id !== id) return;
      S.live = r.state;
      S.processing.add(id);
      renderLive();
      refreshSessions();
      toast('Recording saved — check progress in Meetings');
    }
    catch (e) { toast(e.message, true); }
    finally { S.busy = $('#btnStop').disabled = false; }
  };
  $('#btnPause').onclick = async () => {
    if (!S.live?.recording || S.busy) return;
    try {
      const r = await api('/api/session/pause', { session_id: S.live.id, paused: !S.live.paused });
      if (r.state.id === S.live?.id && S.live.recording) { S.live = r.state; renderLive(); }
    }
    catch (e) { toast(e.message, true); }
  };
  $('#btnMark').onclick = async () => {
    if (!S.live?.recording || S.busy) return;
    try {
      const meeting = S.live.id;
      const { marker } = await api('/api/session/mark', { session_id: meeting, label: 'Bookmark' });
      if (meeting !== S.live?.id) return;
      const turn = S.utts.findLast(u => u.t <= marker.t);
      if (turn) turn.marked = true;
      toast('Moment bookmarked');
      renderLive();
    }
    catch (e) { toast(e.message, true); }
  };
  bindReplace($('#btnLiveReplace'), '#transcriptBody', true);
  $('#btnMicToggle').onclick = async () => {
    if (!S.live?.recording || S.busy) return;
    try {
      const r = await api('/api/session/mic-mute', { session_id: S.live.id, muted: !S.live.mic_muted });
      if (r.state.id !== S.live?.id || !S.live.recording) return;
      S.live = r.state; renderLive();
      toast(S.live.mic_muted ? 'Microphone muted' : 'Microphone unmuted');
    } catch (e) { toast(e.message, true); }
  };
  $('#liveSearch').oninput = (e) => { S.liveSearch = e.target.value; if (S.live) renderTranscript(S.live); };
  $('#btnFilterMarked').onclick = () => {
    S.onlyMarked = !S.onlyMarked;
    $('#btnFilterMarked').classList.toggle('on', S.onlyMarked);
    if (S.live) renderTranscript(S.live);
  };
  $('#btnViewNotes').onclick = () => { if (S.live) openMeeting(S.live.id); };
  $('#btnNewMeeting').onclick = goNewMeeting;

  $('#histSearch').oninput = debounce((e) => { S.histQuery = e.target.value.trim(); loadHistory(); }, 220);
  $('#histSort').onchange = (e) => { S.histSort = e.target.value; loadHistory(); };
  $('#btnHistRefresh').onclick = loadHistory;
  $('#btnHistImport').onclick = openImportModal;
  $('#btnHistTrash').onclick = openTrashModal;

  $$('#kbTabs .tab').forEach((t) => (t.onclick = () => showKbTab(t.dataset.kbtab)));
  $$('#wikiModeCards input').forEach((r) => (r.onchange = () => { $('#wikiMode').value = r.value; }));
  $('#wikiSources').ontoggle = async (e) => {
    if (!e.currentTarget.open || $('#wikiSourceList').dataset.loaded) return;
    try {
      const r = await api('/api/wiki/sources');
      $('#wikiSourceList').innerHTML = r.meetings.map((m) => `<div class="wiki-source-row">
        <label class="check"><input type="checkbox" data-sid="${esc(m.id)}" ${m.included ? 'checked' : ''}> ${esc(m.title)}</label>
        <input type="text" class="input sm" maxlength="64" data-sid="${esc(m.id)}" aria-label="Project for ${esc(m.title)}"
          value="${esc(m.project)}" placeholder="${m.detected_project ? 'Auto · ' + esc(m.detected_project) : 'Auto'}">
      </div>`).join('')
        || '<span class="muted sm">No transcripts or imported documents yet.</span>';
      $('#wikiSourceList').dataset.loaded = '1';
    } catch (err) { toast(err.message, true); }
  };
  $('#wikiSave').onclick = async () => {
    try {
      const settings = { mode: $('#wikiMode').value };
      if ($('#wikiSourceList').dataset.loaded) {
        settings.excluded = $$('#wikiSourceList input[type=checkbox]:not(:checked)').map(el => el.dataset.sid);
        settings.projects = Object.fromEntries($$('#wikiSourceList input[type=text]')
          .filter(el => el.value.trim()).map(el => [el.dataset.sid, el.value.trim()]));
      }
      await api('/api/wiki/mode', settings);
      clearTimeout(S.wikiTimer);
      await loadWiki();
      $('#kbHits').textContent = '';
      toast('Knowledge settings saved');
    } catch (e) { toast(e.message, true); }
  };
  $('#wikiKind').onchange = kbSearch;
  $('#btnKbSearch').onclick = kbSearch;
  $('#kbSearch').onkeydown = (e) => { if (e.key === 'Enter') kbSearch(); };
  $('#btnKbAsk').onclick = kbAsk;
  $('#kbQuestion').onkeydown = (e) => { if (e.key === 'Enter') kbAsk(); };

  $('#startTitle').value = defaultTitle();
  try {
    const b = await api('/api/bootstrap');
    S.platform = b.platform || 'win32';
    S.models = b.models || null;
    S.asr = b.asr || S.asr;
    S.ui = b.ui || S.ui;
    S.llm = b.llm || S.llm;
    S.realtimeBackend = (b.realtime && b.realtime.backend) || '';
    S.trashCount = b.trash_count || 0;
    applyFont();
    if (b.realtime && typeof b.realtime.enabled === 'boolean') $('#optRealtime').checked = b.realtime.enabled;
    if (b.llm && typeof b.llm.live_insights === 'boolean') $('#optInsights').checked = b.llm.live_insights;
    S.devices = b.devices;
    S.sessions = b.sessions || [];
    for (const s of S.sessions) if (s.processing) S.processing.add(s.id);
    fillDevices();
    const savedSys = localStorage.getItem('dev_sys'), savedMic = localStorage.getItem('dev_mic');
    if (savedSys && S.devices.loopbacks.some((d) => d.id === savedSys)) $('#selSys').value = savedSys;
    if (savedMic && S.devices.mics.some((d) => d.id === savedMic)) $('#selMic').value = savedMic;
    renderModelBanner();
    renderSystemCard();
    $('#trashBadge').textContent = S.trashCount || '';
    if (b.state) {
      S.live = b.state; S.since = 0; S.utts = [];
      S.base = Date.now() - (S.live.elapsed || 0) * 1000;
    }
    renderLive();
    startPolling();
  } catch (e) {
    toast('Couldn’t initialize: ' + e.message, true);
  }
  loadKbMini();
  const want = location.hash.slice(1);
  if (want.startsWith('notes:')) { S.notesId = decodeURIComponent(want.slice(6)); showView('notes', true); return; }
  showView(VIEWS.includes(want) && want !== 'notes' ? want : 'live', true);
}

window.addEventListener('DOMContentLoaded', init);

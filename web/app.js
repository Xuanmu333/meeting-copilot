/* 会议实时转写 —— 前端逻辑（无框架，直接操作 DOM） */
'use strict';

// ---------------------------------------------------------------- 工具
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

function hms(sec) {
  sec = Math.max(0, Math.floor(sec || 0));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return [h, m, s].map((x) => String(x).padStart(2, '0')).join(':');
}
function ms(sec) {
  sec = Math.max(0, Math.floor(sec || 0));
  const m = Math.floor(sec / 60), s = sec % 60;
  return String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
}
function clockOf(sec, base) {
  const d = new Date(base + (sec || 0) * 1000);
  return [d.getHours(), d.getMinutes(), d.getSeconds()].map((x) => String(x).padStart(2, '0')).join(':');
}
function toast(msg, isErr) {
  const box = $('#toast');
  const el = document.createElement('div');
  el.className = 'toast' + (isErr ? ' err' : '');
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), isErr ? 5200 : 2600);
}

async function api(path, body) {
  const opt = body === undefined
    ? { method: 'GET' }
    : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  const r = await fetch(path, opt);
  let data = {};
  try { data = await r.json(); } catch (e) { /* 非 JSON */ }
  if (!r.ok || data.ok === false) throw new Error(data.error || `请求失败（${r.status}）`);
  return data;
}

const ICON = {
  doc: '<svg viewBox="0 0 24 24"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13h6M9 17h4"/></svg>',
  cal: '<svg viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/></svg>',
  clock: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>',
  users: '<svg viewBox="0 0 24 24"><circle cx="9" cy="8" r="3"/><path d="M3 20a6 6 0 0 1 12 0"/><circle cx="18" cy="9" r="2.5"/><path d="M16 20a5 5 0 0 1 5-4.5"/></svg>',
  lang: '<svg viewBox="0 0 24 24"><path d="M4 5h10M9 3v2M6 9c1.5 3 4 5 8 6M12 9c-1.5 3-4 5-8 6M14 20l4-9 4 9M15.5 17h5"/></svg>',
  spark: '<svg class="spark" viewBox="0 0 24 24"><path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/></svg>',
  list: '<svg viewBox="0 0 24 24"><path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/></svg>',
  check: '<svg viewBox="0 0 24 24"><path d="M20 6 9 17l-5-5"/></svg>',
  warn: '<svg viewBox="0 0 24 24"><path d="M12 4 2 20h20z"/><path d="M12 10v4M12 17h.01"/></svg>',
  chev: '<svg viewBox="0 0 24 24"><path d="m9 6 6 6-6 6"/></svg>',
  edit: '<svg viewBox="0 0 24 24"><path d="M4 20h4L19 9a2 2 0 0 0-3-3L5 17z"/></svg>',
  refresh: '<svg viewBox="0 0 24 24"><path d="M3 12a9 9 0 0 1 15-6.7L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-15 6.7L3 16"/><path d="M3 21v-5h5"/></svg>',
  share: '<svg viewBox="0 0 24 24"><circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><path d="m8.6 13.5 6.8 4M15.4 6.5l-6.8 4"/></svg>',
  down: '<svg viewBox="0 0 24 24"><path d="M12 4v12M7 11l5 5 5-5M5 20h14"/></svg>',
  mail: '<svg viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/></svg>',
  ppt: '<svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/></svg>',
  task: '<svg viewBox="0 0 24 24"><rect x="4" y="4" width="16" height="16" rx="3"/><path d="m8 12 3 3 5-6"/></svg>',
  chat: '<svg viewBox="0 0 24 24"><path d="M21 12a8 8 0 0 1-11.5 7.2L4 20l1.2-4.6A8 8 0 1 1 21 12z"/></svg>',
  mic: '<svg viewBox="0 0 24 24"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg>',
  play: '<svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>',
  trash: '<svg viewBox="0 0 24 24"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/></svg>',
  info: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 16v-4M12 8h.01"/></svg>',
  shield: '<svg viewBox="0 0 24 24"><path d="M12 3 4 6v6c0 5 3.4 8.4 8 9 4.6-.6 8-4 8-9V6z"/></svg>',
  gear: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M5 19l2-2M17 7l2-2"/></svg>',
  cc: '<svg viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 15h4M13 15h4"/></svg>',
  plug: '<svg viewBox="0 0 24 24"><path d="M9 3v6M15 3v6M6 9h12v4a6 6 0 0 1-12 0zM12 19v3"/></svg>',
};

// ---------------------------------------------------------------- 状态
const S = {
  view: 'live',
  platform: 'win32',
  models: null,
  asr: { backend: 'sensevoice', language: 'auto' },
  ui: { subtitle: true, font_size: 15, auto_summary: true },
  subtitle: true,
  devices: { loopbacks: [], mics: [], default_sys: null, default_mic: null },
  live: null,          // 服务端快照
  utts: [],            // 已收到的实时转写
  since: 0,
  base: Date.now(),    // 会议开始时刻（毫秒），用于把相对秒换成墙上时钟
  liveTab: 'text',
  onlyMarked: false,
  liveSearch: '',
  _uttRenderKey: '',
  sessions: [],
  trashCount: 0,
  histPage: 1,
  histQuery: '',
  histSort: 'recent',
  selId: null,
  selDetail: null,
  histTab: 'text',
  notesId: null,
  notesDetail: null,
  notesTab: 'notes',
  settings: null,
  setTab: 'ai',
  kbHits: [],
  kbHistory: [],
  pollTimer: null,
  probeTimer: null,
  settingsProbeTimer: null,
  settingsProbeId: null,
  busy: false,
};

function langLabel(code) {
  if (code === 'zh') return '中文（普通话）';
  if (code === 'en') return 'English';
  return '自动（中英混说）';
}
function formatBytes(n) {
  if (!n) return '0 B';
  if (n < 1024) return n + ' B';
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
  return (n / (1024 * 1024)).toFixed(1) + ' MB';
}
function stopSettingsProbe() {
  if (S.settingsProbeTimer) { clearInterval(S.settingsProbeTimer); S.settingsProbeTimer = null; }
  if (S.settingsProbeId) {
    api('/api/devices/probe/stop', { id: S.settingsProbeId }).catch(() => {});
    S.settingsProbeId = null;
  }
}

// ---------------------------------------------------------------- 导航
function showView(v, skipHash) {
  if (S.view === 'settings' && v !== 'settings') stopSettingsProbe();
  S.view = v;
  $('.content').scrollTop = 0;
  const section = v === 'notes' ? 'history' : v;
  $$('.nav-item').forEach(n => {
    n.classList.toggle('active', n.dataset.view === section);
    if (n.dataset.view === section) n.setAttribute('aria-current', 'page');
    else n.removeAttribute('aria-current');
  });
  $$('.view').forEach((s) => s.classList.toggle('hidden', s.id !== 'view-' + v));
  if (!skipHash && location.hash.slice(1) !== v) location.hash = v;
  if (v === 'notes') loadNotes();
  if (v === 'history') loadHistory();
  if (v === 'followups') refreshFollowups();
  if (v === 'settings') loadSettings();
  clearTimeout(S.wikiTimer);
  if (v === 'kb') { $('#wikiSources').open = false; delete $('#wikiSourceList').dataset.loaded; loadWiki(); }
  if (v !== 'live') stopProbe();
  else startProbe();
}

// ---------------------------------------------------------------- 实时转写：空闲态
function renderModelBanner() {
  const el = $('#modelBanner');
  if (!el) return;
  if (!S.models || S.models.ready) {
    el.classList.add('hidden');
    el.innerHTML = '';
    return;
  }
  const missing = (S.models.missing || []).join('、') || '识别或声纹模型';
  el.classList.remove('hidden');
  el.innerHTML = `${ICON.warn}<div><b>本地语音模型尚未下载</b>：缺少 ${esc(missing)}。仍可先录音保存，但实时转写和会后识别需先运行 <code>python setup_models.py</code> 下载模型。</div>`;
}

function fillDevices() {
  const selSys = $('#selSys'), selMic = $('#selMic');
  const sysOpts = S.devices.loopbacks.map((d) => `<option value="${esc(d.id)}">${esc(d.name)}</option>`);
  if (sysOpts.length) sysOpts.push('<option value="__none__">（不录系统声音）</option>');
  else sysOpts.push('<option value="__none__">（未检测到回环设备 / 仅录麦克风）</option>');
  selSys.innerHTML = sysOpts.join('');

  const micOpts = S.devices.mics.map((d) => `<option value="${esc(d.id)}">${esc(d.name)}</option>`);
  if (micOpts.length) micOpts.push('<option value="__none__">（不录麦克风）</option>');
  else micOpts.push('<option value="__none__">（没有找到麦克风）</option>');
  selMic.innerHTML = micOpts.join('');

  if (S.devices.default_sys && S.devices.loopbacks.some((d) => d.id === S.devices.default_sys)) selSys.value = S.devices.default_sys;
  if (S.devices.default_mic && S.devices.mics.some((d) => d.id === S.devices.default_mic)) selMic.value = S.devices.default_mic;

  if (!S.devices.loopbacks.length) {
    $('#hintSys').innerHTML = S.platform === 'darwin'
      ? 'macOS 默认不提供系统回环；如需录远端声音可安装 BlackHole 虚拟声卡，仅录麦克风可直接开始。'
      : '未检测到回环设备，请在系统声音设置中启用立体声混音或检查输出设备。';
  } else {
    $('#hintSys').textContent = '选择回环设备，播放测试语音时这里应该有跳动';
  }

  const chip = $('#micChip');
  if (!S.devices.mics.length) { chip.textContent = '未检测到麦克风'; chip.className = 'chip warn'; }
  else { chip.textContent = '已连接'; chip.className = 'chip ok'; }
  if (!S.devices.mics.length) {
    $('#hintMic').innerHTML = '系统里没有可用麦克风。插好耳机后点下面的按钮重新检测。' +
      '<button class="btn ghost sm" id="btnRescan" style="margin-left:8px">重新检测设备</button>';
    const b = $('#btnRescan');
    if (b) b.onclick = async () => { await refreshDevices(); toast('设备列表已刷新'); };
  } else {
    $('#hintMic').textContent = '对着麦克风说话，这里应该有跳动';
  }
}

async function refreshDevices() {
  const d = await api('/api/devices');
  S.devices = {
    loopbacks: d.loopbacks, mics: d.mics,
    default_sys: d.default_sys, default_mic: d.default_mic,
  };
  fillDevices();
  startProbe();
}

function startProbe() {
  stopProbe();
  if (S.live && S.live.recording) return;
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
  } catch (e) { /* 忽略 */ }
}

async function startMeeting() {
  if (S.busy) return;
  const title = $('#startTitle').value.trim();
  const btn = $('#btnStart');
  S.busy = true; btn.disabled = true;
  $('#startMsg').textContent = '正在启动（首次要加载识别模型，约 10 秒）…';
  try {
    stopProbe();
    const res = await api('/api/session/start', {
      title, sys_id: $('#selSys').value, mic_id: $('#selMic').value,
      realtime: $('#optRealtime').checked, live_insights: $('#optInsights').checked,
      review_topic: $('#startTopic').value.trim(),
    });
    S.live = res.state;
    S.utts = []; S.since = 0;
    S.base = Date.now() - (S.live.elapsed || 0) * 1000;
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

// ---------------------------------------------------------------- 实时转写：轮询与渲染
function startPolling() {
  stopPolling();
  const tick = async () => {
    await pollState();
    // 空闲时放慢一点，别白占 CPU
    S.pollTimer = setTimeout(tick, (S.live && S.live.recording) ? 700 : 2500);
  };
  tick();
}
function stopPolling() {
  if (S.pollTimer) { clearTimeout(S.pollTimer); S.pollTimer = null; }
}

async function pollState() {
  try {
    const res = await api('/api/state?since=' + S.since);
    if (!res.state) {
      if (S.live) { S.live = null; S.utts = []; S.since = 0; renderLive(); }
      return;
    }
    const st = res.state;
    const before = S.live;
    S.live = st;
    // 新接手一场会议（别的窗口开的）：重置累积，并重新从 0 拉取
    if (before && before.id !== st.id) {
      S.utts = []; S.since = 0; S._uttRenderKey = '';
      const full = await api('/api/state?since=0');
      if (full.state) {
        S.live = full.state;
        S.utts = full.state.utterances || [];
        S.since = S.utts.length;
      }
    } else if (st.utterances && st.utterances.length) {
      S.utts = S.utts.concat(st.utterances);
      S.since += st.utterances.length;
    }
    if (st.recording) {
      S.base = Date.now() - (st.elapsed || 0) * 1000;
    }
    renderLive();
  } catch (e) { /* 轮询失败不打断界面 */ }
}

function renderLive() {
  const st = S.live;
  const idle = $('#live-idle'), run = $('#live-running'), done = $('#live-done');
  if (!st) { idle.classList.remove('hidden'); run.classList.add('hidden'); done.classList.add('hidden'); return; }
  const recording = st.recording;
  idle.classList.toggle('hidden', recording || !!st.post.running || st.post.done);
  run.classList.toggle('hidden', !recording);
  done.classList.toggle('hidden', recording || !(st.post.running || st.post.done));
  if (recording) renderRunning(st);
  else if (st.post.running || st.post.done) renderDone(st);
}

function renderRunning(st) {
  $('#liveTitle').textContent = st.title;
  const pill = $('#livePill');
  pill.className = 'pill' + (st.paused ? ' paused' : '');
  pill.querySelector('b').textContent = st.paused ? '已暂停' : '会议进行中';
  $('#liveTimer').textContent = hms(st.elapsed);
  $('#liveLang').textContent = langLabel(st.language || (S.asr && S.asr.language));
  $('#barState').textContent = st.status || '实时转写中';

  // 顶部波形（优先系统声音电平，仅录麦克风时退回麦克风电平）
  const sysLv = st.tracks && st.tracks.sys ? st.tracks.sys.level : 0;
  const micLv = st.tracks && st.tracks.mic ? st.tracks.mic.level : 0;
  const waveLv = Math.max(sysLv, micLv);
  const wave = $('#liveWave');
  if (!wave.children.length) {
    wave.innerHTML = Array.from({ length: 28 }, () => '<i></i>').join('');
  }
  $$('#liveWave i').forEach((bar, i) => {
    const k = Math.abs(Math.sin((i + 1) * 0.9 + st.elapsed * 3));
    bar.style.height = Math.max(3, Math.round(waveLv * 22 * (0.45 + 0.55 * k))) + 'px';
  });

  // 告警
  $('#liveWarnings').innerHTML = (st.warnings || []).map((w) =>
    `<div class="warn-bar">${ICON.warn}<span>${esc(w)}</span></div>`).join('');

  // 说话人
  $('#spkCount').textContent = `(${st.speakers.length})`;
  $('#speakerList').innerHTML = st.speakers.map((sp) => {
    const bars = Array.from({ length: 6 }, (_, i) => {
      const h = sp.active ? Math.max(4, Math.round(sp.level * 16 * (0.4 + 0.6 * Math.abs(Math.sin(i * 1.7 + st.elapsed * 4))))) : 4;
      return `<i style="height:${h}px"></i>`;
    }).join('');
    return `<div class="speaker-row ${sp.active ? 'active' : ''}">
      <div class="speaker-avatar" style="--speaker-color:${esc(sp.color)}">${esc(sp.initials)}</div>
      <div class="spk-info">
        <div class="spk-name-line">
          <div class="spk-name">${esc(sp.name)}</div>
          ${sp.active ? '<span class="speaking-pill">发言中</span>' : ''}
        </div>
        <div class="spk-sub-row">
          ${sp.role ? `<span class="spk-role">${esc(sp.role)}</span>` : '<span class="spk-role">在线</span>'}
          ${sp.active ? `<div class="bars">${bars}</div>` : ''}
        </div>
      </div>
    </div>`;
  }).join('') || '<div class="empty-hint">还没有人说话</div>';

  renderTranscript(st);
  renderReview(st);
  renderTalkTime(st);

  // 底部
  const dev = st.tracks && (st.tracks.sys || st.tracks.mic);
  $('#barDevice').textContent = dev ? dev.name : '未连接音频';
  $('#btnPause').classList.toggle('on', st.paused);
  $('#icoPause').innerHTML = st.paused ? '<path d="M8 5v14l11-7z"/>' : '<path d="M9 6v12M15 6v12"/>';
  const lblPause = $('#lblPause');
  if (lblPause) lblPause.textContent = st.paused ? '继续' : '暂停';
  const hasMic = !!(st.tracks && st.tracks.mic);
  const micBtn = $('#btnMicToggle');
  micBtn.disabled = !hasMic;
  micBtn.classList.toggle('muted', !!st.mic_muted);
  $('#lblMicToggle').textContent = st.mic_muted ? '已静音' : '麦克风';
  $('#btnSubtitle').classList.toggle('on', S.subtitle !== false);
  const refBtn = $('#btnRefreshInsights');
  if (refBtn) refBtn.disabled = !!st.insights_running || !S.utts.length;
}

function liveSpeakerTurns() {
  const turns = [];
  let previousSpeaker, turn;
  for (const u of S.utts) {
    if (u.speaker !== previousSpeaker) turn = null;
    previousSpeaker = u.speaker;
    if (S.onlyMarked && !u.marked) continue;
    if (!turn) {
      turn = { speaker: u.speaker, t: u.t, text: '', marked: false };
      turns.push(turn);
    }
    const text = u.text.trim();
    if (/[a-z0-9,.!?]$/i.test(turn.text) && /^[a-z0-9]/i.test(text)) turn.text += ' ';
    turn.text += text;
    if (u.marked) turn.marked = true;
  }
  const q = S.liveSearch.trim().toLowerCase();
  return q ? turns.filter(u => u.text.toLowerCase().includes(q) || String(u.speaker).toLowerCase().includes(q)) : turns;
}

function renderTranscript(st) {
  const body = $('#transcriptBody');
  const spkByLabel = {};
  (st.speakers || []).forEach((s) => { spkByLabel[s.label] = s; });
  const spkSig = (st.speakers || []).map((s) => `${s.label}:${s.name}:${s.role}:${s.color}`).join('|');
  const markSig = S.utts.filter((u) => u.marked).length;
  const renderKey = `${st.id}|${S.utts.length}|${markSig}|${spkSig}|${S.liveSearch}|${S.onlyMarked}|${st.realtime_ready}`;
  let follow = false;
  if (renderKey !== S._uttRenderKey) {
    S._uttRenderKey = renderKey;
    follow = body.scrollHeight - body.scrollTop - body.clientHeight <= 2;
    const previousTop = body.scrollTop;
    body.innerHTML = liveSpeakerTurns().map((u) => {
      const sp = spkByLabel[u.speaker] || { name: u.speaker, initials: String(u.speaker).slice(0, 1), color: '#6366f1' };
      return `<article class="utt live-turn" style="--speaker-color:${esc(sp.color)}">
        <div class="speaker-avatar" aria-hidden="true">${esc(sp.initials)}</div>
        <div class="turn-content"><header>
          <strong>${esc(sp.name)}</strong>
          ${sp.role ? `<span class="turn-role">${esc(sp.role)}</span>` : ''}
          ${u.marked ? '<span class="mark-flag">重点</span>' : ''}
          <time>${clockOf(u.t, S.base)}</time>
        </header><div class="utt-text">${esc(u.text)}</div></div>
      </article>`;
    }).join('') || `<div class="empty-hint">${st.realtime_ready ? '正在聆听…' : '识别模型加载中…'}</div>`;
    if (!follow) body.scrollTop = previousTop;
  }

  // 底部实时字幕条
  const subBar = $('#subtitleBar');
  if (subBar) {
    const last = S.utts[S.utts.length - 1];
    if (last && S.subtitle !== false) {
      const sp = spkByLabel[last.speaker] || { name: last.speaker, color: '#93c5fd' };
      subBar.classList.remove('hidden');
      subBar.innerHTML = `<span class="sub-spk" style="color:${esc(sp.color)}">${esc(sp.name)}</span><span class="sub-txt">${esc(last.text)}</span>`;
    } else {
      subBar.classList.add('hidden');
    }
  }

  if (follow) body.scrollTop = body.scrollHeight;

  // AI 总结（实时）
  const ins = st.insights || { points: [], actions: [], issues: [] };
  $('#aiLiveBody').innerHTML = `
    <div class="insight-item"><b>会议要点</b>${ins.points.length
      ? '<ul>' + ins.points.map((p) => `<li>${esc(p)}</li>`).join('') + '</ul>'
      : '<small>会议进行几分钟后会自动出现</small>'}</div>
    <div class="insight-item"><b>待办</b>${ins.actions.length
      ? '<ul>' + ins.actions.map((a) => `<li>${esc(a.task)} <small>（${esc(a.owner)} · ${esc(a.due)}）</small></li>`).join('') + '</ul>'
      : '<small>暂无</small>'}</div>
    <div class="insight-item"><b>问题与风险</b>${ins.issues.length
      ? '<ul>' + ins.issues.map((p) => `<li>${esc(p)}</li>`).join('') + '</ul>'
      : '<small>暂无</small>'}</div>`;
}

function renderReview(st) {
  const review = st.review || {};
  const field = $('#reviewScope');
  const topic = review.topic || '';
  $('#reviewTopicLabel').textContent = !topic && st.insights?.detected_topic
    ? '自动识别 · ' + st.insights.detected_topic : 'Topic';
  showRelatedFollowups(st, topic);
  if (field.dataset.session !== st.id || field.dataset.applied !== topic) {
    field.value = topic;
    field.dataset.session = st.id;
    field.dataset.applied = topic;
  }
  const waiting = !S.utts.length ? '等待第一段转写。' : '暂无需要追问的问题。';
  const status = !st.review ? '请重启应用以加载评审助手。' :
    !review.configured ? '请在「设置 → AI 模型」配置对话模型。' :
    st.id === 'idle' ? '开始转写后，根据讨论内容生成追问。' : review.error || (st.insights_running ? '正在根据会议发言生成追问…' :
    review.auto ? '随最新发言更新' : '自动更新已关闭，可点击刷新。');
  $('#reviewStatus').textContent = status;
  $('#btnReviewRefresh').disabled = !review.configured || !S.utts.length || st.insights_running;
  const ins = st.insights || {};
  for (const [id, questions, empty] of [
    ['#reviewGeneral', ins.general_questions, waiting],
    ['#reviewScoped', ins.topic_questions, topic ? waiting : '有明确议题时自动追问，也可指定主题。'],
  ]) {
    const box = $(id);
    const html = questions?.length ? '<ol>' + questions.map(q => `<li>${esc(q)}</li>`).join('') + '</ol>'
      : `<p>${esc(empty)}</p>`;
    if (box._rendered !== html) { box.innerHTML = html; box._rendered = html; }
  }
}

function renderTalkTime(st) {
  const sp = (st.speakers || []).slice().sort((a, b) => b.seconds - a.seconds);
  $('#talkBar').innerHTML = sp.map((s) =>
    `<i style="width:${s.percent}%;background:${esc(s.color)}" title="${esc(s.name)} ${s.percent}%"></i>`).join('');
  $('#talkList').innerHTML = sp.map((s) =>
    `<div class="talk-row"><span class="dot" style="background:${esc(s.color)}"></span>
      <span>${esc(s.name)}</span><span class="pct">${s.percent}%</span>
      <span class="sec">${ms(s.seconds)}</span></div>`).join('');
}

function renderDone(st) {
  $('#doneTitle').textContent = '会议已结束';
  const p = st.post || {};
  if (p.running) {
    $('#doneMsg').textContent = p.progress || '正在处理…';
    $('#doneProgress').style.width = '60%';
  } else if (p.error) {
    $('#doneMsg').textContent = '处理完成，但有问题：' + p.error;
    $('#doneProgress').style.width = '100%';
  } else {
    $('#doneMsg').textContent = '文字稿和会议纪要已生成。';
    $('#doneProgress').style.width = '100%';
  }
  $('#btnViewNotes').disabled = !p.done;
  if (p.done && p.warning) $('#doneMsg').textContent += ' ' + p.warning;
}

// ---------------------------------------------------------------- 说话人管理
function openSpeakerModal() {
  const st = S.live;
  if (!st) return;
  const rows = st.speakers.map((s) => `
    <div class="spk-edit-row" data-label="${esc(s.label)}">
      <div class="avatar" style="background:${esc(s.color)}">${esc(s.initials)}</div>
      <input type="text" value="${esc(s.name)}" class="spk-name-input" />
      <select class="spk-merge">
        <option value="">合并到…</option>
        ${st.speakers.filter((x) => x.label !== s.label)
          .map((x) => `<option value="${esc(x.label)}">${esc(x.name)}</option>`).join('')}
      </select>
      <span class="muted">${ms(s.seconds)}</span>
    </div>`).join('');
  openModal(`<h3>说话人管理</h3>
    <p class="muted">改名会同步到实时转写和最终纪要；同一个人被拆成两个时用"合并到"。</p>
    ${rows || '<div class="empty-hint">还没有识别到说话人</div>'}
    <div class="modal-foot"><button class="btn primary" id="mOk">完成</button></div>`);
  $('#mOk').onclick = async () => {
    for (const row of $$('.spk-edit-row')) {
      const label = row.dataset.label;
      const name = $('.spk-name-input', row).value.trim();
      const merge = $('.spk-merge', row).value;
      const orig = st.speakers.find((x) => x.label === label);
      if (name && orig && name !== orig.name) {
        await api('/api/session/speaker/rename', { label, name }).catch((e) => toast(e.message, true));
      }
      if (merge) {
        await api('/api/session/speaker/merge', { src: label, dst: merge }).catch((e) => toast(e.message, true));
      }
    }
    closeModal();
    pollState();
    toast('已保存');
  };
}

// ---------------------------------------------------------------- 会议纪要
async function loadNotes(id) {
  if (id) S.notesId = id;
  try {
    const list = await api('/api/sessions');
    S.sessions = list.sessions;
  } catch (e) { /* 保留已有列表 */ }
  if (!S.notesId || !S.sessions.some((s) => s.id === S.notesId)) {
    if (S.live && S.live.id && S.sessions.some((s) => s.id === S.live.id)) S.notesId = S.live.id;
    else if (S.sessions.length) S.notesId = S.sessions[0].id;
    else S.notesId = null;
  }
  const switcher = $('#notesSessionSel');
  if (switcher) {
    if (S.sessions.length) {
      switcher.classList.remove('hidden');
      switcher.innerHTML = S.sessions.map((s) =>
        `<option value="${esc(s.id)}" ${s.id === S.notesId ? 'selected' : ''}>${esc(s.title)}（${esc(s.started_at.slice(5, 16))}）</option>`).join('');
    } else {
      switcher.classList.add('hidden');
    }
  }
  if (!S.notesId) {
    $('#notesWrap').innerHTML = '<div class="card" style="padding:40px"><div class="empty-hint">还没有会议记录，可以开始一场会议，或在“会议记录”导入音频</div></div>';
    return;
  }
  try {
    const res = await api('/api/sessions/' + encodeURIComponent(S.notesId));
    if (S.notesId !== res.session.id) return;
    S.selId = S.notesId;
    S.notesDetail = res.session;
    renderNotes();
  } catch (e) {
    $('#notesWrap').innerHTML = `<div class="card" style="padding:40px"><div class="empty-hint">${esc(e.message)}</div></div>`;
  }
}

function structHtml(s) {
  if (!s) return '<div class="empty-hint">这个会议还没有生成纪要。点右上角"重新生成"。</div>';
  const topics = (s.topics || []).map((t, i) => `
    <div class="topic-row"><div class="topic-no">${i + 1}</div>
      <div class="topic-content"><div class="topic-title">${esc(t.title)}</div>
      <div class="topic-detail">${esc(t.detail)}</div></div></div>`).join('');
  const actions = (s.actions || []).length ? `
    <table class="actions"><thead><tr><th style="width:46px">#</th><th>任务</th><th style="width:150px">负责人</th>
      <th style="width:140px">截止时间</th><th style="width:92px">状态</th></tr></thead><tbody>
      ${s.actions.map((a, i) => `<tr><td>${i + 1}</td><td>${esc(a.task)}</td>
        <td><span class="owner"><span class="avatar sm" style="background:${avatarGrad(a.owner)}">${esc(initials(a.owner))}</span>${esc(a.owner)}</span></td>
        <td>${esc(a.due)}</td>
        <td><span class="badge ${a.status === '已完成' ? 'green' : (a.status === '未开始' ? 'gray' : '')}">${esc(a.status)}</span></td>
      </tr>`).join('')}</tbody></table>` : '<div class="muted">（没有识别到待办）</div>';
  const decisions = (s.decisions || []).length ? '<ul>' + s.decisions.map((d) => `<li>${esc(d)}</li>`).join('') + '</ul>' : '<div class="muted">（无）</div>';
  const risks = (s.risks || []).length ? '<ul>' + s.risks.map((d) => `<li>${esc(d)}</li>`).join('') + '</ul>' : '<div class="muted">（无）</div>';
  return `
    <div class="card"><div class="notes-body"><div class="card-inner">
      <h4 class="sec-title">${ICON.spark} 会议概述</h4>
      <div class="overview-box">${esc(s.overview || '（无）')}</div>
    </div></div></div>
    <div class="card"><div class="notes-body"><div class="card-inner">
      <h4 class="sec-title">${ICON.list} 核心议题</h4>${topics || '<div class="muted">（无）</div>'}
    </div></div></div>
    <div class="card"><div class="notes-body"><div class="card-inner">
      <h4 class="sec-title">${ICON.task} 待办事项（${(s.actions || []).length}）</h4>${actions}
    </div></div></div>
    <div class="two-col">
      <div class="box-green"><h4 class="sec-title">${ICON.check} 会议决议</h4>${decisions}</div>
      <div class="box-amber"><h4 class="sec-title">${ICON.warn} 风险 / 问题</h4>${risks}</div>
    </div>`;
}

const AV_COLORS = ['#6366f1', '#f43f5e', '#06b6d4', '#10b981', '#a855f7', '#f59e0b', '#3b82f6', '#14b8a6'];
const AV_GRADS = [
  'linear-gradient(135deg,#6366f1,#8b5cf6)',
  'linear-gradient(135deg,#f43f5e,#fb923c)',
  'linear-gradient(135deg,#06b6d4,#3b82f6)',
  'linear-gradient(135deg,#10b981,#14b8a6)',
  'linear-gradient(135deg,#ec4899,#a855f7)',
  'linear-gradient(135deg,#f59e0b,#f97316)',
  'linear-gradient(135deg,#3b82f6,#6366f1)',
  'linear-gradient(135deg,#14b8a6,#0ea5e9)',
];
function avatarColor(name) {
  let h = 0;
  for (const ch of String(name || '')) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return AV_COLORS[h % AV_COLORS.length];
}
function avatarGrad(name) {
  let h = 0;
  for (const ch of String(name || '')) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return AV_GRADS[h % AV_GRADS.length];
}
function initials(name) {
  const n = String(name || '').trim();
  if (!n || n === '—') return '—';
  const parts = n.replace(/_/g, ' ').split(/\s+/);
  if (parts.length >= 2 && parts.slice(0, 2).every((p) => /^[A-Za-z]+$/.test(p))) {
    return (parts[0][0] + parts[1][0]).toUpperCase();
  }
  return /^[A-Za-z]/.test(n) ? n.slice(0, 2).toUpperCase() : n.slice(0, 1);
}

function transcriptHtml(utts, q, clickable) {
  const kw = (q || '').trim().toLowerCase();
  const list = kw ? utts.filter((u) => u.text.toLowerCase().includes(kw) || String(u.speaker).toLowerCase().includes(kw)) : utts;
  if (!list.length) return '<div class="empty-hint">没有匹配的转写内容</div>';
  return list.map((u) => {
    const hl = kw ? esc(u.text).replace(new RegExp(kw.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi'),
      (m) => `<mark style="background:#fde68a">${m}</mark>`) : esc(u.text);
    return `<div class="utt ${clickable ? 'clickable' : ''}" data-start="${Number(u.start || 0)}"><div class="utt-time" title="${clickable ? '点击跳转到此处播放' : ''}">${hms(u.start)}</div>
      <div class="utt-main"><div class="utt-head">
        <div class="avatar sm" style="background:${avatarGrad(u.speaker)}">${esc(initials(u.speaker))}</div>
        <span class="utt-name">${esc(u.speaker)}</span></div>
        <div class="utt-text">${hl}</div></div></div>`;
  }).join('');
}

function bindTranscriptSeek(containerSel, audioSel) {
  $$(containerSel + ' .utt.clickable').forEach((row) => {
    row.onclick = () => {
      if (window.getSelection && String(window.getSelection()).trim()) return;
      const audio = $(audioSel);
      if (!audio) return;
      const t = Number(row.dataset.start || 0);
      audio.currentTime = t;
      audio.play().catch(() => {});
    };
  });
}

function slidesHtml(d) {
  const s = d.summary;
  if (!s) return '<div class="empty-hint">还没有纪要，无法生成幻灯片</div>';
  const slides = [
    { t: d.title, sub: `${d.started_at} · ${Math.round(d.duration / 60)} 分钟 · ${d.speaker_count} 人`, body: s.overview },
    ...(s.topics || []).slice(0, 6).map((t, i) => ({ t: `议题 ${i + 1}：${t.title}`, body: t.detail })),
    { t: '行动项', body: (s.actions || []).map((a) => `• ${a.task}（${a.owner} · ${a.due}）`).join('\n') || '（无）' },
    { t: '决议与风险', body: [...(s.decisions || []).map((x) => '✓ ' + x), ...(s.risks || []).map((x) => '! ' + x)].join('\n') || '（无）' },
  ];
  return `<div style="display:flex;justify-content:flex-end;margin-bottom:12px">
    <button class="btn outline sm" id="btnExportSlides">${ICON.down} 导出可演示 HTML 幻灯片</button></div>
    <div class="slides">${slides.map((sl, i) => `
    <div class="mini-card" style="margin-bottom:12px;background:linear-gradient(135deg,#f6f9ff,#eef3ff)">
      <div class="muted" style="font-size:12px">第 ${i + 1} / ${slides.length} 页</div>
      <h3 style="margin:6px 0 10px">${esc(sl.t)}</h3>
      ${sl.sub ? `<div class="muted" style="margin-bottom:8px">${esc(sl.sub)}</div>` : ''}
      <div style="white-space:pre-wrap;line-height:1.8">${esc(sl.body || '')}</div>
    </div>`).join('')}</div>`;
}

function renderNotes() {
  const d = S.notesDetail;
  if (!d) return;
  const sp = d.speakers || [];
  const names = sp.map((s) => s.name).join('、') || '—';
  const hasAudio = !!(d.audio && d.audio.length);
  const tabs = [['notes', '会议纪要'], ['text', '原文转写'], ['slides', '摘要幻灯片']];
  let body = '';
  if (S.notesTab === 'notes') body = structHtml(d.summary);
  else if (S.notesTab === 'text') body = `<div class="card"><div class="notes-body"><div class="card-inner">
      <div class="search-box" style="margin-bottom:10px">${ICON.doc}
        <input id="notesSearch" placeholder="搜索转写内容…" value="${esc(S.notesSearch || '')}"/></div>
      ${hasAudio ? '<div class="muted" style="font-size:12px;margin-bottom:8px">提示：点击任意发言行可跳转右侧录音播放位置</div>' : ''}
      <div id="notesTranscript">${transcriptHtml(d.utterances || [], S.notesSearch, hasAudio)}</div></div></div></div>`;
  else body = `<div class="card"><div class="notes-body"><div class="card-inner">${slidesHtml(d)}</div></div></div>`;

  $('#notesWrap').innerHTML = `
    <div class="notes-main">
      <div class="card notes-header">
        <div class="notes-title-row">
          <div>
            <h3 class="notes-title"><span class="notes-title-ico">${ICON.doc}</span><span id="notesTitle">${esc(d.title)}</span></h3>
            <div class="notes-meta">
              <span class="meta-pill">${ICON.cal}${esc(d.started_at)}</span>
              <span class="meta-pill">${ICON.clock}${ms(d.duration)}（${Math.round(d.duration / 60)} 分钟）</span>
              <span class="meta-pill">${ICON.users}${d.speaker_count} 位发言人</span>
              <span class="meta-pill">${ICON.lang}${esc(langLabel(d.language))}</span>
            </div>
          </div>
          <div class="notes-tools">
            <button class="btn ghost sm" id="btnNotesEdit">${ICON.edit} 编辑</button>
            <button class="btn ghost sm" id="btnNotesRegen">${ICON.refresh} 重新生成</button>
            <button class="btn ghost sm" id="btnNotesShare">${ICON.share} 复制纪要</button>
            <button class="btn primary sm" id="btnNotesExport">${ICON.down} 导出</button>
          </div>
        </div>
        <div class="tabs">
          ${tabs.map(([k, n]) => `<button class="tab ${S.notesTab === k ? 'active' : ''}" data-ntab="${k}">${n}</button>`).join('')}
        </div>
      </div>
      ${body}
    </div>
    <div class="notes-side">
      <div class="card side-card">
        <h4 class="sec-title">${ICON.info} 会议信息</h4>
        <dl class="kv">
          <dt>${ICON.doc} 会议主题</dt><dd>${esc(d.title)}</dd>
          <dt>${ICON.clock} 会议时间</dt><dd>${esc(d.started_at)}（${Math.round(d.duration / 60)} 分钟）</dd>
          <dt>${ICON.users} 参会人（${d.speaker_count}）</dt><dd>${esc(names)}</dd>
        </dl>
      </div>
      <div class="card side-card">
        <h4 class="sec-title">${ICON.list} 相关资源</h4>
        <div class="link-list">
          <button class="link-item" data-act="audio"><span class="li-ico">${ICON.play}</span>会议录音（${(d.audio || []).length}）${ICON.chev}</button>
          <button class="link-item" data-act="attach"><span class="li-ico">${ICON.doc}</span>附件（${(d.attachments || []).length}）${ICON.chev}</button>
        </div>
        ${hasAudio ? `<div class="audio-bar" style="margin-top:10px">
          <select id="notesAudioSel">${d.audio.map((a) => `<option value="${esc(a.url)}">${esc(a.name)}</option>`).join('')}</select>
          <audio id="notesAudio" controls src="${esc(d.audio[0].url)}"></audio></div>` : ''}
      </div>
      <div class="card side-card">
        <h4 class="sec-title">${ICON.spark} AI 助手</h4>
        <div class="link-list">
          <button class="link-item" data-act="email"><span class="li-ico">${ICON.mail}</span>生成汇报邮件${ICON.chev}</button>
          <button class="link-item" data-act="tasks"><span class="li-ico">${ICON.task}</span>复制待办清单（CSV）${ICON.chev}</button>
          <button class="link-item" data-act="ask"><span class="li-ico">${ICON.chat}</span>问这次会议（基于会议内容）${ICON.chev}</button>
        </div>
      </div>
    </div>`;

  $$('[data-ntab]').forEach((b) => (b.onclick = () => { S.notesTab = b.dataset.ntab; renderNotes(); }));
  $('#btnNotesEdit').onclick = openEditSummary;
  $('#btnNotesRegen').onclick = async () => {
    try {
      await api(`/api/sessions/${encodeURIComponent(d.id)}/regenerate`, {});
      toast('正在重新生成纪要…');
      pollJob(d.id, () => loadNotes(d.id));
    } catch (e) { toast(e.message, true); }
  };
  $('#btnNotesShare').onclick = async () => {
    const text = d.summary_md || JSON.stringify(d.summary || {}, null, 2);
    await copyText(text);
    toast('纪要已复制到剪贴板');
  };
  $('#btnNotesExport').onclick = (ev) => openExportMenu(ev, d.id);
  const expSl = $('#btnExportSlides');
  if (expSl) expSl.onclick = () => window.open(`/api/sessions/${encodeURIComponent(d.id)}/export?format=slides`, '_blank');
  const ns = $('#notesSearch');
  if (ns) ns.oninput = () => {
    S.notesSearch = ns.value;
    $('#notesTranscript').innerHTML = transcriptHtml(d.utterances || [], S.notesSearch, hasAudio);
    if (hasAudio) bindTranscriptSeek('#notesTranscript', '#notesAudio');
  };
  if (hasAudio) bindTranscriptSeek('#notesTranscript', '#notesAudio');
  const asel = $('#notesAudioSel');
  if (asel) asel.onchange = () => { $('#notesAudio').src = asel.value; $('#notesAudio').play().catch(() => {}); };

  $$('.link-item').forEach((li) => (li.onclick = () => notesAction(li.dataset.act, d)));
}

function readFileAsBase64(file) {
  return new Promise((resolve, reject) => {
    const fr = new FileReader();
    fr.onload = () => {
      const res = String(fr.result || '');
      const idx = res.indexOf(',');
      resolve(idx >= 0 ? res.slice(idx + 1) : res);
    };
    fr.onerror = () => reject(new Error('读取文件失败'));
    fr.readAsDataURL(file);
  });
}

function openAttachmentsModal(d) {
  const render = (det) => {
    const list = det.attachments || [];
    openModal(`<h3>会议附件（${list.length}）</h3>
      <div style="margin-bottom:12px">
        <input type="file" id="attachFileInput" />
      </div>
      <div>${list.map((a) => `
        <div class="attach-row">
          <a href="${esc(a.url)}" target="_blank" style="color:var(--blue);text-decoration:none;word-break:break-all">${esc(a.name)}</a>
          <div class="inline">
            <span class="muted" style="font-size:12px">${formatBytes(a.size)}</span>
            <button class="icon-btn a-rm" data-name="${esc(a.name)}" title="删除">${ICON.trash}</button>
          </div>
        </div>`).join('') || '<div class="empty-hint">还没有上传附件</div>'}</div>
      <div class="modal-foot"><button class="btn primary" id="mOk">关闭</button></div>`);
    $('#mOk').onclick = closeModal;
    $('#attachFileInput').onchange = async (ev) => {
      const f = ev.target.files && ev.target.files[0];
      if (!f) return;
      try {
        toast('正在上传附件…');
        const b64 = await readFileAsBase64(f);
        const r = await api(`/api/sessions/${encodeURIComponent(det.id)}/attachments`, {
          name: f.name, content_base64: b64,
        });
        S.notesDetail = r.session;
        renderNotes();
        render(r.session);
        toast('附件已上传');
      } catch (e) { toast(e.message, true); }
    };
    $$('.a-rm').forEach((btn) => {
      btn.onclick = async () => {
        try {
          const r = await api(`/api/sessions/${encodeURIComponent(det.id)}/attachments/delete`, {
            name: btn.dataset.name,
          });
          S.notesDetail = r.session;
          renderNotes();
          render(r.session);
          toast('已删除附件');
        } catch (e) { toast(e.message, true); }
      };
    });
  };
  render(d);
}

function notesAction(act, d) {
  if (act === 'audio') {
    const el = $('#notesAudio');
    if (el) { el.scrollIntoView({ block: 'center' }); el.play().catch(() => {}); }
    else toast('这个会议没有录音文件');
    return;
  }
  if (act === 'attach') { openAttachmentsModal(d); return; }
  if (act === 'tasks') {
    const rows = (d.summary && d.summary.actions) || [];
    if (!rows.length) { toast('没有待办可提取'); return; }
    const csv = '\uFEFF任务,负责人,截止时间,状态\n' +
      rows.map((a) => [a.task, a.owner, a.due, a.status].map((x) => `"${String(x).replace(/"/g, '""')}"`).join(',')).join('\n');
    copyText(csv);
    openModal(`<h3>待办清单（已复制 CSV）</h3><pre>${esc(csv)}</pre>
      <div class="modal-foot"><button class="btn primary" id="mOk">好</button></div>`);
    $('#mOk').onclick = closeModal;
    return;
  }
  if (act === 'email') {
    openModal('<h3>正在生成汇报邮件…</h3><div class="empty-hint">调用 AI 中，通常 10~30 秒</div>');
    api(`/api/sessions/${encodeURIComponent(d.id)}/email`, {}).then((r) => {
      openModal(`<h3>汇报邮件</h3><pre>${esc(r.text)}</pre>
        <div class="modal-foot"><button class="btn ghost" id="mCopy">复制</button>
        <button class="btn primary" id="mOk">关闭</button></div>`);
      $('#mOk').onclick = closeModal;
      $('#mCopy').onclick = () => { copyText(r.text); toast('已复制'); };
    }).catch((e) => {
      openModal(`<h3>生成失败</h3><p class="muted">${esc(e.message)}</p>
        <div class="modal-foot"><button class="btn primary" id="mOk">关闭</button></div>`);
      $('#mOk').onclick = closeModal;
    });
    return;
  }
  if (act === 'ask') openAskModal(d);
}

function openAskModal(d) {
  const history = [];
  const render = () => {
    openModal(`<h3>问这次会议</h3>
      <div class="kb-chat" id="askChat" style="max-height:40vh">${history.map((h) =>
        `<div class="bubble ${h.role === 'user' ? 'q' : 'a'}">${esc(h.content)}</div>`).join('') ||
        '<div class="empty-hint">基于这场会议的转写和纪要提问</div>'}</div>
      <div class="kb-input"><input id="askInput" placeholder="例如：谁负责数据维护？"/>
        <button class="btn primary sm" id="askGo">提问</button></div>
      <div class="modal-foot"><button class="btn ghost" id="mOk">关闭</button></div>`);
    $('#mOk').onclick = closeModal;
    const go = async () => {
      const q = $('#askInput').value.trim();
      if (!q) return;
      history.push({ role: 'user', content: q });
      history.push({ role: 'assistant', content: '思考中…' });
      render();
      try {
        const r = await api(`/api/sessions/${encodeURIComponent(d.id)}/ask`, { question: q, history: history.slice(0, -2) });
        history[history.length - 1].content = r.text;
      } catch (e) { history[history.length - 1].content = '出错：' + e.message; }
      render();
    };
    $('#askGo').onclick = go;
    $('#askInput').onkeydown = (ev) => { if (ev.key === 'Enter') go(); };
  };
  render();
}

function openEditSummary() {
  const d = S.notesDetail;
  const s = d.summary || { overview: '', topics: [], actions: [], decisions: [], risks: [] };
  const actions = (s.actions || []).map((a) => ({ ...a }));
  const html = () => `
    <h3>编辑会议纪要</h3>
    <label class="field"><span class="field-label">会议概述</span>
      <textarea id="eOverview" rows="4">${esc(s.overview || '')}</textarea></label>
    <label class="field"><span class="field-label">关键议题（每行：标题｜内容）</span>
      <textarea id="eTopics" rows="4">${esc((s.topics || []).map((t) => `${t.title}｜${t.detail}`).join('\n'))}</textarea></label>
    <label class="field"><span class="field-label">会议决议（每行一条）</span>
      <textarea id="eDecisions" rows="3">${esc((s.decisions || []).join('\n'))}</textarea></label>
    <label class="field"><span class="field-label">风险 / 问题（每行一条）</span>
      <textarea id="eRisks" rows="3">${esc((s.risks || []).join('\n'))}</textarea></label>
    <div class="field"><span class="field-label">行动项</span>
      <div id="eActions">${actions.map((a, i) => actionRow(a, i)).join('')}</div>
      <button class="btn ghost sm" id="eAddAction" style="margin-top:8px">+ 添加一条</button></div>
    <div class="modal-foot"><button class="btn ghost" id="mCancel">取消</button>
      <button class="btn primary" id="mOk">保存</button></div>`;
  const actionRow = (a, i) => `<div class="inline" style="margin-bottom:6px" data-i="${i}">
      <input type="text" class="a-task" value="${esc(a.task)}" placeholder="事项" style="flex:2"/>
      <input type="text" class="a-owner" value="${esc(a.owner)}" placeholder="负责人" style="flex:1"/>
      <input type="text" class="a-due" value="${esc(a.due)}" placeholder="期限" style="flex:1"/>
      <select class="a-status" style="width:110px">
        ${['未开始', '进行中', '已完成'].map((x) => `<option ${a.status === x ? 'selected' : ''}>${x}</option>`).join('')}
      </select>
      <button class="icon-btn a-del" title="删除">${ICON.trash}</button></div>`;
  openModal(html());
  const syncActionsFromDom = () => {
    actions.length = 0;
    $$('#eActions [data-i]').forEach((row) => {
      actions.push({
        task: $('.a-task', row).value,
        owner: $('.a-owner', row).value,
        due: $('.a-due', row).value,
        status: $('.a-status', row).value,
      });
    });
  };
  const bind = () => $$('.a-del').forEach((b) => (b.onclick = () => {
    syncActionsFromDom();
    const i = Number(b.closest('[data-i]').dataset.i);
    actions.splice(i, 1);
    $('#eActions').innerHTML = actions.map((a, j) => actionRow(a, j)).join('');
    bind();
  }));
  bind();
  $('#eAddAction').onclick = () => {
    syncActionsFromDom();
    actions.push({ task: '', owner: '—', due: '—', status: '未开始' });
    $('#eActions').innerHTML = actions.map((a, j) => actionRow(a, j)).join('');
    bind();
  };
  $('#mCancel').onclick = closeModal;
  $('#mOk').onclick = async () => {
    const next = {
      overview: $('#eOverview').value.trim(),
      topics: $('#eTopics').value.split('\n').map((l) => l.trim()).filter(Boolean).map((l) => {
        const p = l.split('｜');
        return { title: (p[0] || '').trim(), detail: p.slice(1).join('｜').trim() };
      }),
      decisions: $('#eDecisions').value.split('\n').map((l) => l.trim()).filter(Boolean),
      risks: $('#eRisks').value.split('\n').map((l) => l.trim()).filter(Boolean),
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
      S.notesDetail = r.session;
      closeModal(); renderNotes(); toast('已保存');
    } catch (e) { toast(e.message, true); }
  };
}

function openExportMenu(ev, id) {
  openModal(`<h3>导出</h3>
    <div class="link-list">
      <div class="link-item" data-f="md"><span class="li-ico">${ICON.doc}</span>会议纪要（Markdown）${ICON.chev}</div>
      <div class="link-item" data-f="slides"><span class="li-ico">${ICON.ppt}</span>摘要幻灯片（独立 HTML）${ICON.chev}</div>
      <div class="link-item" data-f="txt"><span class="li-ico">${ICON.doc}</span>文字稿（纯文本）${ICON.chev}</div>
      <div class="link-item" data-f="json"><span class="li-ico">${ICON.doc}</span>全部数据（JSON）${ICON.chev}</div>
    </div><div class="modal-foot"><button class="btn ghost" id="mOk">关闭</button></div>`);
  $('#mOk').onclick = closeModal;
  $$('.link-item').forEach((li) => (li.onclick = () => {
    window.open(`/api/sessions/${encodeURIComponent(id)}/export?format=${li.dataset.f}`, '_blank');
    closeModal();
  }));
}

async function copyText(text) {
  try { await navigator.clipboard.writeText(text); }
  catch (e) {
    const ta = document.createElement('textarea');
    ta.value = text; document.body.appendChild(ta); ta.select();
    document.execCommand('copy'); ta.remove();
  }
}

function pollJob(id, onDone) {
  const t = setInterval(async () => {
    try {
      const r = await api('/api/sessions/' + encodeURIComponent(id));
      const job = r.session.job;
      if (job && job.done) {
        clearInterval(t);
        if (job.error) toast('处理失败：' + job.error, true);
        else { toast(job.warning || '完成', !!job.warning); onDone && onDone(); }
      }
    } catch (e) { clearInterval(t); }
  }, 1200);
}

// ---------------------------------------------------------------- 会议记录
async function loadHistory() {
  const [res, tr] = await Promise.all([
    api('/api/sessions?q=' + encodeURIComponent(S.histQuery) + '&sort=' + S.histSort),
    api('/api/trash').catch(() => ({ items: [] })),
  ]);
  S.sessions = res.sessions;
  S.trashCount = (tr.items || []).length;
  const tb = $('#trashBadge');
  if (tb) tb.textContent = S.trashCount ? `(${S.trashCount})` : '';
  renderHistoryList();
  if (S.selId && S.sessions.some((s) => s.id === S.selId)) await selectSession(S.selId);
  else if (S.sessions.length) await selectSession(S.sessions[0].id);
  else $('#histDetail').innerHTML = '<div class="empty-hint">没有匹配的会议</div>';
}

function renderHistoryList() {
  const per = 8;
  const total = S.sessions.length;
  const pages = Math.max(1, Math.ceil(total / per));
  S.histPage = Math.min(S.histPage, pages);
  const items = S.sessions.slice((S.histPage - 1) * per, S.histPage * per);
  const sortText = { recent: '最近优先', duration: '时长优先', title: '名称排序' }[S.histSort] || '最近优先';
  $('#histCount').innerHTML = `<span>共 ${total} 条会议记录</span><span class="muted">${sortText}</span>`;
  $('#histList').innerHTML = items.map((s) => `
    <button type="button" class="hist-item ${s.id === S.selId ? 'active' : ''}" data-id="${esc(s.id)}">
      <div class="hist-title">${esc(s.title)}</div>
      <div class="hist-sub">${esc(s.started_at)}（${Math.round(s.duration / 60)} 分钟）</div>
      <div class="tags">${s.tags.map((t) => `<span class="tag">${esc(t)}</span>`).join('')}
        ${s.has_summary ? '<span class="tag" style="background:#e7f8f0;color:#067647">已生成纪要</span>' : ''}
        ${!s.has_transcript ? '<span class="tag" style="background:#fff4e5;color:#b54708">无转写</span>' : ''}</div>
    </button>`).join('') || '<div class="empty-hint">还没有会议记录</div>';
  $$('#histList .hist-item').forEach((el) => (el.onclick = () => selectSession(el.dataset.id)));
  let pg = '';
  if (pages > 1) {
    pg += `<button data-p="${S.histPage - 1}" ${S.histPage === 1 ? 'disabled' : ''}>‹</button>`;
    for (let i = 1; i <= pages; i++) {
      if (pages > 7 && i > 2 && i < pages - 1 && Math.abs(i - S.histPage) > 1) {
        if (i === 3) pg += '<span class="muted">…</span>';
        continue;
      }
      pg += `<button data-p="${i}" class="${i === S.histPage ? 'active' : ''}">${i}</button>`;
    }
    pg += `<button data-p="${S.histPage + 1}" ${S.histPage === pages ? 'disabled' : ''}>›</button>`;
  }
  $('#histPager').innerHTML = pg;
  $$('#histPager button').forEach((b) => (b.onclick = () => {
    const p = Number(b.dataset.p);
    if (p >= 1) { S.histPage = p; renderHistoryList(); }
  }));
}

async function selectSession(id) {
  S.selId = id;
  renderHistoryList();
  try {
    const r = await api('/api/sessions/' + encodeURIComponent(id));
    if (S.selId !== id) return;
    S.selDetail = r.session;
    renderHistoryDetail();
    if (S.wikiJump && S.wikiJump.id === id) {
      const row = $$('#histText .utt').find(el => Number(el.dataset.start) === S.wikiJump.start);
      if (row) { row.scrollIntoView({ block: 'center' }); row.classList.add('wiki-cited'); }
      S.wikiJump = null;
    }
  } catch (e) {
    $('#histDetail').innerHTML = `<div class="empty-hint">${esc(e.message)}</div>`;
  }
}

function renderHistoryDetail() {
  const d = S.selDetail;
  if (!d) return;
  const hasAudio = !!(d.audio && d.audio.length);
  const tabs = [['text', '转写全文'], ['people', '参会人'], ['info', '会议信息']];
  let body = '';
  if (S.histTab === 'text') {
    body = `<div class="mini-card"><h4>${ICON.doc} 转写全文</h4>
      <div class="search-box" style="margin-bottom:10px">${ICON.doc}
        <input id="histTextSearch" placeholder="搜索转写内容…"/></div>
      ${hasAudio ? '<div class="muted" style="font-size:12px;margin-bottom:8px">提示：点击任意发言行可跳转上方录音播放位置</div>' : ''}
      <div id="histText">${transcriptHtml(d.utterances || [], '', hasAudio)}</div></div>`;
  } else if (S.histTab === 'people') {
    body = `<div class="mini-card"><h4>${ICON.users} 参会人发言统计
        <button class="btn ghost sm" id="btnHistSpk2" style="margin-left:auto">${ICON.edit} 重命名 / 合并说话人</button></h4>
      <div class="talkbar" style="margin:0 0 12px">${(d.speakers || []).map((s) =>
        `<i style="width:${s.percent}%;background:${esc(s.color)}"></i>`).join('')}</div>
      ${(d.speakers || []).map((s) => `<div class="talk-row" style="padding:8px 0">
        <span class="dot" style="background:${esc(s.color)}"></span>
        <span><b>${esc(s.name)}</b> <span class="muted">${s.count} 句</span></span>
        <span class="pct">${s.percent}%</span><span class="sec">${ms(s.seconds)}</span></div>`).join('') ||
        '<div class="empty-hint">没有数据</div>'}
      <h4 style="margin:18px 0 10px">${ICON.chat} 各人主要观点</h4>
      ${((d.summary && d.summary.participants) || []).map((p) =>
        `<div class="insight-item"><b>${esc(p.name)}（${esc(p.role)}）</b>
          ${(p.points || []).map((x) => `<div>· ${esc(x)}</div>`).join('')}</div>`).join('') ||
        '<div class="muted">生成纪要后这里会有每个人的观点</div>'}</div>`;
  } else {
    body = `<div class="mini-card"><h4>${ICON.info} 会议信息
        <button class="btn ghost sm" id="btnHistOpenDir" style="margin-left:auto">打开文件夹</button></h4>
      <dl class="kv">
        <dt>会议名称</dt><dd>${esc(d.title)}</dd>
        <dt>开始时间</dt><dd>${esc(d.started_at)}</dd>
        <dt>时长</dt><dd>${ms(d.duration)}</dd>
        <dt>参会人</dt><dd>${esc((d.speakers || []).map((s) => s.name).join('、') || '—')}</dd>
        <dt>发言条数</dt><dd>${d.utterance_count}</dd>
        <dt>录音设备</dt><dd>${esc((d.devices || []).join('、') || '—')}</dd>
        <dt>保存位置</dt><dd style="word-break:break-all">${esc(d.dir)}</dd>
      </dl></div>`;
  }

  $('#histDetail').innerHTML = `
    <div class="detail-head">
      <div>
        <h3 class="detail-title">${esc(d.title)}</h3>
        <div class="detail-meta">
          <span>${ICON.cal} ${esc(d.started_at)}</span>
          <span>${ICON.clock} ${Math.round(d.duration / 60)} 分钟</span>
          <span>${ICON.users} 参会人：${d.speaker_count}</span>
        </div>
      </div>
      <div class="notes-tools">
        <button class="btn primary sm" id="btnHistNotes">查看纪要</button>
        <button class="btn ghost sm" id="btnHistFollow">添加跟进</button>
        <details class="record-more"><summary>更多操作</summary><div>
        <button class="btn ghost sm" id="btnHistRename">${ICON.edit} 改名</button>
        <button class="btn ghost sm" id="btnHistReprocess">${ICON.refresh} 重新转写</button>
        <button class="btn ghost sm" id="btnHistDelete">${ICON.trash} 删除</button>
        </div></details>
      </div>
    </div>
    <div class="tabs" style="margin-top:12px;padding:0">
      ${tabs.map(([k, n]) => `<button class="tab ${S.histTab === k ? 'active' : ''}" data-htab="${k}">${n}</button>`).join('')}
    </div>
    ${hasAudio ? `<div class="audio-bar">
      <select id="histAudioSel">${d.audio.map((a) => `<option value="${esc(a.url)}">${esc(a.name)}</option>`).join('')}</select>
      <audio id="histAudio" controls src="${esc(d.audio[0].url)}"></audio></div>` : ''}
    <div class="detail-grid" style="grid-template-columns:1fr">${body}</div>`;

  $$('[data-htab]').forEach((b) => (b.onclick = () => { S.histTab = b.dataset.htab; renderHistoryDetail(); }));
  $('#btnHistNotes').onclick = () => { S.notesId = d.id; showView('notes'); };
  $('#btnHistFollow').onclick = () => followupForm(null, d);
  const hs = $('#histTextSearch');
  if (hs) hs.oninput = () => {
    $('#histText').innerHTML = transcriptHtml(d.utterances || [], hs.value, hasAudio);
    if (hasAudio) bindTranscriptSeek('#histText', '#histAudio');
  };
  if (hasAudio) bindTranscriptSeek('#histText', '#histAudio');
  const asel = $('#histAudioSel');
  if (asel) asel.onchange = () => { $('#histAudio').src = asel.value; };
  const openDirBtn = $('#btnHistOpenDir');
  if (openDirBtn) openDirBtn.onclick = () => api(`/api/sessions/${encodeURIComponent(d.id)}/open-folder`, {}).catch((e) => toast(e.message, true));
  const spkBtn2 = $('#btnHistSpk2');
  if (spkBtn2) spkBtn2.onclick = () => openHistSpeakerModal(d);
  $('#btnHistRename').onclick = () => {
    openModal(`<h3>改名</h3><input id="rnInput" value="${esc(d.title)}"/>
      <div class="modal-foot"><button class="btn ghost" id="mCancel">取消</button>
      <button class="btn primary" id="mOk">保存</button></div>`);
    $('#mCancel').onclick = closeModal;
    $('#mOk').onclick = async () => {
      const title = $('#rnInput').value.trim();
      if (!title) return;
      await api(`/api/sessions/${encodeURIComponent(d.id)}/rename`, { title });
      closeModal(); loadHistory(); toast('已改名');
    };
  };
  $('#btnHistReprocess').onclick = async () => {
    try {
      await api(`/api/sessions/${encodeURIComponent(d.id)}/process`, { summary: true, correct: true });
      toast('正在重新转写并生成纪要…');
      pollJob(d.id, () => selectSession(d.id));
    } catch (e) { toast(e.message, true); }
  };
  $('#btnHistDelete').onclick = () => {
    openModal(`<h3>删除这场会议？</h3><p class="muted">录音、文字稿和纪要会一起移到回收目录（recordings/.trash），可以手动恢复。</p>
      <div class="modal-foot"><button class="btn ghost" id="mCancel">取消</button>
      <button class="btn danger" id="mOk">删除</button></div>`);
    $('#mCancel').onclick = closeModal;
    $('#mOk').onclick = async () => {
      try {
        await api(`/api/sessions/${encodeURIComponent(d.id)}/delete`, {});
        closeModal();
        S.selId = null; S.selDetail = null;
        toast('已移到回收目录');
        loadHistory();
      } catch (e) { toast(e.message, true); }
    };
  };
}

function openHistSpeakerModal(d) {
  const sp = d.speakers || [];
  const rows = sp.map((s) => `
    <div class="spk-edit-row" data-label="${esc(s.name)}">
      <div class="avatar" style="background:${esc(s.color)}">${esc(s.initials)}</div>
      <input type="text" value="${esc(s.name)}" class="spk-name-input" />
      <select class="spk-merge">
        <option value="">合并到…</option>
        ${sp.filter((x) => x.name !== s.name)
          .map((x) => `<option value="${esc(x.name)}">${esc(x.name)}</option>`).join('')}
      </select>
      <span class="muted">${ms(s.seconds)}</span>
    </div>`).join('');
  openModal(`<h3>重命名 / 合并说话人</h3>
    <p class="muted">修改会同步写入 session.json、transcript.json 和 transcript.md。</p>
    ${rows || '<div class="empty-hint">该会议还没有识别到说话人</div>'}
    <div class="modal-foot"><button class="btn ghost" id="mCancel">取消</button>
      <button class="btn primary" id="mOk">保存</button></div>`);
  $('#mCancel').onclick = closeModal;
  $('#mOk').onclick = async () => {
    for (const row of $$('.spk-edit-row')) {
      const label = row.dataset.label;
      const name = $('.spk-name-input', row).value.trim();
      const merge = $('.spk-merge', row).value;
      if (merge) {
        await api(`/api/sessions/${encodeURIComponent(d.id)}/speaker/merge`, { src: label, dst: merge })
          .catch((e) => toast(e.message, true));
      } else if (name && name !== label) {
        await api(`/api/sessions/${encodeURIComponent(d.id)}/speaker/rename`, { label, name })
          .catch((e) => toast(e.message, true));
      }
    }
    closeModal();
    await loadHistory();
    toast('说话人已更新');
  };
}

async function openTrashModal() {
  const render = async () => {
    const r = await api('/api/trash');
    const items = r.items || [];
    S.trashCount = items.length;
    const tb = $('#trashBadge');
    if (tb) tb.textContent = S.trashCount ? `(${S.trashCount})` : '';
    openModal(`<h3>回收站（${items.length}）</h3>
      <p class="muted">已删除的会议保存在 recordings/.trash，可以恢复或彻底清除。</p>
      <div>${items.map((it) => `
        <div class="trash-row">
          <div><b>${esc(it.title)}</b><div class="muted" style="font-size:12px">删除于 ${esc(it.deleted_at)}</div></div>
          <div class="inline">
            <button class="btn outline sm t-restore" data-id="${esc(it.id)}">恢复</button>
            <button class="btn danger sm t-purge" data-id="${esc(it.id)}">彻底删除</button>
          </div>
        </div>`).join('') || '<div class="empty-hint">回收站是空的</div>'}</div>
      <div class="modal-foot">
        ${items.length ? '<button class="btn danger" id="mEmpty">清空回收站</button>' : ''}
        <button class="btn primary" id="mOk">关闭</button></div>`);
    $('#mOk').onclick = closeModal;
    const emp = $('#mEmpty');
    if (emp) emp.onclick = async () => {
      await api('/api/trash/empty', {});
      toast('回收站已清空');
      render();
    };
    $$('.t-restore').forEach((b) => {
      b.onclick = async () => {
        try {
          await api(`/api/trash/${encodeURIComponent(b.dataset.id)}/restore`, {});
          toast('已恢复会议');
          await loadHistory();
          render();
        } catch (e) { toast(e.message, true); }
      };
    });
    $$('.t-purge').forEach((b) => {
      b.onclick = async () => {
        try {
          await api(`/api/trash/${encodeURIComponent(b.dataset.id)}/purge`, {});
          toast('已彻底删除');
          render();
        } catch (e) { toast(e.message, true); }
      };
    });
  };
  render().catch((e) => toast(e.message, true));
}

function openImportModal() {
  openModal(`<h3>导入本地音频</h3>
    <p class="muted">支持 .wav（直接转写），以及 .mp3 / .m4a / .ogg（本机有 ffmpeg 时自动转码）。</p>
    <label class="field"><span class="field-label">会议名称（留空则使用文件名）</span>
      <input id="impTitle" type="text" placeholder="例如：项目复盘录音" /></label>
    <label class="field"><span class="field-label">选择音频文件</span>
      <input id="impFile" type="file" accept=".wav,.mp3,.m4a,.ogg,audio/*" /></label>
    <label class="check"><input type="checkbox" id="impAutoProcess" checked /> 导入后立即转写并生成纪要</label>
    <div class="modal-foot"><button class="btn ghost" id="mCancel">取消</button>
      <button class="btn primary" id="mOk">开始导入</button></div>`);
  $('#mCancel').onclick = closeModal;
  $('#mOk').onclick = async () => {
    const f = $('#impFile').files && $('#impFile').files[0];
    if (!f) return toast('请先选择一个音频文件', true);
    const btn = $('#mOk');
    btn.disabled = true; btn.textContent = '导入中…';
    try {
      const b64 = await readFileAsBase64(f);
      const process = $('#impAutoProcess').checked;
      const r = await api('/api/sessions/import', {
        title: $('#impTitle').value.trim(),
        filename: f.name,
        content_base64: b64,
        process,
      });
      closeModal();
      S.selId = r.session.id;
      showView('history');
      toast(process ? '已导入，正在后台转写与生成纪要…' : '音频已导入');
      if (process) pollJob(r.session.id, () => loadHistory());
    } catch (e) {
      toast(e.message, true);
      btn.disabled = false; btn.textContent = '开始导入';
    }
  };
}

// ---------------------------------------------------------------- 知识库
async function loadWiki() {
  try {
    const w = await api('/api/wiki');
    if (S.view !== 'kb') return;
    if (!S.wikiStatus || S.wikiStatus.mode !== w.mode) $('#wikiMode').value = w.mode;
    if (S.wikiStatus?.scope !== w.scope) {
      S.kbHistory = [];
      S.kbHits = [];
      $('#kbChat').replaceChildren();
      $('#kbHits').replaceChildren();
    }
    S.wikiStatus = w;
    $('#wikiStatus').textContent = w.mode === 'off' ? '未启用' :
      [w.engine, w.busy ? '更新中' : w.meetings + ' 场会议 · ' + (w.materials || 0) + ' 份资料', w.note].filter(Boolean).join(' · ');
    const progress = w.learning;
    $('#wikiLearning').hidden = !progress;
    if (progress) {
      const enabled = w.mode === 'learn';
      $('#wikiLearnState').textContent = enabled
        ? [progress.state, `${progress.completed} / ${progress.total} 份来源`, progress.model].filter(Boolean).join(' · ')
        : progress.state + '，当前不进行三类归纳';
      for (const button of $$('#wikiLearnKinds button')) {
        const kind = button.dataset.kind;
        const label = {question: '提问方法', case: '问题与解决', person: '人物思路'}[kind];
        button.textContent = enabled ? `${label} · ${progress.counts[kind]} 条` : label;
        button.disabled = !enabled || !progress.counts[kind];
        button.onclick = () => { $('#wikiKind').value = kind; $('#kbSearch').value = ''; kbSearch(); $('#kbSearch').focus(); };
      }
      $('#wikiLearnTime').textContent = progress.last_success
        ? '最近归纳成功 ' + new Date(progress.last_success * 1000).toLocaleString('zh-CN')
        : enabled ? '当前范围尚无该模型的成功归纳记录' : '';
    }
    if (w.mode !== 'off') S.wikiTimer = setTimeout(loadWiki, 4000);
  } catch (e) { toast(e.message, true); }
}

async function kbSearch() {
  const q = $('#kbSearch').value.trim();
  const kind = $('#wikiKind').value;
  const scope = S.wikiStatus?.scope;
  try {
    let hits = [];
    if (S.wikiStatus?.mode !== 'off') hits = (await api('/api/wiki/search', { query: q, kind })).hits;
    if (!hits.length && q && !kind && S.wikiStatus?.mode === 'off') hits = (await api('/api/kb/search', { q })).hits;
    if (scope !== S.wikiStatus?.scope) return;
    S.kbHits = hits;
    $('#kbHits').innerHTML = hits.length ? hits.map(h => `
      <article class="kb-hit">
        ${h.finding ? '<strong>' + esc(h.topic) + '</strong><div>' + esc(h.finding) + '</div>' : ''}
        ${(h.evidence || [h]).map(r => `<button class="wiki-source" data-id="${esc(r.session_id || h.session_id)}" data-start="${Number(r.start)}">
          <span class="h">${esc(r.title || h.title)} · ${esc(r.speaker)} · ${r.paragraph ? '段落 ' + Number(r.paragraph) : hms(r.start)}</span>
          <span>${esc(r.text)}</span></button>`).join('')}
      </article>`).join('') : '<div class="empty-hint">没有找到相关内容</div>';
    $$('.wiki-source').forEach(el => (el.onclick = () => {
      if (el.dataset.id.startsWith('material-')) { readMaterial(el.dataset.id); return; }
      S.selId = el.dataset.id; S.histTab = 'text'; S.histQuery = ''; $('#histSearch').value = '';
      S.wikiJump = { id: S.selId, start: Number(el.dataset.start) };
      showView('history');
    }));
  } catch (e) { toast(e.message, true); }
}

async function kbAsk() {
  const q = $('#kbQuestion').value.trim();
  if (!q) return;
  const chat = $('#kbChat');
  const qEl = document.createElement('div');
  qEl.className = 'bubble q';
  qEl.textContent = q;
  const aEl = document.createElement('div');
  aEl.className = 'bubble a';
  aEl.textContent = '思考中…';
  chat.appendChild(qEl);
  chat.appendChild(aEl);
  chat.scrollTop = chat.scrollHeight;
  $('#kbQuestion').value = '';
  const hist = S.kbHistory.slice(-6);
  const scope = S.wikiStatus?.scope;
  try {
    const r = await api('/api/kb/ask', { question: q, history: hist, scope });
    if (S.wikiStatus?.scope !== r.scope) { aEl.textContent = '会议范围已更改，请重新提问'; return; }
    aEl.textContent = r.text;
    S.kbHistory.push({ role: 'user', content: q }, { role: 'assistant', content: r.text });
  } catch (e) {
    aEl.textContent = '出错：' + e.message;
  }
  chat.scrollTop = chat.scrollHeight;
}

// ---------------------------------------------------------------- 设置
const SET_TABS = [
  ['ai', 'AI 模型'],
  ['voice', '语音与转写'],
  ['output', '显示与输出'],
  ['privacy', '数据与应用'],
];

async function loadSettings() {
  const r = await api('/api/settings');
  if (S.view !== 'settings') return;
  S.settings = r.settings;
  const d = await api('/api/devices').catch(() => ({loopbacks: [], mics: []}));
  if (S.view !== 'settings') return;
  S.devices = { loopbacks: d.loopbacks, mics: d.mics, default_sys: d.default_sys, default_mic: d.default_mic };
  renderSettings();
}

function renderSettings() {
  stopSettingsProbe();
  const st = S.settings;
  const nav = $('#settingsNav');
  if (!nav.children.length) {
    nav.innerHTML = SET_TABS.map(([key, label]) =>
      `<button type="button" class="snav" data-stab="${key}">${label}</button>`).join('');
    nav.onclick = e => {
      const button = e.target.closest('[data-stab]');
      if (!button || S.setTab === button.dataset.stab) return;
      S.setTab = button.dataset.stab;
      $('.content').scrollTop = 0;
      renderSettings();
    };
  }
  for (const button of nav.children) {
    button.setAttribute('aria-pressed', String(button.dataset.stab === S.setTab));
  }
  const save = $('#btnSaveSettings');
  save.hidden = S.setTab === 'privacy';
  save.onclick = () => saveSettings(false);
  const main = $('#settingsMain');
  const sw = (id, on) => `<label class="switch"><input type="checkbox" id="${id}" ${on ? 'checked' : ''}><span></span></label>`;
  const modelsHtml = (ms) => {
    if (!ms || !ms.items) return '<div class="muted">未知</div>';
    return `<div class="model-list">${ms.items.map((it) => `
      <div class="model-row">
        <span>${esc(it.label)} <small class="muted">${it.required ? '' : '（可选）'}</small></span>
        <span class="chip ${it.exists ? 'ok' : (it.required ? 'warn' : '')}">${it.exists ? '已就绪' : '缺失'}</span>
      </div>`).join('')}</div>`;
  };

  if (S.setTab === 'ai') {
    if (!st.llm.providers) {
      main.textContent = '请重启 Meeting Copilot 以使用新版 AI 模型设置。';
      return;
    }
    main.innerHTML = `
      <div class="card panel">
        <h3>${ICON.spark} 模型连接</h3>
        <p class="desc">选择服务商，填写模型名称和 API Key，即可用于会议纪要、实时追问和知识库归纳。</p>
        <div class="row"><label class="row-label" for="sProvider">模型服务商</label>
          <select id="sProvider">${Object.entries(st.llm.providers).map(([id, p]) =>
            `<option value="${esc(id)}">${esc(p.label)}</option>`).join('')}</select></div>
        <div class="row" id="sGatewayRow"><label class="row-label" for="sBaseUrl">网关地址<small>使用兼容 OpenAI 的接口地址</small></label>
          <input id="sBaseUrl" placeholder="https://gateway.example.com/v1"/></div>
        <div class="row"><label class="row-label" for="sModel">模型名称</label>
          <input id="sModel" type="text" autocomplete="off" spellcheck="false" placeholder="输入服务商提供的模型 ID"/></div>
        <div class="row"><label class="row-label" for="sApiKey">API Key<small id="sKeyTarget"></small></label>
          <input id="sApiKey" type="password" autocomplete="off"/></div>
        <div class="row" id="sProxyRow"><label class="row-label" for="sProxy">网络代理<small>按公司网络要求填写</small></label>
          <input id="sProxy" placeholder="http://host:3128"/></div>
        <div class="inline llm-actions">
          <button class="btn outline sm" id="btnTestLLM">测试连接</button>
          <span class="muted" id="llmState" role="status"></span>
        </div>

      </div>
      <div class="card panel">
        <h3>${ICON.spark} 会议助手</h3>
        <div class="row"><label class="row-label" for="sLiveIns">实时要点与评审追问<small>开会时默认将近期转写文字发送给此模型</small></label>${sw('sLiveIns', st.llm.live_insights)}</div>
        <div class="row"><label class="row-label" for="sAutoActions">自动生成待办<small>识别任务、负责人和截止时间</small></label>${sw('sAutoActions', st.llm.auto_actions)}</div>
        <div class="row"><label class="row-label" for="sAutoIssues">自动识别问题与风险</label>${sw('sAutoIssues', st.llm.auto_issues)}</div>
        <div class="row"><label class="row-label" for="sCorrect">热词纠错<small>按热词表用 AI 修正同音错字</small></label>${sw('sCorrect', st.llm.correct_terms)}</div>
        <div class="row"><label class="row-label" for="sCustom">自定义提示词<small>补充纪要的重点或格式要求</small></label>
          <textarea id="sCustom" rows="3" placeholder="例如：重点关注时间节点和责任人">${esc(st.llm.custom_prompt)}</textarea></div>
      </div>`;
    const provider = $('#sProvider'), model = $('#sModel');
    const message = $('#llmState');
    let revision = 0;
    const selectProvider = () => {
      const p = st.llm.providers[provider.value];
      $('#sGatewayRow').classList.toggle('hidden', provider.value !== 'custom');
      $('#sProxyRow').classList.toggle('hidden', provider.value !== 'custom');
      $('#sBaseUrl').value = p.base_url;
      $('#sProxy').value = p.proxy;
      $('#sProxy').placeholder = p.has_proxy && !p.proxy ? '已配置代理，留空沿用' : 'http://host:3128';
      $('#sApiKey').value = '';
      $('#sKeyTarget').textContent = provider.value === 'custom' ? '由网关管理员提供' : '官方接口 · ' + new URL(p.base_url).hostname;
      $('#sApiKey').placeholder = p.has_key ? '已配置，留空沿用' : '输入此接口的 API Key';
      model.value = p.model || '';
      message.textContent = '';
      revision++;
    };
    provider.value = st.llm.provider;
    selectProvider();
    provider.onchange = selectProvider;
    for (const input of [model, $('#sApiKey'), $('#sBaseUrl'), $('#sProxy')]) {
      input.addEventListener('input', () => { revision++; message.textContent = ''; });
    }
    $('#btnTestLLM').onclick = async () => {
      if (!model.value.trim()) {
        message.textContent = '请先填写模型名称';
        model.focus();
        return;
      }
      const ticket = ++revision;
      message.textContent = '正在测试连接…';
      try {
        const draft = llmDraft();
        const r = await api('/api/llm/test', draft);
        if (ticket !== revision) return;
        message.textContent = `连接成功 · ${r.seconds}s`;
      } catch (e) { if (ticket === revision) message.textContent = e.message; }
    };
  } else if (S.setTab === 'voice') {
    main.innerHTML = `
      <div class="card panel">
        <h3>${ICON.mic} 语音与转写</h3>
        <p class="desc">录音设备、识别引擎和热词。改完点"保存设置"，下一场会议生效。</p>
        <div class="row"><label class="row-label" for="sSysDev">系统声音（远端）<small>一般选默认扬声器的回环设备</small></label>
          <select id="sSysDev">${S.devices.loopbacks.map((d) => `<option value="${esc(d.id)}">${esc(d.name)}</option>`).join('')}</select></div>
        <div class="row"><label class="row-label" for="sMicDev">麦克风（你）<small>说话时右边电平条应该跳动</small></label>
          <div><select id="sMicDev">${S.devices.mics.map((d) => `<option value="${esc(d.id)}">${esc(d.name)}</option>`).join('')}</select>
          <div class="meter" style="margin-top:10px"><div class="meter-fill" id="sMicMeter"></div></div></div></div>
        <div class="row"><label for="sLiveBackend" class="row-label">实时转写引擎</label>
          <select id="sLiveBackend">
            <option value="qwen3-asr-0.6b" ${st.realtime.backend === 'qwen3-asr-0.6b' ? 'selected' : ''}>千问 Qwen3-ASR-0.6B</option>
            <option value="sensevoice" ${st.realtime.backend === 'sensevoice' ? 'selected' : ''}>SenseVoice</option>
            <option value="whisper" ${st.realtime.backend === 'whisper' ? 'selected' : ''}>Whisper（英文及多语言，首次使用会下载模型）</option>
            <option value="paraformer" ${st.realtime.backend === 'paraformer' ? 'selected' : ''}>Paraformer（中文）</option>
          </select></div>
        <div class="row"><label class="row-label" for="sBackend">会后本地转写引擎</label>
          <select id="sBackend">
            <option value="sensevoice" ${st.asr.backend === 'sensevoice' ? 'selected' : ''}>SenseVoice（中文推荐，中英混说）</option>
            <option value="paraformer" ${st.asr.backend === 'paraformer' ? 'selected' : ''}>Paraformer（纯中文）</option>
            <option value="whisper" ${st.asr.backend === 'whisper' ? 'selected' : ''}>Whisper large-v3-turbo（英文更强，慢）</option>
          </select></div>
        <div class="row"><label class="row-label" for="sLang">识别语言</label>
          <select id="sLang">
            <option value="auto" ${st.asr.language === 'auto' ? 'selected' : ''}>自动（中文会议推荐）</option>
            <option value="zh" ${st.asr.language === 'zh' ? 'selected' : ''}>中文（普通话）</option>
            <option value="en" ${st.asr.language === 'en' ? 'selected' : ''}>English</option>
          </select></div>
        <div class="row"><label class="row-label" for="sRealtime">实时转写</label>${sw('sRealtime', st.realtime.enabled)}</div>
        <div class="row"><label class="row-label" for="sRefinement">会后精修<small>选择 GPT 后，录音结束、导入或重新转写时，将发言音频片段发送给 OpenAI，按 API 用量计费。失败时保留本地文字稿。</small></label>
          <select id="sRefinement" aria-label="会后精修方式">
            <option value="local">仅使用本地模型</option>
            <option value="gpt" ${st.asr.cloud_refine === undefined ? 'disabled' : ''} ${st.asr.cloud_refine ? 'selected' : ''}>GPT Transcribe（${st.asr.cloud_refine === undefined ? '重启应用后可用' : '云端'}）</option>
          </select></div>
        <div id="transcriptionKeyRow" class="row${st.asr.cloud_refine ? '' : ' hidden'}"><label for="sTranscriptionKey" class="row-label">OpenAI API Key<small>输入的密钥仅在本次运行有效。长期使用可设置环境变量 OPENAI_API_KEY。</small></label>
          <input type="password" autocomplete="off" id="sTranscriptionKey" placeholder="${st.asr.has_transcription_key ? '已配置，留空可沿用' : '输入 OpenAI API Key'}"></div>
        <div class="row"><div class="row-label">热词 / 行业黑话<small>千问实时转写参考这些词，会后可用 AI 纠错</small></div>
          <div><div class="hotwords-box" id="hwBox"></div>
            <div class="inline" style="margin-top:8px"><input id="hwInput" placeholder="输入一个词，回车添加"/>
              <button class="btn ghost sm" id="hwAdd">添加</button></div></div></div>
        <div class="row"><div class="row-label">本地模型状态<small>缺失时在终端运行 python setup_models.py</small></div>
          <div><div id="settingsModels">${modelsHtml(st.info && st.info.models)}</div>
            <button class="btn ghost sm" id="btnRecheckModels" style="margin-top:8px">重新检查模型</button></div></div>
        <div class="row"><label class="row-label" for="sRate">录音采样率</label>
          <select id="sRate"><option value="48000" ${st.audio.sample_rate == 48000 ? 'selected' : ''}>48 kHz（推荐）</option>
            <option value="44100" ${st.audio.sample_rate == 44100 ? 'selected' : ''}>44.1 kHz</option></select></div>
      </div>
      <details class="card panel settings-detail"><summary>说话人识别</summary>
        <p class="desc">声纹模型自动区分远端发言人；你的麦克风默认标成固定名字。</p>
        <div class="row"><label class="row-label" for="sMicLabel">我的名字<small>麦克风这一路的显示名</small></label>
          <input id="sMicLabel" value="${esc(st.speakers.mic_label)}"/></div>
        <div class="row"><label class="row-label" for="sRemotePrefix">远端前缀<small>远端发言人依次叫 前缀A / 前缀B…</small></label>
          <input id="sRemotePrefix" value="${esc(st.speakers.remote_prefix)}"/></div>
        <div class="row"><label class="row-label" for="sSpkThr">区分阈值<small>越大越容易拆成不同的人</small></label>
          <div class="range-row"><span class="muted">宽松</span>
            <input type="range" id="sSpkThr" min="0.3" max="0.8" step="0.05" value="${st.realtime.speaker_threshold}"/>
            <span class="muted">严格</span><b id="sSpkThrV">${st.realtime.speaker_threshold}</b></div></div>
        <div class="row"><label class="row-label" for="sDiarMic">麦克风也做声纹区分<small>开启后你自己也会被拆成多个说话人</small></label>${sw('sDiarMic', st.diarization.diarize_mic)}</div>
      </details>
      <details class="card panel settings-detail"><summary>识别性能</summary>
        <div class="row"><label class="row-label" for="sThreads">识别线程数<small>CPU 线程，越大越快但更占资源</small></label>
          <input id="sThreads" type="number" min="2" max="32" value="${st.asr.cpu_threads}"/></div>
        <div class="row"><label class="row-label" for="sMaxSeg">最长单段识别时长<small>超过会强制切段</small></label>
          <input id="sMaxSeg" type="number" min="4" max="20" value="${st.realtime.max_segment_seconds}"/> 秒</div>
      </details>
      <details class="card panel settings-detail"><summary>会议软件录音说明</summary>
        <p class="desc">当前版本通过系统声音回环抓远端声音，不直接连接会议软件。</p>
        <div class="row"><div class="row-label">Microsoft Teams<small>录 Teams 会议时选"Realtek HD Audio 2nd output"这类回环设备</small></div>
          <span class="chip">系统声音回环</span></div>
        <div class="row"><div class="row-label">腾讯会议 / Zoom<small>同理，只要声音从扬声器放出来就能录到</small></div>
          <span class="chip">系统声音回环</span></div>
        <div class="row"><div class="row-label">蓝牙耳机<small>部分蓝牙耳机麦克风在系统里不显示，需要在 Windows 声音设置里启用</small></div>
          <span class="chip warn">需手动确认</span></div>
      </details>`;
    for (const [select, stored, fallback] of [[$('#sSysDev'), 'dev_sys', S.devices.default_sys], [$('#sMicDev'), 'dev_mic', S.devices.default_mic]]) {
      const saved = localStorage.getItem(stored);
      if (saved && [...select.options].some(o => o.value === saved)) select.value = saved;
      else if (fallback) select.value = fallback;
    }
    $('#sRefinement').onchange = e => $('#transcriptionKeyRow').classList.toggle('hidden', e.target.value !== 'gpt');
    S.hotwords = (st.hotwords || []).slice();
    const drawHw = () => {
      $('#hwBox').innerHTML = S.hotwords.map((w, i) =>
        `<span class="hw">${esc(w)}<button data-i="${i}">×</button></span>`).join('') ||
        '<span class="muted">还没有热词</span>';
      $$('#hwBox button').forEach((b) => (b.onclick = () => { S.hotwords.splice(Number(b.dataset.i), 1); drawHw(); }));
    };
    drawHw();
    const addHw = () => {
      const v = $('#hwInput').value.trim();
      if (v && !S.hotwords.includes(v)) { S.hotwords.push(v); drawHw(); }
      $('#hwInput').value = '';
    };
    $('#hwAdd').onclick = addHw;
    $('#hwInput').onkeydown = (e) => { if (e.key === 'Enter') { e.preventDefault(); addHw(); } };
    $('#btnRecheckModels').onclick = async () => {
      try {
        const r = await api('/api/models/status');
        S.models = r.models;
        if (S.settings && S.settings.info) S.settings.info.models = r.models;
        $('#settingsModels').innerHTML = modelsHtml(r.models);
        renderModelBanner();
        toast(r.models.ready ? '所需模型已全部就绪' : '仍有模型缺失');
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
    $('#sSpkThr').oninput = (e) => { $('#sSpkThrV').textContent = e.target.value; };
  } else if (S.setTab === 'output') {
    main.innerHTML = `
      <div class="card panel">
        <h3>${ICON.cc} 实时显示与字幕</h3>
        <div class="row"><label class="row-label" for="sSubtitle">显示字幕</label>${sw('sSubtitle', st.ui.subtitle !== false)}</div>
        <div class="row"><label class="row-label" for="sFont">正文字号</label>
          <div class="range-row"><span class="muted">小</span>
            <input type="range" id="sFont" min="13" max="20" step="1" value="${st.ui.font_size || 15}"/>
            <span class="muted">大</span><b id="sFontV">${st.ui.font_size || 15}</b></div></div>
      </div>
      <div class="card panel">
        <h3>${ICON.doc} 会议纪要与输出</h3>
        <div class="row"><label class="row-label" for="sOutDir">保存目录<small>相对项目目录，或填绝对路径</small></label>
          <input id="sOutDir" value="${esc(st.audio.output_dir)}"/></div>
        <div class="row"><label class="row-label" for="sDetail">总结详细程度</label>
          <div class="range-row"><span class="muted">简洁</span>
            <input type="range" id="sDetail" min="0" max="2" step="1"
              value="${['concise', 'standard', 'detailed'].indexOf(st.llm.detail)}"/>
            <span class="muted">详细</span></div></div>
        <div class="row"><label class="row-label" for="sOutLang">输出语言</label>
          <select id="sOutLang">
            <option value="auto" ${st.llm.output_language === 'auto' ? 'selected' : ''}>跟随转写语言</option>
            <option value="zh" ${st.llm.output_language === 'zh' ? 'selected' : ''}>简体中文</option>
            <option value="en" ${st.llm.output_language === 'en' ? 'selected' : ''}>English</option>
          </select></div>
        <div class="row"><label class="row-label" for="sAutoSum">会后自动生成纪要</label>${sw('sAutoSum', st.ui.auto_summary !== false)}</div>
      </div>`;
    $('#sFont').oninput = (e) => { $('#sFontV').textContent = e.target.value; };
  } else if (S.setTab === 'privacy') {
    main.innerHTML = `
      <div class="card panel">
        <h3>${ICON.shield} 数据与隐私</h3>
        <p class="desc">录音和实时字幕保存在本机。启用 GPT 会后精修会将发言音频发送给 OpenAI。AI 纪要和实时要点会将文字发给配置的网关。</p>
        <div class="row"><div class="row-label">语音处理</div><span class="chip">${st.asr.cloud_refine ? '本地实时识别 · OpenAI 会后精修' : '本地识别与说话人分离'}</span></div>
        <div class="row"><div class="row-label">文字处理网关</div><span class="chip">${esc(st.llm.base_url || '未配置')}</span></div>
        <div class="row"><div class="row-label">录音文件位置</div><dd style="word-break:break-all">${esc(st.info.output_dir_abs)}</dd></div>
        <div class="row"><div class="row-label">删除会议<small>在"会议记录"里删除，会移到 recordings/.trash</small></div>
          <span class="muted">共 ${st.info.session_count} 场会议</span></div>
      </div>
      <details class="card panel settings-detail"><summary>关于 Meeting Copilot</summary>
        <div class="row"><div class="row-label">版本</div><span>会议实时转写 1.0（本地界面）</span></div>
        <div class="row"><div class="row-label">识别引擎</div><span>${esc(st.realtime.backend || st.asr.backend)}</span></div>
        <div class="row"><div class="row-label">说话人分离</div><span>pyannote-segmentation-3.0 + 3D-Speaker eres2net</span></div>
        <div class="row"><div class="row-label">模型占用</div><span>${st.info.models_size_gb} GB</span></div>
        <div class="row"><div class="row-label">Python</div><span>${esc(st.info.python)}</span></div>
      </details>`;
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
  const patch = {};
  const val = (id) => { const e = $('#' + id); return e ? e.value : undefined; };
  const chk = (id) => { const e = $('#' + id); return e ? e.checked : undefined; };
  if ($('#sModel')) {
    patch.llm = {
      ...llmDraft(),
      custom_prompt: val('sCustom'),
      live_insights: chk('sLiveIns'), auto_actions: chk('sAutoActions'),
      auto_issues: chk('sAutoIssues'), correct_terms: chk('sCorrect'),
    };
  }
  if ($('#sBackend')) {
    patch.asr = { backend: val('sBackend'), language: val('sLang') };
    patch.asr.cloud_refine = val('sRefinement') === 'gpt';
    if (patch.asr.cloud_refine && val('sTranscriptionKey')) patch.asr.session_key = val('sTranscriptionKey');
    patch.realtime = { enabled: chk('sRealtime'), backend: val('sLiveBackend') };
    patch.hotwords = S.hotwords || [];
    S.devices.default_sys = val('sSysDev');
    S.devices.default_mic = val('sMicDev');
    localStorage.setItem('dev_sys', val('sSysDev') || '');
    localStorage.setItem('dev_mic', val('sMicDev') || '');
  }
  if ($('#sMicLabel')) {
    patch.speakers = { mic_label: val('sMicLabel'), remote_prefix: val('sRemotePrefix') };
    patch.realtime = Object.assign(patch.realtime || {}, { speaker_threshold: Number(val('sSpkThr')) });
    patch.diarization = { diarize_mic: chk('sDiarMic') };
  }
  if ($('#sFont')) patch.ui = { subtitle: chk('sSubtitle'), font_size: Number(val('sFont')) };
  if ($('#sOutDir')) {
    patch.llm = { detail: ['concise', 'standard', 'detailed'][Number(val('sDetail'))], output_language: val('sOutLang') };
    patch.audio = { output_dir: val('sOutDir') };
    patch.ui = Object.assign(patch.ui || {}, { auto_summary: chk('sAutoSum') });
  }
  if ($('#sRate')) patch.audio = { sample_rate: Number(val('sRate')) };
  if ($('#sThreads')) {
    patch.asr = Object.assign(patch.asr || {}, { cpu_threads: Number(val('sThreads')) });
    patch.realtime = Object.assign(patch.realtime || {}, { max_segment_seconds: Number(val('sMaxSeg')) });
  }
  try {
    const r = await api('/api/settings', { settings: patch });
    S.settings = r.settings;
    if (!S.live) renderLive();
    S.ui = r.settings.ui || S.ui;
    S.asr = r.settings.asr || S.asr;
    S.subtitle = S.ui.subtitle !== false;
    document.body.classList.toggle('no-subtitle', !S.subtitle);
    if (r.settings.info && r.settings.info.models) {
      S.models = r.settings.info.models;
      renderModelBanner();
    }
    applyFont();
    if (!silent) { toast('设置已保存'); renderSettings(); }
    return true;
  } catch (e) { toast('保存失败：' + e.message, true); return false; }
}

function applyFont() {
  const fs = (S.settings && S.settings.ui && S.settings.ui.font_size) || (S.ui && S.ui.font_size) || 15;
  document.documentElement.style.setProperty('--utt-font', fs + 'px');
}

// ---------------------------------------------------------------- 弹窗
function openModal(html) {
  $('#modalRoot').innerHTML = `<div class="modal-mask"><div class="modal">${html}</div></div>`;
  $('.modal-mask').onclick = (e) => { if (e.target.classList.contains('modal-mask')) closeModal(); };
}
function closeModal() { $('#modalRoot').innerHTML = ''; }

// ---------------------------------------------------------------- 启动
async function init() {
  window.addEventListener('hashchange', () => {
    const v = location.hash.slice(1);
    if (['live', 'notes', 'history', 'kb', 'followups', 'settings'].includes(v) && v !== S.view) showView(v, true);
  });
  $('#btnHelp').onclick = showHelp;
  $('#btnQuit').onclick = () => {
    openModal(`<h3>退出程序？</h3><p class="muted">正在进行的会议会被结束并保存。</p>
      <div class="modal-foot"><button class="btn ghost" id="mCancel">取消</button>
      <button class="btn danger" id="mOk">退出</button></div>`);
    $('#mCancel').onclick = closeModal;
    $('#mOk').onclick = async () => {
      try { if (S.live && S.live.recording) await api('/api/session/stop', {}); } catch (e) {}
      api('/api/quit', {}).catch(() => {});
    };
  };

  $('#btnStart').onclick = startMeeting;
  async function requestReview(topic) {
    const id = S.live?.id;
    try {
      const r = await api('/api/session/insights/refresh', { session_id: id, topic });
      if (S.live?.id === id && r.state.id === id) {
        S.live = r.state;
        renderReview(r.state);
      }
    } catch (e) { toast(e.message, true); }
  }
  $('#btnReviewRefresh').onclick = () => requestReview();
  $('#reviewScopeForm').onsubmit = e => {
    e.preventDefault();
    const topic = $('#reviewScope').value.trim();
    if (S.live) requestReview(topic);
  };
  $('#btnDetails').onclick = e => {
    const expanded = $('#live-running').classList.toggle('details-open');
    e.currentTarget.setAttribute('aria-expanded', String(expanded));
  };
  $('#btnHistImport').onclick = openImportModal;
  $('#btnHistTrash').onclick = openTrashModal;
  $('#notesSessionSel').onchange = (e) => loadNotes(e.target.value);
  $('#btnPlayTest').onclick = async () => {
    await api('/api/devices/play-test', {});
    toast('正在播放测试语音，看"系统声音"电平条');
  };
  $('#selSys').onchange = startProbe;
  $('#selMic').onchange = startProbe;
  $('#btnStop').onclick = async () => {
    if (!S.live) return;
    try {
      const r = await api('/api/session/stop', {});
      S.live = r.state; renderLive();
      toast('录音已保存，正在生成纪要');
    } catch (e) { toast(e.message, true); }
  };
  $('#btnPause').onclick = async () => {
    if (!S.live) return;
    const r = await api('/api/session/pause', { paused: !S.live.paused });
    S.live = r.state; renderLive();
  };
  $('#btnMark').onclick = async () => {
    try { await api('/api/session/mark', { label: '重点' }); toast('已标记重点'); pollState(); }
    catch (e) { toast(e.message, true); }
  };
  $('#btnSpkManage').onclick = openSpeakerModal;
  $('#btnSubtitle').onclick = () => {
    S.subtitle = S.subtitle === false;
    $('#btnSubtitle').classList.toggle('on', S.subtitle);
    document.body.classList.toggle('no-subtitle', S.subtitle === false);
    if (S.live) renderTranscript(S.live);
  };
  $('#btnMicToggle').onclick = async () => {
    if (!S.live) return;
    try {
      const r = await api('/api/session/mic-mute', { muted: !S.live.mic_muted });
      S.live = r.state; renderLive();
      toast(S.live.mic_muted ? '麦克风已静音' : '麦克风已取消静音');
    } catch (e) { toast(e.message, true); }
  };
  $('#btnRefreshInsights').onclick = async () => {
    if (!S.live) return;
    try {
      const r = await api('/api/session/insights/refresh', {});
      S.live = r.state; renderLive();
      toast(r.started ? '正在刷新实时洞察…' : '暂无足够内容或正在刷新中');
    } catch (e) { toast(e.message, true); }
  };
  $$('.tab[data-tab]').forEach((t) => (t.onclick = () => {
    S.liveTab = t.dataset.tab;
    $('#btnRefreshInsights').classList.toggle('hidden', S.liveTab !== 'ai');
    $('.tab-tools').classList.toggle('hidden', S.liveTab !== 'text');
    $$('.tab[data-tab]').forEach((x) => x.classList.toggle('active', x === t));
    $('#transcriptBody').classList.toggle('hidden', S.liveTab !== 'text');
    $('#aiLiveBody').classList.toggle('hidden', S.liveTab !== 'ai');
  }));
  $('#liveSearch').oninput = (e) => { S.liveSearch = e.target.value; if (S.live) renderTranscript(S.live); };
  $('#btnFilterMarked').onclick = () => {
    S.onlyMarked = !S.onlyMarked;
    $('#btnFilterMarked').style.color = S.onlyMarked ? 'var(--blue)' : '';
    if (S.live) renderTranscript(S.live);
  };
  $('#btnViewNotes').onclick = () => { S.notesId = S.live ? S.live.id : null; showView('notes'); };
  $('#btnNewMeeting').onclick = async () => {
    await api('/api/session/new', {}).catch(() => {});
    S.live = null; S.utts = []; S.since = 0;
    $('#startTopic').value = '';
    stopPolling();
    renderLive();
    startProbe();
    refreshDevices();
  };

  $('#histSearch').oninput = (e) => { S.histQuery = e.target.value; S.histPage = 1; loadHistory(); };
  $('#histSort').onchange = (e) => { S.histSort = e.target.value; loadHistory(); };
  $('#btnHistRefresh').onclick = loadHistory;
  $('#wikiSources').ontoggle = async e => {
    if (!e.currentTarget.open || $('#wikiSourceList').dataset.loaded) return;
    try {
      const r = await api('/api/wiki/sources');
      $('#wikiSourceList').innerHTML = r.meetings.map(m => `<label class="check"><input type="checkbox"
        data-sid="${esc(m.id)}" ${m.included ? 'checked' : ''}> ${esc(m.title)}</label>`).join('')
        || '<span class="muted">暂无会议文字稿或导入资料</span>';
      $('#wikiSourceList').dataset.loaded = '1';
    } catch (e) { toast(e.message, true); }
  };
  $('#wikiSave').onclick = async () => {
    try {
      const excluded = $('#wikiSourceList').dataset.loaded
        ? $$('#wikiSourceList input:not(:checked)').map(el => el.dataset.sid) : undefined;
      await api('/api/wiki/mode', { mode: $('#wikiMode').value, excluded });
      clearTimeout(S.wikiTimer);
      await loadWiki();
      $('#kbHits').textContent = '';
      toast('知识库设置已保存');
    } catch (e) { toast(e.message, true); }
  };
  $('#wikiKind').onchange = kbSearch;
  $('#btnKbSearch').onclick = kbSearch;
  $('#kbSearch').onkeydown = (e) => { if (e.key === 'Enter') kbSearch(); };
  $('#btnKbAsk').onclick = kbAsk;
  $('#kbQuestion').onkeydown = (e) => { if (e.key === 'Enter') kbAsk(); };

  try {
    const b = await api('/api/bootstrap');
    S.platform = b.platform || 'win32';
    S.models = b.models || null;
    S.asr = b.asr || S.asr;
    S.ui = b.ui || S.ui;
    S.subtitle = S.ui.subtitle !== false;
    S.trashCount = b.trash_count || 0;
    document.body.classList.toggle('no-subtitle', !S.subtitle);
    applyFont();
    if (b.realtime && typeof b.realtime.enabled === 'boolean') $('#optRealtime').checked = b.realtime.enabled;
    if (b.llm && typeof b.llm.live_insights === 'boolean') $('#optInsights').checked = b.llm.live_insights;
    S.devices = b.devices;
    S.sessions = b.sessions;
    fillDevices();
    renderModelBanner();
    const tb = $('#trashBadge');
    if (tb) tb.textContent = S.trashCount ? `(${S.trashCount})` : '';
    if (b.state) {
      S.live = b.state;
      S.since = 0;                 // 从头拉，别的窗口开的会也能看到完整转写
      S.utts = [];
      S.base = Date.now() - (S.live.elapsed || 0) * 1000;
      renderLive();
    }
    if (!b.state) renderLive();
    startPolling();
    if (!S.live || !S.live.recording) startProbe();
  } catch (e) {
    toast('初始化失败：' + e.message, true);
  }
  // 默认会议名
  const now = new Date();
  $('#startTitle').value = `会议 ${now.getMonth() + 1}-${now.getDate()} ${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`;
  const savedSys = localStorage.getItem('dev_sys'), savedMic = localStorage.getItem('dev_mic');
  if (savedSys && S.devices.loopbacks.some((d) => d.id === savedSys)) $('#selSys').value = savedSys;
  if (savedMic && S.devices.mics.some((d) => d.id === savedMic)) $('#selMic').value = savedMic;
  if (savedSys || savedMic) startProbe();

  // URL 里带 #notes / #history / #settings 时直接开对应页面
  const want = location.hash.slice(1);
  if (['notes', 'history', 'kb', 'followups', 'settings'].includes(want)) showView(want, true);
}

function showHelp() {
  openModal(`<h3>使用说明</h3>
    <div style="line-height:1.9">
      <p><b>1. 开始前</b>：在"实时转写"页确认两条电平条都会跳动——系统声音代表远端，麦克风代表你。</p>
      <p><b>2. 开会</b>：点"开始转写"。说话人、实时文字、要点会边录边出现；重要的地方点"标记重点"。</p>
      <p><b>3. 结束</b>：点"结束转写"。程序会重新精修一遍（识别 + 说话人分离）并生成会议纪要。</p>
      <p><b>4. 会后</b>：在“会议记录”里回听录音，点“查看纪要”即可编辑、导出或生成汇报邮件。</p>
      <p class="muted">提示：蓝牙/USB 耳机麦克风如果没出现在列表里，先在 Windows 声音设置里确认它已启用。</p>
    </div>
    <div class="modal-foot"><button class="btn primary" id="mOk">知道了</button></div>`);
  $('#mOk').onclick = closeModal;
}

window.addEventListener('DOMContentLoaded', init);

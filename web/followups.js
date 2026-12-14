/* Action items (follow-ups) and knowledge source materials */
'use strict';

let trackedItems = [];
let listRequest = 0;
let fuFilter = 'open';
const stateNames = { open: 'Open', active: 'In progress', closed: 'Closed' };
const stateTone = { open: '', active: 'accent', closed: 'ok' };

function localDay() {
  const d = new Date();
  return [d.getFullYear(), String(d.getMonth() + 1).padStart(2, '0'), String(d.getDate()).padStart(2, '0')].join('-');
}

function sessionTitle(id) {
  const s = (S.sessions || []).find((x) => x.id === id);
  return s ? s.title : '';
}

async function refreshFollowups() {
  const request = ++listRequest;
  try {
    const r = await api('/api/followups');
    if (request !== listRequest) return;
    trackedItems = r.items || [];
    const today = localDay();
    const open = trackedItems.filter((i) => i.state !== 'closed');
    const due = open.filter((i) => i.due && i.due <= today).length;
    const overdue = open.filter((i) => i.due && i.due < today).length;
    $('#followupBadge').textContent = due ? String(due) : '';
    $('#followupBadge').title = due ? `${due} due or overdue` : '';

    $('#followupStats').innerHTML = [
      ['task', 'Open', open.length, ''],
      ['clock', 'Due today', open.filter((i) => i.due === today).length, 'warn'],
      ['warn', 'Overdue', overdue, overdue ? 'err' : ''],
    ].map(([ic, label, value, tone]) => `<div class="stat ${value ? tone : ''}"><div class="stat-label">${ICON[ic]}${label}</div><div class="stat-value">${value}</div></div>`).join('');

    const closed = fuFilter === 'closed';
    const rows = trackedItems.filter((i) => (i.state === 'closed') === closed)
      .sort((a, b) => closed ? (b.updated || 0) - (a.updated || 0) : ((a.due || '9999') < (b.due || '9999') ? -1 : 1));
    $('#followupList').innerHTML = rows.map((i) => {
      const [tone, label] = followupTiming(i);
      const src = i.session ? sessionTitle(i.session) : '';
      return `<button class="fu-row" data-item="${esc(i.id)}" type="button">
        <span class="fu-title"><b>${esc(i.title)}</b><small>${esc(src ? 'From ' + src : i.quote ? '“' + i.quote + '”' : 'Created manually')}</small></span>
        <span><span class="badge ${stateTone[i.state] || ''}">${esc(stateNames[i.state] || i.state)}</span></span>
        <span class="owner-cell hide-sm">${i.owner ? avatar(i.owner, null, 'sm') + `<span>${esc(i.owner)}</span>` : '<span class="muted">Unassigned</span>'}</span>
        <span class="hide-sm"><span class="badge ${tone}">${esc(label)}</span></span>
        <span class="chev">${ICON.chev}</span></button>`;
    }).join('') || (closed
      ? emptyState('archive', 'No closed items', 'Items you resolve will be archived here with their conclusion.')
      : emptyState('checkCircle', 'No open action items', 'Create one here, or add one from any meeting’s transcript.',
        '<button class="btn primary sm" id="emptyAddFu" type="button">New action item</button>'));
    const ea = $('#emptyAddFu'); if (ea) ea.onclick = () => followupForm(null);
    if (S.live) showRelatedFollowups(S.live, (S.live.review && S.live.review.topic) || '');
    if (S.view === 'live') { renderHomeFollowups(); renderHomeStats(); }
  } catch (e) {
    if (S.view === 'followups') $('#followupList').innerHTML = emptyState('warn', 'Couldn’t load action items', e.message);
  }
}

function showRelatedFollowups(st, topic) {
  const recent = [st.title, topic, ...S.utts.slice(-3).map((x) => x.text)].join(' ').toLowerCase();
  const candidates = trackedItems.filter((i) => i.state !== 'closed').map((i) => {
    const tokens = new Set(i.title.toLowerCase().match(/[a-z0-9]+/g) || []);
    for (const m of i.title.matchAll(/(?=([\u3400-\u9fff]{2}))/g)) tokens.add(m[1]);
    const matches = [...tokens].filter((t) => recent.includes(t)).length;
    return { i, score: matches + (i.owner && recent.includes(i.owner.toLowerCase()) ? 2 : 0) };
  }).filter((x) => x.score >= 2).sort((a, b) => b.score - a.score).slice(0, 3);
  const el = $('#relatedFollowups');
  const key = candidates.map((x) => x.i.id).join(' ');
  if (el.dataset.ids === key) return;
  el.dataset.ids = key;
  el.innerHTML = key ? '<div class="q-label" style="margin-top:6px">Related action items</div>' + candidates.map(({ i }) =>
    `<button class="followup-item" data-item="${esc(i.id)}" type="button"><b>${esc(i.title)}</b><small>${esc([stateNames[i.state], i.owner].filter(Boolean).join(' · '))}</small></button>`).join('') : '';
}

function followupForm(item, meeting) {
  const existing = !!item, closed = item && item.state === 'closed';
  const live = S.live && S.live.recording ? S.live : null;
  openModal(`<h3>${existing ? esc(item.title) : 'New action item'}</h3>
    ${existing ? `<p class="modal-sub"><span class="badge ${stateTone[item.state] || ''}">${esc(stateNames[item.state])}</span>&nbsp; ${esc(item.owner || 'Unassigned')}${item.due ? ' · follow up ' + esc(fmtDate(item.due)) : ''}</p>`
      : '<p class="modal-sub">Track a question or commitment until it is resolved.</p>'}
    <form id="followupForm" class="followup-form">
    ${existing ? `
       ${item.quote ? `<blockquote>${esc(item.quote)}</blockquote>` : ''}
       ${item.session ? '<button type="button" class="btn secondary sm" id="followupSource" style="align-self:flex-start">Open source meeting</button>' : ''}
       ${(item.updates || []).map((u) => `<div class="followup-entry"><small>${esc(stateNames[u.state] || u.state)} · ${new Date(u.created * 1000).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })}${u.session ? ' · ' + esc(sessionTitle(u.session) || u.session) : ''}</small><div>${esc(u.note)}</div></div>`).join('')}` :
      `<label>What needs to be resolved?<input id="fuTitle" required maxlength="250" placeholder="e.g. Confirm the launch date with marketing"></label>
       ${meeting ? `<label>Source quote<select id="fuSource"><option value="">Whole meeting</option>${(meeting.utterances || []).map((u, i) =>
         `<option value="${i}">${hms(u.start)} ${esc(u.speaker)} · ${esc(u.text.slice(0, 75))}</option>`).join('')}</select></label>` : ''}`}
    ${closed ? '' : `<div class="form-grid">
        <label>Owner<input id="fuOwner" maxlength="100" value="${esc((item && item.owner) || '')}" placeholder="Who is responsible?"></label>
        <label>Follow-up date<input id="fuDue" type="date" value="${esc((item && item.due) || '')}"></label></div>
      ${existing ? `<label>Update<select id="fuState"><option value="active">Log progress and keep open</option><option value="closed">Record the conclusion and close</option></select></label>
      <label>Progress or conclusion<textarea id="fuNote" required maxlength="5000" rows="3" placeholder="What changed?"></textarea></label>
      ${live ? `<label class="inline check"><input type="checkbox" id="fuLink"> Link to the current meeting · ${esc(live.title)}</label>` : ''}` : ''}`}
    <div class="modal-foot"><button type="button" class="btn secondary" id="fuCancel">Close</button>
    ${closed ? '' : `<button class="btn primary" type="submit">${existing ? 'Save update' : 'Create action item'}</button>`}</div></form>`);
  $('#fuCancel').onclick = closeModal;
  const t = $('#fuTitle'); if (t) t.focus();
  if ($('#followupSource')) $('#followupSource').onclick = () => {
    closeModal();
    openMeeting(item.session, { tab: 'transcript', jump: item.start != null ? { id: item.session, start: item.start } : null });
  };
  $('#followupForm').onsubmit = async (e) => {
    e.preventDefault();
    const button = e.submitter;
    button.disabled = true;
    try {
      const data = { owner: $('#fuOwner').value, due: $('#fuDue').value };
      if (existing) Object.assign(data, { id: item.id, version: item.version, state: $('#fuState').value, note: $('#fuNote').value,
        session: $('#fuLink') && $('#fuLink').checked ? live.id : '' });
      else {
        Object.assign(data, { title: $('#fuTitle').value, session: (meeting && meeting.id) || '' });
        if ($('#fuSource') && $('#fuSource').value !== '') data.source_index = Number($('#fuSource').value);
      }
      await api(existing ? '/api/followups/update' : '/api/followups', data);
      closeModal(); await refreshFollowups(); toast(existing ? 'Action item updated' : 'Action item created');
    } catch (err) { button.disabled = false; toast(err.message, true); }
  };
}

// ---- knowledge materials
async function readMaterial(id) {
  try {
    const { material: doc } = await api('/api/wiki/material?id=' + encodeURIComponent(id));
    openModal(`<h3>${esc(doc.title)}</h3><p class="modal-sub"><span class="badge">${esc(KIND_LABEL[doc.kind] || doc.kind)}</span>${doc.created_at ? ' &nbsp;Imported ' + esc(fmtDate(doc.created_at)) : ''}</p>
      <pre class="material-body">${esc(doc.body)}</pre>
      <div class="modal-foot"><button class="btn primary" id="docClose">Close</button></div>`, 'lg');
    $('#docClose').onclick = closeModal;
  } catch (e) { toast(e.message, true); }
}

async function browseMaterials() {
  try {
    const r = await api('/api/wiki/materials');
    openModal(`<h3>Imported sources</h3><p class="modal-sub mono sm">${esc(r.directory)}</p>
      <div style="display:flex;flex-direction:column;gap:6px">${r.materials.map((d) => `<button class="followup-item" data-doc="${esc(d.id)}" type="button">
        <b>${esc(d.title)}</b><small>${esc(KIND_LABEL[d.kind] || d.kind)} · ${esc(fmtDate(d.created_at))}</small></button>`).join('')
        || emptyState('book', 'No documents yet', 'Upload Markdown or text files, or paste emails and chat logs.')}</div>
      <div class="modal-foot"><button class="btn primary" id="docClose">Close</button></div>`);
    $('#docClose').onclick = closeModal;
    $$('[data-doc]').forEach((b) => (b.onclick = () => readMaterial(b.dataset.doc)));
  } catch (e) { toast(e.message, true); }
}

async function uploadMaterials(input) {
  const files = Array.from(input.files);
  if (!files.length) return;
  const button = $('#uploadMaterials'), status = $('#uploadStatus');
  button.disabled = true;
  const failed = [];
  let saved = 0;
  for (const file of files) {
    status.textContent = 'Uploading ' + file.name + '…';
    try {
      if (file.size > 2 * 1024 * 1024) throw Error('max 2 MB per file');
      const response = await fetch('/api/wiki/materials/upload?' + new URLSearchParams({ filename: file.name }), {
        method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file,
      });
      const result = await response.json();
      if (!response.ok || !result.ok) throw Error(result.error || 'upload failed');
      saved++;
    } catch (e) { failed.push(file.name + ' (' + e.message + ')'); }
  }
  input.value = '';
  button.disabled = false;
  status.textContent = `Saved ${saved} document${saved === 1 ? '' : 's'}.` + (failed.length ? ' Failed: ' + failed.join(', ') : ' Review them under “Browse sources”.');
  if (failed.length) toast(`${failed.length} file(s) couldn’t be uploaded`, true); else if (saved) toast(`${saved} document${saved === 1 ? '' : 's'} added`);
  if (saved) {
    $('#wikiSources').open = false;
    delete $('#wikiSourceList').dataset.loaded;
    clearTimeout(S.wikiTimer);
    await loadWiki();
  }
}

function importMaterial() {
  openModal(`<h3>Paste text</h3><p class="modal-sub">Add emails, chat logs or notes to your knowledge base. Text is stored on this device; with Auto-summarize on, included sources are sent to your AI model.</p>
    <form id="materialForm" class="followup-form">
    <div class="form-grid">
      <label>Source type<select id="docKind"><option value="资料">Document</option><option value="邮件">Email</option><option value="Teams 聊天">Teams chat</option></select></label>
      <label>Load from file <input id="docFile" type="file" accept=".txt,.md,.markdown"></label>
    </div>
    <label>Title<input id="docTitle" required maxlength="200" placeholder="e.g. Launch planning thread"></label>
    <label>Content<textarea id="docBody" rows="8" required placeholder="Paste the text here, or load a UTF-8 text file (max 2 MB)"></textarea></label>
    <div class="modal-foot"><button type="button" class="btn secondary" id="docCancel">Cancel</button>
    <button class="btn primary" type="submit" id="docSave">Add to knowledge</button></div></form>`, 'lg');
  $('#docCancel').onclick = closeModal;
  const file = $('#docFile'), text = $('#docBody'), title = $('#docTitle'), save = $('#docSave');
  file.onchange = async () => {
    const f = file.files[0]; if (!f) return;
    save.disabled = true;
    try {
      if (f.size > 2 * 1024 * 1024 || !/\.(txt|md|markdown)$/i.test(f.name)) throw Error('Choose a TXT or Markdown file up to 2 MB');
      const value = new TextDecoder('utf-8', { fatal: true }).decode(await f.arrayBuffer());
      if (file.files[0] !== f) return;
      text.value = value; if (!title.value) title.value = f.name;
    } catch (e) { file.value = ''; toast('Couldn’t read the file. Choose a UTF-8 text file.', true); }
    finally { save.disabled = false; }
  };
  $('#materialForm').onsubmit = async (e) => {
    e.preventDefault(); save.disabled = true;
    try {
      await api('/api/wiki/materials', { title: title.value, text: text.value, kind: $('#docKind').value });
      closeModal(); $('#wikiSources').open = false; delete $('#wikiSourceList').dataset.loaded;
      clearTimeout(S.wikiTimer); await loadWiki(); toast('Added to knowledge');
    } catch (err) { save.disabled = false; toast(err.message, true); }
  };
}

window.addEventListener('DOMContentLoaded', () => {
  $('#addFollowup').onclick = () => followupForm(null);
  $$('#followupSeg .seg').forEach((b) => (b.onclick = () => {
    fuFilter = b.dataset.filter;
    $('#followupFilter').value = fuFilter;
    $$('#followupSeg .seg').forEach((x) => x.classList.toggle('active', x === b));
    refreshFollowups();
  }));
  for (const el of [$('#followupList'), $('#relatedFollowups')]) el.addEventListener('click', (e) => {
    const b = e.target.closest('[data-item]'); if (!b) return;
    const item = trackedItems.find((i) => i.id === b.dataset.item); if (item) followupForm(item);
  });
  $('#importMaterial').onclick = importMaterial;
  $('#uploadMaterials').onclick = () => $('#wikiFiles').click();
  $('#wikiFiles').onchange = (e) => uploadMaterials(e.target);
  $('#browseMaterials').onclick = browseMaterials;
  refreshFollowups();
  setInterval(() => { if (!document.hidden) refreshFollowups(); }, 30000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshFollowups(); });
});

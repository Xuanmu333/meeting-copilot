'use strict';

let trackedItems = [];
let listRequest = 0;
const stateNames = {open: '待跟进', active: '进行中', closed: '已结案'};

function localDay() {
  const d = new Date();
  return [d.getFullYear(), String(d.getMonth()+1).padStart(2, '0'), String(d.getDate()).padStart(2, '0')].join('-');
}

async function refreshFollowups() {
  const request = ++listRequest;
  try {
    const r = await api('/api/followups');
    if (request !== listRequest) return;
    trackedItems = r.items;
    const today = localDay();
    const due = trackedItems.filter(i => i.state !== 'closed' && i.due && i.due <= today).length;
    $('#followupBadge').textContent = due ? due + ' 到期' : '';
    const closed = $('#followupFilter').value === 'closed';
    const rows = trackedItems.filter(i => (i.state === 'closed') === closed);
    $('#followupList').innerHTML = rows.map(i => {
      const timing = !i.due ? '' : i.state === 'closed' ? i.due :
        i.due < today ? '已逾期 · ' + i.due : i.due === today ? '今天跟进' : '提醒 ' + i.due;
      return `<button class="followup-item" data-item="${esc(i.id)}"><strong>${esc(i.title)}</strong>
        <small>${esc([stateNames[i.state], i.owner, timing].filter(Boolean).join(' · '))}</small></button>`;
    }).join('') || (closed ? '<p class="empty-hint">还没有已结案的事项。</p>' : '<p class="empty-hint">暂无待跟进事项。可在这里新建，也可从会议发言添加。</p>');
    if (S.live) showRelatedFollowups(S.live, S.live.review?.topic || '');
  } catch (e) { if (S.view === 'followups') $('#followupList').textContent = e.message; }
}

function showRelatedFollowups(st, topic) {
  const recent = [st.title, topic, ...S.utts.slice(-3).map(x => x.text)].join(' ').toLowerCase();
  const candidates = trackedItems.filter(i => i.state !== 'closed').map(i => {
    const tokens = new Set(i.title.toLowerCase().match(/[a-z0-9]+/g) || []);
    for (const m of i.title.matchAll(/(?=([\u3400-\u9fff]{2}))/g)) tokens.add(m[1]);
    const matches = [...tokens].filter(t => recent.includes(t)).length;
    return {i, score: matches + (i.owner && recent.includes(i.owner.toLowerCase()) ? 2 : 0)};
  }).filter(x => x.score >= 2).sort((a,b) => b.score-a.score).slice(0,3);
  const el = $('#relatedFollowups');
  const key = candidates.map(x => x.i.id).join(' ');
  if (el.dataset.ids === key) return;
  el.dataset.ids = key;
  el.innerHTML = key ? '<small class="muted">可能相关的待跟进事项</small>' + candidates.map(({i}) =>
    `<button class="followup-item" data-item="${esc(i.id)}">${esc(i.title)}</button>`).join('') : '';
}

function followupForm(item, meeting) {
  const existing = !!item, closed = item?.state === 'closed';
  const live = S.live?.recording ? S.live : null;
  openModal(`<h3>${existing ? esc(item.title) : '新建跟进事项'}</h3>
    <form id="followupForm" class="followup-form">
    ${existing ? `<small>${stateNames[item.state]} · ${esc(item.owner || '未指定负责人')}</small>
       ${item.quote ? `<blockquote>${esc(item.quote)}</blockquote>` : ''}
       ${item.session ? '<button type="button" class="btn ghost sm" id="followupSource">查看来源会议</button>' : ''}
       ${item.updates.map(u => `<div class="followup-entry"><small>${stateNames[u.state]} · ${new Date(u.created*1000).toLocaleDateString()} ${u.session ? '· ' + esc(u.session) : ''}</small><div>${esc(u.note)}</div></div>`).join('')}` :
      `<label>待解决的问题<input id="fuTitle" required maxlength="250"></label>
       ${meeting ? `<label>来源发言<select id="fuSource"><option value="">整场会议</option>${meeting.utterances.map((u,i) =>
         `<option value="${i}">${hms(u.start)} ${esc(u.speaker)} · ${esc(u.text.slice(0,75))}</option>`).join('')}</select></label>` : ''}`}
    ${closed ? '' : `<label>负责人<input id="fuOwner" maxlength="100" value="${esc(item?.owner || '')}"></label>
      <label>提醒日期<input id="fuDue" type="date" value="${esc(item?.due || '')}"></label>
      ${existing ? `<label>本次跟进<select id="fuState"><option value="active">记录进展，继续跟进</option><option value="closed">填写结论并结案</option></select></label>
      <label>进展或结论<textarea id="fuNote" required maxlength="5000" rows="3"></textarea></label>
      ${live ? `<label class="inline"><input type="checkbox" id="fuLink">关联本场会议 · ${esc(live.title)}</label>` : ''}` : ''}`}
    <div class="modal-foot"><button type="button" class="btn ghost" id="fuCancel">关闭</button>
    ${closed ? '' : '<button class="btn primary" type="submit">保存</button>'}</div></form>`);
  $('#fuCancel').onclick = closeModal;
  if ($('#followupSource')) $('#followupSource').onclick = () => {
    closeModal(); S.selId = item.session; S.histQuery = ''; $('#histSearch').value = ''; S.histTab = 'text';
    S.wikiJump = {id: item.session, start: item.start}; showView('history');
  };
  $('#followupForm').onsubmit = async e => {
    e.preventDefault();
    const button = e.submitter;
    button.disabled = true;
    try {
      const data = {owner: $('#fuOwner').value, due: $('#fuDue').value};
      if (existing) Object.assign(data, {id:item.id, version:item.version, state:$('#fuState').value, note:$('#fuNote').value,
        session: $('#fuLink')?.checked ? live.id : ''});
      else {
        Object.assign(data, {title: $('#fuTitle').value, session:meeting?.id || ''});
        if ($('#fuSource') && $('#fuSource').value !== '') data.source_index = Number($('#fuSource').value);
      }
      await api(existing ? '/api/followups/update' : '/api/followups', data);
      closeModal(); await refreshFollowups(); toast('跟进事项已保存');
    } catch (err) { button.disabled = false; toast(err.message,true); }
  };
}

async function readMaterial(id) {
  try {
    const {material: doc} = await api('/api/wiki/material?id='+encodeURIComponent(id));
    openModal(`<h3>${esc(doc.title)}</h3><small>${esc(doc.kind)}</small><pre class="material-body">${esc(doc.body)}</pre>
      <div class="modal-foot"><button class="btn primary" id="docClose">关闭</button></div>`);
    $('#docClose').onclick = closeModal;
  } catch (e) { toast(e.message,true); }
}

async function browseMaterials() {
  try {
    const r = await api('/api/wiki/materials');
    openModal(`<h3>原始资料</h3><small class="muted">${esc(r.directory)}</small>
      ${r.materials.map(d=>`<button class="followup-item" data-doc="${esc(d.id)}"><strong>${esc(d.title)}</strong><small>${esc(d.kind)}</small></button>`).join('') || '<p>还没有导入资料</p>'}
      <div class="modal-foot"><button class="btn primary" id="docClose">关闭</button></div>`);
    $('#docClose').onclick = closeModal;
    $$('[data-doc]').forEach(b=>b.onclick=()=>readMaterial(b.dataset.doc));
  } catch (e) { toast(e.message,true); }
}

async function uploadMaterials(input) {
  const files = Array.from(input.files);
  if (!files.length) return;
  const button = $('#uploadMaterials'), status = $('#uploadStatus');
  button.disabled = true;
  const failed = [];
  let saved = 0;
  for (const file of files) {
    status.textContent = '正在上传 ' + file.name;
    try {
      if (file.size > 2 * 1024 * 1024) throw Error('每份文件最多 2 MB');
      const response = await fetch('/api/wiki/materials/upload?' + new URLSearchParams({filename: file.name}), {
        method: 'POST', headers: {'Content-Type': 'application/octet-stream'}, body: file
      });
      const result = await response.json();
      if (!response.ok || !result.ok) throw Error(result.error || '上传失败');
      saved++;
    } catch (e) { failed.push(file.name + '（' + e.message + '）'); }
  }
  input.value = '';
  button.disabled = false;
  status.textContent = '已保存 ' + saved + ' 份文档。' + (failed.length ? '上传失败：' + failed.join('、') : '可在「查看原始资料」核对。');
  if (saved) {
    $('#wikiSources').open = false;
    delete $('#wikiSourceList').dataset.loaded;
    clearTimeout(S.wikiTimer);
    await loadWiki();
  }
}

function importMaterial() {
  openModal(`<h3>导入资料</h3><form id="materialForm" class="followup-form">
    <label>来源<select id="docKind"><option>资料</option><option>邮件</option><option>Teams 聊天</option></select></label>
    <label>文本文件（可选）<input id="docFile" type="file" accept=".txt,.md,.markdown"></label>
    <label>标题<input id="docTitle" required maxlength="200"></label>
    <label>原文<textarea id="docBody" rows="7" required placeholder="粘贴邮件、聊天正文，或选择 UTF-8 文本文件（最多 2 MB）"></textarea></label>
    <small>原文保存在本机。启用自动归纳时，纳入范围的资料会发送给所选 AI 模型。</small>
    <div class="modal-foot"><button type="button" class="btn ghost" id="docCancel">取消</button>
    <button class="btn primary" type="submit" id="docSave">导入</button></div></form>`);
  $('#docCancel').onclick = closeModal;
  const file = $('#docFile'), text = $('#docBody'), title = $('#docTitle'), save = $('#docSave');
  file.onchange = async () => {
    const f = file.files[0]; if (!f) return;
    save.disabled = true;
    try {
      if (f.size > 2*1024*1024 || !/\.(txt|md|markdown)$/i.test(f.name)) throw Error('请选择不超过 2 MB 的 TXT 或 Markdown 文件');
      const value = new TextDecoder('utf-8',{fatal:true}).decode(await f.arrayBuffer());
      if (file.files[0] !== f) return;
      text.value = value; if (!title.value) title.value = f.name;
    } catch(e) { file.value=''; toast('读取失败，请选择 UTF-8 文本文件。',true); }
    finally {save.disabled=false;}
  };
  $('#materialForm').onsubmit = async e => {
    e.preventDefault(); save.disabled=true;
    try {
      await api('/api/wiki/materials',{title:title.value,text:text.value,kind:$('#docKind').value});
      closeModal(); $('#wikiSources').open = false; delete $('#wikiSourceList').dataset.loaded;
      clearTimeout(S.wikiTimer); await loadWiki(); toast('原文已保存');
    } catch(err) {save.disabled=false;toast(err.message,true);}
  };
}

window.addEventListener('DOMContentLoaded', () => {
  $('#addFollowup').onclick = () => followupForm(null);
  $('#followupFilter').onchange = refreshFollowups;
  for (const el of [$('#followupList'),$('#relatedFollowups')]) el.onclick = e => {
    const b=e.target.closest('[data-item]'); if(!b) return;
    const item = trackedItems.find(i=>i.id===b.dataset.item); if (item) followupForm(item);
  };
  $('#importMaterial').onclick = importMaterial;
  $('#uploadMaterials').onclick = () => $('#wikiFiles').click();
  $('#wikiFiles').onchange = e => uploadMaterials(e.target);
  $('#browseMaterials').onclick = browseMaterials;
  refreshFollowups();
  setInterval(() => { if(!document.hidden) refreshFollowups(); },30000);
  document.addEventListener('visibilitychange',()=>{if(!document.hidden) refreshFollowups();});
});

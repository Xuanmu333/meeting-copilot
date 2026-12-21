/* Knowledge source materials */
'use strict';

const ALLOWED_DOC_RE = /\.(md|markdown|txt)$/i;
const MAX_DOC_BYTES = 2 * 1024 * 1024;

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
        || emptyState('book', 'No documents yet', 'Upload Markdown (.md) or plain text (.txt) files, or paste emails and chat logs.')}</div>
      <div class="modal-foot"><button class="btn primary" id="docClose">Close</button></div>`);
    $('#docClose').onclick = closeModal;
    $$('[data-doc]').forEach((b) => (b.onclick = () => readMaterial(b.dataset.doc)));
  } catch (e) { toast(e.message, true); }
}

function validateDocFile(file) {
  if (!ALLOWED_DOC_RE.test(file.name)) return 'Unsupported format (.md or .txt only)';
  if (!file.size) return 'Empty file';
  if (file.size > MAX_DOC_BYTES) return 'Exceeds 2 MB limit';
  return '';
}

async function uploadFileList(files) {
  const list = Array.from(files || []);
  if (!list.length) return { saved: 0, failed: [] };
  const button = $('#uploadMaterials'), status = $('#uploadStatus');
  if (button) button.disabled = true;
  const failed = [];
  let saved = 0;
  for (const file of list) {
    const err = validateDocFile(file);
    if (err) { failed.push(`${file.name} (${err})`); continue; }
    if (status) status.textContent = 'Uploading ' + file.name + '…';
    try {
      const response = await fetch('/api/wiki/materials/upload?' + new URLSearchParams({ filename: file.name }), {
        method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file,
      });
      const result = await response.json();
      if (!response.ok || !result.ok) throw Error(result.error || 'upload failed');
      saved++;
    } catch (e) { failed.push(file.name + ' (' + e.message + ')'); }
  }
  if (button) button.disabled = false;
  if (status) {
    status.textContent = `Saved ${saved} document${saved === 1 ? '' : 's'}.` +
      (failed.length ? ' Failed: ' + failed.join(', ') : ' Review them under “Browse sources”.');
  }
  if (failed.length) toast(`${failed.length} file(s) couldn’t be uploaded`, true);
  else if (saved) toast(`${saved} document${saved === 1 ? '' : 's'} added`);
  if (saved) {
    $('#wikiSources').open = false;
    delete $('#wikiSourceList').dataset.loaded;
    clearTimeout(S.wikiTimer);
    await loadWiki();
  }
  return { saved, failed };
}

function openUploadModal() {
  let selected = [];
  openModal(`<h3>Upload documents</h3>
    <p class="modal-sub">Add reference notes and documentation to your local knowledge base.</p>
    <div class="format-spec">
      <div><b>Supported file formats:</b> Markdown (<code>.md</code>) and plain text (<code>.txt</code>)</div>
      <div><b>Encoding &amp; size limit:</b> UTF-8 text files, up to <b>2 MB</b> per file</div>
      <div class="muted">PDF, Word (<code>.docx</code>), Excel, slides and images are not supported — copy their text and use <b>Paste text</b> instead.</div>
    </div>
    <label class="upload-drop" id="upDrop">
      <span class="ud-ico">${ICON.upload}</span>
      <b>Click to choose files, or drag and drop them here</b>
      <small>Only .md and .txt files (UTF-8 · max 2 MB each)</small>
      <input type="file" id="upDocInput" accept=".md,.markdown,.txt" multiple hidden />
    </label>
    <div class="upload-files" id="upFileList"></div>
    <div class="modal-foot">
      <button type="button" class="btn secondary" id="upCancel">Cancel</button>
      <button type="button" class="btn primary" id="upSubmit" disabled>${ICON.upload} Upload</button>
    </div>`);

  const input = $('#upDocInput'), listEl = $('#upFileList'), submit = $('#upSubmit'), drop = $('#upDrop');
  $('#upCancel').onclick = closeModal;

  const addFiles = (incoming) => {
    for (const f of Array.from(incoming || [])) {
      if (!selected.some((x) => x.name === f.name && x.size === f.size)) selected.push(f);
    }
    renderList();
  };

  const renderList = () => {
    const validCount = selected.filter((f) => !validateDocFile(f)).length;
    listEl.innerHTML = selected.map((f, idx) => {
      const err = validateDocFile(f);
      return `<div class="upload-file-row ${err ? 'invalid' : ''}">
        <span class="uf-name" title="${esc(f.name)}">${esc(f.name)}</span>
        <span class="uf-meta">
          <span class="muted sm">${formatBytes(f.size)}</span>
          <span class="badge ${err ? 'warn' : 'ok'}">${esc(err || 'Ready')}</span>
          <button type="button" class="icon-btn uf-rm" data-i="${idx}" title="Remove">×</button>
        </span>
      </div>`;
    }).join('');
    $$('.uf-rm', listEl).forEach((b) => (b.onclick = () => {
      selected.splice(Number(b.dataset.i), 1);
      renderList();
    }));
    submit.disabled = !validCount;
    submit.innerHTML = `${ICON.upload} ${validCount ? `Upload ${validCount} file${validCount === 1 ? '' : 's'}` : 'Upload'}`;
  };

  input.onchange = () => { addFiles(input.files); input.value = ''; };
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add('over'); };
  drop.ondragleave = () => drop.classList.remove('over');
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove('over'); addFiles(e.dataTransfer && e.dataTransfer.files); };

  submit.onclick = async () => {
    const valid = selected.filter((f) => !validateDocFile(f));
    if (!valid.length) return toast('Choose at least one .md or .txt file under 2 MB', true);
    submit.disabled = true;
    submit.textContent = 'Uploading…';
    await uploadFileList(valid);
    closeModal();
  };
}

function importMaterial() {
  openModal(`<h3>Paste text</h3><p class="modal-sub">Add emails, chat logs or notes to your knowledge base. Text is stored on this device; with Auto-summarize on, included sources are sent to your AI model.</p>
    <form id="materialForm" class="followup-form">
    <div class="form-grid">
      <label>Source type<select id="docKind"><option value="资料">Document</option><option value="邮件">Email</option><option value="Teams 聊天">Teams chat</option></select></label>
      <label><span>Load from file <span class="muted" style="font-weight:400">(.md, .txt · max 2 MB)</span></span><input id="docFile" type="file" accept=".txt,.md,.markdown"></label>
    </div>
    <label>Title<input id="docTitle" required maxlength="200" autocomplete="off" placeholder="e.g. Launch planning thread"></label>
    <label>Content<textarea id="docBody" rows="8" required placeholder="Paste the text here, or load a UTF-8 .md / .txt file (max 2 MB)"></textarea></label>
    <div class="modal-foot"><button type="button" class="btn secondary" id="docCancel">Cancel</button>
    <button class="btn primary" type="submit" id="docSave">Add to knowledge</button></div></form>`, 'lg');
  $('#docCancel').onclick = closeModal;
  const file = $('#docFile'), text = $('#docBody'), title = $('#docTitle'), save = $('#docSave');
  file.onchange = async () => {
    const f = file.files[0]; if (!f) return;
    save.disabled = true;
    try {
      const err = validateDocFile(f);
      if (err) throw Error(err);
      const value = new TextDecoder('utf-8', { fatal: true }).decode(await f.arrayBuffer());
      if (file.files[0] !== f) return;
      text.value = value; if (!title.value) title.value = f.name;
    } catch (e) { file.value = ''; toast(e.message || 'Couldn’t read the file. Choose a UTF-8 .md or .txt file.', true); }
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
  $('#importMaterial').onclick = importMaterial;
  $('#uploadMaterials').onclick = openUploadModal;
  $('#wikiFiles').onchange = (e) => { uploadFileList(e.target.files); e.target.value = ''; };
  $('#browseMaterials').onclick = browseMaterials;
});

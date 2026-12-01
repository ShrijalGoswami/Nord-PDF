// App bootstrap: home screen, opening documents, top bar, keyboard shortcuts.
import { api, ApiError, docUrl } from './api.js';
import { imagesToPdfDialog, isImage } from './imagestopdf.js';
import { createFromFiles, createIdDialog, importIdDialog, openPanel, pageAction } from './panels.js';
import { downloadUrl, emit, exportFile, isDesktop, on, setDoc, state } from './state.js';
import { deleteSelectedImage, deselectImage, setTool } from './tools.js';
import { printDialog } from './print.js';
import { $, $$, busy, confirmDialog, field, fmtBytes, h, icon, modal, pickFiles, toast } from './ui.js';
import { fitWidth, refreshOverlays, scrollToPage, zoomTo } from './viewer.js';

const home = $('#home');
const editor = $('#editor');

// ------------------------------------------------------------------ screens
function showHome() {
  editor.hidden = true;
  home.hidden = false;
  state.doc = null;
  sessionStorage.removeItem('nordpdf.last');
  renderRecent();
  renderStorage();
}

function showEditor() {
  home.hidden = true;
  editor.hidden = false;
}

function openDoc(doc) {
  state.current = 0;
  state.selected = new Set([0]);
  state.search = { q: '', hits: [], index: -1 };
  state.redactMarks = [];
  state.annotations = [];
  state.fit = true;
  $('#search-input').value = '';
  $('#search-count').textContent = '';
  showEditor();
  setDoc(doc);
  setTool('select');
  openPanel('tools');
  $('#viewer').scrollTop = 0;
}
on('open-doc', openDoc);

on('doc', ({ doc }) => {
  if (!doc) return;
  $('#docname').value = doc.filename;
  document.title = `${doc.filename} · Nord PDF`;
  $('#btn-undo').disabled = !doc.can_undo;
  $('#btn-redo').disabled = !doc.can_redo;
  $('#badge-signed').hidden = !doc.signed;
  if (state.search.q) runSearch(state.search.q, true);
});

// ------------------------------------------------------------------ opening files
async function uploadFile(file, password = '') {
  const fd = new FormData();
  fd.append('file', file);
  fd.append('password', password);
  const done = busy(file.name.toLowerCase().endsWith('.pdf') ? 'Opening…' : `Converting ${file.name}…`);
  try {
    openDoc(await api.upload('/api/documents', fd));
  } catch (e) {
    done();
    if (e instanceof ApiError && (e.code === 'password_required' || e.code === 'password_incorrect')) {
      const pw = await askPassword(file.name, e.code === 'password_incorrect');
      if (pw !== null) return uploadFile(file, pw);
      return;
    }
    toast(e.message, 'error', 7000);
  } finally { done(); }
}

function askPassword(name, wrong) {
  const input = h('input', { type: 'password', autocomplete: 'off' });
  return modal({
    title: 'Password required',
    body: h('div', {}, h('p', { style: { marginTop: 0 } }, wrong ? 'That password was incorrect. Try again:' : `"${name}" is protected. Enter its password to open it:`), field('Password', input)),
    buttons: [{ label: 'Cancel', value: null }, { label: 'Open', kind: 'primary', onClick: () => input.value }],
  });
}

function handleFiles(files) {
  files = [...files];
  if (!files.length) return;
  if (files.every(isImage)) return imagesToPdfDialog(files); // photos/scans: layout options first
  if (files.length === 1) return uploadFile(files[0]);
  const allPdf = files.every((f) => f.name.toLowerCase().endsWith('.pdf'));
  return allPdf ? mergeDialog(files) : createFromFiles(files);
}

async function mergeDialog(files) {
  if (!files) files = await pickFiles('.pdf,application/pdf', true);
  if (!files.length) return;
  const list = h('div', { class: 'list' });
  const draw = () => list.replaceChildren(...files.map((f, i) => h('div', { class: 'file-pill' },
    h('span', { class: 'muted' }, `${i + 1}.`), h('span', { class: 'grow' }, f.name),
    h('button', { class: 'icon-btn sm', disabled: i === 0, onclick: () => { [files[i - 1], files[i]] = [files[i], files[i - 1]]; draw(); } }, icon('up')),
    h('button', { class: 'icon-btn sm', disabled: i === files.length - 1, onclick: () => { [files[i + 1], files[i]] = [files[i], files[i + 1]]; draw(); } }, icon('down')),
    h('button', { class: 'icon-btn sm danger', onclick: () => { files.splice(i, 1); draw(); } }, icon('x')))));
  draw();
  const add = h('button', { class: 'btn', onclick: async () => { files.push(...await pickFiles('.pdf', true)); draw(); } }, icon('plus'), 'Add files');
  const go = await modal({
    title: 'Merge PDFs', body: h('div', {}, h('p', { class: 'muted', style: { marginTop: 0 } }, 'Arrange the files in the order they should appear.'), list, add),
    buttons: [{ label: 'Cancel', value: false }, { label: 'Merge', kind: 'primary', value: true }],
  });
  if (!go || files.length < 1) return;
  const fd = new FormData();
  files.forEach((f) => fd.append('files', f));
  const done = busy('Merging…');
  try { openDoc(await api.upload('/api/documents/merge', fd)); toast(`Merged ${files.length} files`, 'ok'); } catch (e) { toast(e.message, 'error', 7000); } finally { done(); }
}

async function idsDialog() {
  const listEl = h('div', { class: 'list' });
  const load = async () => {
    const { ids } = await api.get('/api/ids');
    listEl.replaceChildren(...(ids.length ? ids.map((d) => h('div', { class: 'list-item' }, icon('key'),
      h('div', { class: 'grow' }, h('div', { class: 'title' }, d.name), h('div', { class: 'sub' }, `${d.email || d.kind} · valid until ${d.not_after.slice(0, 10)} · SHA-256 ${d.fingerprint_sha256.slice(0, 23)}…`)),
      h('button', { class: 'icon-btn sm', onclick: () => downloadUrl(`/api/ids/${d.id}/certificate`), title: 'Export certificate' }, icon('download'))))
      : [h('div', { class: 'muted' }, 'No Digital IDs yet.')]));
  };
  await load();
  await modal({
    title: 'Digital IDs', wide: true,
    body: h('div', {}, listEl, h('div', { class: 'row', style: { marginTop: '12px' } },
      h('button', { class: 'btn', onclick: async () => { if (await createIdDialog()) load(); } }, 'Create new ID…'),
      h('button', { class: 'btn', onclick: async () => { if (await importIdDialog()) load(); } }, 'Import .pfx / .p12…'))),
    buttons: [{ label: 'Close', value: true }],
  });
}

// "Continue editing": Nord PDF's working copies (with their undo history). Old ones are removed
// automatically (see workspace.py); here the user can see the space they use and remove them.
async function renderRecent() {
  const el = $('#recent');
  let data = { documents: [], total_bytes: 0 };
  try { data = await api.get('/api/documents'); } catch { /* engine not reachable */ }
  el.replaceChildren();
  const docs = data.documents;
  if (!docs.length) return;
  el.append(h('div', { class: 'recent-head' },
    h('h3', {}, 'Continue editing'),
    h('span', { class: 'muted', title: 'Working copies and undo history. Your original files are separate.' }, `${fmtBytes(data.total_bytes)} on this PC`),
    h('button', {
      class: 'linkish', onclick: async () => {
        if (!(await confirmDialog('Clear "Continue editing"?',
          `Removes Nord PDF's working copies and undo history (${fmtBytes(data.total_bytes)}). Your original files are not affected.`, 'Clear all', true))) return;
        try { await api.del('/api/documents'); } catch (e) { toast(e.message, 'error'); }
        sessionStorage.removeItem('nordpdf.last');
        renderRecent();
      },
    }, 'Clear all')));
  for (const r of docs) {
    const pages = r.pages == null ? '' : `${r.pages} page${r.pages === 1 ? '' : 's'} · `;
    el.append(h('div', { class: 'recent-row', 'data-id': r.id },
      h('button', {
        class: 'recent-item', onclick: async () => {
          try { openDoc(await api.get(docUrl(r.id))); } catch {
            toast('That document is no longer available.', 'error');
            renderRecent();
          }
        },
      }, icon('file'), h('span', { class: 'grow' }, r.filename),
      h('span', { class: 'muted' }, `${pages}${fmtBytes(r.bytes)} · ${new Date(r.time * 1000).toLocaleDateString()}`)),
      h('button', {
        class: 'icon-btn sm', title: 'Remove from this list and free the space (your original file is not affected)',
        'aria-label': `Remove ${r.filename}`,
        onclick: async () => {
          try { await api.del(docUrl(r.id)); } catch { /* already gone */ }
          if (sessionStorage.getItem('nordpdf.last') === r.id) sessionStorage.removeItem('nordpdf.last');
          renderRecent();
        },
      }, icon('x'))));
  }
}

// Storage: where the working copies (+ undo history) and Digital IDs live; can be moved, e.g. to E:.
async function renderStorage() {
  const el = $('#storage-bar');
  let s;
  try { s = await api.get('/api/settings/storage'); } catch { el.hidden = true; return; }
  const free = s.free_bytes == null ? '' : ` · ${fmtBytes(s.free_bytes)} free`;
  el.replaceChildren(icon('folder'),
    h('span', {},
      s.unavailable ? [h('b', {}, s.unavailable), ' is not available (drive disconnected?), so documents are kept in ', h('b', {}, s.path), ' for now.']
        : ['Documents and Digital IDs are stored in ', h('b', { title: s.path }, s.path), h('span', { class: 'muted' }, ` · ${fmtBytes(s.bytes)}${free}`)]),
    h('button', { class: 'btn', onclick: () => storageDialog(s) }, 'Change…'));
  el.classList.toggle('warn', !!s.unavailable);
  el.hidden = false;
}

async function storageDialog(s) {
  const input = h('input', { type: 'text', placeholder: 'For example E:\\NordPDF', spellcheck: 'false' });
  const canBrowse = isDesktop() && window.pywebview.api.choose_folder;
  const browse = canBrowse ? h('button', {
    class: 'btn', type: 'button', style: { flex: 'none' },
    onclick: async () => { const p = await window.pywebview.api.choose_folder(s.path); if (p) input.value = p; },
  }, icon('folder'), 'Browse…') : null;
  const body = h('div', {},
    h('p', { style: { marginTop: 0 } }, 'Nord PDF keeps working copies of your documents (with their undo history) and your Digital IDs here. Your original files are never moved or changed.'),
    h('dl', { class: 'kv' },
      h('dt', {}, 'Current folder'), h('dd', { style: { wordBreak: 'break-all' } }, s.path),
      h('dt', {}, 'Using'), h('dd', {}, fmtBytes(s.bytes)),
      s.free_bytes == null ? null : [h('dt', {}, 'Free on that drive'), h('dd', {}, fmtBytes(s.free_bytes))]),
    s.unavailable ? h('div', { class: 'callout warn' }, `The folder you chose (${s.unavailable}) is not available. Reconnect the drive and restart Nord PDF, or choose a new folder.`) : null,
    h('div', { class: 'field' }, h('label', {}, 'Move to another folder'), h('div', { class: 'row' }, input, browse)),
    h('p', { class: 'muted', style: { fontSize: '12.5px', margin: '4px 0 0' } },
      'If the folder already contains other files, a "Nord PDF" folder is created inside it. The app itself stays where Windows installed it.'));
  const buttons = [{ label: 'Cancel', value: null }];
  if (!s.is_default) buttons.push({ label: 'Use the default folder', value: { path: null } });
  buttons.push({
    label: 'Move here', kind: 'primary', onClick: () => {
      if (!input.value.trim()) { toast(canBrowse ? 'Click Browse… to choose a folder.' : 'Type a folder path first.', 'error'); return false; }
      return { path: input.value.trim() };
    },
  });
  const choice = await modal({ title: 'Storage location', body, buttons, wide: true });
  if (choice) await moveStorage(choice.path);
}

async function moveStorage(path) {
  let plan;
  try { plan = await api.post('/api/settings/storage', { path, dry_run: true }); } catch (e) { toast(e.message, 'error', 8000); return; }
  const files = `${plan.files} file${plan.files === 1 ? '' : 's'}`;
  if (!(await confirmDialog('Move your documents?',
    `Move ${fmtBytes(plan.bytes)} (${files}) to ${plan.to}? Nord PDF will keep its documents and Digital IDs there from now on.`, 'Move'))) return;
  const done = busy('Moving your documents…');
  try {
    const r = await api.post('/api/settings/storage', { path });
    toast(`Moved ${fmtBytes(r.moved_bytes)} to ${r.path}`, 'ok', 6000);
  } catch (e) { toast(e.message, 'error', 8000); } finally { done(); }
  renderStorage();
  renderRecent();
}

const dz = $('#dropzone');
$('#open-input').addEventListener('change', (e) => { handleFiles(e.target.files); e.target.value = ''; });
for (const ev of ['dragenter', 'dragover']) dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add('over'); });
for (const ev of ['dragleave', 'drop']) dz.addEventListener(ev, () => dz.classList.remove('over'));
dz.addEventListener('drop', (e) => { e.preventDefault(); handleFiles(e.dataTransfer.files); });
document.addEventListener('dragover', (e) => e.preventDefault());
document.addEventListener('drop', (e) => { e.preventDefault(); if (!home.hidden && !dz.contains(e.target)) handleFiles(e.dataTransfer.files); });
$$('[data-home]').forEach((b) => b.addEventListener('click', () => {
  const a = b.dataset.home;
  if (a === 'images') imagesToPdfDialog();
  if (a === 'create') createFromFiles();
  if (a === 'merge') mergeDialog();
  if (a === 'ids') idsDialog();
}));

// ------------------------------------------------------------------ top bar
$('#btn-home').addEventListener('click', showHome);
$('#btn-undo').addEventListener('click', () => stepHistory('undo'));
$('#btn-redo').addEventListener('click', () => stepHistory('redo'));
$('#btn-zoom-in').addEventListener('click', () => zoomTo(state.zoom * 1.2));
$('#btn-zoom-out').addEventListener('click', () => zoomTo(state.zoom / 1.2));
$('#zoom-label').addEventListener('click', fitWidth);
$('#btn-download').addEventListener('click', () => exportFile({ format: 'pdf' }, 'Preparing download…'));
$('#btn-print').addEventListener('click', () => printDialog());
$('#btn-open').addEventListener('click', () => openAnotherFile());

async function openAnotherFile() {
  const files = await pickFiles($('#open-input').accept, true);
  if (files.length) handleFiles(files);
}
$('#docname').addEventListener('change', async (e) => {
  try { setDoc(await api.post(docUrl(state.doc.id, '/rename'), { filename: e.target.value })); } catch (err) { toast(err.message, 'error'); }
});
$$('[data-page-action]').forEach((b) => b.addEventListener('click', () => pageAction(b.dataset.pageAction)));

async function stepHistory(dir) { // (not "history": that would shadow window.history)
  try { setDoc(await api.post(docUrl(state.doc.id, `/${dir}`))); } catch (e) { toast(e.message); }
}

// ------------------------------------------------------------------ search
const searchInput = $('#search-input');
async function runSearch(q, silent = false) {
  q = q.trim();
  state.search = { q, hits: [], index: -1 };
  if (!q) { $('#search-count').textContent = ''; refreshOverlays(); return; }
  try {
    const { hits } = await api.get(docUrl(state.doc.id, `/search?q=${encodeURIComponent(q)}`));
    state.search.hits = hits;
    state.search.index = hits.length && !silent ? 0 : -1;
    updateSearchUi();
    if (!silent && hits.length) scrollToPage(hits[0].page, hits[0].rect);
    if (!silent && !hits.length) toast(`"${q}" was not found. Scanned pages need OCR first.`);
  } catch (e) { toast(e.message, 'error'); }
}
function updateSearchUi() {
  const { hits, index } = state.search;
  $('#search-count').textContent = hits.length ? `${Math.max(index, 0) + 1}/${hits.length}` : (state.search.q ? '0' : '');
  refreshOverlays();
}
function stepSearch(d) {
  const { hits } = state.search;
  if (!hits.length) return runSearch(searchInput.value);
  state.search.index = (state.search.index + d + hits.length) % hits.length;
  const hit = hits[state.search.index];
  updateSearchUi();
  scrollToPage(hit.page, hit.rect);
}
searchInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') {
    e.preventDefault();
    if (searchInput.value.trim() === state.search.q && state.search.hits.length) stepSearch(e.shiftKey ? -1 : 1);
    else runSearch(searchInput.value);
  }
  if (e.key === 'Escape') { searchInput.value = ''; runSearch(''); searchInput.blur(); }
});
$('#search-next').addEventListener('click', () => stepSearch(1));
$('#search-prev').addEventListener('click', () => stepSearch(-1));

// ------------------------------------------------------------------ keyboard
const KEYS = { v: 'select', e: 'edittext', t: 'addtext', h: 'highlight', n: 'note', d: 'ink', r: 'redact', s: 'sign' };
document.addEventListener('keydown', (e) => {
  if (editor.hidden || document.querySelector('.modal-backdrop') || !$('#busy').hidden) return;
  const typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName);
  const mod = e.ctrlKey || e.metaKey;
  if (mod && e.key.toLowerCase() === 'z' && !typing) { e.preventDefault(); stepHistory(e.shiftKey ? 'redo' : 'undo'); return; }
  if (mod && e.key.toLowerCase() === 'y' && !typing) { e.preventDefault(); stepHistory('redo'); return; }
  if (mod && e.key.toLowerCase() === 'f') { e.preventDefault(); searchInput.focus(); searchInput.select(); return; }
  if (mod && e.key.toLowerCase() === 's') { e.preventDefault(); exportFile({ format: 'pdf' }); return; }
  if (mod && (e.key === '=' || e.key === '+')) { e.preventDefault(); zoomTo(state.zoom * 1.2); return; }
  if (mod && e.key === '-') { e.preventDefault(); zoomTo(state.zoom / 1.2); return; }
  if (mod && e.key === '0') { e.preventDefault(); fitWidth(); return; }
  if (mod && e.key.toLowerCase() === 'p') { e.preventDefault(); printDialog(); return; }
  if (mod && e.key.toLowerCase() === 'o') { e.preventDefault(); openAnotherFile(); return; }
  if (typing || mod || e.altKey) return;
  if (state.selImage && (e.key === 'Delete' || e.key === 'Backspace')) { e.preventDefault(); deleteSelectedImage(); return; }
  if (e.key === 'Escape') { if (!deselectImage()) setTool('select'); return; }
  if (KEYS[e.key.toLowerCase()]) { setTool(KEYS[e.key.toLowerCase()]); return; }
  if (e.key === 'Delete' && document.activeElement?.closest?.('#thumbs-pane')) pageAction('delete');
  if (e.key === 'PageDown' || e.key === 'ArrowRight') { scrollToPage(Math.min(state.doc.page_count - 1, state.current + 1)); }
  if (e.key === 'PageUp' || e.key === 'ArrowLeft') { scrollToPage(Math.max(0, state.current - 1)); }
});

// ------------------------------------------------------------------ boot
// heartbeat: lets the desktop launcher know a window is still open (browser fallback mode)
const ping = () => fetch('/api/ping').catch(() => {});
ping();
setInterval(ping, 15000);

// ------------------------------------------------------------------ files handed over by Windows
// NordPDF.exe file.pdf (double-click, Open with, drag onto the icon) -> #launch=<token>,...
// Later files from a second launch arrive through window.NordPDFLaunch([...]).
async function openLaunchToken(token, password = '') {
  const fd = new FormData();
  fd.append('password', password);
  const done = busy('Opening…');
  try {
    openDoc(await api.upload(`/api/documents/launch/${token}`, fd));
    return true;
  } catch (e) {
    done();
    if (e instanceof ApiError && (e.code === 'password_required' || e.code === 'password_incorrect')) {
      const pw = await askPassword(e.data.filename || 'This file', e.code === 'password_incorrect');
      return pw === null ? false : openLaunchToken(token, pw);
    }
    toast(e.message, 'error', 7000);
    return false;
  } finally { done(); }
}

async function openLaunchTokens(tokens) {
  for (const t of tokens) await openLaunchToken(t); // the last one stays open; all appear in Recent
}
window.NordPDFLaunch = (tokens) => openLaunchTokens(tokens);

function setupDesktopTip() {
  const show = () => {
    if (!isDesktop()) return;
    $('#desktop-tip').hidden = false;
    $('#btn-default-app').onclick = () => window.pywebview.api.open_default_apps();
  };
  show();
  window.addEventListener('pywebviewready', show);
}

(async function boot() {
  setupDesktopTip();
  try { state.caps = await api.get('/api/capabilities'); } catch { state.caps = { ocr_engines: [], office: {} }; }
  const launch = /launch=([\w,-]+)/.exec(location.hash);
  if (launch) {
    history.replaceState(null, '', location.pathname);
    showHome();
    await openLaunchTokens(launch[1].split(','));
    return;
  }
  // Every start of the app begins on the home screen. The open document is remembered only in
  // sessionStorage, which survives reloading the window (F5) but not closing the app.
  localStorage.removeItem('nordpdf.last'); // 1.4.1 and earlier kept it here and reopened it at every start
  const last = sessionStorage.getItem('nordpdf.last');
  if (last) {
    try { openDoc(await api.get(docUrl(last))); return; } catch { /* fall through */ }
  }
  showHome();
})();

emit('ready');

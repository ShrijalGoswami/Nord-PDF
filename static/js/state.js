// Shared application state + a tiny event bus + the operation runner.
import { api, ApiError, docUrl } from './api.js';
import { busy, confirmDialog, saveBlob, toast } from './ui.js';

export const state = {
  doc: null,            // payload from the server (id, pages, version, history, ...)
  zoom: 1,
  fit: true,            // fit page width to the viewer
  tool: 'select',
  current: 0,           // page in view
  selected: new Set([0]),
  annotations: [],
  blocks: new Map(),    // page -> text blocks (edit tool), keyed per version
  pageImages: new Map(), // page -> image placements (edit tool), keyed per version
  selImage: null,       // {page, index, rect} - image selected with the edit tool
  search: { q: '', hits: [], index: -1 },
  redactMarks: [],      // [{page, rect}]
  caps: null,
  toolColor: '#ffd400',
  pendingSigField: null, // digital signature settings waiting for a box to be drawn
};

const listeners = new Map();
export function on(evt, fn) {
  if (!listeners.has(evt)) listeners.set(evt, new Set());
  listeners.get(evt).add(fn);
}
export function emit(evt, data) {
  for (const fn of listeners.get(evt) || []) fn(data);
}

export function setDoc(doc) {
  const prev = state.doc;
  state.doc = doc;
  if (!prev || prev.version !== doc.version || prev.id !== doc.id) {
    state.blocks.clear();
    state.pageImages.clear();
    if (!prev || prev.id !== doc.id) state.selImage = null;
  }
  if (doc) {
    localStorage.setItem('pdfeditor.last', doc.id);
    rememberRecent(doc);
    if (state.current >= doc.page_count) state.current = doc.page_count - 1;
    state.selected = new Set([...state.selected].filter((p) => p < doc.page_count));
    if (!state.selected.size) state.selected.add(state.current);
  }
  emit('doc', { prev, doc });
}

function rememberRecent(doc) {
  try {
    const list = JSON.parse(localStorage.getItem('pdfeditor.recent') || '[]').filter((r) => r.id !== doc.id);
    list.unshift({ id: doc.id, filename: doc.filename, pages: doc.page_count, time: Date.now() });
    localStorage.setItem('pdfeditor.recent', JSON.stringify(list.slice(0, 8)));
  } catch { /* ignore */ }
}

/**
 * Run a server-side operation on the open document and refresh the UI.
 * Handles the "this will invalidate signatures" confirmation transparently.
 */
export async function runOp(name, body = {}, { busyText = 'Working…', success } = {}) {
  const done = busy(busyText);
  try {
    const doc = await api.post(docUrl(state.doc.id, `/ops/${name}`), body);
    setDoc(doc);
    if (success) toast(typeof success === 'function' ? success(doc.result) : success, 'ok');
    return doc.result;
  } catch (e) {
    if (e instanceof ApiError && e.code === 'signed_document' && !body.force) {
      done();
      const ok = await confirmDialog('Document is digitally signed', e.message + ' Continue?', 'Continue anyway', true);
      if (ok) return runOp(name, { ...body, force: true }, { busyText, success });
      return null;
    }
    toast(e.message, 'error', 6000);
    throw e;
  } finally {
    done();
  }
}

// In the desktop app (PDFeditor.exe) the page runs inside a native window: files are
// saved through a native "Save As" dialog by the Python side (window.pywebview.api).
export const isDesktop = () => !!(window.pywebview && window.pywebview.api && window.pywebview.api.save_download);

async function desktopSave(method, url, body) {
  const r = await window.pywebview.api.save_download(method, url, body ? JSON.stringify(body) : '');
  if (r.error) throw new Error(r.error);
  if (r.cancelled) return null;
  toast(`Saved ${r.filename}`, 'ok');
  return { filename: r.filename, path: r.path, headers: new Headers(r.headers || {}) };
}

export async function exportFile(body, busyText = 'Preparing file…') {
  const done = busy(busyText);
  try {
    const url = docUrl(state.doc.id, '/export');
    if (isDesktop()) return await desktopSave('POST', url, body);
    const { blob, filename, headers } = await api.download(url, body);
    saveBlob(blob, filename);
    return { filename, headers };
  } catch (e) {
    toast(e.message, 'error', 6000);
    throw e;
  } finally {
    done();
  }
}

/** Download a GET resource (single image, certificate) as a file. */
export async function downloadUrl(url, busyText = 'Downloading…') {
  const done = busy(busyText);
  try {
    if (isDesktop()) return await desktopSave('GET', url, null);
    const res = await fetch(url);
    if (!res.ok) {
      let msg = res.statusText;
      try { msg = (await res.json()).error || msg; } catch { /* not json */ }
      throw new Error(msg);
    }
    const cd = res.headers.get('Content-Disposition') || '';
    const m = /filename\*=UTF-8''([^;]+)/i.exec(cd);
    const filename = m ? decodeURIComponent(m[1]) : url.split('/').pop().split('?')[0];
    saveBlob(await res.blob(), filename);
    return { filename };
  } catch (e) {
    toast(e.message, 'error', 6000);
    return null;
  } finally {
    done();
  }
}

export const pageSel = () => [...state.selected].sort((a, b) => a - b);

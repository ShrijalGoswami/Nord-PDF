// Page rendering (server-rendered PNGs), zoom, thumbnails, page tracking and overlays.
import { docUrl } from './api.js';
import { emit, on, runOp, state } from './state.js';
import { $, fmtBytes, h } from './ui.js';

const viewer = $('#viewer');
const pagesEl = $('#pages');
const thumbsEl = $('#thumbs');
let pageEls = [];
let thumbEls = [];
let layoutSig = '';
let pageObserver = null;
let thumbObserver = null;
let anchor = 0; // shift-click selection anchor
const decorators = [];

export const MIN_ZOOM = 0.25;
export const MAX_ZOOM = 5;

export function addDecorator(fn) { decorators.push(fn); }
export function overlayOf(pno) { return pageEls[pno]?.overlay; }
export function place(el, r) {
  const z = state.zoom;
  Object.assign(el.style, {
    left: `${r[0] * z}px`, top: `${r[1] * z}px`,
    width: `${Math.max(1, (r[2] - r[0]) * z)}px`, height: `${Math.max(1, (r[3] - r[1]) * z)}px`,
  });
  return el;
}

/** Client (mouse) coordinates -> {pno, x, y} in page points (display space). */
export function toPagePoint(e, overlay) {
  const r = overlay.getBoundingClientRect();
  const z = state.zoom;
  return { x: (e.clientX - r.left) / z, y: (e.clientY - r.top) / z };
}

const dpr = () => Math.min(window.devicePixelRatio || 1, 2);
const renderScale = () => Math.min(4, Math.round(state.zoom * dpr() * 100) / 100);

// ------------------------------------------------------------------ build / refresh
function signature(doc) {
  return doc.id + '|' + doc.pages.map((p) => `${p.width}x${p.height}`).join(',');
}

export function render() {
  const doc = state.doc;
  if (!doc) return;
  const sig = signature(doc);
  if (sig !== layoutSig) {
    layoutSig = sig;
    buildPages();
    buildThumbs();
  } else {
    pageEls.forEach((pe, i) => { if (pe.visible) loadPage(i); });
    thumbEls.forEach((te, i) => { if (te.visible) loadThumb(i); });
  }
  refreshOverlays();
  updateStatus();
}

function buildPages() {
  pageObserver?.disconnect();
  pagesEl.innerHTML = '';
  pageEls = state.doc.pages.map((p, i) => {
    const img = h('img', { alt: '', draggable: 'false' });
    const overlay = h('div', { class: 'overlay', 'data-page': i });
    const el = h('div', { class: 'page', 'data-page': i }, img, overlay, h('span', { class: 'pno' }, `${i + 1}`));
    pagesEl.append(el);
    return { el, img, overlay, key: null, visible: false };
  });
  pageObserver = new IntersectionObserver((entries) => {
    for (const en of entries) {
      const i = Number(en.target.dataset.page);
      pageEls[i].visible = en.isIntersecting;
      if (en.isIntersecting) loadPage(i);
    }
  }, { root: viewer, rootMargin: '800px 0px' });
  pageEls.forEach((pe) => pageObserver.observe(pe.el));
  layout();
}

export function layout() {
  if (!state.doc) return;
  if (state.fit) {
    const avail = viewer.clientWidth - 56;
    const maxW = Math.max(...state.doc.pages.map((p) => p.width));
    state.zoom = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, avail / maxW));
  }
  state.doc.pages.forEach((p, i) => {
    const pe = pageEls[i];
    if (!pe) return;
    pe.el.style.width = `${p.width * state.zoom}px`;
    pe.el.style.height = `${p.height * state.zoom}px`;
  });
  $('#zoom-label').textContent = `${Math.round(state.zoom * 100)}%`;
  clearTimeout(layout.t);
  layout.t = setTimeout(() => pageEls.forEach((pe, i) => { if (pe.visible) loadPage(i); }), 120);
  refreshOverlays();
}

function loadPage(i) {
  const pe = pageEls[i];
  const scale = renderScale();
  const key = `${state.doc.version}|${scale}`;
  if (pe.key === key) return;
  pe.key = key;
  const url = docUrl(state.doc.id, `/pages/${i}/image?scale=${scale}&v=${state.doc.version}`);
  const pre = new Image();
  pre.onload = () => { if (pe.key === key) pe.img.src = url; };
  pre.src = url;
}

// ------------------------------------------------------------------ thumbnails
function buildThumbs() {
  thumbObserver?.disconnect();
  thumbsEl.innerHTML = '';
  thumbEls = state.doc.pages.map((p, i) => {
    const img = h('img', { alt: `Page ${i + 1}`, draggable: 'false', hidden: true });
    const ph = h('div', { class: 'ph', style: { height: `${120 * p.height / p.width}px` } });
    const el = h('div', { class: 'thumb', 'data-page': i, draggable: 'true' }, ph, img, h('span', {}, `${i + 1}`));
    thumbsEl.append(el);
    return { el, img, ph, key: null, visible: false };
  });
  thumbObserver = new IntersectionObserver((entries) => {
    for (const en of entries) {
      const i = Number(en.target.dataset.page);
      thumbEls[i].visible = en.isIntersecting;
      if (en.isIntersecting) loadThumb(i);
    }
  }, { root: thumbsEl, rootMargin: '300px 0px' });
  thumbEls.forEach((te) => thumbObserver.observe(te.el));
  updateSelection();
}

function loadThumb(i) {
  const te = thumbEls[i];
  const p = state.doc.pages[i];
  const scale = Math.round(Math.min(132 / p.width, 170 / p.height) * dpr() * 100) / 100;
  const key = `${state.doc.version}|${scale}`;
  if (te.key === key) return;
  te.key = key;
  const url = docUrl(state.doc.id, `/pages/${i}/image?scale=${scale}&v=${state.doc.version}`);
  const pre = new Image();
  pre.onload = () => {
    if (te.key !== key) return;
    te.img.src = url;
    te.img.hidden = false;
    te.ph.hidden = true;
  };
  pre.src = url;
}

export function updateSelection() {
  thumbEls.forEach((te, i) => {
    te.el.classList.toggle('selected', state.selected.has(i));
    te.el.classList.toggle('current', i === state.current);
  });
  const n = state.selected.size;
  $('#sel-info').textContent = n > 1 ? `${n} selected` : '';
}

thumbsEl.addEventListener('click', (e) => {
  const t = e.target.closest('.thumb');
  if (!t) return;
  const i = Number(t.dataset.page);
  if (e.shiftKey) {
    const [a, b] = [Math.min(anchor, i), Math.max(anchor, i)];
    state.selected = new Set(Array.from({ length: b - a + 1 }, (_, k) => a + k));
  } else if (e.ctrlKey || e.metaKey) {
    if (state.selected.has(i) && state.selected.size > 1) state.selected.delete(i);
    else state.selected.add(i);
    anchor = i;
  } else {
    state.selected = new Set([i]);
    anchor = i;
    scrollToPage(i);
  }
  updateSelection();
  emit('selection');
});

// drag & drop reordering
let dragFrom = null;
thumbsEl.addEventListener('dragstart', (e) => {
  const t = e.target.closest('.thumb');
  if (!t) return;
  dragFrom = Number(t.dataset.page);
  e.dataTransfer.effectAllowed = 'move';
  e.dataTransfer.setData('text/plain', String(dragFrom));
});
thumbsEl.addEventListener('dragover', (e) => {
  const t = e.target.closest('.thumb');
  if (dragFrom === null || !t) return;
  e.preventDefault();
  thumbsEl.querySelectorAll('.drop-before,.drop-after').forEach((x) => x.classList.remove('drop-before', 'drop-after'));
  const r = t.getBoundingClientRect();
  t.classList.add(e.clientY < r.top + r.height / 2 ? 'drop-before' : 'drop-after');
});
thumbsEl.addEventListener('dragleave', (e) => {
  if (!thumbsEl.contains(e.relatedTarget)) thumbsEl.querySelectorAll('.drop-before,.drop-after').forEach((x) => x.classList.remove('drop-before', 'drop-after'));
});
thumbsEl.addEventListener('drop', (e) => {
  const t = e.target.closest('.thumb');
  thumbsEl.querySelectorAll('.drop-before,.drop-after').forEach((x) => x.classList.remove('drop-before', 'drop-after'));
  if (dragFrom === null || !t) return;
  e.preventDefault();
  const r = t.getBoundingClientRect();
  let to = Number(t.dataset.page) + (e.clientY < r.top + r.height / 2 ? 0 : 1);
  const order = state.doc.pages.map((_, i) => i);
  const [moved] = order.splice(dragFrom, 1);
  if (to > dragFrom) to -= 1;
  order.splice(to, 0, moved);
  const from = dragFrom;
  dragFrom = null;
  if (order.every((v, i) => v === i)) return;
  state.selected = new Set([to]);
  state.current = to;
  runOp('reorder', { order }, { busyText: 'Reordering pages…', success: `Moved page ${from + 1} to position ${to + 1}` });
});
thumbsEl.addEventListener('dragend', () => { dragFrom = null; });

// ------------------------------------------------------------------ navigation / tracking
export function scrollToPage(i, rect = null) {
  const pe = pageEls[i];
  if (!pe) return;
  if (rect) {
    const top = pe.el.offsetTop + rect[1] * state.zoom - viewer.clientHeight / 3;
    const left = pe.el.offsetLeft + rect[0] * state.zoom - viewer.clientWidth / 3;
    viewer.scrollTo({ top, left: Math.max(0, left), behavior: 'smooth' });
  } else {
    viewer.scrollTo({ top: pe.el.offsetTop - 16, behavior: 'smooth' });
  }
}

let scrollRaf = 0;
viewer.addEventListener('scroll', () => {
  if (scrollRaf) return;
  scrollRaf = requestAnimationFrame(() => {
    scrollRaf = 0;
    const mid = viewer.getBoundingClientRect().top + viewer.clientHeight * 0.4;
    let best = state.current;
    for (let i = 0; i < pageEls.length; i++) {
      const r = pageEls[i].el.getBoundingClientRect();
      if (r.top <= mid && r.bottom >= mid) { best = i; break; }
      if (r.top > mid) { best = Math.max(0, i - 1); break; }
    }
    if (best !== state.current) {
      state.current = best;
      updateSelection();
      updateStatus();
      emit('page', best);
    }
  });
});

export function zoomTo(z, keepFit = false) {
  const before = state.zoom;
  state.fit = keepFit;
  state.zoom = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, z));
  const ratio = state.zoom / before;
  const topBefore = viewer.scrollTop;
  layout();
  viewer.scrollTop = topBefore * ratio;
}

export function fitWidth() {
  state.fit = true;
  layout();
}

window.addEventListener('resize', () => { if (state.fit) layout(); });
viewer.addEventListener('wheel', (e) => {
  if (!e.ctrlKey) return;
  e.preventDefault();
  zoomTo(state.zoom * (e.deltaY < 0 ? 1.1 : 1 / 1.1));
}, { passive: false });

// ------------------------------------------------------------------ overlays
export function refreshOverlays() {
  pageEls.forEach((pe, i) => {
    pe.overlay.querySelectorAll('.dyn').forEach((x) => x.remove());
    for (const fn of decorators) fn(i, pe.overlay);
  });
}

// search-hit decorator lives here
addDecorator((pno, overlay) => {
  state.search.hits.forEach((hit, idx) => {
    if (hit.page !== pno) return;
    overlay.append(place(h('div', { class: `dyn search-hit ${idx === state.search.index ? 'current' : ''}` }), hit.rect));
  });
});

export function updateStatus() {
  const d = state.doc;
  if (!d) return;
  $('#st-page').textContent = `Page ${state.current + 1} of ${d.page_count}`;
  $('#st-size').textContent = fmtBytes(d.file_size);
  const cur = d.history.find((x) => x.current);
  $('#st-version').textContent = cur ? `Version ${cur.index + 1}/${d.history.length} · ${cur.label}` : '';
}

on('doc', () => render());

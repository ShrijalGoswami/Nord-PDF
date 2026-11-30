// Interactive page tools: everything the user does directly on a page.
import { api, docUrl } from './api.js';
import { createSignature, getSignature } from './sigpad.js';
import { emit, on, runOp, state } from './state.js';
import { $, $$, confirmDialog, h, icon, modal, pickFiles, promptDialog, readAsDataURL, segmented, toast } from './ui.js';
import { addDecorator, overlayOf, place, refreshOverlays, toPagePoint } from './viewer.js';

const viewer = $('#viewer');
const pagesEl = $('#pages');
const floatbar = $('#floatbar');

const TOOL_INFO = {
  select: 'Select: hover a comment to edit or delete it',
  edittext: 'Edit: click text to change it · click an image to move, resize, replace or delete it',
  addtext: 'Add text: click (or drag a box) where the text should go',
  image: 'Image: drag a box where the image should go',
  shape: 'Shape: drag to draw a rectangle into the page content',
  highlight: 'Highlight: drag across the text',
  underline: 'Underline: drag across the text',
  strikeout: 'Strike-out: drag across the text',
  note: 'Sticky note: click where the note should be pinned',
  textbox: 'Text box: drag a box for a text comment',
  rectc: 'Box: drag to draw a rectangle comment',
  ellipse: 'Ellipse: drag to draw an ellipse comment',
  ink: 'Draw: each stroke becomes a drawing comment',
  redact: 'Redact: drag over content to mark it, then click Apply',
  sign: 'Sign: drag a box (or click) where your signature goes',
  crop: 'Crop: drag the area of the page to keep',
  sigfield: 'Digital signature: drag the box where the signature appearance goes',
};

export function setTool(name) {
  if (activeEditor) activeEditor.save(); else closeEditor();
  if (state.tool === 'sigfield' && name !== 'sigfield') state.pendingSigField = null;
  if (name !== 'edittext') state.selImage = null;
  state.tool = name;
  $$('#toolstrip [data-tool]').forEach((b) => b.classList.toggle('active', b.dataset.tool === name));
  viewer.dataset.tool = name;
  $('#st-tool').textContent = TOOL_INFO[name] || '';
  if (name === 'edittext') loadBlocks();
  if (name === 'select') loadAnnotations();
  updateFloatbar();
  refreshOverlays();
}

$('#toolstrip').addEventListener('click', (e) => {
  const b = e.target.closest('[data-tool]');
  if (b) setTool(b.dataset.tool);
});
$('#tool-color').addEventListener('input', (e) => { state.toolColor = e.target.value; });

// ------------------------------------------------------------------ data loading
export async function loadAnnotations() {
  if (!state.doc) return;
  try {
    const { annotations } = await api.get(docUrl(state.doc.id, '/annotations'));
    state.annotations = annotations;
    refreshOverlays();
    emit('annotations');
  } catch (e) { toast(e.message, 'error'); }
}

async function loadBlocks() {
  if (!state.doc) return;
  const version = state.doc.version;
  const around = [];
  for (let i = Math.max(0, state.current - 2); i <= Math.min(state.doc.page_count - 1, state.current + 3); i++) around.push(i);
  await Promise.all(around.filter((p) => !state.blocks.has(p) || !state.pageImages.has(p)).map(async (p) => {
    const [{ blocks }, { images }] = await Promise.all([
      api.get(docUrl(state.doc.id, `/pages/${p}/blocks`)),
      api.get(docUrl(state.doc.id, `/pages/${p}/images`)).catch(() => ({ images: [] })),
    ]);
    if (state.doc.version === version) {
      state.blocks.set(p, blocks);
      state.pageImages.set(p, images);
    }
  }));
  // keep an image selected across its own edits (same page + index, fresh box)
  if (state.selImage) {
    const imgs = state.pageImages.get(state.selImage.page);
    const again = imgs && imgs.find((i) => i.index === state.selImage.index);
    state.selImage = again ? { page: state.selImage.page, index: again.index, rect: again.rect } : null;
  }
  if (state.tool === 'edittext') refreshOverlays();
}

on('doc', () => {
  if (state.tool === 'edittext') loadBlocks();
  if (state.tool === 'select') loadAnnotations();
});
on('page', () => { if (state.tool === 'edittext') loadBlocks(); });

// ------------------------------------------------------------------ decorators
addDecorator((pno, overlay) => {
  if (state.tool === 'edittext') {
    // images first, so text blocks sitting on top of an image stay clickable
    for (const img of state.pageImages.get(pno) || []) {
      const sel = state.selImage && state.selImage.page === pno && state.selImage.index === img.index;
      if (sel) continue;
      const el = place(h('div', { class: 'dyn img-block', title: `Image ${img.width}×${img.height} px: click to select` }), img.rect);
      el.addEventListener('click', (e) => { e.stopPropagation(); selectImage(pno, img); });
      overlay.append(el);
    }
    for (const b of state.blocks.get(pno) || []) {
      const el = place(h('div', { class: 'dyn text-block', title: 'Click to edit' }), b.bbox);
      el.addEventListener('click', (e) => { e.stopPropagation(); openBlockEditor(pno, b, overlay); });
      overlay.append(el);
    }
    if (state.selImage && state.selImage.page === pno) overlay.append(imageSelection(pno, overlay));
  }
  if (state.tool === 'select') {
    for (const a of state.annotations) {
      if (a.page !== pno || ['Widget', 'Link', 'Popup'].includes(a.type)) continue;
      const tools = h('div', { class: 'annot-tools' });
      if (['Text', 'FreeText', 'Highlight', 'Square', 'Circle', 'Ink', 'Underline', 'StrikeOut'].includes(a.type)) {
        tools.append(h('button', { title: 'Edit comment text', onclick: (e) => { e.stopPropagation(); editAnnotText(a); } }, icon('note')));
      }
      tools.append(h('button', {
        title: `Delete ${a.label.toLowerCase()}`,
        onclick: (e) => { e.stopPropagation(); runOp('delete_annotation', { page: a.page, xref: a.xref }, { busyText: 'Deleting…' }); },
      }, icon('trash')));
      overlay.append(place(h('div', { class: 'dyn annot-box', title: `${a.label}${a.content ? ': ' + a.content : ''}` }, tools), a.rect));
    }
  }
  for (const [idx, m] of state.redactMarks.entries()) {
    if (m.page !== pno) continue;
    const del = h('button', { title: 'Remove mark', onclick: (e) => { e.stopPropagation(); state.redactMarks.splice(idx, 1); refreshOverlays(); updateFloatbar(); } }, icon('x'));
    overlay.append(place(h('div', { class: 'dyn redact-mark' }, del), m.rect));
  }
});

// ------------------------------------------------------------------ editing existing images
function selectImage(pno, img) {
  if (activeEditor) activeEditor.save();
  state.selImage = { page: pno, index: img.index, rect: img.rect.slice() };
  refreshOverlays();
}

export function deselectImage() {
  if (!state.selImage) return false;
  state.selImage = null;
  refreshOverlays();
  return true;
}

export async function deleteSelectedImage() {
  const s = state.selImage;
  if (!s) return;
  state.selImage = null;
  await runOp('image_delete', { page: s.page, index: s.index, expect: s.rect }, { busyText: 'Deleting image…', success: 'Image deleted' })
    .catch(() => {});
}

async function replaceSelectedImage() {
  const s = state.selImage;
  if (!s) return;
  const [file] = await pickFiles('image/*');
  if (!file) return;
  await runOp('image_replace', { page: s.page, index: s.index, expect: s.rect, image: await readAsDataURL(file) },
    { busyText: 'Replacing image…', success: 'Image replaced' }).catch(() => {});
}

function imageSelection(pno, overlay) {
  const s = state.selImage;
  const z = state.zoom;
  const pageImg = overlay.parentElement.querySelector('img');
  const frame = place(h('div', { class: 'dyn img-sel', title: 'Drag to move · drag a corner to resize (Shift: free)' }), s.rect);
  for (const c of ['nw', 'ne', 'sw', 'se']) frame.append(h('div', { class: `hdl ${c}`, 'data-corner': c }));
  const w0 = s.rect[2] - s.rect[0];
  const h0 = s.rect[3] - s.rect[1];
  frame.append(h('div', { class: 'img-tools', onpointerdown: (e) => e.stopPropagation() },
    h('span', { class: 'dim' }, `${Math.round(w0 / 72 * 25.4)} × ${Math.round(h0 / 72 * 25.4)} mm`),
    h('button', { title: 'Replace with another picture', onclick: replaceSelectedImage }, icon('image'), 'Replace'),
    h('button', { class: 'danger', title: 'Delete image (Del)', onclick: deleteSelectedImage }, icon('trash'), 'Delete'),
    h('button', { title: 'Deselect (Esc)', onclick: deselectImage }, icon('x'))));

  // live preview while dragging: show the image's pixels, cut from the rendered page
  const preview = (r) => {
    if (!pageImg || !pageImg.src) return;
    const sx = (r[2] - r[0]) / w0;
    const sy = (r[3] - r[1]) / h0;
    const pw = state.doc.pages[pno].width * z;
    const ph = state.doc.pages[pno].height * z;
    Object.assign(frame.style, {
      backgroundImage: `url("${pageImg.src}")`,
      backgroundSize: `${pw * sx}px ${ph * sy}px`,
      backgroundPosition: `${-s.rect[0] * z * sx}px ${-s.rect[1] * z * sy}px`,
    });
  };

  frame.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    const corner = e.target.dataset.corner;
    const start = toPagePoint(e, overlay);
    const page = state.doc.pages[pno];
    const r0 = s.rect.slice();
    let r = r0.slice();
    frame.setPointerCapture(e.pointerId);
    frame.classList.add('dragging');
    const move = (ev) => {
      const p = toPagePoint(ev, overlay);
      const dx = p.x - start.x;
      const dy = p.y - start.y;
      if (!corner) {
        const ox = Math.max(-r0[0], Math.min(page.width - r0[2], dx)); // keep on the page
        const oy = Math.max(-r0[1], Math.min(page.height - r0[3], dy));
        r = [r0[0] + ox, r0[1] + oy, r0[2] + ox, r0[3] + oy];
      } else {
        const ax = corner.includes('w') ? r0[2] : r0[0]; // anchor = opposite corner
        const ay = corner.includes('n') ? r0[3] : r0[1];
        let nw = Math.max(8, Math.abs(p.x - ax));
        let nh = Math.max(8, Math.abs(p.y - ay));
        if (!ev.shiftKey) { // keep proportions unless Shift is held
          const k = Math.max(nw / w0, nh / h0);
          nw = w0 * k;
          nh = h0 * k;
        }
        const x0 = corner.includes('w') ? ax - nw : ax;
        const y0 = corner.includes('n') ? ay - nh : ay;
        r = [x0, y0, x0 + nw, y0 + nh];
      }
      place(frame, r);
      preview(r);
    };
    const up = async () => {
      frame.removeEventListener('pointermove', move);
      frame.removeEventListener('pointerup', up);
      frame.classList.remove('dragging');
      const moved = r.some((v, i) => Math.abs(v - r0[i]) > 0.75);
      if (!moved) return;
      const res = await runOp('image_transform', { page: pno, index: s.index, rect: r, expect: r0 },
        { busyText: corner ? 'Resizing image…' : 'Moving image…' }).catch(() => null);
      if (!res) { place(frame, r0); frame.style.backgroundImage = ''; }
    };
    frame.addEventListener('pointermove', move);
    frame.addEventListener('pointerup', up);
  });
  return frame;
}

async function editAnnotText(a) {
  const text = await promptDialog(`Edit ${a.label.toLowerCase()}`, 'Comment', { value: a.content || '', multiline: true, okLabel: 'Save' });
  if (text === null) return;
  runOp('update_annotation', { page: a.page, xref: a.xref, text }, { busyText: 'Saving comment…' });
}

// ------------------------------------------------------------------ pointer interactions
function norm(a, b, page) {
  const p = state.doc.pages[page];
  const cl = (v, max) => Math.max(0, Math.min(max, v));
  return [cl(Math.min(a.x, b.x), p.width), cl(Math.min(a.y, b.y), p.height), cl(Math.max(a.x, b.x), p.width), cl(Math.max(a.y, b.y), p.height)];
}

function dragRect(e, overlay, cls = '') {
  return new Promise((resolve) => {
    const pno = Number(overlay.dataset.page);
    const p0 = toPagePoint(e, overlay);
    const band = h('div', { class: `rubber ${cls}` });
    overlay.append(band);
    place(band, [p0.x, p0.y, p0.x, p0.y]);
    overlay.setPointerCapture(e.pointerId);
    const move = (ev) => place(band, norm(p0, toPagePoint(ev, overlay), pno));
    const up = (ev) => {
      overlay.removeEventListener('pointermove', move);
      overlay.removeEventListener('pointerup', up);
      overlay.removeEventListener('pointercancel', up);
      band.remove();
      const p1 = toPagePoint(ev, overlay);
      const click = Math.hypot((p1.x - p0.x) * state.zoom, (p1.y - p0.y) * state.zoom) < 5;
      resolve({ rect: norm(p0, p1, pno), click, point: p0, page: pno });
    };
    overlay.addEventListener('pointermove', move);
    overlay.addEventListener('pointerup', up);
    overlay.addEventListener('pointercancel', up);
  });
}

function drawInk(e, overlay) {
  const pno = Number(overlay.dataset.page);
  const canvas = h('canvas', { class: 'ink-canvas' });
  const r = overlay.getBoundingClientRect();
  canvas.width = r.width; canvas.height = r.height;
  overlay.append(canvas);
  const ctx = canvas.getContext('2d');
  ctx.strokeStyle = state.toolColor;
  ctx.lineWidth = 2 * state.zoom;
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  const pts = [toPagePoint(e, overlay)];
  ctx.beginPath();
  ctx.moveTo(pts[0].x * state.zoom, pts[0].y * state.zoom);
  overlay.setPointerCapture(e.pointerId);
  const move = (ev) => {
    const p = toPagePoint(ev, overlay);
    pts.push(p);
    ctx.lineTo(p.x * state.zoom, p.y * state.zoom);
    ctx.stroke();
  };
  const up = () => {
    overlay.removeEventListener('pointermove', move);
    overlay.removeEventListener('pointerup', up);
    if (pts.length < 2) { canvas.remove(); return; }
    runOp('annotate', { kind: 'ink', page: pno, points: [pts.map((p) => [p.x, p.y])], color: state.toolColor, width: 2 }, { busyText: 'Saving drawing…' })
      .finally(() => canvas.remove());
  };
  overlay.addEventListener('pointermove', move);
  overlay.addEventListener('pointerup', up);
}

pagesEl.addEventListener('pointerdown', async (e) => {
  if (e.button !== 0 || !state.doc) return;
  const overlay = e.target.closest('.overlay');
  if (!overlay || e.target.closest('.text-editor, .redact-mark button, .annot-tools, .text-block')) return;
  const tool = state.tool;
  if (tool === 'edittext' && !e.target.closest('.img-sel, .img-block')) deselectImage();
  if (tool === 'select' || tool === 'edittext') return;
  e.preventDefault();
  if (tool === 'ink') return drawInk(e, overlay);
  if (activeEditor) { activeEditor.save(); return; } // clicking away commits the text being typed

  const cls = tool === 'redact' ? 'redact' : tool === 'ellipse' ? 'ellipse' : '';
  const { rect, click, point, page } = await dragRect(e, overlay, cls);
  const color = state.toolColor;
  switch (tool) {
    case 'highlight': case 'underline': case 'strikeout':
      if (click) return;
      return runOp('annotate', { kind: tool, page, rect, color }, { busyText: 'Marking up…' });
    case 'note': {
      const text = await promptDialog('Sticky note', 'Comment', { multiline: true, okLabel: 'Add note' });
      if (text === null) return;
      return runOp('annotate', { kind: 'note', page, points: [[point.x, point.y]], text, color }, { busyText: 'Adding note…' });
    }
    case 'textbox': {
      const r = click ? [point.x, point.y, point.x + 180, point.y + 60] : rect;
      const text = await promptDialog('Text box comment', 'Text', { multiline: true, okLabel: 'Add' });
      if (!text) return;
      return runOp('annotate', { kind: 'textbox', page, rect: r, text, color }, { busyText: 'Adding comment…' });
    }
    case 'rectc': case 'ellipse':
      if (click) return;
      return runOp('annotate', { kind: tool === 'rectc' ? 'rect' : 'ellipse', page, rect, color, width: 2 }, { busyText: 'Adding…' });
    case 'shape':
      if (click) return;
      return runOp('add_shape', { page, rect, stroke: color, width: 2 }, { busyText: 'Drawing…' });
    case 'image': {
      const [file] = await pickFiles('image/*');
      if (!file) return;
      const r = click ? [point.x, point.y, point.x + 200, point.y + 200] : rect;
      return runOp('add_image', { page, rect: r, image: await readAsDataURL(file) }, { busyText: 'Adding image…' });
    }
    case 'addtext': {
      const r = click ? [point.x, point.y - 4, Math.min(point.x + 260, state.doc.pages[page].width), point.y + 26] : rect;
      return openTextEditor({
        page, rect: r, overlay, text: '', style: { size: 12, color: '#000000', family: 'sans', bold: false, italic: false, align: 'left' },
        title: 'Add text',
        onSave: (text, style) => runOp('add_text', { page, rect: r, text, ...style }, { busyText: 'Adding text…' }),
      });
    }
    case 'redact':
      if (click) return;
      state.redactMarks.push({ page, rect });
      refreshOverlays();
      return updateFloatbar();
    case 'sign': {
      const sig = getSignature() || await createSignature();
      if (!sig) return;
      const r = click || (rect[2] - rect[0]) < 20 ? [point.x, point.y, point.x + 170, point.y + 60] : rect;
      return runOp('sign_image', { page, rect: r, image: sig }, { busyText: 'Placing signature…', success: 'Signature placed' });
    }
    case 'crop': {
      if (click) return;
      const scope = await chooseCropScope();
      if (!scope) return;
      const pages = scope === 'all' ? 'all' : scope === 'selected' ? [...state.selected] : [page];
      return runOp('crop', { page, rect, pages }, { busyText: 'Cropping…', success: 'Cropped' }).then(() => setTool('select'));
    }
    case 'sigfield': {
      if (click || !state.pendingSigField) return;
      const settings = state.pendingSigField;
      const res = await runOp('sign_digital', { ...settings, page, rect }, { busyText: 'Signing with your Digital ID…', success: 'Document signed' });
      if (res) { setTool('select'); emit('signed'); }
      return;
    }
    default:
  }
});

async function chooseCropScope() {
  let scope = 'this';
  const body = h('div', {},
    h('p', { style: { marginTop: 0 } }, 'Apply the crop box to:'),
    segmented([['this', 'This page'], ['selected', 'Selected pages'], ['all', 'All pages']], scope, (v) => { scope = v; }),
    h('p', { class: 'muted', style: { fontSize: '12px' } }, 'Cropping sets the CropBox. Content outside the box is hidden, not deleted. Use Redact to remove content.'));
  return modal({ title: 'Crop pages', body, buttons: [{ label: 'Cancel', value: null }, { label: 'Crop', kind: 'primary', onClick: () => scope }] });
}

// ------------------------------------------------------------------ text editor
const FAMILY_CSS = { sans: 'Helvetica, Arial, sans-serif', serif: '"Times New Roman", Times, serif', mono: '"Courier New", Courier, monospace' };

let activeEditor = null; // { save }

function closeEditor() {
  activeEditor = null;
  document.querySelectorAll('.text-editor').forEach((x) => x.remove());
}

async function openBlockEditor(pno, b, overlay) {
  if (activeEditor) await activeEditor.save(); // commit the block being edited first
  // Non-horizontal blocks stay editable: the text is re-inserted in its original direction.
  const family = b.mono ? 'mono' : b.serif ? 'serif' : 'sans';
  openTextEditor({
    page: pno, rect: b.bbox, overlay, text: b.text, title: 'Edit text',
    style: { size: b.size, color: b.color, family, bold: b.bold, italic: b.italic, align: 'left' },
    note: `Original font: ${b.font}`,
    onSave: (text, style) => runOp('edit_text', {
      page: pno, bbox: b.bbox, text, dir: b.dir, baseline: b.baseline, ...style,
      line_pitch: b.line_pitch * ((Number(style.size) || b.size) / b.size), // keep leading proportional
    }, { busyText: 'Updating text…' }),
  });
}

function openTextEditor({ page, rect, overlay, text, style, onSave, note }) {
  closeEditor();
  const s = { ...style };
  const z = state.zoom;
  const ta = h('textarea', { spellcheck: 'true' });
  ta.value = text;
  const wrap = h('div', { class: 'text-editor' });
  place(wrap, [rect[0], rect[1], rect[2], Math.max(rect[3], rect[1] + s.size * 1.6)]);
  // browser fonts are not metric-identical to the PDF's: give the textarea some slack
  wrap.style.minWidth = `${Math.max(160, (rect[2] - rect[0]) * z * 1.12 + 18)}px`;
  const applyStyle = () => {
    Object.assign(ta.style, {
      fontSize: `${s.size * z}px`, color: s.color, fontFamily: FAMILY_CSS[s.family],
      fontWeight: s.bold ? '700' : '400', fontStyle: s.italic ? 'italic' : 'normal', textAlign: s.align,
    });
  };
  const fam = h('select', { title: 'Font' },
    h('option', { value: 'sans' }, 'Sans (Helvetica)'), h('option', { value: 'serif' }, 'Serif (Times)'), h('option', { value: 'mono' }, 'Mono (Courier)'));
  fam.value = s.family;
  fam.addEventListener('change', () => { s.family = fam.value; applyStyle(); });
  const size = h('input', { type: 'number', min: 4, max: 144, step: 0.5, value: s.size, title: 'Font size (pt)' });
  size.addEventListener('input', () => { s.size = Number(size.value) || s.size; applyStyle(); });
  const color = h('input', { type: 'color', value: s.color, title: 'Text colour' });
  color.addEventListener('input', () => { s.color = color.value; applyStyle(); });
  const tog = (key, label, title) => {
    const b = h('button', { type: 'button', class: `tog ${s[key] ? 'on' : ''}`, title, style: key === 'italic' ? { fontStyle: 'italic' } : {} }, label);
    b.addEventListener('click', () => { s[key] = !s[key]; b.classList.toggle('on', s[key]); applyStyle(); });
    return b;
  };
  const align = h('select', { title: 'Alignment' }, ...['left', 'center', 'right', 'justify'].map((a) => h('option', { value: a }, a[0].toUpperCase() + a.slice(1))));
  align.value = s.align;
  align.addEventListener('change', () => { s.align = align.value; applyStyle(); });
  const save = async () => {
    const value = ta.value;
    closeEditor();
    if (value === text && JSON.stringify(s) === JSON.stringify(style)) return;
    if (!value.trim() && !text) return; // new empty text box: nothing to add
    await onSave(value, s).catch(() => {});
  };
  const bar = h('div', { class: 'text-style', title: note || '' }, fam, size, color, tog('bold', 'B', 'Bold'), tog('italic', 'I', 'Italic'), align,
    h('button', { class: 'btn primary', type: 'button', onclick: save }, 'Save'),
    h('button', { class: 'btn', type: 'button', onclick: closeEditor }, 'Cancel'));
  wrap.append(bar, ta);
  ta.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { e.preventDefault(); closeEditor(); }
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); save(); }
    e.stopPropagation();
  });
  ta.addEventListener('input', () => {
    ta.style.height = 'auto';
    ta.style.height = `${Math.max(ta.scrollHeight, (rect[3] - rect[1]) * z)}px`;
  });
  wrap.addEventListener('pointerdown', (e) => e.stopPropagation());
  applyStyle();
  overlay.append(wrap);
  activeEditor = { save };
  ta.focus();
  ta.setSelectionRange(ta.value.length, ta.value.length);
}

// ------------------------------------------------------------------ floating action bar
export function updateFloatbar() {
  floatbar.replaceChildren();
  if (state.tool === 'redact' && state.redactMarks.length) {
    const n = state.redactMarks.length;
    floatbar.append(
      h('span', {}, `${n} area${n > 1 ? 's' : ''} marked for redaction`),
      h('button', { class: 'btn', onclick: () => { state.redactMarks = []; refreshOverlays(); updateFloatbar(); } }, 'Clear'),
      h('button', { class: 'btn danger solid', onclick: applyRedactions }, 'Apply redactions'));
  } else if (state.tool === 'sigfield') {
    floatbar.append(h('span', {}, 'Drag a box on the page where the digital signature should appear'),
      h('button', { class: 'btn', onclick: () => setTool('select') }, 'Cancel'));
  } else if (state.tool === 'ink') {
    floatbar.append(h('span', {}, 'Draw on the page. Each stroke is saved as a drawing comment.'),
      h('button', { class: 'btn', onclick: () => setTool('select') }, 'Done'));
  }
  floatbar.hidden = !floatbar.childElementCount;
}

export async function applyRedactions() {
  const ok = await confirmDialog('Apply redactions?',
    'The marked content (text, image pixels and vector graphics) will be permanently removed from the file, not just covered. You can still undo in this session.',
    'Redact permanently', true);
  if (!ok) return;
  const areas = state.redactMarks.slice();
  const res = await runOp('redact', { areas }, { busyText: 'Redacting…', success: 'Redactions applied' });
  if (res) {
    state.redactMarks = [];
    updateFloatbar();
    refreshOverlays();
  }
}

export function startSignatureField(settings) {
  state.pendingSigField = settings;
  setTool('sigfield');
  state.pendingSigField = settings; // setTool clears it when leaving; re-set
  toast('Now drag a box on the page for the signature.');
}

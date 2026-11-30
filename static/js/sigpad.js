// Fill & Sign signature creator: draw, type (handwriting fonts) or upload.
// Produces a trimmed transparent PNG data URL, remembered in localStorage.
import { h, modal, pickFiles, readAsDataURL, segmented, toast } from './ui.js';

const KEY = 'pdfeditor.signature';
const FONTS = ['Segoe Script', 'Ink Free', 'Lucida Handwriting', 'Brush Script MT', 'Gabriola', 'cursive'];

export const getSignature = () => localStorage.getItem(KEY);
export const clearSignature = () => localStorage.removeItem(KEY);

function trim(canvas, pad = 8) {
  const ctx = canvas.getContext('2d');
  const { width, height } = canvas;
  const data = ctx.getImageData(0, 0, width, height).data;
  let x0 = width, y0 = height, x1 = -1, y1 = -1;
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      if (data[(y * width + x) * 4 + 3] > 10) {
        if (x < x0) x0 = x;
        if (x > x1) x1 = x;
        if (y < y0) y0 = y;
        if (y > y1) y1 = y;
      }
    }
  }
  if (x1 < 0) return null;
  x0 = Math.max(0, x0 - pad); y0 = Math.max(0, y0 - pad);
  x1 = Math.min(width - 1, x1 + pad); y1 = Math.min(height - 1, y1 + pad);
  const out = document.createElement('canvas');
  out.width = x1 - x0 + 1;
  out.height = y1 - y0 + 1;
  out.getContext('2d').drawImage(canvas, x0, y0, out.width, out.height, 0, 0, out.width, out.height);
  return out.toDataURL('image/png');
}

function drawPane(stateRef) {
  const canvas = h('canvas');
  const pad = h('div', { class: 'sigpad' }, canvas, h('div', { class: 'baseline' }), h('div', { class: 'hint' }, 'Sign above the line'));
  let ctx; let drawing = false; let last = null; let dirty = false;
  const color = { v: '#14213d' };
  const fit = () => {
    const r = pad.getBoundingClientRect();
    const s = window.devicePixelRatio || 1;
    canvas.width = Math.max(10, r.width * s * 2);
    canvas.height = Math.max(10, r.height * s * 2);
    ctx = canvas.getContext('2d');
    ctx.scale(s * 2, s * 2);
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
  };
  const pos = (e) => { const r = canvas.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top, p: e.pressure || 0.5 }; };
  canvas.addEventListener('pointerdown', (e) => {
    if (!ctx) fit();
    drawing = true; last = pos(e); canvas.setPointerCapture(e.pointerId);
  });
  canvas.addEventListener('pointermove', (e) => {
    if (!drawing) return;
    const p = pos(e);
    ctx.strokeStyle = color.v;
    ctx.lineWidth = 1.6 + p.p * 2.2;
    ctx.beginPath();
    ctx.moveTo(last.x, last.y);
    ctx.quadraticCurveTo(last.x, last.y, (last.x + p.x) / 2, (last.y + p.y) / 2);
    ctx.lineTo(p.x, p.y);
    ctx.stroke();
    last = p; dirty = true;
  });
  canvas.addEventListener('pointerup', () => { drawing = false; });
  const clear = () => { if (ctx) { ctx.save(); ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, canvas.width, canvas.height); ctx.restore(); } dirty = false; };
  const colors = h('div', { class: 'row', style: { marginTop: '8px', justifyContent: 'space-between' } },
    segmented([['#14213d', 'Black'], ['#1d3fbf', 'Blue']], color.v, (v) => { color.v = v; }),
    h('button', { class: 'btn', type: 'button', onclick: clear, style: { flex: 'none' } }, 'Clear'));
  stateRef.draw = { el: h('div', {}, pad, colors), get: () => (dirty ? trim(canvas) : null), init: fit };
}

function typePane(stateRef) {
  const input = h('input', { type: 'text', placeholder: 'Type your name', value: localStorage.getItem('pdfeditor.signer') || '' });
  const preview = h('div', { class: 'sig-typed' });
  let font = FONTS[0];
  const fonts = h('div', { class: 'sig-fonts' });
  const update = () => {
    preview.textContent = input.value || 'Your Name';
    preview.style.fontFamily = `"${font}", cursive`;
    fonts.querySelectorAll('button').forEach((b) => b.classList.toggle('on', b.dataset.f === font));
  };
  for (const f of FONTS.slice(0, 5)) {
    fonts.append(h('button', { type: 'button', 'data-f': f, style: { fontFamily: `"${f}", cursive` }, onclick: () => { font = f; update(); } }, 'Signature'));
  }
  input.addEventListener('input', update);
  update();
  const get = () => {
    const text = input.value.trim();
    if (!text) return null;
    localStorage.setItem('pdfeditor.signer', text);
    const c = document.createElement('canvas');
    c.width = 1400; c.height = 360;
    const ctx = c.getContext('2d');
    ctx.fillStyle = '#14213d';
    ctx.textBaseline = 'middle';
    let size = 170;
    ctx.font = `${size}px "${font}", cursive`;
    while (ctx.measureText(text).width > c.width - 80 && size > 40) { size -= 6; ctx.font = `${size}px "${font}", cursive`; }
    ctx.fillText(text, 40, c.height / 2);
    return trim(c);
  };
  stateRef.type = { el: h('div', {}, h('div', { class: 'field' }, input), preview, fonts), get };
}

function uploadPane(stateRef) {
  const img = h('img', { alt: '' });
  const box = h('div', { class: 'preview-sig' }, h('span', { class: 'muted' }, 'No image selected'));
  let data = null;
  const choose = async () => {
    const [file] = await pickFiles('image/*');
    if (!file) return;
    data = await readAsDataURL(file);
    img.src = data;
    box.replaceChildren(img);
  };
  stateRef.upload = {
    el: h('div', {}, box, h('button', { class: 'btn', type: 'button', onclick: choose }, 'Choose image…'),
      h('p', { class: 'muted', style: { fontSize: '12px' } }, 'Tip: a PNG with a transparent background looks best.')),
    get: () => data,
  };
}

export async function createSignature() {
  const panes = {};
  drawPane(panes); typePane(panes); uploadPane(panes);
  let mode = 'draw';
  const holder = h('div', { style: { marginTop: '12px' } }, panes.draw.el);
  const body = h('div', {},
    segmented([['draw', 'Draw'], ['type', 'Type'], ['upload', 'Upload']], mode, (v) => {
      mode = v;
      holder.replaceChildren(panes[v].el);
      if (v === 'draw') requestAnimationFrame(panes.draw.init);
    }), holder,
    h('p', { class: 'muted', style: { fontSize: '12px', marginBottom: 0 } },
      'This creates a visual signature (an image on the page). For a tamper-evident signature use Digital signature.'));
  const result = await modal({
    title: 'Create your signature', body,
    onOpen: () => requestAnimationFrame(panes.draw.init),
    buttons: [
      { label: 'Cancel', value: null },
      {
        label: 'Use signature', kind: 'primary', onClick: () => {
          const d = panes[mode].get();
          if (!d) { toast('Draw, type or upload a signature first.', 'error'); return false; }
          return d;
        },
      },
    ],
  });
  if (result) localStorage.setItem(KEY, result);
  return result;
}

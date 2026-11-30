// Small UI toolkit: element builder, toasts, modals, busy overlay, file helpers.

export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
    else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === 'html') el.innerHTML = v;
    else if (v === true) el.setAttribute(k, '');
    else el.setAttribute(k, v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

export const icon = (name, cls = '') => {
  const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  if (cls) s.setAttribute('class', cls);
  const u = document.createElementNS('http://www.w3.org/2000/svg', 'use');
  u.setAttribute('href', `#i-${name}`);
  s.append(u);
  return s;
};

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

export function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

export function toast(message, kind = '', ms = 3800) {
  const el = h('div', { class: `toast ${kind}` }, message);
  document.getElementById('toasts').append(el);
  setTimeout(() => el.remove(), ms);
}

let busyDepth = 0;
export function busy(text = 'Working…') {
  busyDepth++;
  document.getElementById('busy-text').textContent = text;
  document.getElementById('busy').hidden = false;
  let released = false;
  return () => {
    if (released) return;
    released = true;
    busyDepth = Math.max(0, busyDepth - 1);
    if (!busyDepth) document.getElementById('busy').hidden = true;
  };
}

/**
 * modal({title, body: Node|string, buttons: [{label, value, kind, close=true, onClick}], wide})
 * Resolves with the clicked button's value (or onClick's return), or null when dismissed.
 */
export function modal({ title, body, buttons = [{ label: 'OK', value: true, kind: 'primary' }], wide = false, onOpen }) {
  return new Promise((resolve) => {
    const root = document.getElementById('modal-root');
    const content = typeof body === 'string' ? h('div', { html: body }) : body;
    const foot = h('div', { class: 'modal-foot' });
    const close = (value) => {
      backdrop.remove();
      document.removeEventListener('keydown', onKey, true);
      resolve(value);
    };
    for (const b of buttons) {
      foot.append(h('button', {
        class: `btn ${b.kind || ''}`,
        onclick: async () => {
          if (b.onClick) {
            const r = await b.onClick(content);
            if (r === false) return; // keep open (validation failed)
            close(r === undefined ? b.value : r);
          } else close(b.value);
        },
      }, b.label));
    }
    const dlg = h('div', { class: `modal ${wide ? 'wide' : ''}`, role: 'dialog', 'aria-modal': 'true' },
      h('div', { class: 'modal-head' }, h('h3', {}, title),
        h('button', { class: 'icon-btn', title: 'Close', onclick: () => close(null) }, icon('x'))),
      h('div', { class: 'modal-body' }, content), foot);
    const backdrop = h('div', { class: 'modal-backdrop', onmousedown: (e) => { if (e.target === backdrop) close(null); } }, dlg);
    const onKey = (e) => {
      if (e.key === 'Escape') { e.stopPropagation(); close(null); }
      if (e.key === 'Enter' && e.target.tagName !== 'TEXTAREA') {
        const primary = foot.querySelector('.btn.primary');
        if (primary) { e.preventDefault(); primary.click(); }
      }
    };
    document.addEventListener('keydown', onKey, true);
    root.append(backdrop);
    const first = dlg.querySelector('input, select, textarea');
    if (first) setTimeout(() => first.focus(), 30);
    if (onOpen) onOpen(content, close);
  });
}

export function confirmDialog(title, message, okLabel = 'Continue', danger = false) {
  return modal({
    title,
    body: h('p', { style: { margin: '4px 0 8px' } }, message),
    buttons: [{ label: 'Cancel', value: false }, { label: okLabel, value: true, kind: danger ? 'danger solid' : 'primary' }],
  });
}

export async function promptDialog(title, label, { value = '', type = 'text', placeholder = '', okLabel = 'OK', multiline = false } = {}) {
  const input = multiline
    ? h('textarea', { rows: 4, placeholder })
    : h('input', { type, placeholder, value });
  if (multiline) input.value = value;
  const body = h('div', { class: 'field' }, h('label', {}, label), input);
  return modal({
    title, body,
    buttons: [{ label: 'Cancel', value: null }, { label: okLabel, kind: 'primary', onClick: () => input.value }],
  });
}

export function saveBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const a = h('a', { href: url, download: filename });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}

export function readAsDataURL(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(r.result);
    r.onerror = () => reject(r.error);
    r.readAsDataURL(file);
  });
}

export function pickFiles(accept = '', multiple = false) {
  return new Promise((resolve) => {
    const input = h('input', { type: 'file', accept, multiple, style: { display: 'none' } });
    input.addEventListener('change', () => { resolve([...input.files]); input.remove(); });
    input.addEventListener('cancel', () => { resolve([]); input.remove(); });
    document.body.append(input);
    input.click();
  });
}

export function fmtBytes(n) {
  if (!n && n !== 0) return '';
  const u = ['B', 'KB', 'MB', 'GB'];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return `${n.toFixed(i ? 1 : 0)} ${u[i]}`;
}

export function field(label, control, hint) {
  return h('div', { class: 'field' }, h('label', {}, label), control, hint ? h('div', { class: 'hint' }, hint) : null);
}

export function segmented(options, value, onChange) {
  const wrap = h('div', { class: 'seg' });
  for (const [val, label] of options) {
    const b = h('button', { type: 'button', class: val === value ? 'on' : '' }, label);
    b.addEventListener('click', () => {
      wrap.querySelectorAll('button').forEach((x) => x.classList.remove('on'));
      b.classList.add('on');
      onChange(val);
    });
    wrap.append(b);
  }
  return wrap;
}

export function rangeInput(min, max, step, value, fmt = (v) => v) {
  const input = h('input', { type: 'range', min, max, step, value });
  const out = h('output', {}, fmt(value));
  input.addEventListener('input', () => { out.textContent = fmt(input.value); });
  const row = h('div', { class: 'range-row' }, input, out);
  row.input = input;
  return row;
}

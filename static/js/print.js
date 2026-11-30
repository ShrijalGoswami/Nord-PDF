// Printing.
// Preferred: hand a real PDF (the chosen pages) to the browser/WebView2 PDF engine and call
// print() on it -> vector-quality output and the full system print dialog (printer, copies,
// duplex, paper). Fallback when no PDF viewer is available: print page images at each page's
// true paper size.
import { docUrl } from './api.js';
import { pageSel, state } from './state.js';
import { busy, field, h, modal, segmented, toast } from './ui.js';

let frame = null;

function printFrame() {
  if (frame) frame.remove(); // a fresh frame per job: no stale document can be printed
  frame = h('iframe', {
    title: 'print', 'aria-hidden': 'true',
    style: { position: 'fixed', right: '0', bottom: '0', width: '2px', height: '2px', border: '0', opacity: '0', pointerEvents: 'none' },
  });
  document.body.append(frame);
  return frame;
}

function viaPdfEngine(url) {
  return new Promise((resolve, reject) => {
    const f = printFrame();
    const timer = setTimeout(() => reject(new Error('The print preview did not load.')), 30000);
    f.addEventListener('load', () => {
      clearTimeout(timer);
      setTimeout(() => { // give the PDF viewer a moment to initialise
        try {
          f.contentWindow.focus();
          f.contentWindow.print();
          resolve();
        } catch (e) { reject(e); }
      }, 700);
    }, { once: true });
    f.src = url;
  });
}

function viaImages(pages) {
  return new Promise((resolve, reject) => {
    const { id, version } = state.doc;
    const css = pages.map((p) => {
      const { width: w, height: hh } = state.doc.pages[p];
      return `@page p${p} { size: ${w / 72}in ${hh / 72}in; margin: 0 } .pg${p} { page: p${p}; width: ${w / 72}in; height: ${hh / 72}in }`;
    }).join('\n');
    const body = pages.map((p) => `<div class="pg pg${p}"><img src="${location.origin}${docUrl(id, `/pages/${p}/image?scale=2.5&fmt=jpg&v=${version}`)}"></div>`).join('');
    const f = printFrame();
    f.srcdoc = `<!doctype html><html><head><style>html,body{margin:0}.pg{break-after:page;overflow:hidden}.pg img{width:100%;height:100%;display:block}${css}</style></head><body>${body}</body></html>`;
    f.addEventListener('load', async () => {
      try {
        const imgs = [...f.contentDocument.images];
        await Promise.all(imgs.map((i) => (i.complete ? null : new Promise((r) => { i.onload = r; i.onerror = r; }))));
        f.contentWindow.focus();
        f.contentWindow.print();
        resolve();
      } catch (e) { reject(e); }
    }, { once: true });
  });
}

export async function printPages(pages, annots = true) {
  const done = busy('Preparing to print…');
  const spec = pages.map((p) => p + 1).join(',');
  const url = docUrl(state.doc.id, `/print?pages=${encodeURIComponent(spec)}&annots=${annots ? 1 : 0}&v=${state.doc.version}`);
  try {
    if (navigator.pdfViewerEnabled !== false) {
      try {
        await viaPdfEngine(url);
        return;
      } catch (e) {
        console.warn('PDF-engine printing failed, using page images instead', e);
      }
    }
    await viaImages(pages);
  } catch (e) {
    toast(`Printing failed: ${e.message}`, 'error', 7000);
  } finally {
    done();
  }
}

export function parseRange(text, n) {
  const out = new Set();
  for (const part of text.replace(/\s+/g, '').split(',')) {
    if (!part) continue;
    const m = /^(\d*)-(\d*)$/.exec(part);
    if (m) {
      const a = m[1] ? Number(m[1]) : 1;
      const b = m[2] ? Number(m[2]) : n;
      for (let i = a; i <= b; i++) if (i >= 1 && i <= n) out.add(i - 1);
    } else if (/^\d+$/.test(part) && Number(part) >= 1 && Number(part) <= n) {
      out.add(Number(part) - 1);
    } else {
      return null;
    }
  }
  return [...out].sort((a, b) => a - b);
}

/** Acrobat-style print dialog: which pages, with or without comments -> system dialog. */
export async function printDialog(preset = null) {
  if (!state.doc) return;
  const n = state.doc.page_count;
  const sel = pageSel();
  let which = preset || (sel.length > 1 ? 'selected' : 'all');
  let annots = true;
  const range = h('input', { type: 'text', placeholder: `e.g. 1-3, 5 (of ${n})` });
  const rangeField = field('Pages to print', range);
  rangeField.hidden = which !== 'range';
  const options = [['all', `All (${n})`], ['current', `Current (${state.current + 1})`]];
  if (sel.length > 1) options.push(['selected', `Selected (${sel.length})`]);
  options.push(['range', 'Custom']);
  const body = h('div', {},
    h('div', { class: 'field' }, h('span', { class: 'lbl' }, 'Pages'),
      segmented(options, which, (v) => { which = v; rangeField.hidden = v !== 'range'; if (v === 'range') range.focus(); })),
    rangeField,
    h('div', { class: 'field' }, h('span', { class: 'lbl' }, 'Comments & markup'),
      segmented([['yes', 'Print them'], ['no', 'Document only']], 'yes', (v) => { annots = v === 'yes'; })),
    h('p', { class: 'muted', style: { fontSize: '12.5px', margin: '4px 0 0' } },
      'Next, the system print dialog opens: choose the printer, copies, colour and double-sided printing there, or "Save as PDF".'));
  const go = await modal({
    title: 'Print', body,
    buttons: [{ label: 'Cancel', value: null }, {
      label: 'Print…', kind: 'primary', onClick: () => {
        if (which === 'range') {
          const pages = parseRange(range.value, n);
          if (!pages || !pages.length) { toast('Enter pages like 1-3, 5', 'error'); return false; }
          return pages;
        }
        if (which === 'current') return [state.current];
        if (which === 'selected') return sel;
        return [...Array(n).keys()];
      },
    }],
  });
  if (go) printPages(go, annots);
}

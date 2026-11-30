// Right-hand tool panels.
import { api, docUrl } from './api.js';
import { imagesToPdfDialog } from './imagestopdf.js';
import { parseRange, printDialog } from './print.js';
import { clearSignature, createSignature, getSignature } from './sigpad.js';
import { downloadUrl, emit, exportFile, on, pageSel, runOp, setDoc, state } from './state.js';
import { applyRedactions, loadAnnotations, setTool, startSignatureField } from './tools.js';
import {
  $, busy, confirmDialog, esc, field, fmtBytes, h, icon, modal, pickFiles, rangeInput,
  readAsDataURL, segmented, toast,
} from './ui.js';
import { scrollToPage } from './viewer.js';

const head = $('#panel-head');
const body = $('#panel-body');
let current = 'tools';

const PANELS = {
  organize: { title: 'Organize pages', icon: 'pages', desc: 'Rotate, reorder, insert, extract, split', render: organizePanel, on: ['selection', 'doc'] },
  watermark: { title: 'Watermark', icon: 'water', desc: 'Add or remove text/image watermarks', render: watermarkPanel },
  headerfooter: { title: 'Header & footer', icon: 'header', desc: 'Page numbers, dates, Bates numbering', render: headerFooterPanel },
  ocr: { title: 'Recognize text (OCR)', icon: 'scan', desc: 'Make scanned pages searchable', render: ocrPanel },
  convert: { title: 'Export & convert', icon: 'convert', desc: 'Word, Excel, images, text, HTML', render: convertPanel },
  images: { title: 'Extract images', icon: 'image', desc: 'Save embedded pictures at full quality', render: imagesPanel, on: ['doc'] },
  fillsign: { title: 'Fill & Sign', icon: 'sign', desc: 'Draw, type or upload a signature', render: fillSignPanel },
  digital: { title: 'Digital signature', icon: 'shield', desc: 'Certificate signing & validation', render: digitalPanel, on: ['signed'] },
  protect: { title: 'Protect', icon: 'lock', desc: 'Password & permissions (AES-256)', render: protectPanel },
  redact: { title: 'Redact', icon: 'redact', desc: 'Permanently remove sensitive content', render: redactPanel },
  optimize: { title: 'Reduce file size', icon: 'gauge', desc: 'Compress images, subset fonts', render: optimizePanel },
  forms: { title: 'Forms', icon: 'form', desc: 'Fill form fields, flatten', render: formsPanel },
  comments: { title: 'Comments', icon: 'comments', desc: 'Review, jump to, delete', render: commentsPanel, on: ['annotations'] },
  properties: { title: 'Properties', icon: 'info', desc: 'Title, author, document info', render: propertiesPanel, on: ['doc'] },
  history: { title: 'History', icon: 'history', desc: 'Every edit is a version', render: historyPanel, on: ['doc'] },
};

export function openPanel(name = 'tools', fromEvent = false) {
  if (name === 'comments' && !fromEvent) loadAnnotations();
  current = name;
  head.replaceChildren();
  body.replaceChildren();
  if (name === 'tools' || !PANELS[name]) {
    current = 'tools';
    head.append(h('h2', {}, 'All tools'));
    const grid = h('div', { class: 'tool-grid' });
    for (const [key, p] of Object.entries(PANELS)) {
      grid.append(h('button', { class: 'tool-tile', onclick: () => openPanel(key) }, icon(p.icon), h('b', {}, p.title), h('span', {}, p.desc)));
    }
    body.append(grid);
    return;
  }
  const p = PANELS[name];
  head.append(h('button', { class: 'icon-btn', title: 'All tools', onclick: () => openPanel('tools') }, icon('left')), h('h2', {}, p.title));
  p.render(body);
}

for (const evt of ['doc', 'selection', 'annotations', 'signed']) {
  on(evt, () => {
    const p = PANELS[current];
    if (p?.on?.includes(evt)) openPanel(current, true);
  });
}
on('doc', () => { if (current === 'comments' && state.tool !== 'select') loadAnnotations(); });

const pagesInput = (placeholder = 'All pages (e.g. 1-3, 5)') => h('input', { type: 'text', placeholder });
const callout = (html, kind = '') => h('div', { class: `callout ${kind}`, html });
const title = (t) => h('div', { class: 'section-title' }, t);

// =========================================================================== Organize
const orgPrefs = { mode: 'every', every: 1, ranges: '', range: '' };

export async function pageAction(action) {
  const sel = pageSel();
  const one = sel[0];
  const label = sel.length > 1 ? `${sel.length} pages` : `page ${one + 1}`;
  switch (action) {
    case 'rotl': return runOp('rotate', { pages: sel, angle: -90 }, { busyText: 'Rotating…' });
    case 'rotr': return runOp('rotate', { pages: sel, angle: 90 }, { busyText: 'Rotating…' });
    case 'dup': return runOp('duplicate_page', { page: one }, { busyText: 'Duplicating…' });
    case 'blank': return runOp('insert_blank', { at: sel[sel.length - 1] + 1 }, { busyText: 'Inserting…', success: 'Blank page inserted' });
    case 'extract': return exportFile({ format: 'extract', pages: sel });
    case 'delete': {
      if (sel.length >= state.doc.page_count) return toast('You cannot delete every page.', 'error');
      if (!(await confirmDialog('Delete pages', `Delete ${label}?`, 'Delete', true))) return;
      state.selected = new Set([Math.max(0, one - 1)]);
      return runOp('delete_pages', { pages: sel }, { busyText: 'Deleting…', success: `Deleted ${label}` });
    }
    default:
  }
}

function organizePanel(root) {
  const sel = pageSel();
  root.append(
    callout(`Selected: <b>${sel.length > 6 ? sel.length + ' pages' : sel.map((p) => p + 1).join(', ')}</b>. Click thumbnails to select (Ctrl/Shift for several). Drag a thumbnail to move it.`),
    h('div', { class: 'tool-grid' },
      tile('rotate-l', 'Rotate left', () => pageAction('rotl')),
      tile('rotate-r', 'Rotate right', () => pageAction('rotr')),
      tile('copy', 'Duplicate', () => pageAction('dup')),
      tile('page-plus', 'Insert blank', () => pageAction('blank')),
      tile('split', 'Extract selected', () => pageAction('extract')),
      tile('print', 'Print selected', () => printDialog(sel.length > 1 ? 'selected' : 'current')),
      tile('trash', 'Delete selected', () => pageAction('delete'))),
  );

  const pos = h('select', {}, h('option', { value: 'end' }, 'At the end'), h('option', { value: 'after' }, `After page ${state.current + 1}`), h('option', { value: 'start' }, 'At the beginning'));
  root.append(title('Insert pages from a PDF'), field('Position', pos),
    h('button', {
      class: 'btn block', onclick: async () => {
        const [file] = await pickFiles('.pdf,application/pdf');
        if (!file) return;
        const at = pos.value === 'end' ? null : pos.value === 'start' ? 0 : state.current + 1;
        runOp('insert_pdf', { file: await readAsDataURL(file), at }, { busyText: 'Inserting pages…', success: (r) => `Inserted ${r.inserted} page(s)` });
      },
    }, icon('upload'), 'Choose PDF…'),
    h('div', { style: { height: '8px' } }),
    h('button', { class: 'btn block', onclick: () => imagesToPdfDialog(null, 'insert') }, icon('image'), 'Insert images as pages…'));

  // The panel is redrawn after every change and selection: typed values live in orgPrefs so they survive.
  const P = orgPrefs;
  const every = h('input', { type: 'number', min: 1, value: P.every });
  every.addEventListener('input', () => { P.every = every.value; });
  const ranges = h('input', { type: 'text', placeholder: '1-3; 4-6; 7-', value: P.ranges });
  ranges.addEventListener('input', () => { P.ranges = ranges.value; });
  const splitField = (v) => (v === 'every' ? field('Pages per file', every) : field('Ranges (separated by ;)', ranges));
  const holder = h('div', {}, splitField(P.mode));
  root.append(title('Split document'),
    segmented([['every', 'Every N pages'], ['ranges', 'Custom ranges']], P.mode, (v) => {
      P.mode = v;
      holder.replaceChildren(splitField(v));
    }), h('div', { style: { height: '8px' } }), holder,
    h('button', {
      class: 'btn block', onclick: () => {
        if (P.mode === 'ranges' && !ranges.value.trim()) { toast('Enter the ranges first, e.g. 1-3; 4-6; 7-', 'error'); ranges.focus(); return; }
        exportFile(P.mode === 'every' ? { format: 'split', every: Number(every.value) || 1 } : { format: 'split', ranges: ranges.value }, 'Splitting…');
      },
    }, icon('split'), 'Split & download ZIP'));

  const rng = pagesInput('e.g. 2, 5-7');
  rng.value = P.range;
  rng.addEventListener('input', () => { P.range = rng.value; });
  const range = () => {
    if (rng.value.trim()) return rng.value.trim();
    toast('Enter the pages first, e.g. 2, 5-7', 'error');
    rng.focus();
    return null;
  };
  root.append(title('Page range'), field('Pages', rng),
    h('div', { class: 'row' },
      h('button', { class: 'btn', onclick: () => { const r = range(); if (r) runOp('rotate', { pages: r, angle: 90 }); } }, 'Rotate'),
      h('button', { class: 'btn', onclick: () => { const r = range(); if (r) exportFile({ format: 'extract', pages: r }); } }, 'Extract'),
      h('button', {
        class: 'btn danger', onclick: async () => {
          const r = range();
          if (!r || !(await confirmDialog('Delete pages', `Delete pages ${r}?`, 'Delete', true))) return;
          P.range = ''; // those page numbers now point at other pages
          runOp('delete_pages', { pages: r });
        },
      }, 'Delete')),
    h('div', { style: { height: '8px' } }),
    h('button', { class: 'btn block', onclick: () => runOp('reorder', { order: state.doc.pages.map((_, i) => i).reverse() }, { success: 'Page order reversed' }) }, 'Reverse page order'));
}

function tile(ic, label, onclick) {
  return h('button', { class: 'tool-tile', onclick }, icon(ic), h('b', {}, label));
}

// =========================================================================== Watermark
function watermarkPanel(root) {
  const s = { kind: 'text', image: null };
  const text = h('textarea', { rows: 2 });
  text.value = 'CONFIDENTIAL';
  const family = h('select', {}, h('option', { value: 'sans' }, 'Helvetica'), h('option', { value: 'serif' }, 'Times'), h('option', { value: 'mono' }, 'Courier'));
  const size = h('input', { type: 'number', min: 6, max: 300, value: 64 });
  const color = h('input', { type: 'color', value: '#888888', style: { height: '36px', width: '100%' } });
  const bold = h('input', { type: 'checkbox', checked: true });
  const textPane = h('div', {}, field('Text', text), h('div', { class: 'row' }, field('Font', family), field('Size', size), field('Colour', color)),
    h('label', { class: 'check' }, bold, 'Bold'));
  const preview = h('div', { class: 'preview-sig' }, h('span', { class: 'muted' }, 'No image'));
  const scale = rangeInput(5, 100, 1, 50, (v) => `${v}%`);
  const imagePane = h('div', {}, preview,
    h('button', {
      class: 'btn', onclick: async () => {
        const [f] = await pickFiles('image/*');
        if (!f) return;
        s.image = await readAsDataURL(f);
        preview.replaceChildren(h('img', { src: s.image }));
      },
    }, 'Choose image…'), h('div', { style: { height: '10px' } }), field('Width (% of page)', scale));
  const holder = h('div', {}, textPane);
  const opacity = rangeInput(5, 100, 1, 30, (v) => `${v}%`);
  const rotation = rangeInput(-90, 90, 1, 45, (v) => `${v}°`);
  const position = h('select', {}, h('option', { value: 'center' }, 'Centre'), h('option', { value: 'top' }, 'Top'), h('option', { value: 'bottom' }, 'Bottom'), h('option', { value: 'tile' }, 'Tiled across page'));
  let behind = false;
  const pages = pagesInput();
  root.append(
    segmented([['text', 'Text'], ['image', 'Image']], 'text', (v) => { s.kind = v; holder.replaceChildren(v === 'text' ? textPane : imagePane); }),
    h('div', { style: { height: '12px' } }), holder,
    field('Opacity', opacity), field('Rotation', rotation), field('Position', position),
    h('div', { class: 'field' }, h('span', { class: 'lbl' }, 'Layer'), segmented([['front', 'In front of content'], ['behind', 'Behind content']], 'front', (v) => { behind = v === 'behind'; })),
    field('Pages', pages),
    h('button', {
      class: 'btn primary block', onclick: () => {
        if (s.kind === 'image' && !s.image) return toast('Choose an image first.', 'error');
        if (s.kind === 'text' && !text.value.trim()) return toast('Enter watermark text.', 'error');
        runOp('watermark', {
          text: s.kind === 'text' ? text.value : '', image: s.kind === 'image' ? s.image : null,
          family: family.value, bold: bold.checked, font_size: Number(size.value), color: color.value,
          opacity: Number(opacity.input.value) / 100, rotation: Number(rotation.input.value), position: position.value,
          behind, image_scale: Number(scale.input.value) / 100, pages: pages.value || null,
        }, { busyText: 'Adding watermark…', success: (r) => `Watermark added to ${r.pages} page(s)` });
      },
    }, icon('water'), 'Add watermark'),
    title('Remove'),
    h('button', { class: 'btn block', onclick: () => runOp('remove_watermark', {}, { busyText: 'Removing watermarks…', success: (r) => `Removed ${r.removed} watermark(s)` }) }, icon('eraser'), 'Remove watermarks'),
    h('div', { style: { height: '12px' } }),
    callout('How it works: the watermark is a <b>Form XObject</b> drawn with an <b>ExtGState</b> for opacity and wrapped in <code>/Artifact &lt;&lt;/Subtype /Watermark&gt;&gt; BDC … EMC</code> marked content. Removal finds those marks in the content streams, so it also works on standard watermarks made by other tools.'),
  );
}

// =========================================================================== Header & footer
const HF_TOKENS = [['{page}', 'Page number'], ['{pages}', 'Total pages'], ['{date}', "Today's date"], ['{time}', 'Current time'],
  ['{file}', 'File name'], ['{title}', 'Document title'], ['{bates}', 'Bates number']];
const hfPrefs = {
  texts: { footer_center: 'Page {page} of {pages}' }, family: 'sans', size: 10, color: '#000000', bold: false,
  top: 13, bottom: 11, side: 19, pages: '', start: '', prefix: '', bstart: 1, digits: 6, suffix: '',
};

function headerFooterPanel(root) {
  const P = hfPrefs;
  const inputs = {};
  let lastFocused = null;
  const preview = h('div', { class: 'hf-preview' });
  const mm = (v) => (Number(v) || 0) * 72 / 25.4;

  const resolve = (t) => {
    // same numbering as the engine: the real page number "of" all pages, or a restart from "First number"
    const n = state.doc.page_count;
    const sel = (P.pages.trim() && parseRange(P.pages, n)) || [...Array(n).keys()];
    const start = P.start === '' ? 1 : Number(P.start) || 1;
    const now = new Date();
    const pad = (v) => String(v).padStart(2, '0');
    const values = {
      '{page}': String(P.start === '' ? (sel[0] ?? 0) + 1 : start), '{pages}': String(P.start === '' ? n : start + sel.length - 1),
      '{date}': `${pad(now.getDate())}/${pad(now.getMonth() + 1)}/${now.getFullYear()}`,
      '{time}': `${pad(now.getHours())}:${pad(now.getMinutes())}`, '{file}': state.doc.filename,
      '{title}': (state.doc.metadata || {}).title || '',
      '{bates}': `${P.prefix}${String(Number(P.bstart) || 1).padStart(Number(P.digits) || 6, '0')}${P.suffix}`,
    };
    return Object.entries(values).reduce((s, [k, v]) => s.split(k).join(v), t);
  };
  const updatePreview = () => {
    const row = (where) => ['left', 'center', 'right'].map((a) => P.texts[`${where}_${a}`]).map((t) => (t ? resolve(t) : '—')).join('  |  ');
    preview.replaceChildren(h('div', {}, h('b', {}, 'First page · header: '), row('header')), h('div', {}, h('b', {}, 'First page · footer: '), row('footer')));
  };
  const box = (key, placeholder) => {
    const i = h('input', { type: 'text', value: P.texts[key] || '', placeholder, 'aria-label': key.replace('_', ' ') });
    i.addEventListener('focus', () => { lastFocused = i; });
    i.addEventListener('input', () => { P.texts[key] = i.value; updatePreview(); });
    inputs[key] = i;
    return i;
  };
  const row = (where) => h('div', {},
    h('div', { class: 'hf-row-label' }, where === 'header' ? 'Header' : 'Footer'),
    h('div', { class: 'hf-grid' }, box(`${where}_left`, 'Left'), box(`${where}_center`, 'Centre'), box(`${where}_right`, 'Right')));
  const setTexts = (texts) => {
    for (const k of Object.keys(inputs)) { P.texts[k] = texts[k] || ''; inputs[k].value = P.texts[k]; }
    updatePreview();
  };
  const insertToken = (tok) => {
    const i = lastFocused || inputs.footer_center;
    const s = i.selectionStart ?? i.value.length;
    i.value = i.value.slice(0, s) + tok + i.value.slice(i.selectionEnd ?? s);
    i.dispatchEvent(new Event('input'));
    i.focus();
    i.setSelectionRange(s + tok.length, s + tok.length);
  };
  const num = (key, attrs = {}) => {
    const i = h('input', { type: 'number', value: P[key], ...attrs });
    i.addEventListener('input', () => { P[key] = i.value; updatePreview(); });
    return i;
  };
  const txt = (key, placeholder) => {
    const i = h('input', { type: 'text', value: P[key], placeholder });
    i.addEventListener('input', () => { P[key] = i.value; updatePreview(); });
    return i;
  };
  const family = h('select', {}, h('option', { value: 'sans' }, 'Helvetica'), h('option', { value: 'serif' }, 'Times'), h('option', { value: 'mono' }, 'Courier'));
  family.value = P.family;
  family.addEventListener('change', () => { P.family = family.value; });
  const color = h('input', { type: 'color', value: P.color, style: { height: '36px', width: '100%' } });
  color.addEventListener('input', () => { P.color = color.value; });
  const bold = h('input', { type: 'checkbox', checked: P.bold });
  bold.addEventListener('change', () => { P.bold = bold.checked; });

  root.append(
    h('div', { class: 'preset-row' },
      h('button', { class: 'btn', onclick: () => setTexts({ footer_center: '{page}' }) }, '1, 2, 3'),
      h('button', { class: 'btn', onclick: () => setTexts({ footer_center: 'Page {page} of {pages}' }) }, 'Page 1 of N'),
      h('button', { class: 'btn', onclick: () => setTexts({ footer_right: '{bates}' }) }, 'Bates number'),
      h('button', { class: 'btn', onclick: () => setTexts({ header_left: '{file}', header_right: '{date}', footer_center: 'Page {page} of {pages}' }) }, 'File · date · page'),
      h('button', { class: 'btn', onclick: () => setTexts({}) }, 'Clear')),
    row('header'), row('footer'),
    h('div', { class: 'chips' }, ...HF_TOKENS.map(([tok, label]) => h('button', { class: 'chip', title: `Insert: ${label}`, onclick: () => insertToken(tok) }, tok))),
    preview,
    h('div', { class: 'row' }, field('Font', family), field('Size', num('size', { min: 5, max: 48, step: 0.5 })), field('Colour', color)),
    h('label', { class: 'check' }, bold, 'Bold'),
    h('div', { class: 'row' }, field('Top (mm)', num('top', { min: 0, step: 1 })), field('Bottom (mm)', num('bottom', { min: 0, step: 1 })), field('Sides (mm)', num('side', { min: 0, step: 1 }))),
    h('div', { class: 'row' }, field('Pages', txt('pages', 'All')), field('First number', txt('start', 'Page number'))),
    title('Bates numbering'),
    h('div', { class: 'row' }, field('Prefix', txt('prefix', 'e.g. ACME')), field('Start', num('bstart', { min: 0 })),
      field('Digits', num('digits', { min: 1, max: 12 })), field('Suffix', txt('suffix', ''))),
    h('button', {
      class: 'btn primary block', onclick: () => {
        if (!Object.values(P.texts).some((t) => t && t.trim())) return toast('Type something into a header or footer box.', 'error');
        runOp('header_footer', {
          texts: P.texts, family: P.family, bold: P.bold, size: Number(P.size) || 10, color: P.color,
          margin_top: mm(P.top), margin_bottom: mm(P.bottom), margin_side: mm(P.side), pages: P.pages || null,
          start_number: P.start === '' ? null : Number(P.start), bates_prefix: P.prefix, bates_start: P.bstart === '' || Number.isNaN(Number(P.bstart)) ? 1 : Number(P.bstart),
          bates_digits: Number(P.digits) || 6, bates_suffix: P.suffix,
        }, {
          busyText: 'Adding header & footer…',
          success: (r) => (r.bates_range ? `Bates ${r.bates_range[0]} – ${r.bates_range[1]} added` : `Added to ${r.pages} page(s)`),
        });
      },
    }, icon('header'), 'Apply to pages'),
    h('div', { style: { height: '8px' } }),
    h('button', { class: 'btn block', onclick: () => runOp('remove_header_footer', {}, { busyText: 'Removing…', success: (r) => `Removed ${r.removed} header/footer item(s)` }) }, icon('eraser'), 'Remove headers & footers'),
    h('div', { style: { height: '12px' } }),
    callout('Written as <code>/Artifact &lt;&lt;/Subtype /Header&gt;&gt;</code> / <code>/Footer</code> marked content, like Acrobat, so they are skipped by screen readers and can be removed later without touching the page. <b>Bates numbers</b> give every page a unique sequential ID, as used for legal documents.'));
  updatePreview();
}

// =========================================================================== OCR
function ocrPanel(root) {
  const engines = state.caps?.ocr_engines || [];
  if (!engines.length) {
    root.append(callout('No OCR engine is available. Install <code>rapidocr-onnxruntime</code> (pip) or Tesseract.', 'warn'));
    return;
  }
  const engine = h('select', {}, ...engines.map((e) => h('option', { value: e.id }, e.label)));
  const lang = h('select', {});
  const langField = field('Language', lang);
  const syncLang = () => {
    const e = engines.find((x) => x.id === engine.value);
    lang.replaceChildren(...(e?.languages || ['eng']).map((l) => h('option', { value: l }, l)));
    if (e?.id === 'tesseract' && e.languages.includes('eng')) lang.value = 'eng';
    langField.hidden = e?.id !== 'tesseract';
  };
  engine.addEventListener('change', syncLang);
  syncLang();
  const pages = pagesInput();
  const dpi = h('select', {}, h('option', { value: 200 }, '200 dpi (fast)'), h('option', { value: 300, selected: true }, '300 dpi (recommended)'), h('option', { value: 400 }, '400 dpi (small print)'));
  const force = h('input', { type: 'checkbox' });
  const result = h('div', {});
  root.append(
    callout('Scanned pages are just pictures. OCR recognises the words and adds an <b>invisible text layer</b> (text render mode 3) exactly over them, so the page looks the same but becomes searchable and selectable.'),
    field('Engine', engine), langField, field('Pages', pages), field('Resolution', dpi),
    h('label', { class: 'check' }, force, 'Also process pages that already contain text'),
    h('button', {
      class: 'btn primary block', onclick: async () => {
        const r = await runOp('ocr', { engine: engine.value, lang: lang.value, pages: pages.value || null, dpi: Number(dpi.value), force: force.checked },
          { busyText: 'Recognizing text… (this can take a while)' });
        if (!r) return;
        result.replaceChildren(r.note ? callout(esc(r.note), 'warn')
          : callout(`Recognized <b>${r.text_items}</b> text items on page(s) ${r.pages_ocrd.join(', ')} with <b>${esc(r.engine)}</b>.${r.pages_skipped_have_text.length ? ` Skipped (already had text): ${r.pages_skipped_have_text.join(', ')}.` : ''} Try the search box!`, 'ok'));
      },
    }, icon('scan'), 'Recognize text'),
    h('div', { style: { height: '12px' } }), result,
  );
}

// =========================================================================== Convert
function convertPanel(root) {
  const formats = [
    ['docx', 'Word document', '.docx · editable paragraphs & tables'],
    ['xlsx', 'Excel workbook', '.xlsx · detected tables'],
    ['png', 'PNG images', 'one image per page'],
    ['jpg', 'JPEG images', 'smaller photos'],
    ['txt', 'Plain text', '.txt'],
    ['html', 'Web page', '.html'],
    ['md', 'Markdown', '.md · for notes & LLMs'],
    ['pdf', 'PDF (current)', 'download as is'],
  ];
  let fmt = 'docx';
  const list = h('div', { class: 'list' });
  const draw = () => {
    list.replaceChildren(...formats.map(([k, t, sub]) => h('div', { class: `list-item clickable ${k === fmt ? 'current' : ''}`, onclick: () => { fmt = k; draw(); dpiField.hidden = !['png', 'jpg'].includes(fmt); } },
      h('div', { class: 'grow' }, h('div', { class: 'title' }, t), h('div', { class: 'sub' }, sub)))));
  };
  const pages = pagesInput();
  const dpi = h('select', {}, h('option', { value: 72 }, '72 dpi'), h('option', { value: 150, selected: true }, '150 dpi'), h('option', { value: 300 }, '300 dpi'));
  const dpiField = field('Image resolution', dpi);
  dpiField.hidden = true;
  draw();
  root.append(title('Export this PDF as'), list, h('div', { style: { height: '12px' } }), field('Pages', pages), dpiField,
    h('button', {
      class: 'btn primary block', onclick: () => exportFile(fmt === 'pdf' && pages.value.trim()
        ? { format: 'extract', pages: pages.value.trim() } // "PDF" + pages = just those pages
        : { format: fmt, pages: pages.value || null, dpi: Number(dpi.value) }, 'Converting…'),
    }, icon('download'), 'Export'),
    h('div', { style: { height: '12px' } }),
    callout('PDF → Word/Excel is <b>reconstruction</b>: a PDF stores positioned glyphs, so paragraphs, columns and tables are inferred from geometry. Complex layouts may need touch-ups.'),
    title('Pictures inside the PDF'),
    h('button', { class: 'btn block', onclick: () => openPanel('images') }, icon('image'), 'Extract images…'),
    title('Create a new PDF'),
    h('button', { class: 'btn block', onclick: () => imagesToPdfDialog() }, icon('image'), 'Images to PDF…'),
    h('div', { style: { height: '8px' } }),
    h('button', { class: 'btn block', onclick: () => createFromFiles() }, icon('convert'), 'Office / HTML / text files to PDF…'));
}

// =========================================================================== Extract images
const imgPrefs = { pages: '', min: 32, fmt: 'original' };

function imagesPanel(root) {
  const pages = pagesInput();
  pages.value = imgPrefs.pages;
  const min = h('select', {},
    h('option', { value: 0 }, 'All images'), h('option', { value: 32 }, 'Skip tiny icons (< 32 px)'),
    h('option', { value: 150 }, 'Only large images (≥ 150 px)'));
  min.value = String(imgPrefs.min);
  const fmt = h('select', {},
    h('option', { value: 'original' }, 'Original (JPEG stays JPEG, others PNG)'),
    h('option', { value: 'png' }, 'All as PNG (lossless)'), h('option', { value: 'jpg' }, 'All as JPEG (smaller)'));
  fmt.value = imgPrefs.fmt;
  const info = h('div', { class: 'img-found' });
  const grid = h('div', { class: 'img-grid in-panel' });
  const dl = h('button', { class: 'btn primary block' }, icon('download'), 'Download');
  let found = [];
  let selected = new Set();

  const updateButton = () => {
    const n = selected.size;
    dl.disabled = !n;
    dl.lastChild.textContent = n > 1 ? `Download ${n} images (ZIP)` : n === 1 ? 'Download image' : 'Select images to download';
  };
  const draw = () => {
    grid.replaceChildren();
    if (!found.length) {
      info.replaceChildren(callout('No embedded images found with these settings. (Scanned pages are a single image each; vector drawings are not images.)'));
      updateButton();
      return;
    }
    const total = found.reduce((s, i) => s + i.bytes, 0);
    info.replaceChildren(h('div', { class: 'row', style: { justifyContent: 'space-between', margin: '4px 0 8px' } },
      h('span', {}, h('b', {}, `${found.length} image${found.length > 1 ? 's' : ''}`), h('span', { class: 'muted' }, ` · ${fmtBytes(total)}`)),
      h('span', { style: { flex: 'none' } },
        h('button', { class: 'linkish', onclick: () => { selected = new Set(found.map((i) => i.id)); draw(); } }, 'All'), ' · ',
        h('button', { class: 'linkish', onclick: () => { selected.clear(); draw(); } }, 'None'))));
    for (const it of found) {
      const on = selected.has(it.id);
      const card = h('div', { class: `img-card pick ${on ? 'sel' : ''}`, title: `${it.width}×${it.height} px · ${it.encoding}${it.has_alpha ? ' + transparency' : ''} · ${it.colorspace}` },
        h('span', { class: 'img-check' }, on ? icon('check') : null),
        h('div', { class: 'img-thumb' }, h('img', { src: docUrl(state.doc.id, `/images/${it.id}?thumb=1&v=${state.doc.version}`), alt: '', loading: 'lazy', draggable: 'false' })),
        h('div', { class: 'img-meta' }, h('b', {}, `p.${it.pages.length > 3 ? it.pages.slice(0, 3).join(',') + '…' : it.pages.join(',')}`), h('span', {}, `${it.width}×${it.height}`)),
        h('div', { class: 'img-meta' }, h('span', {}, `${it.ext.toUpperCase()} · ${fmtBytes(it.bytes)}`)),
        h('div', { class: 'img-actions' },
          it.rect ? h('button', { type: 'button', title: 'Show on page', onclick: (e) => { e.stopPropagation(); scrollToPage(it.page, it.rect); } }, icon('search')) : null,
          h('button', { type: 'button', title: 'Save this image', onclick: (e) => { e.stopPropagation(); downloadUrl(docUrl(state.doc.id, `/images/${it.id}?fmt=${fmt.value}&download=1`)); } }, icon('download'))));
      card.addEventListener('click', () => { if (selected.has(it.id)) selected.delete(it.id); else selected.add(it.id); draw(); });
      grid.append(card);
    }
    updateButton();
  };
  const scan = async () => {
    imgPrefs.pages = pages.value.trim();
    imgPrefs.min = Number(min.value);
    info.replaceChildren(h('div', { class: 'muted' }, 'Looking for images…'));
    grid.replaceChildren();
    try {
      const q = new URLSearchParams({ pages: imgPrefs.pages, min_size: imgPrefs.min });
      ({ images: found } = await api.get(docUrl(state.doc.id, `/images?${q}`)));
      selected = new Set(found.map((i) => i.id));
      draw();
    } catch (e) { info.replaceChildren(callout(esc(e.message), 'bad')); }
  };
  min.addEventListener('change', scan);
  pages.addEventListener('change', scan);
  fmt.addEventListener('change', () => { imgPrefs.fmt = fmt.value; });
  dl.addEventListener('click', () => {
    const ids = found.filter((i) => selected.has(i.id)).map((i) => i.id);
    if (ids.length) exportFile({ format: 'images', ids, image_format: fmt.value }, 'Extracting images…');
  });
  root.append(
    callout('Saves the pictures stored <b>inside</b> the PDF at their original resolution. JPEG photos are copied byte-for-byte (no quality loss). To save whole pages as pictures use <b>Export &amp; convert → PNG/JPEG</b>.'),
    h('div', { class: 'row' }, field('Pages', pages), field('Size', min)), field('Save as', fmt),
    info, grid, h('div', { style: { height: '10px' } }), dl);
  scan();
}

export async function createFromFiles(files) {
  files = files || await pickFiles('.pdf,.png,.jpg,.jpeg,.tif,.tiff,.bmp,.gif,.webp,.docx,.doc,.xlsx,.xls,.pptx,.ppt,.rtf,.odt,.txt,.html,.htm', true);
  if (!files.length) return;
  const fd = new FormData();
  files.forEach((f) => fd.append('files', f));
  const done = busy(`Converting ${files.length} file(s)…`);
  try {
    const doc = await api.upload('/api/documents/create', fd);
    emit('open-doc', doc);
    toast('PDF created', 'ok');
  } catch (e) { toast(e.message, 'error', 7000); } finally { done(); }
}

// =========================================================================== Fill & Sign
function fillSignPanel(root) {
  const sig = getSignature();
  const prev = h('div', { class: 'preview-sig' }, sig ? h('img', { src: sig, alt: 'Your signature' }) : h('span', { class: 'muted' }, 'No signature yet'));
  root.append(
    callout('Fill &amp; Sign places a <b>picture</b> of your signature on the page, like signing on paper. It is not cryptographic. For tamper-evidence use <b>Digital signature</b>.'),
    prev,
    h('div', { class: 'row' },
      h('button', { class: 'btn', onclick: async () => { if (await createSignature()) openPanel('fillsign'); } }, sig ? 'Change…' : 'Create signature…'),
      sig ? h('button', { class: 'btn', onclick: () => { clearSignature(); openPanel('fillsign'); } }, 'Clear') : null),
    h('div', { style: { height: '10px' } }),
    h('button', { class: 'btn primary block', onclick: async () => { if (getSignature() || await createSignature()) { setTool('sign'); toast('Drag a box (or click) on the page to place your signature.'); } } }, icon('sign'), 'Place signature on page'),
    title('Fill in'),
    h('button', { class: 'btn block', onclick: () => { setTool('addtext'); toast('Click on the page where the text should go.'); } }, icon('text'), 'Add text'),
    h('div', { style: { height: '8px' } }),
    h('button', { class: 'btn block', onclick: () => openPanel('forms') }, icon('form'), 'Fill form fields'),
  );
}

// =========================================================================== Digital signature
async function digitalPanel(root) {
  const sigBox = h('div', {}, h('div', { class: 'muted' }, 'Checking signatures…'));
  root.append(title('Signatures in this document'), sigBox);
  api.get(docUrl(state.doc.id, '/signatures')).then(({ signatures }) => {
    if (!signatures.length) { sigBox.replaceChildren(h('div', { class: 'muted', style: { fontSize: '13px' } }, 'This document has no digital signatures.')); return; }
    sigBox.replaceChildren(h('div', { class: 'list' }, ...signatures.map(sigItem)));
  }).catch((e) => sigBox.replaceChildren(callout(esc(e.message), 'bad')));

  const { ids } = await api.get('/api/ids');
  const idSel = h('select', {}, ...ids.map((d) => h('option', { value: d.id }, `${d.name}${d.email ? ' <' + d.email + '>' : ''}`)));
  const pw = h('input', { type: 'password', placeholder: 'Digital ID password', autocomplete: 'current-password' });
  const reason = h('input', { type: 'text', list: 'reasons', placeholder: 'I approve this document' });
  const reasons = h('datalist', { id: 'reasons' }, ...['I am the author of this document', 'I approve this document', 'I have reviewed this document', 'I agree to the terms'].map((r) => h('option', { value: r })));
  const location = h('input', { type: 'text', placeholder: 'City, Country' });
  const visible = h('input', { type: 'checkbox', checked: true });
  const useSig = h('input', { type: 'checkbox', disabled: !getSignature() });
  const certify = h('input', { type: 'checkbox' });
  const tsa = h('input', { type: 'url', placeholder: 'https://freetsa.org/tsr (optional)' });

  root.append(title('Sign with a Digital ID'));
  if (!ids.length) {
    root.append(callout('You have no Digital ID yet. Create a self-signed one (like Acrobat\'s "Create a new Digital ID") or import a .pfx/.p12 from a certificate authority.', 'warn'));
  } else {
    root.append(field('Digital ID', idSel), field('Password', pw), reasons, field('Reason', reason), field('Location', location),
      h('label', { class: 'check' }, visible, 'Visible signature (draw its box on the page)'),
      h('label', { class: 'check', title: getSignature() ? '' : 'Create a signature in Fill & Sign first' }, useSig, 'Use my handwritten signature in the appearance'),
      h('label', { class: 'check' }, certify, 'Certify (author signature, locks the document)'),
      field('Timestamp server', tsa, 'Optional RFC 3161 server; proves when it was signed.'),
      h('button', {
        class: 'btn primary block', onclick: async () => {
          if (!pw.value) return toast('Enter the Digital ID password.', 'error');
          const settings = {
            id: idSel.value, password: pw.value, reason: reason.value, location: location.value, certify: certify.checked,
            tsa_url: tsa.value.trim(), appearance_image: useSig.checked ? getSignature() : null,
          };
          if (visible.checked) startSignatureField(settings);
          else {
            const r = await runOp('sign_digital', settings, { busyText: 'Signing…', success: 'Document signed (invisible signature)' });
            if (r) emit('signed');
          }
        },
      }, icon('shield'), 'Sign document'));
  }

  root.append(title('Your Digital IDs'));
  root.append(h('div', { class: 'list' }, ...ids.map((d) => h('div', { class: 'list-item' }, icon('key'),
    h('div', { class: 'grow' }, h('div', { class: 'title' }, d.name), h('div', { class: 'sub' }, `${d.email || d.organization || d.kind} · expires ${d.not_after.slice(0, 10)}`)),
    h('button', { class: 'icon-btn sm', title: 'Export public certificate (.cer) to share', onclick: () => downloadUrl(`/api/ids/${d.id}/certificate`) }, icon('download')),
    h('button', { class: 'icon-btn sm danger', title: 'Delete', onclick: async () => { if (await confirmDialog('Delete Digital ID', `Delete the Digital ID for ${d.name}? Documents already signed stay signed.`, 'Delete', true)) { await api.del(`/api/ids/${d.id}`); openPanel('digital'); } } }, icon('trash'))))));
  root.append(h('div', { class: 'row', style: { marginTop: '8px' } },
    h('button', { class: 'btn', onclick: async () => { if (await createIdDialog()) openPanel('digital'); } }, 'Create ID…'),
    h('button', { class: 'btn', onclick: async () => { if (await importIdDialog()) openPanel('digital'); } }, 'Import .pfx…')));
  root.append(h('div', { style: { height: '12px' } }),
    callout('A digital signature hashes the whole file except a reserved hole (<code>/ByteRange</code>), signs the hash with your private key (CMS/PKCS#7) and embeds your certificate. Later edits are appended as <b>incremental updates</b>, so the signature stays verifiable and changes after signing are detected.'));
}

function sigItem(s) {
  const kind = s.error ? 'bad' : (!s.intact || !s.valid) ? 'bad' : (s.trusted && s.coverage === 'ENTIRE_FILE') ? 'ok' : 'warn';
  const when = s.signing_time ? new Date(s.signing_time).toLocaleString() : 'unknown time';
  return h('div', { class: 'list-item' }, h('span', { class: `sig-status ${kind}` }),
    h('div', { class: 'grow' },
      h('div', { class: 'title' }, s.signer_cn || s.field),
      h('div', { class: 'sub' }, s.summary),
      h('dl', { class: 'kv' },
        h('dt', {}, 'Signed'), h('dd', {}, when),
        s.reason ? [h('dt', {}, 'Reason'), h('dd', {}, s.reason)] : null,
        s.location ? [h('dt', {}, 'Location'), h('dd', {}, s.location)] : null,
        h('dt', {}, 'Integrity'), h('dd', {}, s.intact ? 'Hash matches signed bytes' : 'Modified!'),
        h('dt', {}, 'Identity'), h('dd', {}, s.trusted ? 'Trusted' : s.self_signed ? 'Self-signed, not trusted here' : 'Not trusted'),
        s.error ? [h('dt', {}, 'Problem'), h('dd', {}, s.error)] : [
          h('dt', {}, 'Coverage'), h('dd', {}, s.coverage === 'ENTIRE_FILE' ? 'Whole document' : `Later changes: ${(s.modified_after_signing || '').toLowerCase().replace(/_/g, ' ')}`),
          h('dt', {}, 'Format'), h('dd', {}, [s.subfilter, s.digest, s.timestamped ? 'timestamped' : ''].filter(Boolean).join(' · ') || '—')])));
}

export async function createIdDialog() {
  const name = h('input', { type: 'text', placeholder: 'Full name', value: localStorage.getItem('nordpdf.signer') || '' });
  const email = h('input', { type: 'email', placeholder: 'name@example.com' });
  const org = h('input', { type: 'text', placeholder: 'Organization (optional)' });
  const country = h('input', { type: 'text', placeholder: 'IN', maxlength: 2 });
  const pw = h('input', { type: 'password', autocomplete: 'new-password' });
  const pw2 = h('input', { type: 'password', autocomplete: 'new-password' });
  const bodyEl = h('div', {},
    callout('Creates an RSA-2048 key pair and a self-signed X.509 certificate, saved in a password-protected PKCS#12 file on this computer.'),
    field('Name', name), h('div', { class: 'row' }, field('Email', email), field('Country', country)), field('Organization', org),
    h('div', { class: 'row' }, field('Password', pw), field('Confirm', pw2)));
  return modal({
    title: 'Create a new Digital ID', body: bodyEl,
    buttons: [{ label: 'Cancel', value: null }, {
      label: 'Create', kind: 'primary', onClick: async () => {
        if (pw.value !== pw2.value) { toast('Passwords do not match.', 'error'); return false; }
        try {
          const r = await api.post('/api/ids', { name: name.value, email: email.value, organization: org.value, country: country.value, password: pw.value });
          toast(`Digital ID created for ${r.id.name}`, 'ok');
          return r.id;
        } catch (e) { toast(e.message, 'error'); return false; }
      },
    }],
  });
}

export async function importIdDialog() {
  let file = null;
  const label = h('span', { class: 'muted' }, 'No file chosen');
  const pw = h('input', { type: 'password' });
  const bodyEl = h('div', {},
    h('div', { class: 'row', style: { marginBottom: '12px' } }, h('button', { class: 'btn', style: { flex: 'none' }, onclick: async () => { [file] = await pickFiles('.pfx,.p12'); if (file) label.textContent = file.name; } }, 'Choose .pfx / .p12…'), label),
    field('Password', pw));
  return modal({
    title: 'Import a Digital ID', body: bodyEl,
    buttons: [{ label: 'Cancel', value: null }, {
      label: 'Import', kind: 'primary', onClick: async () => {
        if (!file) { toast('Choose a file.', 'error'); return false; }
        const fd = new FormData();
        fd.append('file', file); fd.append('password', pw.value);
        try { const r = await api.upload('/api/ids/import', fd); toast(`Imported ${r.id.name}`, 'ok'); return r.id; } catch (e) { toast(e.message, 'error'); return false; }
      },
    }],
  });
}

// =========================================================================== Protect
function protectPanel(root) {
  const open = h('input', { type: 'password', autocomplete: 'new-password' });
  const open2 = h('input', { type: 'password', autocomplete: 'new-password' });
  const owner = h('input', { type: 'password', autocomplete: 'new-password', placeholder: 'Generated if empty' });
  const perms = [['print', 'Printing'], ['copy', 'Copying text & images'], ['edit', 'Editing'], ['annotate', 'Commenting'], ['fill_forms', 'Filling forms'], ['assemble', 'Page assembly']];
  const boxes = Object.fromEntries(perms.map(([k]) => [k, h('input', { type: 'checkbox', checked: true })]));
  root.append(
    callout('Encrypts every string and stream with <b>AES-256</b>. The <b>open password</b> is required to read the file. The <b>permissions password</b> controls what compliant viewers allow; the permission flags are a policy, not encryption.'),
    h('div', { class: 'row' }, field('Open password', open), field('Confirm', open2)),
    field('Permissions password', owner),
    h('div', { class: 'section-title' }, 'Allow'), ...perms.map(([k, l]) => h('label', { class: 'check' }, boxes[k], l)),
    h('button', {
      class: 'btn primary block', style: { marginTop: '8px' }, onclick: async () => {
        if (open.value !== open2.value) return toast('Open passwords do not match.', 'error');
        const allow = Object.fromEntries(perms.map(([k]) => [k, boxes[k].checked]));
        allow.print_high_quality = allow.print;
        allow.accessibility = true;
        const restricted = Object.values(allow).some((v) => !v);
        if (!open.value && !restricted) return toast('Set an open password or restrict at least one permission.', 'error');
        const r = await exportFile({ format: 'protected', user_password: open.value, owner_password: owner.value, allow }, 'Encrypting…');
        if (!r) return; // Save As was cancelled
        const gen = r.headers.get('X-Owner-Password');
        if (gen) modal({ title: 'Protected copy downloaded', body: h('div', {}, h('p', {}, 'A random permissions password was generated. Keep it if you ever need to change the restrictions:'), h('code', { style: { fontSize: '15px', userSelect: 'all' } }, gen)) });
        else toast('Protected copy downloaded', 'ok');
      },
    }, icon('lock'), 'Download protected copy'),
    h('p', { class: 'muted', style: { fontSize: '12px' } }, 'Your working copy stays unencrypted so you can keep editing.'));
}

// =========================================================================== Redact
function redactPanel(root) {
  const terms = h('textarea', { rows: 4, placeholder: 'One word or phrase per line\ne.g. account numbers, names' });
  const cs = h('input', { type: 'checkbox' });
  root.append(
    callout('Real redaction <b>deletes</b> the glyphs, image pixels and vector art under the marks, then rewrites the whole file so nothing survives in an older revision. A black rectangle alone would leave the text copyable.'),
    title('Mark areas'),
    h('button', { class: 'btn block', onclick: () => { setTool('redact'); toast('Drag over content to mark it.'); } }, icon('redact'), 'Use the Redact tool'),
    state.redactMarks.length ? h('button', { class: 'btn danger solid block', style: { marginTop: '8px' }, onclick: applyRedactions }, `Apply ${state.redactMarks.length} redaction(s)`) : null,
    title('Find & redact'), field('Words or phrases', terms), h('label', { class: 'check' }, cs, 'Match case'),
    h('button', {
      class: 'btn danger block', onclick: async () => {
        const list = terms.value.split('\n').map((t) => t.trim()).filter(Boolean);
        if (!list.length) return toast('Enter at least one term.', 'error');
        if (!(await confirmDialog('Redact all matches?', `Every occurrence of ${list.length} term(s) will be permanently removed.`, 'Redact', true))) return;
        runOp('redact_search', { terms: list, case_sensitive: cs.checked }, { busyText: 'Redacting…', success: (r) => `Redacted ${r.redacted} occurrence(s)` });
      },
    }, 'Redact all matches'),
    title('Sanitize'),
    h('p', { class: 'muted', style: { fontSize: '12.5px', marginTop: 0 } }, 'Removes metadata, hidden text, JavaScript, embedded files, thumbnails and other hidden information.'),
    h('button', { class: 'btn block', onclick: async () => { if (await confirmDialog('Sanitize document', 'Remove all hidden information from the document?', 'Sanitize', true)) runOp('sanitize', {}, { busyText: 'Sanitizing…', success: 'Document sanitized' }); } }, icon('eraser'), 'Sanitize document'));
}

// =========================================================================== Optimize
function optimizePanel(root) {
  let preset = 'balanced';
  const fonts = h('input', { type: 'checkbox', checked: true });
  const meta = h('input', { type: 'checkbox' });
  const lin = h('input', { type: 'checkbox' });
  const res = h('div', {});
  root.append(
    h('div', { class: 'stats' }, h('div', {}, h('b', {}, fmtBytes(state.doc.file_size)), h('span', {}, 'current size')),
      h('div', {}, h('b', {}, state.doc.page_count), h('span', {}, 'pages')), h('div', {}, h('b', {}, state.doc.pdf_version.replace('PDF ', '') || '?'), h('span', {}, 'PDF version'))),
    h('div', { class: 'field' }, h('span', { class: 'lbl' }, 'Image quality'),
      segmented([['high', 'High'], ['balanced', 'Balanced'], ['small', 'Smallest']], preset, (v) => { preset = v; })),
    h('label', { class: 'check' }, fonts, 'Subset embedded fonts'),
    h('label', { class: 'check' }, meta, 'Remove document metadata'),
    h('label', { class: 'check' }, lin, 'Fast Web View (linearize)'),
    h('button', {
      class: 'btn primary block', onclick: async () => {
        const r = await runOp('optimize', { preset, subset_fonts: fonts.checked, remove_metadata: meta.checked, linearize: lin.checked }, { busyText: 'Optimizing…' });
        if (r) res.replaceChildren(callout(r.after < r.before ? `Reduced from <b>${fmtBytes(r.before)}</b> to <b>${fmtBytes(r.after)}</b> (${r.saved_percent}% smaller).` : 'The file is already well optimized; size unchanged.', r.after < r.before ? 'ok' : ''));
      },
    }, icon('gauge'), 'Reduce file size'),
    h('div', { style: { height: '12px' } }), res,
    callout('Downsamples images above the target resolution, re-encodes them as JPEG, keeps only the glyphs actually used in each font, removes unused objects, and packs objects into compressed object streams.'));
}

// =========================================================================== Forms
async function formsPanel(root) {
  root.append(h('div', { class: 'muted' }, 'Loading fields…'));
  const { fields } = await api.get(docUrl(state.doc.id, '/fields'));
  root.replaceChildren();
  if (!fields.length) {
    root.append(callout('This document has no fillable form fields. Use <b>Add text</b> to type anywhere on the page.'),
      h('button', { class: 'btn block', onclick: () => setTool('addtext') }, icon('text'), 'Add text'));
    return;
  }
  const inputs = new Map();
  for (const f of fields) {
    let ctrl;
    if (f.type === 'checkbox' || f.type === 'radio') {
      ctrl = h('input', { type: 'checkbox', checked: f.checked, disabled: f.readonly });
      root.append(h('label', { class: 'check', title: `Page ${f.page + 1}` }, ctrl, `${f.label}${f.type === 'radio' ? ` (${f.on_state})` : ''}`));
    } else if (f.multi) { // list box that allows several choices (Ctrl/Shift-click)
      const chosen = new Set(f.value || []);
      ctrl = h('select', { multiple: true, size: Math.min(6, Math.max(3, f.options.length)), disabled: f.readonly },
        ...f.options.map((o) => h('option', { value: o, selected: chosen.has(o) }, o)));
      root.append(field(f.label, ctrl, 'Ctrl+click to choose several'));
    } else if (f.type === 'combobox' || f.type === 'listbox') {
      ctrl = h('select', { disabled: f.readonly }, h('option', { value: '' }, '—'), ...f.options.map((o) => h('option', { value: o }, o)));
      ctrl.value = f.value || '';
      root.append(field(f.label, ctrl));
    } else {
      ctrl = h('input', { type: 'text', value: f.value || '', disabled: f.readonly });
      root.append(field(f.label, ctrl));
    }
    ctrl.addEventListener('focus', () => scrollToPage(f.page, f.rect));
    inputs.set(String(f.xref), { f, ctrl });
  }
  root.append(
    h('button', {
      class: 'btn primary block', onclick: () => {
        const values = {};
        const same = (a, b) => JSON.stringify([...a].sort()) === JSON.stringify([...b].sort());
        for (const [xref, { f, ctrl }] of inputs) {
          if (f.multi) {
            const v = [...ctrl.selectedOptions].map((o) => o.value);
            if (!same(v, f.value || [])) values[xref] = v;
            continue;
          }
          const v = ctrl.type === 'checkbox' ? ctrl.checked : ctrl.value;
          const old = f.type === 'checkbox' || f.type === 'radio' ? f.checked : (f.value || '');
          if (v !== old) values[xref] = v;
        }
        if (!Object.keys(values).length) return toast('No changes to save.');
        runOp('fill_form', { values }, { busyText: 'Filling form…', success: (r) => `Updated ${r.changed} field(s)` });
      },
    }, 'Save field values'),
    h('div', { style: { height: '8px' } }),
    h('button', { class: 'btn block', onclick: async () => { if (await confirmDialog('Flatten form?', 'Form fields and comments become permanent page content and can no longer be edited.', 'Flatten', true)) runOp('flatten', {}, { busyText: 'Flattening…', success: 'Flattened' }); } }, icon('layers'), 'Flatten form & comments'));
}

// =========================================================================== Comments
function commentsPanel(root) {
  const items = state.annotations.filter((a) => !['Widget', 'Link', 'Popup'].includes(a.type));
  if (!items.length) {
    root.append(h('div', { class: 'muted', style: { fontSize: '13px' } }, 'No comments yet. Use the Comment tools in the toolbar.'));
    return;
  }
  root.append(h('div', { class: 'list' }, ...items.map((a) => h('div', { class: 'list-item clickable', onclick: () => scrollToPage(a.page, a.rect) },
    icon(a.type === 'Highlight' ? 'highlight' : a.type === 'Ink' ? 'pen' : a.type === 'Text' ? 'note' : 'comments'),
    h('div', { class: 'grow' }, h('div', { class: 'title' }, `${a.label} · p.${a.page + 1}`), a.content ? h('div', { class: 'sub' }, a.content) : null, a.author ? h('div', { class: 'sub' }, a.author) : null),
    h('button', { class: 'icon-btn sm danger', title: 'Delete', onclick: (e) => { e.stopPropagation(); runOp('delete_annotation', { page: a.page, xref: a.xref }).then(loadAnnotations); } }, icon('trash'))))),
  h('div', { style: { height: '10px' } }),
  h('button', { class: 'btn block', onclick: async () => { if (await confirmDialog('Flatten comments?', 'Comments become part of the page content and can no longer be edited or deleted.', 'Flatten', true)) runOp('flatten', {}, { success: 'Comments flattened' }).then(loadAnnotations); } }, icon('layers'), 'Flatten all comments'));
}

// =========================================================================== Properties
function propertiesPanel(root) {
  const d = state.doc;
  const m = d.metadata || {};
  const inputs = Object.fromEntries(['title', 'author', 'subject', 'keywords'].map((k) => [k, h('input', { type: 'text', value: m[k] || '' })]));
  const p = d.pages[state.current] || d.pages[0];
  const mm = (pt) => Math.round(pt / 72 * 25.4);
  root.append(
    field('Title', inputs.title), field('Author', inputs.author), field('Subject', inputs.subject), field('Keywords', inputs.keywords),
    h('button', { class: 'btn primary block', onclick: () => runOp('metadata', { metadata: Object.fromEntries(Object.entries(inputs).map(([k, v]) => [k, v.value])) }, { success: 'Properties saved' }) }, 'Save properties'),
    title('Document'),
    h('dl', { class: 'kv' },
      h('dt', {}, 'File'), h('dd', {}, d.filename),
      h('dt', {}, 'Size'), h('dd', {}, fmtBytes(d.file_size)),
      h('dt', {}, 'Pages'), h('dd', {}, d.page_count),
      h('dt', {}, 'Page size'), h('dd', {}, `${mm(p.width)} × ${mm(p.height)} mm (${Math.round(p.width)} × ${Math.round(p.height)} pt)`),
      h('dt', {}, 'Format'), h('dd', {}, d.pdf_version || '—'),
      h('dt', {}, 'Producer'), h('dd', {}, m.producer || '—'),
      h('dt', {}, 'Creator'), h('dd', {}, m.creator || '—'),
      h('dt', {}, 'Signed'), h('dd', {}, d.signed ? 'Yes' : 'No'),
      h('dt', {}, 'Form fields'), h('dd', {}, d.has_forms ? 'Yes' : 'No')));
  if (d.toc.length) {
    root.append(title('Bookmarks'), h('div', { class: 'list' }, ...d.toc.map((t) => h('div', { class: 'list-item clickable', style: { paddingLeft: `${t.level * 10}px` }, onclick: () => scrollToPage(t.page - 1) }, h('div', { class: 'grow' }, h('div', { class: 'title' }, t.title), h('div', { class: 'sub' }, `Page ${t.page}`))))));
  }
}

// =========================================================================== History
function historyPanel(root) {
  root.append(callout('Every operation saves a new version of the file. Click a version to go back to it; Undo/Redo move one step.'));
  const list = h('div', { class: 'list' });
  for (const v of [...state.doc.history].reverse()) {
    list.append(h('div', {
      class: `list-item clickable ${v.current ? 'current' : ''}`,
      onclick: async () => {
        if (v.current) return;
        try { setDoc(await api.post(docUrl(state.doc.id, `/history/${v.index}`))); } catch (e) { toast(e.message, 'error'); }
      },
    }, icon('history'), h('div', { class: 'grow' }, h('div', { class: 'title' }, v.label), h('div', { class: 'sub' }, `Version ${v.index + 1} · ${new Date(v.time * 1000).toLocaleTimeString()}`))));
  }
  root.append(list);
}

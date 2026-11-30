// Images -> PDF: pick, reorder (drag), rotate and remove images, choose page layout.
// mode "new"    : creates a new PDF document
// mode "insert" : adds the images as pages of the open document
import { api, docUrl } from './api.js';
import { emit, setDoc, state } from './state.js';
import { busy, field, h, icon, modal, pickFiles, segmented, toast } from './ui.js';

export const IMAGE_ACCEPT = '.png,.jpg,.jpeg,.jfif,.bmp,.gif,.tif,.tiff,.webp';
export const isImage = (f) => /\.(png|jpe?g|jfif|bmp|gif|tiff?|webp)$/i.test(f.name) || f.type.startsWith('image/');

export async function imagesToPdfDialog(initialFiles = null, mode = 'new') {
  let files = initialFiles ? [...initialFiles] : await pickFiles(IMAGE_ACCEPT, true);
  files = files.filter(isImage);
  if (!files.length) return null;
  const items = files.map((file) => ({ file, url: URL.createObjectURL(file), rotation: 0 }));
  const opts = { page_size: mode === 'insert' ? 'match' : 'a4', orientation: 'auto', margin: mode === 'insert' ? 18 : 18 };

  // ---------------------------------------------------------------- thumbnails grid
  const grid = h('div', { class: 'img-grid' });
  const count = h('span', { class: 'muted' });
  let dragFrom = null;
  const draw = () => {
    grid.replaceChildren(...items.map((it, i) => {
      // a CSS rotation doesn't change layout size: swap the size limits for quarter turns
      const quarter = it.rotation % 180 !== 0;
      const img = h('img', {
        src: it.url, alt: it.file.name, draggable: 'false',
        style: { transform: `rotate(${it.rotation}deg)`, maxWidth: quarter ? '106px' : '100%', maxHeight: quarter ? '92px' : '100%' },
      });
      img.addEventListener('error', () => img.replaceWith(h('div', { class: 'img-fallback' }, icon('image'), h('span', {}, it.file.name.split('.').pop().toUpperCase()))));
      const card = h('div', { class: 'img-card', draggable: 'true', title: it.file.name },
        h('div', { class: 'img-thumb' }, img),
        h('div', { class: 'img-meta' }, h('b', {}, i + 1), h('span', {}, it.file.name)),
        h('div', { class: 'img-actions' },
          h('button', { type: 'button', title: 'Rotate right', onclick: () => { it.rotation = (it.rotation + 90) % 360; draw(); } }, icon('rotate-r')),
          h('button', { type: 'button', title: 'Remove', onclick: () => { URL.revokeObjectURL(it.url); items.splice(i, 1); draw(); } }, icon('x'))));
      card.addEventListener('dragstart', (e) => { dragFrom = i; e.dataTransfer.effectAllowed = 'move'; card.classList.add('dragging'); });
      card.addEventListener('dragend', () => { dragFrom = null; card.classList.remove('dragging'); });
      card.addEventListener('dragover', (e) => { if (dragFrom !== null) { e.preventDefault(); card.classList.add('drop-target'); } });
      card.addEventListener('dragleave', () => card.classList.remove('drop-target'));
      card.addEventListener('drop', (e) => {
        e.preventDefault();
        card.classList.remove('drop-target');
        if (dragFrom === null || dragFrom === i) return;
        const [moved] = items.splice(dragFrom, 1);
        items.splice(i, 0, moved);
        dragFrom = null;
        draw();
      });
      return card;
    }));
    grid.append(h('button', { type: 'button', class: 'img-add', onclick: addMore }, icon('plus'), 'Add images'));
    count.textContent = `${items.length} image${items.length === 1 ? '' : 's'} · drag to reorder`;
  };
  async function addMore() {
    const more = (await pickFiles(IMAGE_ACCEPT, true)).filter(isImage);
    items.push(...more.map((file) => ({ file, url: URL.createObjectURL(file), rotation: 0 })));
    draw();
  }
  // files dropped from the desktop straight into the dialog
  grid.addEventListener('dragover', (e) => { if (dragFrom === null && e.dataTransfer.types.includes('Files')) e.preventDefault(); });
  grid.addEventListener('drop', (e) => {
    if (dragFrom !== null || !e.dataTransfer.files.length) return;
    e.preventDefault();
    const more = [...e.dataTransfer.files].filter(isImage);
    items.push(...more.map((file) => ({ file, url: URL.createObjectURL(file), rotation: 0 })));
    draw();
  });
  draw();

  // ---------------------------------------------------------------- layout options
  const size = h('select', {},
    mode === 'insert' ? h('option', { value: 'match' }, 'Same as document pages') : null,
    h('option', { value: 'image' }, 'Fit page to image'),
    h('option', { value: 'a4' }, 'A4 (210 × 297 mm)'),
    h('option', { value: 'letter' }, 'US Letter (8.5 × 11 in)'),
    h('option', { value: 'legal' }, 'US Legal (8.5 × 14 in)'),
    h('option', { value: 'a3' }, 'A3 (297 × 420 mm)'),
    h('option', { value: 'a5' }, 'A5 (148 × 210 mm)'));
  size.value = opts.page_size;
  const orient = segmented([['auto', 'Auto'], ['portrait', 'Portrait'], ['landscape', 'Landscape']], opts.orientation, (v) => { opts.orientation = v; });
  const margin = segmented([['0', 'None'], ['18', 'Small'], ['36', 'Large']], String(opts.margin), (v) => { opts.margin = Number(v); });
  const paperOnly = h('div', {}, h('div', { class: 'field' }, h('span', { class: 'lbl' }, 'Orientation'), orient),
    h('div', { class: 'field' }, h('span', { class: 'lbl' }, 'Margin'), margin));
  const sync = () => { opts.page_size = size.value; paperOnly.hidden = size.value === 'image'; };
  size.addEventListener('change', sync);
  sync();

  let pos = null;
  let posField = null;
  if (mode === 'insert') {
    pos = h('select', {}, h('option', { value: 'end' }, 'At the end'),
      h('option', { value: String(state.current + 1) }, `After page ${state.current + 1}`), h('option', { value: '0' }, 'At the beginning'));
    posField = field('Insert', pos);
  }
  const nameInput = mode === 'new' ? h('input', { type: 'text', placeholder: 'Images.pdf' }) : null;

  const body = h('div', { class: 'img2pdf' },
    h('div', { class: 'img2pdf-main' }, grid, count),
    h('div', { class: 'img2pdf-side' },
      field('Page size', size), paperOnly, posField,
      nameInput ? field('File name', nameInput) : null,
      h('p', { class: 'muted', style: { fontSize: '12px', margin: '4px 0 0' } },
        'One page per image (multi-page TIFFs give several pages). Phone photos are turned upright automatically.')));

  const result = await modal({
    title: mode === 'insert' ? 'Insert images as pages' : 'Images to PDF',
    wide: true, body,
    buttons: [
      { label: 'Cancel', value: null },
      {
        label: mode === 'insert' ? 'Insert pages' : 'Create PDF', kind: 'primary',
        onClick: () => (items.length ? submit() : (toast('Add at least one image.', 'error'), false)),
      },
    ],
  });
  items.forEach((it) => URL.revokeObjectURL(it.url));
  return result;

  async function submit() {
    const fd = new FormData();
    items.forEach((it) => fd.append('files', it.file, it.file.name));
    fd.append('page_size', opts.page_size);
    fd.append('orientation', opts.orientation);
    fd.append('margin', String(opts.page_size === 'image' ? 0 : opts.margin));
    fd.append('rotations', JSON.stringify(items.map((it) => it.rotation)));
    const done = busy(`Converting ${items.length} image(s)…`);
    try {
      if (mode === 'insert') {
        fd.append('at', pos.value);
        const doc = await api.upload(docUrl(state.doc.id, '/insert-images'), fd);
        setDoc(doc);
        toast(`Inserted ${doc.result.inserted} page(s)`, 'ok');
        return doc;
      }
      if (nameInput.value.trim()) fd.append('filename', nameInput.value.trim());
      const doc = await api.upload('/api/documents/from-images', fd);
      emit('open-doc', doc);
      toast(`Created a ${doc.page_count}-page PDF`, 'ok');
      return doc;
    } catch (e) {
      toast(e.message, 'error', 7000);
      return false;
    } finally { done(); }
  }
}

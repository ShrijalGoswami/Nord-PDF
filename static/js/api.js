// Thin wrapper around fetch() for the PDFeditor HTTP API.
export class ApiError extends Error {
  constructor(message, status, code, data) {
    super(message);
    this.status = status;
    this.code = code;
    this.data = data;
  }
}

async function check(res) {
  if (res.ok) return res;
  let data = {};
  try { data = await res.json(); } catch { /* not json */ }
  throw new ApiError(data.error || `${res.status} ${res.statusText}`, res.status, data.code, data);
}

export const api = {
  async get(url) {
    return (await check(await fetch(url))).json();
  },
  async post(url, body = {}) {
    const res = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    return (await check(res)).json();
  },
  async del(url) {
    return (await check(await fetch(url, { method: 'DELETE' }))).json();
  },
  async upload(url, formData) {
    return (await check(await fetch(url, { method: 'POST', body: formData }))).json();
  },
  /** POST json, receive a file. Returns {blob, filename, headers}. */
  async download(url, body = {}) {
    const res = await check(await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }));
    const cd = res.headers.get('Content-Disposition') || '';
    let filename = 'download';
    const m = /filename\*=UTF-8''([^;]+)/i.exec(cd) || /filename="?([^";]+)"?/i.exec(cd);
    if (m) filename = decodeURIComponent(m[1]);
    return { blob: await res.blob(), filename, headers: res.headers };
  },
};

export const docUrl = (id, rest = '') => `/api/documents/${id}${rest}`;

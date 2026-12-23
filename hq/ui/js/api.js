// The HTTP API: get and send, with every error as an ApiError.
import { noteServerDate } from './clock.js';

export class ApiError extends Error {
  constructor(status, body = {}) {
    super(body.error || body.message || (status ? `HQ answered with error ${status}.`
      : 'HQ does not answer. Check that it is running; this page reconnects by itself.'));
    Object.assign(this, { name: 'ApiError', status, code: body.code || (status ? 'error' : 'unreachable') });
    this.fix = body.fix || [];
    this.blockedBy = body.blocked_by || [];
  }
}

export function url(path, params) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params || {})) {
    for (const v of [value].flat()) if (v !== undefined && v !== null && v !== '') query.append(key, v);
  }
  const text = query.toString();
  return text ? `${path}${path.includes('?') ? '&' : '?'}${text}` : path;
}

async function request(method, path, body) {
  let response;
  try {
    const init = { method, headers: { Accept: 'application/json' } };
    if (body !== undefined && body !== null) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(body);
    }
    response = await fetch(path, init);
  } catch {
    throw new ApiError(0);
  }
  noteServerDate(response.headers.get('Date'));
  const text = await response.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    if (response.ok) throw new ApiError(response.status, { error: 'the answer was not JSON', code: 'bad_answer' });
  }
  if (!response.ok || data?.ok === false) throw new ApiError(response.status, data || {});
  return data;
}

export const get = (path, params) => request('GET', url(path, params));

/** A command. Afterwards (also when refused) every resource in use is reloaded. */
export async function send(method, path, body) {
  try {
    return await request(method, path, body);
  } finally {
    window.dispatchEvent(new Event('hq:changed'));
  }
}

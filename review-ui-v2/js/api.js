const token = document.querySelector('meta[name="review-token"]')?.content;
const requests = new Map();
const locationParams = new URLSearchParams(location.search);
let sourceId = locationParams.get('library');
let subScope = locationParams.get('sub') || '';

export function setRequestLibrary(id, scope = '') {
  sourceId = id;
  subScope = scope;
}

function scopedPath(path) {
  if (!sourceId && !subScope) return path;
  const target = new URL(path, location.origin);
  if (sourceId && !target.searchParams.has('sourceId')) target.searchParams.set('sourceId', sourceId);
  if (subScope && !target.searchParams.has('subScope')) target.searchParams.set('subScope', subScope);
  return target.pathname + target.search;
}

export async function api(path, { method = 'GET', body, signal } = {}) {
  const headers = { 'X-Review-Token': token };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const response = await fetch(scopedPath(path), {
    method, headers, signal, cache: 'no-store',
    body: body === undefined ? undefined : JSON.stringify(body)
  });
  const result = await response.json();
  if (!response.ok) throw Object.assign(new Error(result.error || '出错了，请重试'), { status: response.status });
  return result;
}

export async function apiBytes(path, body, signal) {
  const response = await fetch(scopedPath(path), {
    method: 'POST', cache: 'no-store', body: JSON.stringify(body), signal,
    headers: { 'X-Review-Token': token, 'Content-Type': 'application/json' }
  });
  if (!response.ok) throw Object.assign(new Error('出错了，请重试'), { status: response.status });
  return response.arrayBuffer();
}

export function cancel(channel) {
  requests.get(channel)?.abort();
  requests.delete(channel);
}

export async function latest(channel, operation) {
  cancel(channel);
  const controller = new AbortController();
  requests.set(channel, controller);
  try {
    const result = await operation(controller.signal);
    return controller.signal.aborted ? undefined : result;
  } catch (error) {
    if (!controller.signal.aborted) throw error;
  } finally {
    if (requests.get(channel) === controller) requests.delete(channel);
  }
}

export function url(path, params = {}) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if ((value !== '' || key === 'cursor') && value != null) query.set(key, value);
  }
  return query.size ? path + '?' + query : path;
}

export const mediaURL = (path, params = {}) => scopedPath(url(path, { ...params, token }));
export const thumbnail = (sha) => mediaURL('/thumb/' + sha + '.jpg');

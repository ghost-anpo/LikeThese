import { stopUndo } from './undo.js';

const token = document.querySelector('meta[name="review-token"]')?.content;
const requests = new Map();
// Only signal invalidation. Photos, names and decisions stay in the requesting tab.
export const ratingChanges = typeof BroadcastChannel === 'function'
  ? new BroadcastChannel('image-library-v2:rating') : null;
const locationParams = new URLSearchParams(location.search);
let sourceId = locationParams.get('library');
let subScope = locationParams.get('sub') || '';

export function setRequestLibrary(id, scope = '') {
  if (sourceId && (String(id) !== String(sourceId) || scope !== subScope)) {
    stopUndo('图库范围已切换，请在操作历史中核对');
  }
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
  // These edits have independent histories. A gallery shortcut must not
  // skip over one of them and change a previously marked photo.
  if (method !== 'GET' && /^\/api\/(memory-notes|smart-collections|people|review|output\/execute|patterns(?!\/cards))\b/.test(path)) {
    stopUndo('上一项操作不支持在图库中撤回，请到对应功能查看');
  }
  const headers = { 'X-Review-Token': token };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const response = await fetch(scopedPath(path), {
    method, headers, signal, cache: 'no-store',
    body: body === undefined ? undefined : JSON.stringify(body)
  });
  const result = await response.json();
  if (!response.ok) throw Object.assign(new Error(result.error || '出错了，请重试'), { status: response.status });
  if (method === 'POST' && (path === '/api/privacy-decisions' || path === '/api/settings/unrated' ||
      (path === '/api/plugins/active' && body?.capability === 'rating') ||
      (path === '/api/review/undo' && body?.privacyUndo) || (path === '/api/undo' && body?.scope === 'privacy'))) {
    ratingChanges?.postMessage(null);
  }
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
export const thumbnail = (sha, rating) => mediaURL('/thumb/' + sha + '.jpg', { rating });

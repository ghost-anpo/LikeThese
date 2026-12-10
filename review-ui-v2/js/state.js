const preferenceKey = 'image-library-v2-preferences';
const ranges = { thumb: [140, 340], gap: [2, 20], radius: [0, 18], sidebar: [68, 300], hue: [0, 359], tolerance: [5, 60], minPurity: [0, 90] };
export const ratings = { safe: '安全', mild: '轻微', all: '全部', private: '私密' };
export const types = { photo: '照片', screenshot: '截图', artwork: '绘画', video: '视频' };

const defaults = { theme: 'graphite', fit: 'smart', thumb: 210, gap: 8, radius: 10, sidebar: 212, shield: true, justified: false, overlay: 'off', viewerDetails: true, customContext: true, rating: 'safe' };
const filters = { q: '', mode: 'keyword', type: '', ocr: '', app: '', camera: '', place: '', gps: '', month: '', note: '', color: '' };
const routeDefaults = {
  view: 'gallery', spectrumMode: 'rainbow', hue: 35, tolerance: 20, minPurity: 0,
  spectrumType: 'all', spectrumSort: 'hue', task: '', browse: 'grid', sort: 'taken', order: 'desc', page: 1, ...filters,
  album: '', placeAlbum: '', media: '', collection: '', person: '', event: '', pattern: '', patternThreshold: '', title: '', period: '', focus: ''
};
const choices = {
  view: ['gallery', 'albums', 'people', 'review', 'spectrum', 'patterns', 'insights', 'output', 'tasks', 'archive', 'trash'],
  spectrumMode: ['hue', 'achromatic', 'rainbow'], spectrumType: ['all', 'photo', 'artwork', 'no-screenshot'],
  spectrumSort: ['match', 'purity', 'hue'], task: ['', 'color-spectrum', 'scan'],
  browse: ['grid', 'timeline', 'list', 'overview'], sort: ['taken', 'mtime', 'name', 'aesthetic', 'size'],
  order: ['desc', 'asc'], mode: ['keyword', 'semantic'], type: ['', ...Object.keys(types)],
  overlay: ['off', 'compact', 'detailed'], rating: Object.keys(ratings), theme: ['graphite', 'light'], fit: ['smart', 'cover', 'contain']
};

function normalize(key, value, fallback) {
  if (choices[key]) return choices[key].includes(value) ? value : fallback;
  if (ranges[key]) {
    const [min, max] = ranges[key];
    return value != null && Number.isFinite(Number(value)) ? Math.min(max, Math.max(min, Math.round(value))) : fallback;
  }
  if (['shield', 'justified', 'viewerDetails', 'customContext'].includes(key)) return typeof value === 'boolean' ? value : fallback;
  if (key === 'page') return Number.isSafeInteger(Number(value)) && Number(value) > 0 ? Number(value) : 1;
  return typeof value === 'string' && value.length <= 300 ? value : fallback;
}

function readPreferences() {
  let saved;
  try { saved = JSON.parse(localStorage.getItem(preferenceKey)); } catch { /* Use defaults. */ }
  return Object.fromEntries(Object.entries(defaults).map(([key, value]) =>
    [key, normalize(key, saved?.[key], value)]));
}

export const prefs = readPreferences();
export const changes = new EventTarget();
export let route;

function readRoute() {
  const params = new URLSearchParams(location.search);
  const values = { ...routeDefaults, rating: prefs.rating };
  const legacy = { sfw: 'safe', nsfw: 'private', all: 'all' };
  if (!params.has('rating') && legacy[params.get('space')]) params.set('rating', legacy[params.get('space')]);
  return Object.fromEntries(Object.entries(values).map(([key, value]) =>
    [key, normalize(key, params.get(key), value)]));
}

function emit(type, detail) {
  changes.dispatchEvent(new CustomEvent(type, { detail }));
}

export function setPreference(key, value) {
  prefs[key] = normalize(key, value, defaults[key]);
  localStorage.setItem(preferenceKey, JSON.stringify(prefs));
  emit('preferences', key);
}

function routeURL() {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(route)) {
    if (value !== routeDefaults[key]) params.set(key, value);
  }
  const current = new URLSearchParams(location.search);
  for (const key of ['library', 'sub']) {
    if (current.get(key)) params.set(key, current.get(key));
  }
  return '/?' + params;
}

export function rememberPosition(scroll, batches) {
  history.replaceState({ ...history.state, scroll, batches }, '');
}

export function navigate(values, { replace = false, clean = false, fromLobby = false } = {}) {
  route = { ...(clean ? { ...routeDefaults, rating: route.rating } : route), ...values };
  history[replace ? 'replaceState' : 'pushState']({ scroll: 0, batches: 1, fromLobby: fromLobby || (replace && Boolean(history.state?.fromLobby)) }, '', routeURL());
  emit('route', history.state);
}

export const overlayLabels = { off: '关闭', compact: '精简', detailed: '详细' };

export function cycleOverlay() {
  const modes = choices.overlay;
  setPreference('overlay', modes[(modes.indexOf(prefs.overlay) + 1) % modes.length]);
}

export function resetFilters() {
  navigate({ ...filters, page: 1 }, { replace: true });
}

export function initState() {
  route = readRoute();
  history.replaceState(history.state ?? { scroll: 0, batches: 1 }, '', routeURL());
  addEventListener('popstate', () => {
    route = readRoute();
    emit('route', history.state ?? {});
  });
}

export function galleryParams() {
  const { album, collection, person, event, period, type, month, sort, order } = route;
  return {
    rating: route.rating, classification: 'all', albumCategory: album, collectionId: collection,
    personId: person, eventId: event, patternId: route.pattern, patternThreshold: route.patternThreshold, withinDate: period, sortRanked: 1, search: route.q, searchMode: route.mode,
    contentType: type === 'video' ? '' : type, mediaKind: route.media || (type === 'video' ? 'video' : type ? 'image' : ''),
    ocrPrivacyOnly: route.ocr, sourceApp: route.app, camera: route.camera, location: route.place, albumLocation: route.placeAlbum,
    hasGps: route.gps, hasNote: route.note, color: route.color, dateYear: month.slice(0, 4), dateMonth: month.slice(5),
    sort: sort === 'name' ? 'path-' + order : sort + '_' + order
  };
}

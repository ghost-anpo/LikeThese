const preferenceKey = 'image-library-v2-preferences';
const ranges = { thumb: [140, 340], gap: [2, 20], radius: [0, 18], sidebar: [68, 300], viewerTransparency: [0, 100], hue: [0, 359], tolerance: [5, 60], minPurity: [0, 90] };
export const ratings = { safe: '安全', mild: '轻微', all: '全部', private: '私密' };
export const types = { photo: '照片', screenshot: '截图', artwork: '绘画', video: '视频', 'no-screenshot': '排除截图' };

const defaults = { workspace: 'browse', theme: 'graphite', fit: 'smart', thumb: 210, gap: 8, radius: 10, sidebar: 212, shield: true, shieldStartup: 'on', justified: false, overlay: 'off', viewerDetails: true, viewerTransparency: 16, customContext: true, rating: 'safe' };
const filters = { q: '', mode: 'keyword', type: '', ocr: '', judgment: '', app: '', apps: '', camera: '', place: '', gps: '', month: '', note: '', color: '' };
const routeDefaults = {
  view: 'gallery', spectrumMode: 'rainbow', hue: 35, tolerance: 20, minPurity: 0,
  spectrumType: 'all', spectrumSort: 'hue', task: '', browse: 'grid', sort: 'taken', order: 'desc', page: 1, ...filters,
  album: '', placeAlbum: '', media: '', collection: '', corrections: '', person: '', event: '', patternAlbum: '', patternView: '', pattern: '', withinPattern: '', excludePattern: '', patternMode: '', patternThreshold: '', title: '', period: '', focus: ''
};
const choices = {
  workspace: ['browse', 'organize'], ocr: ['', '1', 'text'], judgment: ['', 'model', 'manual', 'unrated'],
  view: ['gallery', 'albums', 'people', 'review', 'spectrum', 'patterns', 'insights', 'output', 'tasks', 'trash'],
  patternView: ['', 'bands', 'review', 'top'], spectrumMode: ['hue', 'achromatic', 'rainbow'], spectrumType: ['all', 'photo', 'artwork', 'no-screenshot'],
  spectrumSort: ['match', 'purity', 'hue'], task: ['', 'color-spectrum', 'scan'],
  browse: ['grid', 'timeline', 'list'], sort: ['taken', 'mtime', 'name', 'aesthetic', 'size'],
  order: ['desc', 'asc'], mode: ['keyword', 'semantic'], type: ['', ...Object.keys(types)],
  overlay: ['off', 'compact', 'detailed'], shieldStartup: ['on', 'remember'], rating: Object.keys(ratings), theme: ['graphite', 'light'], fit: ['smart', 'cover', 'contain']
};

function normalize(key, value, fallback) {
  if (key === 'apps') return typeof value === 'string' ? value : fallback;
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
// The privacy shield is on whenever the album opens, unless the user chose to keep the last state.
if (prefs.shieldStartup === 'on') prefs.shield = true;
export const changes = new EventTarget();
export let route;

function readRoute() {
  const params = new URLSearchParams(location.search);
  const values = { ...routeDefaults, rating: prefs.rating };
  if (params.has('locationKey')) {
    const saved = history.state?.locationFilter;
    if (saved?.key !== params.get('locationKey')) return { ...values, view: 'albums' };
    for (const [name, value] of Object.entries(saved.fields)) params.set(name, value);
  }
  const legacy = { sfw: 'safe', nsfw: 'private', all: 'all' };
  if (!params.has('rating') && legacy[params.get('space')]) params.set('rating', legacy[params.get('space')]);
  return scopedRoute(Object.fromEntries(Object.entries(values).map(([key, value]) =>
    [key, normalize(key, params.get(key), value)])));
}

// History location may pin a photo outside the first page, only in the unfiltered gallery.
function scopedRoute(next) {
  if (next.focus && (next.view !== 'gallery' || next.page !== 1 ||
      [...Object.keys(filters), 'album', 'placeAlbum', 'collection', 'person', 'event', 'period',
        'pattern', 'withinPattern', 'excludePattern', 'media'].some(key => key !== 'mode' && next[key]))) {
    next.focus = '';
  }
  return next;
}

function emit(type, detail) {
  changes.dispatchEvent(new CustomEvent(type, { detail }));
}

export function setPreference(key, value) {
  prefs[key] = normalize(key, value, defaults[key]);
  localStorage.setItem(preferenceKey, JSON.stringify(prefs));
  if (key === 'shield') syncLocationURL();
  emit('preferences', key);
}

// Keep shielded place names out of the address bar, including the album title.
// The history entry survives refresh. A link without its state opens the lobby.
function locationFilter() {
  if (!prefs.shield || !(route.place || route.placeAlbum || route.event)) return null;
  const fields = { place: route.place, placeAlbum: route.placeAlbum };
  if (route.placeAlbum || route.event) fields.title = route.title;
  return { key: crypto.randomUUID(), fields };
}

function syncLocationURL() {
  const state = history.state || {};
  if (!state.locationFilter && !route.place && !route.placeAlbum && !route.event) return;
  const filter = locationFilter();
  const target = new URL(routeURL(filter), location.href);
  if (state.photo) target.searchParams.set('photo', state.photo);
  history.replaceState({ ...state, locationFilter: filter }, '', target);
}

function routeURL(filter = history.state?.locationFilter) {
  const params = new URLSearchParams();
  if (filter) params.set('locationKey', filter.key);
  for (const [key, value] of Object.entries(route)) {
    if (filter && Object.hasOwn(filter.fields, key)) continue;
    if (value !== routeDefaults[key]) params.set(key, value);
  }
  const current = new URLSearchParams(location.search);
  for (const key of ['library', 'sub']) {
    if (current.get(key)) params.set(key, current.get(key));
  }
  return '/?' + params;
}

// Album and review mode identify the page beneath a linked photo. Keep its DOM mounted.
export function rememberPattern(id, view) {
  if (route.view !== 'patterns') return;
  route.patternAlbum = String(id);
  route.patternView = view;
  const target = new URL(routeURL(), location.href);
  if (history.state?.photo) target.searchParams.set('photo', history.state.photo);
  history.replaceState(history.state, '', target);
}

// Session only. A different library, rating, filter or layout gets its own anchor.
const albumPositions = new Map();
function albumKey() {
  if (route.view !== 'gallery' || route.browse !== 'grid' || route.focus ||
      !(route.collection || route.album || route.placeAlbum || route.event || route.media || route.person)) return;
  const query = new URLSearchParams(location.search);
  return JSON.stringify([query.get('library'), query.get('sub'), galleryParams(), prefs.justified, prefs.fit]);
}

export function rememberPosition(scroll, batches, start = 0, gridAnchor = null) {
  const position = { scroll, batches, start, gridAnchor };
  const key = albumKey();
  if (key) {
    albumPositions.delete(key);
    albumPositions.set(key, position);
    if (albumPositions.size > 80) albumPositions.delete(albumPositions.keys().next().value);
  }
  history.replaceState({ ...history.state, ...position }, '');
}

export function navigate(values, { replace = false, clean = false, fromLobby = false, combination = null, outputKey = null } = {}) {
  wallKey = undefined;
  route = scopedRoute({ ...(clean ? { ...routeDefaults, rating: route.rating } : route), ...values });
  const filter = locationFilter();
  const position = fromLobby && albumPositions.get(albumKey());
  history[replace ? 'replaceState' : 'pushState']({
    scroll: 0, batches: 1, ...position, combination, outputKey, locationFilter: filter,
    fromLobby: fromLobby || (replace && Boolean(history.state?.fromLobby))
  }, '', routeURL(filter));
  emit('route', history.state);
}

export const overlayLabels = { off: '关闭', compact: '精简', detailed: '详细' };

export function cycleOverlay() {
  const modes = choices.overlay;
  setPreference('overlay', modes[(modes.indexOf(prefs.overlay) + 1) % modes.length]);
}

export function hasFilters() {
  return Object.keys(filters).some(key => key !== 'mode' && route[key]);
}

export function resetFilters() {
  navigate({ ...filters, page: 1 }, { replace: true });
}

// A viewer entry shares its underlying page with the immediately preceding entry.
let wallKey;
const supportsPhoto = () => ['gallery', 'spectrum', 'patterns', 'insights'].includes(route.view);
export function linkPhoto(sha) {
  if (!supportsPhoto() || history.state?.photo === sha) return;
  const target = new URL(location.href);
  target.searchParams.set('photo', sha);
  if (!history.state?.photo) {
    wallKey = crypto.randomUUID();
    history.replaceState({ ...history.state, wallKey }, '');
    history.pushState({ ...history.state, photo: sha }, '', target);
  } else {
    history.replaceState({ ...history.state, photo: sha }, '', target);
  }
}

export function initState() {
  route = readRoute();
  history.scrollRestoration = 'manual';
  const sha = new URLSearchParams(location.search).get('photo');
  const position = history.state ?? { scroll: 0, batches: 1 };
  wallKey = position.wallKey;
  if (supportsPhoto() && /^[a-f0-9]{64}$/.test(sha) && position.photo === sha) {
    history.replaceState(position, '', routeURL() + '&photo=' + sha);
  } else {
    history.replaceState({ ...position, photo: null }, '', routeURL());
    if (/^[a-f0-9]{64}$/.test(sha)) linkPhoto(sha);
  }
  syncLocationURL();
  addEventListener('popstate', () => {
    if (wallKey && history.state?.wallKey === wallKey) {
      emit('photo', history.state.photo);
      return;
    }
    wallKey = history.state?.wallKey;
    route = readRoute();
    syncLocationURL();
    emit('route', history.state ?? {});
  });
}

export function patternParams({ pattern, withinPattern, excludePattern, patternMode, patternThreshold, type, media }) {
  return {
    patternId: pattern, withinPatternId: withinPattern, excludePatternId: excludePattern, patternMode, patternThreshold,
    contentType: type === 'video' || type === 'no-screenshot' ? '' : type,
    omitScreenshots: type === 'no-screenshot' ? 1 : '',
    mediaKind: media || (type === 'video' ? 'video' : type ? 'image' : '')
  };
}

export function collectionParams(collection) {
  return galleryParams({ ...routeDefaults, rating: route.rating, collection });
}

export function galleryParams(routeState = route) {
  const { album, collection, person, event, period, month, sort, order } = routeState;
  return {
    rating: routeState.rating, classification: 'all', albumCategory: album, collectionId: collection, corrections: routeState.corrections,
    personId: person, eventId: event, ...patternParams(routeState), withinDate: period, sortRanked: 1, search: routeState.q, searchMode: routeState.mode,
    ocrPrivacyOnly: routeState.ocr === '1' ? 1 : '', crossFilter: routeState.ocr === 'text' ? 'has_ocr_text' : '',
    judgment: routeState.judgment, sourceApp: routeState.app, sourceApps: routeState.apps, camera: routeState.camera, location: routeState.place, albumLocation: routeState.placeAlbum,
    hasGps: routeState.gps, hasNote: routeState.note, color: routeState.color, dateYear: month.slice(0, 4), dateMonth: month.slice(5),
    sort: sort === 'name' ? 'path-' + order : sort + '_' + order
  };
}

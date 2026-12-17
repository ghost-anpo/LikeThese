import { sourcePicker } from './source-picker.js';
import { api, cancel, latest, url } from './api.js';
import { $, button, node, run, toggle } from './dom.js';
import { navigate, prefs, resetFilters, route, setPreference, types } from './state.js';

const colors = {
  red: ['#d46062', '红'], orange: ['#d88852', '橙'], yellow: ['#d1b44a', '黄'],
  green: ['#62a66e', '绿'], cyan: ['#59a8aa', '青'], blue: ['#5888ce', '蓝'],
  purple: ['#8868ba', '紫'], pink: ['#c674a4', '粉'], bw: ['#9a9a9a', '黑白灰']
};
const fields = { judgment: 'judgment', camera: 'camera', location: 'place', gps: 'gps', month: 'month' };
const search = $('search-input');
const filters = $('filter-panel');
const view = $('view-panel');
let activePanel;
let searchTimer;
let facets;
let facetsRating;
let pendingFacets;
const sources = sourcePicker(names => patch({
  app: names.length === 1 ? names[0] : '', apps: names.length > 1 ? JSON.stringify(names) : ''
}));

export const closeSources = () => sources.close();

function openPanel(name) {
  activePanel = name;
  filters.hidden = name !== 'filters';
  view.hidden = name !== 'view';
  $('float-trigger').setAttribute('aria-expanded', String(!filters.hidden));
  $('view-trigger').setAttribute('aria-expanded', String(!view.hidden));
  if ((!filters.hidden || sources.open) && route.view === 'gallery') run(fetchFacets);
}

export function closeDock() {
  if (sources.close(true)) return true;
  if (!activePanel) return false;
  openPanel(null);
  return true;
}

function expandTools() {
  if (prefs.sidebar < 176) setPreference('sidebar', 212);
}

export function focusSearch() {
  expandTools();
  search.focus();
}

export function stopPendingSearch() {
  clearTimeout(searchTimer);
}

function patch(values) {
  stopPendingSearch();
  navigate({ q: search.value.trim(), ...values, page: 1 }, { replace: true });
}

function applyOptions(id, entries, label, mask = false) {
  const select = $(id);
  select.replaceChildren(new Option(label, ''));
  entries.forEach(([value, name], index) => {
    if (value) select.add(new Option(mask ? '地点 ' + (index + 1) : name, value));
  });
}

function renderFacets() {
  if (!facets || facetsRating !== route.rating) return;
  const [places, dates] = facets;
  sources.load(places.sourceApps || []);
  applyOptions('camera', (places.cameras || []).map((item) => [item.cameraModel, item.cameraModel]), '全部设备');
  applyOptions('location', (places.places || []).map((item) => [item.locationLabel, item.locationLabel]), '全部地点', prefs.shield);
  applyOptions('month', (dates.months || []).map((item) => [
    item.year + '-' + item.month, item.year + ' 年 ' + Number(item.month) + ' 月'
  ]), '全部月份');
}

export function invalidateFacets() {
  cancel('facets');
  pendingFacets = facets = facetsRating = undefined;
  sources.reset();
  for (const id of ['camera', 'location', 'month']) {
    $(id).replaceChildren(new Option('正在加载…', ''));
    $(id).disabled = true;
  }
  if ((!filters.hidden || sources.open) && route.view === 'gallery') run(fetchFacets);
}

async function fetchFacets() {
  const { rating } = route;
  if (facetsRating === rating || pendingFacets?.rating === rating) return;
  const request = { rating };
  pendingFacets = request;
  const controls = ['camera', 'location', 'month'].map(id => $(id));
  for (const control of controls) {
    control.disabled = true;
    control.replaceChildren(new Option('正在加载…', ''));
  }
  try {
    const results = await latest('facets', (signal) => Promise.all([
      api(url('/api/gallery/facets', { rating }), { signal }),
      api(url('/api/gallery/dates', { rating, covers: 0 }), { signal })
    ]));
    if (!results || rating !== route.rating) return;
    facets = results;
    facetsRating = rating;
    renderFacets();
    syncDock();
  } finally {
    if (pendingFacets === request) {
      pendingFacets = undefined;
      if (facetsRating !== rating) sources.reset('加载失败，请重新打开来源应用');
      for (const control of controls) {
        control.disabled = facetsRating !== route.rating;
        if (control.disabled) control.replaceChildren(new Option('重新打开以加载', ''));
      }
    }
  }
}

function syncField(id, value) {
  const select = $(id);
  for (const option of [...select.options]) {
    if (option.dataset.temporary) option.remove();
  }
  if (value && ![...select.options].some((option) => option.value === value)) {
    const entry = new Option(id === 'location' && prefs.shield ? '地点已遮挡' : value, value);
    entry.dataset.temporary = 'true';
    select.add(entry);
  }
  select.value = value;
}

let resultTotal = null;
export function syncDock(total = resultTotal) {
  resultTotal = total;
  if ((pendingFacets || facets) && (pendingFacets?.rating ?? facetsRating) !== route.rating) invalidateFacets();
  search.placeholder = route.mode === 'semantic' ? '描述画面或文字…' : '搜文件名、文字、年份…';
  if (search.value.trim() !== route.q && document.activeElement !== search) search.value = route.q;
  toggle('[data-search-mode]', 'searchMode', route.mode);
  toggle('[data-type]', 'type', route.type || 'all');
  toggle('[data-browse]', 'browse', route.browse);
  toggle('[data-sort]', 'sort', route.sort);
  toggle('[data-color]', 'color', route.color);
  toggle('#quick-fit-pills [data-fit]', 'fit', prefs.fit);
  for (const [id, key] of Object.entries(fields)) syncField(id, route[key]);
  const sourceLabel = sources.sync(total);
  if (!filters.hidden && !facets && !pendingFacets) run(fetchFacets);
  for (const [id, active] of [['ocr-only-btn', route.ocr === '1'], ['text-only-btn', route.ocr === 'text'], ['note-filter', route.note]]) {
    $(id).classList.toggle('active', Boolean(active));
    $(id).setAttribute('aria-pressed', String(Boolean(active)));
  }
  $('sort-dir-btn').textContent = route.order === 'desc' ? '↓ 逆序' : '↑ 顺序';
  const parts = [
    route.q && '“' + route.q + '”', types[route.type], route.ocr && (route.ocr === 'text' ? '含文字' : '文字可能敏感'),
    route.judgment && $('judgment').selectedOptions[0]?.textContent,
    sourceLabel, route.camera, route.place && (prefs.shield ? '地点已遮挡' : route.place),
    route.gps && (route.gps === '1' ? '有定位' : '无定位'), route.month,
    route.note && '有备注', colors[route.color]?.[1]
  ].filter(Boolean);
  $('filter-badge').textContent = parts.length;
  $('filter-badge').hidden = !parts.length;
  $('active-query-pill').hidden = !parts.length;
  $('active-query-label').textContent = [...parts, total == null ? '' : total + ' 张'].filter(Boolean).join(' · ');
}

export function syncDockPrivacy(total) {
  renderFacets();
  syncDock(total);
}

export function initDock() {
  toggle('button[data-workspace]', 'workspace', prefs.workspace);
  openPanel(prefs.workspace === 'organize' ? 'filters' : null);
  for (const control of document.querySelectorAll('button[data-workspace]')) {
    control.addEventListener('click', () => {
      const mode = control.dataset.workspace;
      setPreference('workspace', mode);
      $('sidebar').scrollTop = 0;
      toggle('button[data-workspace]', 'workspace', mode);
      if (mode === 'organize') expandTools();
      openPanel(mode === 'organize' ? 'filters' : null);
      if (route.view !== 'gallery') navigate({ view: 'gallery' }, { clean: true });
    });
  }
  $('expand-tools').addEventListener('click', () => { expandTools(); openPanel('filters'); });
  $('float-trigger').addEventListener('click', () => openPanel(filters.hidden ? 'filters' : null));
  $('view-trigger').addEventListener('click', () => openPanel(view.hidden ? 'view' : null));
  sources.init(() => run(fetchFacets));
  search.addEventListener('compositionstart', stopPendingSearch);
  search.addEventListener('compositionend', scheduleSearch);
  search.addEventListener('input', scheduleSearch);
  function scheduleSearch(event) {
    if (event.isComposing) return;
    stopPendingSearch();
    searchTimer = setTimeout(() => patch({}), 250);
  }
  search.addEventListener('keydown', (event) => {
    if (!event.isComposing && event.key === 'Enter') patch({});
  });
  for (const [selector, key] of [['searchMode', 'mode'], ['type', 'type'], ['browse', 'browse'], ['sort', 'sort']]) {
    const attribute = selector === 'searchMode' ? 'search-mode' : selector;
    document.querySelectorAll('[data-' + attribute + ']').forEach((control) => {
      control.addEventListener('click', () => patch({
        [key]: control.dataset[selector] === 'all' && key === 'type' ? '' : control.dataset[selector]
      }));
    });
  }
  for (const [id, key] of Object.entries(fields)) $(id).addEventListener('change', () => patch({ [key]: $(id).value }));
  $('colors').replaceChildren(...Object.entries(colors).map(([key, [color, label]]) => {
    const dot = button('', () => patch({ color: route.color === key ? '' : key }), 'color-dot');
    dot.dataset.color = key;
    dot.style.setProperty('--swatch', color);
    dot.title = label;
    dot.setAttribute('aria-label', label);
    return dot;
  }));
  for (const [id, value] of [['text-only-btn', 'text'], ['ocr-only-btn', '1']]) {
    $(id).addEventListener('click', () => patch({ ocr: route.ocr === value ? '' : value }));
  }
  $('note-filter').addEventListener('click', () => patch({ note: route.note ? '' : '1' }));
  $('sort-dir-btn').addEventListener('click', () => patch({ order: route.order === 'desc' ? 'asc' : 'desc' }));
  $('active-query-edit').addEventListener('click', () => route.q ? focusSearch() : openPanel('filters'));
  for (const id of ['clear-filters', 'active-query-clear']) $(id).addEventListener('click', () => {
    stopPendingSearch();
    search.value = '';
    resetFilters();
  });
  document.querySelectorAll('#quick-fit-pills [data-fit]').forEach((control) =>
    control.addEventListener('click', () => setPreference('fit', control.dataset.fit)));
}

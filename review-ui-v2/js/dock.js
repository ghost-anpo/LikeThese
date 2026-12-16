import { api, cancel, latest, url } from './api.js';
import { $, button, run, toggle } from './dom.js';
import { navigate, prefs, resetFilters, route, setPreference, types } from './state.js';

const colors = {
  red: ['#d46062', '红'], orange: ['#d88852', '橙'], yellow: ['#d1b44a', '黄'],
  green: ['#62a66e', '绿'], cyan: ['#59a8aa', '青'], blue: ['#5888ce', '蓝'],
  purple: ['#8868ba', '紫'], pink: ['#c674a4', '粉'], bw: ['#9a9a9a', '黑白灰']
};
const fields = { 'source-app': 'app', camera: 'camera', location: 'place', gps: 'gps', month: 'month' };
const search = $('search-input');
const column = $('float-column');
const rail = [...column.querySelectorAll('.rail-item')];
const options = $('filter-options');
let closeTimer;
let searchTimer;
let facets;
let facetsRating;
let pendingFacets;

function setStrip(name) {
  if (!options.hidden && name !== 'filter') return;
  clearTimeout(closeTimer);
  column.classList.add('expanded');
  $('float-trigger').setAttribute('aria-expanded', 'true');
  rail.forEach((item) => {
    const open = item.dataset.flyout === name;
    item.classList.toggle('open', open);
    item.querySelector('.flyout-strip').inert = !open;
    item.querySelector('.rail-btn').setAttribute('aria-expanded', String(open));
  });
  if (name !== 'filter') showMore(false);
  else run(fetchFacets);
}

export function closeDock() {
  clearTimeout(closeTimer);
  column.classList.remove('expanded');
  $('float-trigger').setAttribute('aria-expanded', 'false');
  $('float-trigger').blur();
  rail.forEach((item) => {
    item.classList.remove('open');
    item.querySelector('.flyout-strip').inert = true;
    item.querySelector('.rail-btn').setAttribute('aria-expanded', 'false');
  });
  showMore(false);
}

function scheduleClose() {
  clearTimeout(closeTimer);
  if (!options.hidden) return;
  closeTimer = setTimeout(() => {
    if (document.activeElement !== search && !options.contains(document.activeElement) && !column.matches(':hover')) closeDock();
  }, 190);
}

export function focusSearch() {
  setStrip('search');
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
  applyOptions('source-app', (places.sourceApps || []).map((item) => [item.sourceApp, item.sourceApp]), '全部来源');
  applyOptions('camera', (places.cameras || []).map((item) => [item.cameraModel, item.cameraModel]), '全部设备');
  applyOptions('location', (places.places || []).map((item) => [item.locationLabel, item.locationLabel]), '全部地点', prefs.shield);
  applyOptions('month', (dates.months || []).map((item) => [
    item.year + '-' + item.month, item.year + ' 年 ' + Number(item.month) + ' 月'
  ]), '全部月份');
}

export function invalidateFacets() {
  cancel('facets');
  pendingFacets = facets = facetsRating = undefined;
  for (const id of ['source-app', 'camera', 'location', 'month']) {
    $(id).replaceChildren(new Option('正在加载…', ''));
    $(id).disabled = true;
  }
  if (!options.hidden) run(fetchFacets);
}

async function fetchFacets() {
  const { rating } = route;
  if (facetsRating === rating || pendingFacets?.rating === rating) return;
  const request = { rating };
  pendingFacets = request;
  const controls = ['source-app', 'camera', 'location', 'month'].map(id => $(id));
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
      for (const control of controls) {
        control.disabled = facetsRating !== route.rating;
        if (control.disabled) control.replaceChildren(new Option('重新打开以加载', ''));
      }
    }
  }
}

function showMore(open) {
  options.hidden = !open;
  $('more-filters').setAttribute('aria-expanded', String(open));
  $('more-filters').textContent = open ? '更多 ▴' : '更多 ▾';
  if (open) run(fetchFacets);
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

export function syncDock(total = null) {
  if ((pendingFacets || facets) && (pendingFacets?.rating ?? facetsRating) !== route.rating) invalidateFacets();
  search.placeholder = route.mode === 'semantic' ? '描述画面或输入图片中的文字…' : '搜索文件名、截图文字或年份…';
  if (search.value.trim() !== route.q && document.activeElement !== search) search.value = route.q;
  toggle('[data-search-mode]', 'searchMode', route.mode);
  toggle('[data-type]', 'type', route.type || 'all');
  toggle('[data-browse]', 'browse', route.browse);
  toggle('[data-sort]', 'sort', route.sort);
  toggle('[data-color]', 'color', route.color);
  toggle('#quick-fit-pills [data-fit]', 'fit', prefs.fit);
  for (const [id, key] of Object.entries(fields)) syncField(id, route[key]);
  for (const [id, active] of [['ocr-only-btn', route.ocr], ['note-filter', route.note]]) {
    $(id).classList.toggle('active', Boolean(active));
    $(id).setAttribute('aria-pressed', String(Boolean(active)));
  }
  $('sort-dir-btn').textContent = route.order === 'desc' ? '↓ 逆序' : '↑ 顺序';
  const parts = [
    route.q && '“' + route.q + '”', types[route.type], route.ocr && '有文字线索',
    route.app, route.camera, route.place && (prefs.shield ? '地点已遮挡' : route.place),
    route.gps && (route.gps === '1' ? '有定位' : '无定位'), route.month,
    route.note && '有备注', colors[route.color]?.[1]
  ].filter(Boolean);
  $('filter-badge').textContent = parts.length;
  $('filter-badge').hidden = !parts.length;
  $('active-query-pill').hidden = !parts.length;
  $('active-query-label').textContent = [...parts, total == null ? '' : total + ' 张'].filter(Boolean).join(' · ');
  rail[0].classList.toggle('active-filter', Boolean(route.q));
  rail[1].classList.toggle('active-filter', parts.length > Number(Boolean(route.q)));
}

export function syncDockPrivacy(total) {
  renderFacets();
  syncDock(total);
}

export function initDock() {
  const trigger = $('float-trigger');
  trigger.addEventListener('click', () => setStrip());
  column.addEventListener('mouseenter', () => {
    clearTimeout(closeTimer);
    column.classList.add('expanded');
    trigger.setAttribute('aria-expanded', 'true');
  });
  column.addEventListener('mouseleave', scheduleClose);
  column.querySelector('.overlay-trigger').addEventListener('mouseenter', () => setStrip());
  column.addEventListener('focusout', scheduleClose);
  rail.forEach((item) => {
    item.querySelector('.flyout-strip').inert = true;
    item.addEventListener('mouseenter', () => setStrip(item.dataset.flyout));
    item.querySelector('.rail-btn').addEventListener('click', () => setStrip(item.dataset.flyout));
  });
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
  $('ocr-only-btn').addEventListener('click', () => patch({ ocr: route.ocr ? '' : '1' }));
  $('note-filter').addEventListener('click', () => patch({ note: route.note ? '' : '1' }));
  $('more-filters').addEventListener('click', () => {
    showMore(options.hidden);
    if (options.hidden) scheduleClose();
  });
  document.addEventListener('pointerdown', (event) => {
    if (options.hidden || options.contains(event.target) || event.target.closest('[data-flyout="filter"]')) return;
    closeDock();
  });
  $('sort-dir-btn').addEventListener('click', () => patch({ order: route.order === 'desc' ? 'asc' : 'desc' }));
  $('active-query-edit').addEventListener('click', () => route.q ? focusSearch() : setStrip('filter'));
  for (const id of ['clear-filters', 'active-query-clear']) $(id).addEventListener('click', () => {
    stopPendingSearch();
    search.value = '';
    resetFilters();
  });
  document.querySelectorAll('#quick-fit-pills [data-fit]').forEach((control) =>
    control.addEventListener('click', () => setPreference('fit', control.dataset.fit)));
}

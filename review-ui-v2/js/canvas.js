import { bindPhotoActions } from './photo-cards.js';
import { api, cancel, latest, thumbnail, url } from './api.js';
import { bindContextMenu, closeContextMenu } from './context-menu.js';
import { $, button, fileName, node, ocrClue, protectedItem, run, toast } from './dom.js';
import { galleryParams, hasFilters, resetFilters, navigate, prefs, rememberPosition, route } from './state.js';
import { analysis, assetDate, assetSizeParts, categoryName, deviceInfo, ratingName, scoreText } from './metadata.js';
import { spectrumParams, spectrumProgress } from './spectrum.js';
import { invalidateFacets, syncDock, syncDockPrivacy } from './dock.js';
import { hideOverview, inCollection, redrawOverview, initOverview, gridHit, gridStroke, refreshGridSelection, gridRanges, showGrid, resizeGrid, currentAnchor } from './overview.js';

import { displayBulk, initBulk } from './bulk.js';

const pageSize = 60;
const spectrumVisible = () => route.view === 'spectrum';
const wallVisible = () => spectrumVisible() || route.view === 'gallery';
const grid = $('photo-grid');
const scroller = $('canvas-wrap');
const more = $('load-more');
const earlier = $('load-earlier');
let start = 0;
let saveScroll;
const selected = new Set();
let items = [];
let anchor;
let total = null;
let batches = 0;
let cursor;
let busy = false;
let retryRequired = false;
let lastScrollTop = 0;
const loadedShas = new Set();
let selectionMode = false;
let actions;
let restoreSequence = 0;
let restoring = false;
let locationRequest;

function isVideo(item) {
  return /\.(mov|mp4|m4v|avi|mkv|webm|wmv|mts|m2ts|3gp|mpeg|mpg)$/i.test(item.extension || fileName(item));
}

function cardKind(item) {
  if (isVideo(item)) return 'video';
  const kind = item.organization?.category || item.standard?.contentType || item.model?.contentType;
  return kind || 'unknown';
}

function rowName(item, masked) {
  return masked ? '已遮挡的图片' : fileName(item) || '未命名图片';
}

function mediaRatio(item) {
  const ratio = Number(item.width || item.metadata?.width) / Number(item.height || item.metadata?.height);
  return Number.isFinite(ratio) && ratio > 0 ? (spectrumVisible() ? ratio : Math.min(2.4, Math.max(0.48, ratio))) : 4 / 3;
}

function paintOverlay(media, item) {
  media.querySelector('.thumb-overlay')?.remove();
  if (prefs.overlay === 'off' || (prefs.shield && protectedItem(item))) return;
  const overlay = node('span', 'thumb-overlay');
  overlay.setAttribute('aria-hidden', 'true');
  const caption = node('span', 'thumb-caption');
  caption.append(node('strong', '', fileName(item) || '未命名图片'));
  const date = assetDate(item);
  if (date) {
    const time = node('time', 'thumb-date', date.value.slice(2));
    time.dateTime = date.value;
    caption.append(time);
  }
  caption.append(node('span', 'thumb-kind', categoryName(item)));
  if (prefs.overlay === 'detailed') {
    const marks = node('span', 'thumb-marks');
    const aesthetic = scoreText(analysis(item, 'aesthetic_quality')?.result?.aestheticScore);
    for (const label of [ratingName(item), aesthetic && '美感 ' + aesthetic].filter(Boolean)) {
      marks.append(node('span', '', label));
    }
    if (marks.childElementCount) overlay.append(marks);
    const facts = node('span', 'thumb-facts');
    facts.append(...assetSizeParts(item).map((part) => node('span', '', part)));
    if (facts.childElementCount) caption.append(facts);
    const extra = [deviceInfo(item), item.hasNote && '有备注', ocrClue(item) && '文字线索'].filter(Boolean);
    if (extra.length) caption.append(node('span', 'thumb-extra', extra.join(' · ')));
  }
  overlay.append(caption);
  media.append(overlay);
}

export function setCanvasNote(sha, hasNote) {
  const item = items.find((entry) => entry.sha256 === sha);
  if (!item) return;
  item.hasNote = hasNote;
  syncCanvasOverlays();
}

export function syncCanvasOverlays() {
  if (inCollection()) return redrawOverview(true);
  const bySha = new Map(items.map((item) => [item.sha256, item]));
  for (const card of grid.querySelectorAll('.photo-card')) {
    const item = bySha.get(card.dataset.sha);
    if (item) paintOverlay(card.querySelector('.photo-media'), item);
  }
}

function card(item, virtual = false) {
  const element = button('', event => activate(item, event, element), 'photo-card');
  element.dataset.sha = item.sha256;
  element.addEventListener('keydown', event => {
    if (event.altKey || event.metaKey || event.ctrlKey || event.isComposing) return;
    if (event.key === ' ') {
      event.preventDefault();
      if (!event.repeat) selectItem(item.sha256, { range: event.shiftKey });
    } else if (event.key === 'Enter' && selectionMode) {
      event.preventDefault();
      if (!event.repeat) actions.openViewer(item, items, element);
    } else if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      // The virtual wall mounts cards in scroll order, not necessarily photo order.
      const index = items.findIndex(entry => entry.sha256 === item.sha256);
      const neighbor = items[index + (event.key === 'ArrowRight' ? 1 : -1)];
      if (index < 0 || !neighbor) return;
      const next = element.parentElement.querySelector('.photo-card[data-sha="' + neighbor.sha256 + '"]');
      if (!next) return;
      event.preventDefault();
      next.focus({ preventScroll: true });
      next.scrollIntoView({ block: 'nearest', inline: 'nearest' });
      if (event.shiftKey) {
        anchor ??= item.sha256;
        selectItem(next.dataset.sha, { range: true });
      }
    }
  });
  const taken = item.metadata?.taken_at || item.takenAt;
  element.dataset.month = route.sort !== 'mtime' && taken ? taken.slice(0, 7)
    : item.mtimeNs > 0 ? new Date(item.mtimeNs / 1e6).toISOString().slice(0, 7) : '';
  element.dataset.ratio = mediaRatio(item);
  element.dataset.kind = cardKind(item);
  element.dataset.rating = item.visualRating || (protectedItem(item) ? 'private' : 'safe');
  element.dataset.ocrPrivacy = String(Number(ocrClue(item)));
  const masked = prefs.shield && protectedItem(item);
  element.setAttribute('aria-label', rowName(item, masked));
  const media = node('span', 'photo-media');
  if (!virtual) {
    const image = node('img');
    image.alt = '';
    image.loading = 'lazy';
    image.decoding = 'async';
    image.src = thumbnail(item.sha256);
    image.addEventListener('error', () => { image.hidden = true; media.classList.add('missing-thumb'); });
    media.append(image);
  }
  if (element.dataset.kind === 'video') {
    const duration = Number(item.durationSeconds);
    const label = duration > 0 ? Math.floor(duration / 60) + ':' + String(Math.floor(duration % 60)).padStart(2, '0') : '视频';
    media.append(node('span', 'vid-badge', label));
  }
  paintOverlay(media, item);
  if (protectedItem(item)) media.append(node('span', 'shield-overlay', ocrClue(item) ? '文字里可能有隐私' : '已遮挡'));
  if (item.palette?.length) {
    const strip = node('span', 'spectrum-strip');
    strip.setAttribute('aria-hidden', 'true');
    for (const color of item.palette) {
      const swatch = node('span');
      swatch.style.backgroundColor = color.hex;
      swatch.style.flexGrow = color.weight;
      strip.append(swatch);
    }
    media.append(strip, node('span', 'spectrum-score', '纯度 ' + Math.round(item.purityScore * 100) + '%'));
  }
  element.append(media, node('span', 'sel-check', '✓'));
  if (grid.dataset.browse === 'list') {
    element.append(node('span', 'photo-row-name', rowName(item, masked)),
      node('span', 'photo-row-meta photo-row-date', item.takenAt?.slice(0, 10) || '日期未知'));
  }
  bindPhotoActions(element, item, {
    open: () => actions.openViewer(item, items, element),
    extra: event => [
      ['多选此项', () => selectItem(item.sha256, { force: true })],
      ...rangeEntries(event),
      ['改分类', () => actions.chooseCategory([item.sha256])],
      ['设为安全', () => actions.privacy([item.sha256], 'normal')],
      ['设为私密', () => actions.privacy([item.sha256], 'nsfw')],
      ['找相似', () => actions.similar(item)],
    ],
  });
  return element;
}

let layoutFrame;
let layoutWidth;

export function scheduleCanvasLayout() {
  if (inCollection()) return resizeGrid();
  cancelAnimationFrame(layoutFrame);
  layoutFrame = requestAnimationFrame(layoutCanvas);
}

function layoutCanvas({ tail } = {}) {
  if (!wallVisible() || grid.closest('[hidden]')) return;
  const active = grid.dataset.browse === 'grid' && (spectrumVisible() || (prefs.justified && prefs.fit !== 'cover'));
  const wasActive = grid.classList.contains('justified-grid');
  if (!active && !wasActive) return;
  // Only the unfinished last row can change when appending another page.
  const partial = active && wasActive && tail?.classList.contains('justified-row');
  const cards = [];
  if (partial) {
    cards.push(...tail.children);
    for (let next = tail.nextElementSibling; next; next = next.nextElementSibling) cards.push(next);
  } else cards.push(...grid.querySelectorAll('.photo-card'));
  const width = grid.clientWidth;
  if (!width) return;
  const canvasTop = scroller.getBoundingClientRect().top;
  const anchor = cards.find((card) => card.getBoundingClientRect().bottom > canvasTop);
  const top = anchor?.getBoundingClientRect().top;
  const focused = grid.contains(document.activeElement) ? document.activeElement : null;
  grid.classList.toggle('justified-grid', active);
  if (!active) grid.replaceChildren(...cards);
  else {
    const fragment = document.createDocumentFragment();
    let row = [];
    let ratioSum = 0;
    const targetHeight = prefs.thumb * 0.75;
    const available = () => width - prefs.gap * (row.length - 1);
    function appendRow(last) {
      if (!row.length) return;
      const height = last ? Math.min(targetHeight, available() / ratioSum) : available() / ratioSum;
      const group = node('div', 'justified-row');
      group.style.gridTemplateColumns = row.map((card) => Number(card.dataset.ratio) * height + 'px').join(' ');
      group.style.height = height + 'px';
      group.append(...row);
      fragment.append(group);
      row = [];
      ratioSum = 0;
    }
    for (const card of cards) {
      const ratio = Number(card.dataset.ratio);
      if (row.length && (ratioSum + ratio) * targetHeight + prefs.gap * row.length > width) {
        const before = Math.abs(available() / ratioSum - targetHeight);
        const after = Math.abs((available() - prefs.gap) / (ratioSum + ratio) - targetHeight);
        if (before < after) appendRow(false);
      }
      row.push(card);
      ratioSum += ratio;
      if (ratioSum * targetHeight >= available()) appendRow(false);
    }
    appendRow(true);
    if (partial) tail.replaceWith(fragment);
    else grid.replaceChildren(fragment);
  }
  if (anchor && top != null && !restoring) {
    scroller.scrollTop += anchor.getBoundingClientRect().top - top;
    lastScrollTop = scroller.scrollTop;
  }
  focused?.focus({ preventScroll: true });
}

const changedByBrush = new Set();
let brushFrame;
let selectionRevision = 0;
function updateSelection(changed) {
  selectionRevision++;
  displayBulk(selected, selectionMode);
  if (inCollection()) return refreshGridSelection(changed);
  for (const element of grid.querySelectorAll('[data-sha]')) {
    const marked = selected.has(element.dataset.sha);
    element.classList.toggle('selected', marked);
    if (selectionMode) element.setAttribute('aria-pressed', String(marked));
    else element.removeAttribute('aria-pressed');
  }
}

function selectItem(sha, { range = false, force = false } = {}) {
  selectionMode = true;
  if (range) {
    if (!loadedShas.has(anchor)) anchor = sha;
    const start = items.findIndex(item => item.sha256 === anchor);
    const end = items.findIndex(item => item.sha256 === sha);
    for (let i = Math.min(start, end); i <= Math.max(start, end); i++) selected.add(items[i].sha256);
  } else {
    if (selected.has(sha) && !force) selected.delete(sha);
    else selected.add(sha);
    anchor = sha;
  }
  updateSelection(range ? undefined : [sha]);
}

let brush;

function bindMiddleSelection() {
  function hit(event) {
    if (inCollection()) return items[gridHit(event)]?.sha256;
    return event.target.closest('.photo-card')?.dataset.sha;
  }
  function paint(sha) {
    if (!sha || selected.has(sha) === brush.add) return;
    if (brush.add) selected.add(sha);
    else selected.delete(sha);
    anchor = sha;
    selectionMode = true;
    changedByBrush.add(sha);
    if (!brushFrame) brushFrame = requestAnimationFrame(() => {
      brushFrame = 0;
      updateSelection(changedByBrush);
      changedByBrush.clear();
    });
  }
  scroller.addEventListener('mousedown', event => {
    if (event.button !== 1 || !wallVisible()) return;
    const sha = hit(event);
    if (!sha) return;
    event.preventDefault();
    brush = { add: !selected.has(sha), x: event.clientX, y: event.clientY };
    paint(sha);
  });
  scroller.addEventListener('mousemove', event => {
    if (!brush) return;
    if (!(event.buttons & 4)) { brush = null; return; }
    if (inCollection()) gridStroke(brush, event, paint);
    else paint(hit(event));
    brush.x = event.clientX;
    brush.y = event.clientY;
  });
  scroller.addEventListener('auxclick', event => {
    if (event.button === 1 && hit(event)) event.preventDefault();
  });
  window.addEventListener('mouseup', event => { if (event.button === 1) brush = null; });
  window.addEventListener('blur', () => { brush = null; });
}

export function clearSelection() {
  brush = null;
  cancelAnimationFrame(brushFrame);
  brushFrame = 0;
  changedByBrush.clear();
  const wasSelecting = selectionMode;
  selectionMode = false;
  selected.clear();
  anchor = '';
  updateSelection();
  return wasSelecting;
}

function rangeEntries(event) {
  if (!wallVisible() || !items.length) return [];
  const ranges = inCollection() ? gridRanges(event ? gridHit(event) : -1)
    : [['已加载', items.map(item => item.sha256)]];
  const version = restoreSequence;
  return ranges.map(([label, ids]) => ['选中' + label + ' · ' + ids.length.toLocaleString() + ' 张', () => {
    if (version !== restoreSequence) return;
    if (label === '当前屏幕') ids = gridRanges()[0]?.[1] || [];
    if (!ids.length) return;
    selected.clear();
    anchor = ids[0];
    for (const sha of ids) selected.add(sha);
    selectionMode = selected.size > 0;
    updateSelection();
  }]);
}

function activate(item, event, trigger) {
  if (selectionMode || event.ctrlKey || event.metaKey || event.shiftKey) {
    selectItem(item.sha256, { range: event.shiftKey });
  } else {
    anchor = item.sha256;
    actions.openViewer(item, items, trigger);
  }
}

function entryStub(sha256) {
  return { sha256, visualRating: 'private', stub: true };
}

// Page metadata can arrive after the order changes. Never attach it to a different picture.
const detailPages = new Set();
let pendingPage;
function loadDetails(first, end) {
  const size = 120;
  let offset = Math.floor(first / size) * size;
  while (offset < end && detailPages.has(offset)) offset += size;
  if (offset >= end || pendingPage === offset) return;
  pendingPage = offset;
  const version = restoreSequence;
  run(async () => {
    try {
      const page = await latest('grid-details', signal => query(signal, { offset, limit: size, skipTotal: 1 }));
      if (!page || version !== restoreSequence) return;
      page.items.forEach((item, i) => {
        if (items[offset + i]?.sha256 === item.sha256) items[offset + i] = item;
      });
      detailPages.add(offset);
      if (detailPages.size > 8) {
        const oldest = detailPages.values().next().value;
        detailPages.delete(oldest);
        for (let i = oldest; i < Math.min(items.length, oldest + size); i++) items[i] = entryStub(items[i].sha256);
      }
      redrawOverview();
    } finally {
      if (version === restoreSequence && pendingPage === offset) pendingPage = undefined;
    }
  });
}

function entryTitle() {
  return prefs.shield && (route.event || route.placeAlbum) ? '地点已遮挡' : route.title;
}

function updateChrome() {
  if (spectrumVisible()) {
    $('crumb-pill').hidden = true;
    $('active-query-label').closest('.active-query-pill').hidden = true;
    return;
  }
  syncDock(total);
  $('crumb-pill').hidden = !(route.title || route.period || route.focus);
  $('crumb-label').textContent = route.title ? (route.person ? '人物 · ' : '相册 · ') + entryTitle()
    : route.focus ? '定位图片' : route.period === 'unknown' ? '日期未知' : route.period.split(':').at(-1);
  $('crumb-count').textContent = total == null ? '' : '(' + total + ' 张)';
}

function showEmpty(unavailable = false) {
  const status = $('canvas-status');
  if ($('library-trigger').dataset.empty === 'true') {
    setStatus('添加本地文件夹后会自动扫描，原图留在原处。');
    status.append(button('添加图库', () => {
      if ($('library-panel').hidden) $('library-trigger').click();
      $('library-form').elements.path.focus();
    }, 'cap-btn'));
    return;
  }
  if (unavailable) {
    setStatus('画面和文字搜索尚未就绪');
    if (route.q && route.mode === 'semantic') {
      status.append(button('改用关键词', () => navigate({ mode: 'keyword', page: 1 }, { replace: true }), 'cap-btn'));
    }
    status.append(button('图库状况', () => navigate({ view: 'tasks' }, { clean: true }), 'cap-btn'));
  } else if (hasFilters()) {
    setStatus('当前范围内没有符合条件的图片');
    status.append(button('清除筛选', resetFilters, 'cap-btn'));
  } else {
    setStatus(route.rating === 'safe'
      ? '暂无可显示的图片。扫描和分级需要时间，未分级图片可能已隐藏。'
      : '当前范围内还没有可显示的图片');
    status.append(button('查看扫描和插件', () => navigate({ view: 'tasks' }, { clean: true }), 'cap-btn'));
    if (route.rating === 'safe') status.append(button('分级设置', () => $('open-settings').click(), 'cap-btn'));
  }
}

function setStatus(message = '') {
  $('canvas-status').textContent = message;
  $('canvas-status').hidden = !message;
}

function nextPage(result, previous) {
  if (result.nextCursor && result.nextCursor !== previous?.cursor) return { cursor: result.nextCursor };
  if (Number.isInteger(result.nextOffset) && result.nextOffset > (previous?.offset ?? 0)) {
    return { offset: result.nextOffset };
  }
  return null;
}

function appendBatch(result, previous = cursor) {
  const newItems = [];
  for (const item of result.items || []) {
    if (loadedShas.has(item.sha256)) continue;
    loadedShas.add(item.sha256);
    newItems.push(item);
  }
  items.push(...newItems);
  grid.append(...newItems.map(item => card(item)));
  total = result.total ?? total ?? 0;
  cursor = newItems.length ? nextPage(result, previous) : null;
  batches++;
  updateChrome();
  if (selectionMode) updateSelection();
}

function renderTimeline(result) {
  total = result.resultCount;
  const entries = [...result.months];
  if (route.order === 'asc') entries.reverse();
  const make = (entry, title, period) => {
    const tile = button('', () => navigate({ browse: 'grid', page: 1, period }), 'album-tile');
    const meta = node('span', 'album-meta');
    meta.append(node('strong', '', title), node('span', '', entry.count + ' 张'));
    if (entry.coverSha256) {
      const img = node('img');
      img.alt = '';
      if (entry.coverSensitive) img.classList.add('sensitive-thumb');
      img.loading = 'lazy';
      img.src = thumbnail(entry.coverSha256);
      tile.append(img);
    }
    tile.append(meta);
    return tile;
  };
  if (result.unknown && route.sort !== 'mtime') entries.push({ count: result.unknown, coverSha256: result.unknownCoverSha256, coverSensitive: result.unknownCoverSensitive });
  grid.replaceChildren(...entries.map((entry) => entry.year
    ? make(entry, entry.year + ' 年 ' + Number(entry.month) + ' 月',
      (route.sort === 'mtime' ? 'mtime:' : 'taken:') + entry.year + '-' + entry.month)
    : make(entry, '日期未知', 'unknown')));
  updateChrome();
}

function query(signal, extra = {}) {
  if (spectrumVisible()) return api(url('/api/spectrum', { ...spectrumParams(), limit: pageSize, ...extra }), { signal });
  return api(url('/api/gallery', { ...galleryParams(), limit: pageSize, ...extra, skipTotal: extra.cursor ? 1 : '' }), { signal });
}

function showMore() {
  more.hidden = inCollection() || !wallVisible() || grid.dataset.browse !== 'grid' || !cursor;
  earlier.hidden = inCollection() || !start;
  more.disabled = busy;
  more.setAttribute('aria-busy', String(busy));
  more.textContent = busy ? '加载中…' : retryRequired ? '重试加载' : '加载更多';
}

function persistPosition() {
  if (!restoring && !inCollection()) rememberPosition(scroller.scrollTop, batches, start);
}

function fillGrid() {
  loadNearBottom(scroller.clientHeight);
}

function loadNearBottom(distance) {
  if (!restoring && !inCollection() && !retryRequired && wallVisible() && grid.dataset.browse === 'grid'
      && scroller.scrollHeight - scroller.clientHeight - scroller.scrollTop <= distance) {
    run(loadMore);
  }
}

function onCanvasScroll() {
  if (inCollection() || !wallVisible()) return;
  const top = scroller.scrollTop;
  const movedDown = top > lastScrollTop;
  lastScrollTop = top;
  clearTimeout(saveScroll);
  saveScroll = setTimeout(persistPosition, 140);
  if (movedDown) loadNearBottom(scroller.clientHeight * 4);
  else if (start && top < scroller.clientHeight && !restoring) run(loadEarlier);
}

async function loadEarlier() {
  if (!start || busy || inCollection()) return;
  busy = true;
  const version = restoreSequence;
  const offset = Math.max(0, start - pageSize);
  try {
    const page = await latest('canvas-more', signal => query(signal, { offset }));
    if (!page || version !== restoreSequence) return;
    const fresh = page.items.filter(item => !loadedShas.has(item.sha256));
    const first = grid.querySelector('.photo-card');
    const top = first?.getBoundingClientRect().top;
    fresh.forEach(item => loadedShas.add(item.sha256));
    items.unshift(...fresh);
    grid.prepend(...fresh.map(item => card(item)));
    if (selectionMode) updateSelection();
    start = offset;
    batches++;
    earlier.hidden = !start || inCollection();
    layoutCanvas();
    if (first) scroller.scrollTop += first.getBoundingClientRect().top - top;
    persistPosition();
  } finally {
    if (version === restoreSequence) busy = false;
  }
}

function onCanvasWheel(event) {
  if (event.defaultPrevented || event.ctrlKey || event.shiftKey || event.deltaY <= Math.abs(event.deltaX)
      || event.target.closest('input, select, textarea, [contenteditable]')) return;
  // At the lower scroll limit another wheel tick need not produce a scroll event.
  loadNearBottom(1);
}

async function loadMore() {
  if (busy || !cursor || more.hidden) return;
  const version = restoreSequence;
  const previous = cursor;
  busy = true;
  retryRequired = false;
  setStatus();
  showMore();
  try {
    const limit = grid.clientHeight < scroller.clientHeight && !spectrumVisible() ? pageSize * 3 : pageSize;
    const result = await latest('canvas-more', (signal) => query(signal, { ...previous, limit }));
    if (result && version === restoreSequence) {
      const tail = grid.lastElementChild;
      appendBatch(result, previous);
      batches += Math.max(0, Math.ceil(result.items.length / pageSize) - 1);
      layoutCanvas({ tail });
      if (!cursor) {
        setStatus(nextPage(result) ? '加载不下去了，刷新一下试试' : '没有更多了');
      }
      persistPosition();
    }
  } catch (error) {
    if (version === restoreSequence) {
      retryRequired = true;
      setStatus(error.message);
    }
  } finally {
    if (version === restoreSequence) {
      busy = false;
      lastScrollTop = scroller.scrollTop;
      showMore();
      if (cursor && grid.clientHeight < scroller.clientHeight) loadNearBottom(100);
    }
  }
}

export function leaveCanvas({ keepSelection = false } = {}) {
  clearTimeout(saveScroll);
  earlier.hidden = true;
  ++restoreSequence;
  hideOverview();
  cancel('grid-details');
  cancel('linked-photo');
  cancel('selection-scope');
  detailPages.clear();
  pendingPage = undefined;
  restoring = false;
  cancel('canvas');
  cancel('canvas-more');
  if (!keepSelection) clearSelection();
  closeContextMenu();
}

export async function refreshScannedFiles(done) {
  if (route.view !== 'gallery') return;
  if (busy || restoring || selectionMode || scroller.scrollTop || $('viewer').open) {
    if (done) toast('扫描结束', { label: '刷新图库', operation: () => actions.refreshCurrent() });
    return;
  }
  await loadCanvas({ gridAnchor: currentAnchor() });
}

export async function refreshCanvasRatings() {
  invalidateFacets();
  const previous = [...selected];
  const previousAnchor = anchor;
  const version = restoreSequence + 1;
  const loading = loadCanvas(history.state || {});
  const revision = selectionRevision;
  await loading;
  if (restoreSequence !== version || revision !== selectionRevision || !previous.length) return;
  // Only paged layouts can have a selection outside the loaded cards.
  let eligible = loadedShas;
  if (route.view === 'gallery' && !inCollection() && route.browse !== 'timeline' &&
      previous.some(sha => !loadedShas.has(sha))) {
    const scope = await latest('selection-scope', signal =>
      api(url('/api/gallery', { ...galleryParams(), overview: 1 }), { signal }));
    if (!scope || restoreSequence !== version || revision !== selectionRevision) return;
    eligible = new Set(scope.sha256s);
  }
  for (const sha of previous) if (eligible.has(sha)) selected.add(sha);
  if (eligible.has(previousAnchor)) anchor = previousAnchor;
  selectionMode = selected.size > 0;
  updateSelection();
}

// Only a layout change inside the same gallery can carry off-page IDs.
export function changeGridLayout(position = history.state || {}) {
  return renderCanvas(position, true);
}

export function loadCanvas(position = {}) {
  return renderCanvas(position, false);
}

async function renderCanvas(position, keepSelection) {
  leaveCanvas({ keepSelection });
  const version = restoreSequence;
  restoring = true;
  busy = false;
  retryRequired = false;
  more.disabled = false;
  more.hidden = true;
  grid.replaceChildren();
  grid.classList.remove("justified-grid");
  items = [];
  loadedShas.clear();
  total = null;
  batches = 0;
  cursor = null;
  $('canvas-pages').hidden = true;
  updateChrome();
  setStatus();
  if (!position.scroll && (route.collection || route.album || route.placeAlbum || route.event || route.person || route.pattern)) {
    scroller.scrollTop = 0;
    setStatus(route.title ? '正在打开「' + route.title + '」…' : '正在加载图片…');
    const preview = node('span', 'album-row');
    preview.setAttribute('aria-hidden', 'true');
    preview.append(...Array.from({ length: 18 }, () => node('span', 'album-tile album-pending')));
    $('canvas-status').append(preview);
  }
  const browse = spectrumVisible() ? 'grid' : route.browse;
  if (spectrumVisible()) spectrumProgress();
  grid.dataset.browse = browse;
  grid.hidden = false;
  start = browse === 'grid' && !spectrumVisible() ? position.start || 0 : 0;
  try {
    if (browse === 'grid' && !spectrumVisible() && (!prefs.justified || prefs.fit === 'cover' || position.gridAnchor?.zoom)) {
      grid.hidden = true;
      const shas = await showGrid(position);
      if (!shas || version !== restoreSequence) return;
      items = shas.map(entryStub);
      for (const sha of shas) loadedShas.add(sha);
      total = shas.length;
      if (keepSelection && selectionMode) {
        for (const sha of selected) if (!loadedShas.has(sha)) selected.delete(sha);
        if (!loadedShas.has(anchor)) anchor = '';
        selectionMode = selected.size > 0;
        updateSelection();
      }
      updateChrome();
      if (total) setStatus(); else showEmpty();
      locationRequest = '';
      return;
    }
    const result = await latest('canvas', async (signal) => {
      if (browse === 'timeline') {
        return api(url('/api/gallery/dates', { ...galleryParams(), source: route.sort === 'mtime' ? 'mtime' : 'taken' }), { signal });
      }
      const first = await query(signal, browse === 'grid' ? (start ? { offset: start } : { cursor: '' }) : { offset: (route.page - 1) * pageSize });
      if (signal.aborted) return null;
      const pages = [first];
      if (!spectrumVisible() && route.focus) {
        try { pages.focusItem = await api(url('/api/items/' + route.focus, { rating: route.rating }), { signal }); }
        catch (error) { if (error.status !== 404) throw error; }
      }
      if (browse === 'grid') {
        const seen = new Set(first.items.map((item) => item.sha256));
        let next = nextPage(first);
        while (next && pages.length < (position.batches || 1)) {
          const page = await query(signal, next);
          pages.push(page);
          const newItems = page.items.filter((item) => !seen.has(item.sha256));
          if (!newItems.length) break;
          newItems.forEach((item) => seen.add(item.sha256));
          next = nextPage(page, next);
        }
      }
      return pages;
    });
    if (!result || version !== restoreSequence) return;
    setStatus();
    if (browse === 'timeline') renderTimeline(result);
    else {
      if (result.focusItem) {
        loadedShas.add(result.focusItem.sha256);
        items.push(result.focusItem);
        grid.append(card(result.focusItem));
      }
      for (const page of result) appendBatch(page);
      if (spectrumVisible()) spectrumProgress(result[0]);
      if (browse === 'list') {
        $('canvas-pages').hidden = total <= pageSize;
        $('page-label').textContent = route.page + ' / ' + Math.max(1, Math.ceil(total / pageSize));
        $('page-prev').disabled = route.page <= 1;
        $('page-next').disabled = route.page * pageSize >= total;
      }
    }
    if (!grid.childElementCount) {
      if (spectrumVisible()) setStatus(result[0].indexedCount ? '这个颜色下没有图片' : '先提取颜色，才能按颜色找图');
      else showEmpty(result[0]?.ready === false);
    }
    layoutCanvas();
    scroller.scrollTop = position.scroll || 0;
    lastScrollTop = scroller.scrollTop;
    if (position.gridAnchor?.sha) {
      grid.querySelector('[data-sha="' + CSS.escape(position.gridAnchor.sha) + '"]')?.scrollIntoView({ block: 'center' });
    }
    if (locationRequest && locationRequest === route.focus) {
      const target = grid.querySelector('[data-sha="' + CSS.escape(locationRequest) + '"]');
      target?.scrollIntoView({ block: 'center' });
      target?.focus({ preventScroll: true });
      target?.classList.add('flash');
      locationRequest = '';
    }
    showMore();
    if (!spectrumVisible() && browse === 'grid' && items.length) {
      if (grid.clientHeight < scroller.clientHeight) requestAnimationFrame(fillGrid);
    }
  } catch (error) {
    if (version === restoreSequence) {
      setStatus(error.message);
      $('canvas-status').append(button('重试', () => run(() => loadCanvas(position)), 'cap-btn'));
    }
  } finally {
    if (version === restoreSequence) {
      restoring = false;
      lastScrollTop = scroller.scrollTop;
      persistPosition();
    }
  }
}

export async function openLinkedPhoto(sha) {
  const version = restoreSequence;
  let list = items;
  // A shared link may refer to a later page of the original-ratio layout.
  if (!inCollection() && route.browse === 'grid' && !loadedShas.has(sha)) {
    const result = await latest('linked-photo', signal => api(url('/api/gallery/overview', galleryParams()), { signal }));
    if (!result || version !== restoreSequence || history.state?.photo !== sha) return;
    list = result.shas.map(entryStub);
  }
  const item = list.find(entry => entry.sha256 === sha);
  if (item) actions.openViewer(item, list, scroller);
  else {
    toast('当前图库和筛选范围内没有这张图片');
    history.back();
  }
}

export function locateItem(entry) {
  locationRequest = entry.sha256;
  navigate({ view: 'gallery', rating: entry.rating, focus: entry.sha256 }, { clean: true });
}

export function syncCanvasPrivacy() {
  for (const element of grid.querySelectorAll('[data-sha]')) {
    const item = items.find((candidate) => candidate.sha256 === element.dataset.sha);
    if (!item) continue;
    const masked = prefs.shield && protectedItem(item);
    const label = rowName(item, masked);
    element.setAttribute('aria-label', label);
    const name = element.querySelector('.photo-row-name');
    if (name) name.textContent = label;
  }
  syncCanvasOverlays();
  if (!spectrumVisible()) syncDockPrivacy(total);
  updateChrome();
}

export function initCanvas(handlers) {
  actions = handlers;
  bindMiddleSelection();
  initOverview({
    selected, selecting: () => selectionMode, loadDetails,
    activate: (index, event, trigger) => activate(items[index], event, trigger),
    detail: i => items[i]?.stub ? null : items[i],
    card: item => card(item, true),
    fromJustified(step, event) {
      if (!grid.classList.contains('justified-grid')) return;
      const sha = event && document.elementFromPoint(event.clientX, event.clientY)?.closest('[data-sha]')?.dataset.sha;
      run(() => changeGridLayout({ gridAnchor: { sha, zoom: step }, scroll: scroller.scrollTop }));
    },
    toJustified(anchor) {
      const offset = items.findIndex(item => item.sha256 === anchor.sha);
      run(() => changeGridLayout({ start: Math.max(0, offset - pageSize), gridAnchor: anchor, batches: 3 }));
    }
  });
  new ResizeObserver(([entry]) => {
    const width = entry.contentRect.width;
    if (width === layoutWidth) return;
    layoutWidth = width;
    scheduleCanvasLayout();
  }).observe(grid);
  clearSelection();
  scroller.addEventListener('scroll', onCanvasScroll, { passive: true });
  scroller.addEventListener('wheel', onCanvasWheel, { passive: true });
  more.addEventListener('click', () => run(loadMore));
  earlier.addEventListener('click', () => run(loadEarlier));
  $('page-prev').addEventListener('click', () => navigate({ page: route.page - 1 }));
  $('page-next').addEventListener('click', () => navigate({ page: route.page + 1 }));
  $('crumb-pill').addEventListener('click', () => {
    if (route.period) navigate({ period: '', browse: 'timeline', page: 1 }, { replace: true });
    else if (history.state?.fromLobby && history.length > 1) history.back();
    else navigate({ view: route.pattern ? 'patterns' : route.person ? 'people' : route.title ? 'albums' : 'gallery' }, { clean: true });
  });

  bindContextMenu(scroller, (event) => {
    if (!['gallery', 'albums', 'people', 'spectrum'].includes(route.view) ||
        event.target.closest('button, a, input, select, textarea, summary, #float-dock')) return [];
    const index = gridHit(event);
    const item = items[index];
    return [
      ...(item ? [
        ['多选此项', () => selectItem(item.sha256, { force: true })],
        ['打开详情', () => actions.openViewer(item, items, event.target)]
      ] : []),
      ...rangeEntries(event),
      ...(wallVisible() ? [['切换信息叠加', actions.cycleOverlay]] : []),
      ['刷新', actions.refreshCurrent],
      ['打开设置', actions.openSettings]
    ];
  });
  initBulk(actions, selected, clearSelection, rangeEntries, () => {
    const picked = items.filter(item => selected.has(item.sha256));
    if (picked.length === selected.size) return picked;
    const visible = new Map(picked.map(item => [item.sha256, item]));
    return [...selected].map(sha => visible.get(sha) || entryStub(sha));
  });
}

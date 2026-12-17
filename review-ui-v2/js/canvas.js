import { bindPhotoActions } from './photo-cards.js';
import { api, cancel, latest, thumbnail, url } from './api.js';
import { bindContextMenu, closeContextMenu } from './context-menu.js';
import { $, button, fileName, node, ocrClue, protectedItem, run, toast } from './dom.js';
import { galleryParams, hasFilters, resetFilters, navigate, prefs, rememberPosition, route } from './state.js';
import { analysis, assetDate, assetSizeParts, categoryName, deviceInfo, ratingName, scoreText } from './metadata.js';
import { spectrumParams, spectrumProgress } from './spectrum.js';
import { closeSources, invalidateFacets, stopPendingSearch, syncDock, syncDockPrivacy } from './dock.js';
import { concealGridItems, gridIndex, removeGridItems, updateGridCard, hideOverview, inCollection, redrawOverview, initOverview, gridHit, gridStroke, refreshGridSelection, gridRanges, showGrid, locateGridPhoto, resizeGrid, currentAnchor } from './overview.js';

import { gallerySelection } from './gallery-selection.js';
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
const selection = gallerySelection();
const { selected, targets } = selection;
let items = [];
let scopeKey;
let reviewSelection;
let selectionReady = false;
let total = null;
let batches = 0;
let cursor;
let busy = false;
let retryRequired = false;
let lastScrollTop = 0;
const loadedShas = new Set();
// Justified layout loads cards a page at a time. A selection needs the full
// filtered membership, but plain browsing should not pay for a second query.
let resultScope;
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

function card(item, virtual = false, images) {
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
        selectItem(next.dataset.sha, { range: true, startKey: item.sha256 });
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
    let image = images?.get(item.sha256);
    if (!image) {
      image = node('img');
      image.alt = '';
      image.loading = 'lazy';
      image.decoding = 'async';
      image.src = thumbnail(item.sha256);
      image.addEventListener('error', () => { image.hidden = true; image.parentElement?.classList.add('missing-thumb'); });
    }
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
  const check = node('span', 'sel-check', '✓');
  check.title = '单击勾选或取消，按住左键拖动可连续选择（空格切换单张）';
  check.setAttribute('aria-hidden', 'true');
  element.append(media, check);
  if (grid.dataset.browse === 'list') {
    element.append(node('span', 'photo-row-name', rowName(item, masked)),
      node('span', 'photo-row-meta photo-row-date', item.takenAt?.slice(0, 10) || '日期未知'));
  }
  bindPhotoActions(element, item, {
    open: () => actions.openViewer(item, items, element),
    extra: event => [
      ...pickEntries(item.sha256),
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
function updateSelection(changed) {
  if (selectionReady) selection.project(resultScope || loadedShas, changed);
  else targets.clear();
  displayBulk(selected.size, targets.size, {
    active: selectionMode || Boolean(reviewSelection), reviewing: Boolean(reviewSelection),
    canReview: route.view === 'gallery', ready: selectionReady, paged: grid.dataset.browse === 'list',
  });
  syncSelectionTools();
  if ($('viewer').open) actions.syncViewerSelection();
  $('start-selection').setAttribute('aria-pressed', String(selectionMode));
  if (inCollection()) return refreshGridSelection(changed);
  for (const element of grid.querySelectorAll('[data-sha]')) {
    const marked = selected.has(element.dataset.sha);
    element.classList.toggle('selected', marked);
    if (selectionMode) element.setAttribute('aria-pressed', String(marked));
    else element.removeAttribute('aria-pressed');
  }
}

function selectionRange() {
  if (spectrumVisible()) return '已加载';
  return grid.dataset.browse === 'list' ? '本页' : '全部结果';
}

function syncSelectionTools() {
  $('start-selection').textContent = !selectionMode ? '多选' : selected.size ? '取消本次勾选' : '退出多选';
  $('start-selection').disabled = !selectionReady || (selected.size ? !targets.size : !items.length);
  $('select-results').textContent = '选入' + selectionRange();
  $('select-results').disabled = !selectionReady || !items.length;
}

function canPick(sha) {
  return wallVisible() && selectionReady && (resultScope || loadedShas).has(sha);
}

function selectItem(sha, { range = false, startKey } = {}) {
  if (!canPick(sha)) return;
  selectionMode = true;
  if (range) selection.extend(items, sha, startKey);
  else selection.set(sha, !selected.has(sha));
  updateSelection(range ? undefined : [sha]);
}

export function viewerSelection(sha, toggle = false) {
  if (!canPick(sha)) return null;
  if (toggle) selectItem(sha);
  return { picked: selected.has(sha), count: targets.size, total: selected.size };
}

// Build the ordered snapshot only on entry, never for every wheel event.
export function pickedItems() {
  if (!wallVisible() || !selectionReady || !targets.size) return [];
  if (resultScope) return Array.from(resultScope).filter(id => targets.has(id)).map(entryStub);
  return items.filter(item => targets.has(item.sha256));
}

function pickEntries(sha) {
  const entries = [[selected.has(sha) ? '取消勾选' : '勾选这张', () => selectItem(sha)]];
  if (selection.anchor && selection.anchor !== sha && loadedShas.has(selection.anchor)) {
    entries.push(['从起点选到这里', () => selectItem(sha, { range: true })]);
  }
  entries.push(['设为选择起点', () => {
    if (!selectionReady || !loadedShas.has(sha)) return;
    selection.set(sha, true);
    selectionMode = true;
    updateSelection([sha]);
    toast('已选起点，右键点终点可选中间整段');
  }]);
  return entries;
}

let brush;

function bindBrushSelection() {
  function paint(sha) {
    if (!sha || selected.has(sha) === brush.add) return;
    selection.set(sha, brush.add);
    brush.changed.add(sha);
    selectionMode = true;
    changedByBrush.add(sha);
    if (!brushFrame) brushFrame = requestAnimationFrame(() => {
      brushFrame = 0;
      updateSelection(changedByBrush);
      changedByBrush.clear();
    });
  }

  function stroke(event) {
    const dx = event.clientX - brush.x, dy = event.clientY - brush.y;
    if (!dx && !dy) return;
    if (!brush.dragging) {
      if (Math.hypot(dx, dy) < 4) return;
      brush.dragging = true;
      paint(brush.first);
    }
    if (inCollection()) gridStroke(brush, event, paint);
    else {
      // Captured events target the scroller. Sample the actual cards under the
      // path, including the ones between two fast moves in list/justified view.
      const steps = Math.ceil(Math.hypot(dx, dy) / 16);
      for (let i = 1; i <= steps; i++) {
        const hit = document.elementFromPoint(brush.x + dx * i / steps, brush.y + dy * i / steps);
        paint(hit?.closest('#photo-grid .photo-card')?.dataset.sha);
      }
    }
    brush.x = event.clientX;
    brush.y = event.clientY;
  }

  scroller.addEventListener('pointerdown', event => {
    if (!wallVisible() || !selectionReady || event.pointerType !== 'mouse') return;
    const middle = event.button === 1;
    if (!middle && (event.button !== 0 || !event.target.closest('.sel-check'))) return;
    const first = inCollection() ? items[gridHit(event)]?.sha256 : event.target.closest('.photo-card')?.dataset.sha;
    if (!first) return;
    event.preventDefault();
    // The scroller survives recycling. It receives the release and subsequent
    // click, so a drag back to the first card cannot also toggle or open it.
    scroller.setPointerCapture(event.pointerId);
    brush = {
      pointer: event.pointerId, mask: middle ? 4 : 1, x: event.clientX, y: event.clientY,
      first, add: !selected.has(first), dragging: middle, range: event.shiftKey,
      changed: new Set(), previousMode: selectionMode, anchor: selection.anchor
    };
    if (middle) paint(first);
  });
  scroller.addEventListener('pointermove', event => {
    if (brush?.pointer !== event.pointerId) return;
    if (!(event.buttons & brush.mask)) { brush = null; return; }
    stroke(event);
  });
  scroller.addEventListener('pointerup', event => {
    if (brush?.pointer !== event.pointerId) return;
    stroke(event);
    if (!brush.dragging) selectItem(brush.first, { range: brush.range });
    brush = null;
  });
  scroller.addEventListener('lostpointercapture', event => {
    if (brush?.pointer === event.pointerId) brush = null;
  });
  window.addEventListener('blur', () => { brush = null; });
  document.addEventListener('keydown', event => {
    if (!brush || event.key !== 'Escape') return;
    event.preventDefault();
    const { changed, add, previousMode, anchor } = brush;
    brush = null;
    for (const id of changed) selection.set(id, !add);
    selection.endRange(anchor);
    selectionMode = previousMode;
    updateSelection(changed);
  });
}

function stopSelectionGesture() {
  brush = null;
  cancelAnimationFrame(brushFrame);
  brushFrame = 0;
  changedByBrush.clear();
  selection.endRange();
}

function offerSelectionRestore(previous) {
  if (!previous?.length) return;
  const version = restoreSequence;
  toast('已取消 ' + previous.length + ' 张的勾选', { label: '恢复选择', operation: () => {
    if (version !== restoreSequence || !selectionReady) return toast('图库已变化，请重新选择');
    selection.add(previous);
    selectionMode = true;
    updateSelection();
  } });
}

export function clearSelection(offerRestore = false) {
  cancel('select-all');
  stopSelectionGesture();
  const wasSelecting = selectionMode;
  const previous = offerRestore && selected.size ? [...selected] : null;
  selectionMode = false;
  selection.reset();
  updateSelection();
  if (reviewSelection) run(toggleSelectionReview);
  offerSelectionRestore(previous);
  return wasSelecting;
}

async function filteredScope() {
  const result = await latest('select-all', signal =>
    api(url('/api/gallery', { ...galleryParams(), overview: 1 }), { signal }));
  if (result) return new Set(result.sha256s);
}

async function selectResult(version) {
  if (version !== restoreSequence || !selectionReady) return;
  const expected = total;
  selectionReady = false;
  updateSelection();
  try {
    const scope = resultScope || await filteredScope();
    if (!scope || version !== restoreSequence) return;
    if (expected != null && scope.size !== expected) {
      toast('结果数量已变化，请刷新后重新选择', { label: '刷新图库', operation: () => actions.refreshCurrent() });
      return;
    }
    resultScope = scope;
    selection.add(scope);
    selectionMode = true;
  } finally {
    if (version === restoreSequence) {
      selectionReady = true;
      updateSelection();
    }
  }
}

function rangeEntries(event) {
  if (!wallVisible() || !selectionReady || !items.length) return [];
  const version = restoreSequence;
  if (!inCollection() && !spectrumVisible() && grid.dataset.browse === 'grid') {
    const count = total == null ? '' : ' · ' + total.toLocaleString() + ' 张';
    return [['选入全部结果' + count, () => run(() => selectResult(version))]];
  }
  const ranges = inCollection() ? gridRanges(event ? gridHit(event) : -1)
    : [[selectionRange(), items.map(item => item.sha256)]];
  return ranges.map(([label, ids]) => ['选入' + label + ' · ' + ids.length.toLocaleString() + ' 张', () => {
    if (version !== restoreSequence || !selectionReady || !ids.length || !ids.every(id => loadedShas.has(id))) return;
    selection.add(ids);
    selectionMode = true;
    updateSelection();
  }]);
}

function activate(item, event, trigger) {
  if (!item || !selectionReady) return;
  if (event.target.closest('.sel-check') || event.ctrlKey || event.metaKey || event.shiftKey) {
    selectItem(item.sha256, { range: event.shiftKey });
  } else {
    actions.openViewer(item, items, trigger);
  }
}

function entryStub(sha256) {
  return { sha256, visualRating: 'private', stub: true };
}

// Page metadata can arrive after the order changes. Never attach it to a different picture.
// A page can be partially cached after removals shift the following rows.
const detailPages = new Map();
const detailSize = 120;
function trimDetailPages() {
  while (detailPages.size > 8) {
    const oldest = detailPages.keys().next().value;
    detailPages.delete(oldest);
    for (let i = oldest; i < Math.min(items.length, oldest + detailSize); i++) items[i] = entryStub(items[i].sha256);
  }
}

let pendingPage;
function loadDetails(first, end) {
  if (restoring) return;
  const size = detailSize;
  let offset = Math.floor(first / size) * size;
  while (offset < end) {
    if (!detailPages.get(offset)) {
      const visible = items.slice(Math.max(first, offset), Math.min(end, offset + size));
      if (visible.some(item => item.stub)) break;
    }
    offset += size;
  }
  if (offset >= end || pendingPage === offset) return;
  pendingPage = offset;
  const version = restoreSequence;
  run(async () => {
    try {
      const review = reviewSelection;
      const keys = review && items.slice(offset, offset + size).map(item => item.sha256);
      const page = await latest('grid-details', signal => review
        ? api(url('/api/patterns/cards', { rating: route.rating }), { method: 'POST', body: { sha256s: keys }, signal })
        : query(signal, { offset, limit: size, skipTotal: 1 }));
      if (!page || version !== restoreSequence) return;
      page.items.forEach((item, i) => {
        const pos = review ? gridIndex(item.sha256) : offset + i;
        if (items[pos]?.sha256 === item.sha256) items[pos] = item;
      });
      detailPages.delete(offset);
      detailPages.set(offset, true);
      trimDetailPages();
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
  syncSelectionTools();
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

function appendBatch(result, previous = cursor, images) {
  const newItems = [];
  for (const item of result.items || []) {
    if (loadedShas.has(item.sha256)) continue;
    loadedShas.add(item.sha256);
    newItems.push(item);
  }
  items.push(...newItems);
  grid.append(...newItems.map(item => card(item, false, images)));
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
  if (!reviewSelection && !restoring && !inCollection()) rememberPosition(scroller.scrollTop, batches, start);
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

export function leaveCanvas({ keepSelection = false, keepFrame = false } = {}) {
  clearTimeout(saveScroll);
  earlier.hidden = true;
  ++restoreSequence;
  if (!keepFrame) hideOverview();
  cancel('grid-details');
  cancel('linked-photo');
  cancel('selection-scope');
  cancel('select-all');
  resultScope = null;
  detailPages.clear();
  pendingPage = undefined;
  restoring = false;
  cancel('canvas');
  cancel('canvas-more');
  selectionReady = false;
  stopSelectionGesture();
  if (!keepSelection) {
    reviewSelection = null;
    clearSelection();
  } else updateSelection();
  closeContextMenu();
}

export async function refreshScannedFiles(done) {
  if (route.view !== 'gallery') return;
  if (busy || restoring || selectionMode || scroller.scrollTop || $('viewer').open) {
    if (done) toast('扫描结束', { label: '刷新图库', operation: () => actions.refreshCurrent() });
    return;
  }
  await refreshCanvas();
}

// Hold back just the affected photos until the server supplies the new visibility.
export function concealCanvasItems(ids) {
  const affected = new Set(ids);
  closeContextMenu();
  if (inCollection()) return concealGridItems(affected);
  for (const item of items) {
    if (affected.has(item.sha256)) item.visualRating = 'private';
  }
  for (const element of grid.querySelectorAll('[data-sha]')) {
    if (affected.has(element.dataset.sha)) {
      element.inert = true;
      element.style.visibility = 'hidden';
    }
  }
}

// Apply confirmed writes to the current order only when membership is predictable.
function applyGridChange({ ids, tag, category, removed }) {
  if (!inCollection() || restoring || busy || route.view !== 'gallery' || route.q || route.judgment ||
      route.album || route.collection || route.person || route.event || route.placeAlbum ||
      route.pattern || route.patternAlbum || route.withinPattern || route.excludePattern ||
      route.corrections || route.focus) return false;
  const safe = tag === 'normal';
  if (!removed) {
    if (!ids || !ids.every(sha => loadedShas.has(sha))) return false;
    if (category) {
      if (route.type) return false;
    } else {
      if (!safe && tag !== 'nsfw' && tag !== 'private_self') return false;
      const leavesScope = safe ? route.rating === 'private' : ['safe', 'mild'].includes(route.rating);
      if (leavesScope) removed = ids;
      // An unloaded card has no separate OCR flag. Never unmask it by guessing.
      else if (safe && ids.some(sha => items[gridIndex(sha)].stub)) return false;
    }
  }
  cancel('grid-details');
  pendingPage = undefined;
  if (!removed) {
    for (const sha of ids) {
      const i = gridIndex(sha);
      const item = items[i];
      if (category) {
        if (!item.stub) items[i] = { ...item, organization: { ...item.organization, category, status: 'done', basis: 'manual' } };
      } else {
        items[i] = { ...item, manualPrivacy: tag, visualRating: safe ? 'safe' : 'private' };
        updateGridCard(i, items[i]);
      }
    }
    redrawOverview();
    return true;
  }
  const gone = new Set(removed);
  for (const sha of gone) loadedShas.delete(sha);
  items = items.filter(item => !gone.has(item.sha256));
  total = items.length;
  detailPages.clear();
  for (let i = 0; i < total; i++) {
    if (!items[i].stub) detailPages.set(i - i % detailSize, false);
  }
  removeGridItems(gone);
  invalidateFacets();
  forgetRemoved(gone);
  updateSelection();
  updateChrome();
  if (!total) {
    if (reviewSelection) setStatus('这批照片已全部移出，可返回原位');
    else showEmpty();
  }
  return true;
}

function forgetRemoved(keys) {
  selection.drop(keys);
  if (reviewSelection) for (const key of keys) reviewSelection.keys.delete(key);
  selectionMode = Boolean(selected.size);
}

export async function refreshCanvas({ keepFrame = true, change } = {}) {
  if (change && applyGridChange(change)) return;
  invalidateFacets();
  if (change?.removed) forgetRemoved(change.removed);
  const version = restoreSequence + 1;
  await renderCanvas({ scroll: scroller.scrollTop, gridAnchor: currentAnchor(), batches, start }, true, keepFrame);
  if (version !== restoreSequence || !selectionReady || !selected.size || reviewSelection) return;
  // A write, rescan or undo can invalidate picks outside the filter. Recheck only
  // those missing here, against the library's rating boundary, never the filter.
  const missing = [...selected].filter(id => !(resultScope || loadedShas).has(id));
  if (!missing.length) return;
  if (route.view === 'gallery') {
    const scope = await latest('selection-scope', signal =>
      api(url('/api/gallery', { rating: route.rating, classification: 'all', overview: 1 }), { signal }));
    if (!scope || version !== restoreSequence) return;
    const eligible = new Set(scope.sha256s);
    forgetRemoved(missing.filter(id => !eligible.has(id)));
  } else forgetRemoved(missing);
  updateSelection();
}

export function returnFromSelection() {
  if (!reviewSelection) return false;
  run(toggleSelectionReview);
  return true;
}

async function toggleSelectionReview() {
  if (reviewSelection) {
    const position = reviewSelection.position;
    reviewSelection = null;
    return renderCanvas(position, true);
  }
  if (route.view !== 'gallery' || !selected.size || !selectionReady) return;
  stopPendingSearch();
  closeSources();
  reviewSelection = {
    keys: new Set(selected),
    position: { scroll: scroller.scrollTop, gridAnchor: currentAnchor(), batches, start }
  };
  await renderCanvas({}, true);
}

export function changeGridLayout(position = history.state || {}) {
  return renderCanvas(position, true);
}

export function loadCanvas(position = {}) {
  // Keep choices across sorting, filtering and paging, never across access boundaries.
  const query = new URLSearchParams(location.search);
  const next = route.view === 'gallery' ? JSON.stringify([
    query.get('library'), query.get('sub'), route.rating, route.album, route.collection,
    route.person, route.event, route.placeAlbum, route.pattern, route.withinPattern, route.excludePattern,
  ]) : null;
  const keep = next && next === scopeKey;
  scopeKey = next;
  reviewSelection = null;
  return renderCanvas(position, keep);
}

function resetCards() {
  grid.replaceChildren();
  grid.classList.remove("justified-grid");
  items = [];
  loadedShas.clear();
  total = null;
  batches = 0;
  cursor = null;
  $('canvas-pages').hidden = true;
}

async function renderCanvas(position, keepSelection, keepFrame = false) {
  leaveCanvas({ keepSelection, keepFrame });
  const version = restoreSequence;
  restoring = true;
  busy = false;
  retryRequired = false;
  more.disabled = false;
  more.hidden = true;
  if (!keepFrame) {
    resetCards();
    updateChrome();
    setStatus();
  }
  if (!keepFrame && !position.scroll &&
      (route.collection || route.album || route.placeAlbum || route.event || route.person || route.pattern)) {
    scroller.scrollTop = 0;
    setStatus(route.title ? '正在打开「' + route.title + '」…' : '正在加载图片…');
    const preview = node('span', 'album-row');
    preview.setAttribute('aria-hidden', 'true');
    preview.append(...Array.from({ length: 18 }, () => node('span', 'album-tile album-pending')));
    $('canvas-status').append(preview);
  }
  const browse = spectrumVisible() || reviewSelection ? 'grid' : route.browse;
  if (spectrumVisible()) spectrumProgress();
  grid.dataset.browse = browse;
  grid.hidden = false;
  start = browse === 'grid' && !spectrumVisible() ? position.start || 0 : 0;
  try {
    if (browse === 'grid' && !spectrumVisible() && (reviewSelection || !prefs.justified || prefs.fit === 'cover' || position.gridAnchor?.zoom)) {
      grid.hidden = true;
      const shas = await showGrid(position, reviewSelection?.keys);
      if (!shas || version !== restoreSequence) return;
      if (keepFrame) resetCards();
      items = shas.map(entryStub);
      for (const sha of shas) loadedShas.add(sha);
      total = shas.length;
      if (reviewSelection) {
        const unavailable = [...reviewSelection.keys].filter(id => !loadedShas.has(id));
        if (unavailable.length) forgetRemoved(unavailable);
        if (unavailable.length) toast('部分照片已移出当前可见范围');
      }
      selectionReady = true;
      updateSelection();
      updateChrome();
      if (total) setStatus();
      else if (reviewSelection) setStatus('已选照片已不可用，可返回原位');
      else showEmpty();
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
    if (browse === 'grid' && !spectrumVisible() && selected.size) {
      const scope = await filteredScope();
      if (version !== restoreSequence) return;
      resultScope = scope;
    }
    const images = new Map();
    if (keepFrame) {
      position.scroll = scroller.scrollTop;
      for (const image of grid.querySelectorAll('.photo-media img')) {
        if (image.naturalWidth) images.set(image.closest('[data-sha]').dataset.sha, image);
      }
      resetCards();
    }
    setStatus();
    selectionReady = true;
    if (browse === 'timeline') {
      renderTimeline(result);
      updateSelection();
    }
    else {
      if (result.focusItem) {
        loadedShas.add(result.focusItem.sha256);
        items.push(result.focusItem);
        grid.append(card(result.focusItem, false, images));
      }
      for (const page of result) appendBatch(page, cursor, images);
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
      selectionReady = false;
      updateSelection();
      setStatus(error.message);
      $('canvas-status').append(button('重试', () => run(() => renderCanvas(position, true)), 'cap-btn'));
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

// The viewer's position button stays in the current filter, layout and zoom.
// A justified grid may need a different window of cards for a reviewed pick.
export async function showInGallery(sha) {
  if (!canPick(sha)) return;
  if (inCollection()) return locateGridPhoto(sha);
  if (!loadedShas.has(sha) && resultScope) {
    const offset = Array.from(resultScope).indexOf(sha);
    const version = restoreSequence + 1;
    await changeGridLayout({ start: Math.max(0, offset - pageSize), gridAnchor: { sha }, batches: 3 });
    if (version !== restoreSequence || $('viewer').open) return;
  }
  const target = grid.querySelector('[data-sha="' + CSS.escape(sha) + '"]');
  if (!target) return toast('当前范围内找不到这张照片');
  target.scrollIntoView({ block: 'center' });
  target.focus({ preventScroll: true });
  target.classList.add('flash');
  target.addEventListener('animationend', () => target.classList.remove('flash'), { once: true });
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
  $('start-selection').addEventListener('click', () => {
    if (route.view !== 'gallery' || !selectionReady || busy || !items.length) return;
    if (selectionMode) {
      if (!selected.size) return clearSelection();
      const previous = [...targets];
      selection.drop(previous);
      updateSelection();
      offerSelectionRestore(previous);
      return;
    }
    selectionMode = true;
    updateSelection();
  });
  $('select-results').addEventListener('click', () => {
    if (route.view !== 'gallery' || busy || !items.length) return;
    rangeEntries().at(-1)?.[1]();
  });
  $('bulk-review').onclick = () => run(toggleSelectionReview);
  bindBrushSelection();
  initOverview({
    selected, selecting: () => selectionMode, reviewing: () => Boolean(reviewSelection), loadDetails,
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
        ...pickEntries(item.sha256),
        ['打开详情', () => actions.openViewer(item, items, event.target)]
      ] : []),
      ...rangeEntries(event),
      ...(wallVisible() ? [['切换信息叠加', actions.cycleOverlay]] : []),
      ['刷新', actions.refreshCurrent],
      ['打开设置', actions.openSettings]
    ];
  });
  initBulk(actions, targets, clearSelection, rangeEntries, pickedItems);
}

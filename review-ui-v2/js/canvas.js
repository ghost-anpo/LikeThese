import { api, cancel, latest, thumbnail, url } from './api.js';
import { bindContextMenu, closeContextMenu, fileContextActions } from './context-menu.js';
import { $, button, fileName, node, ocrClue, protectedItem, run, toast } from './dom.js';
import { galleryParams, navigate, prefs, rememberPosition, route } from './state.js';
import { analysis, assetDate, assetSizeParts, categoryName, deviceInfo, ratingName, scoreText } from './metadata.js';
import { spectrumParams, spectrumProgress } from './spectrum.js';
import { syncDock, syncDockPrivacy } from './dock.js';
import { hideOverview, redrawOverview, showOverview } from './overview.js';

const pageSize = 60;
import { maintainAssets } from './trash.js';

const spectrumVisible = () => route.view === 'spectrum';
const wallVisible = () => spectrumVisible() || route.view === 'gallery';
const grid = $('photo-grid');
const scroller = $('canvas-wrap');
const more = $('load-more');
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
  const bySha = new Map(items.map((item) => [item.sha256, item]));
  for (const card of grid.querySelectorAll('.photo-card')) {
    const item = bySha.get(card.dataset.sha);
    if (item) paintOverlay(card.querySelector('.photo-media'), item);
  }
}

function card(item) {
  const element = button('', (event) => {
    if (selectionMode || event.ctrlKey || event.metaKey) selectItem(item.sha256, event.shiftKey);
    else actions.openViewer(item, items, element);
  }, 'photo-card');
  element.dataset.sha = item.sha256;
  element.dataset.ratio = mediaRatio(item);
  element.dataset.kind = cardKind(item);
  element.dataset.rating = item.visualRating || (protectedItem(item) ? 'private' : 'safe');
  element.dataset.ocrPrivacy = String(Number(ocrClue(item)));
  const masked = prefs.shield && protectedItem(item);
  element.setAttribute('aria-label', rowName(item, masked));
  const media = node('span', 'photo-media');
  const image = node('img');
  image.src = thumbnail(item.sha256);
  image.alt = '';
  image.loading = 'lazy';
  image.addEventListener('error', () => { image.hidden = true; media.classList.add('missing-thumb'); });
  media.append(image);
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
  bindContextMenu(element, () => [
    ['多选此项', () => selectItem(item.sha256, false, true)],
    ['打开详情', () => actions.openViewer(item, items, element)],
    ['改分类', () => actions.chooseCategory([item.sha256])],
    ['设为安全', () => actions.privacy([item.sha256], 'normal')],
    ['设为私密', () => actions.privacy([item.sha256], 'nsfw')],
    ['找相似', () => actions.similar(item)],
    ...fileContextActions(item, isVideo(item))
  ]);
  return element;
}

let layoutFrame;
let layoutWidth;

export function scheduleCanvasLayout() {
  cancelAnimationFrame(layoutFrame);
  layoutFrame = requestAnimationFrame(layoutCanvas);
}

function layoutCanvas() {
  if (!wallVisible() || grid.closest('[hidden]')) return;
  const active = grid.dataset.browse === 'grid' && (spectrumVisible() || (prefs.justified && prefs.fit !== 'cover'));
  const wasActive = grid.classList.contains('justified-grid');
  if (!active && !wasActive) return;
  const cards = [...grid.querySelectorAll('.photo-card')];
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
    grid.replaceChildren(fragment);
  }
  if (anchor && top != null && !restoring) {
    scroller.scrollTop += anchor.getBoundingClientRect().top - top;
    lastScrollTop = scroller.scrollTop;
  }
  focused?.focus({ preventScroll: true });
}

function updateSelection() {
  document.body.classList.toggle('multi-select', selectionMode);
  $('bulk-capsule').inert = !selectionMode;
  $('bulk-count').textContent = '已选 ' + selected.size + ' 张';
  for (const id of ['bulk-cat', 'bulk-private', 'bulk-safe', 'bulk-compare', 'bulk-output', 'bulk-transfer', 'bulk-archive', 'bulk-trash', 'bulk-purge']) $(id).disabled = !selected.size;
  for (const element of grid.querySelectorAll('[data-sha]')) {
    const marked = selected.has(element.dataset.sha);
    element.classList.toggle('selected', marked);
    if (selectionMode) element.setAttribute('aria-pressed', String(marked));
    else element.removeAttribute('aria-pressed');
  }
}

function selectItem(sha, extend = false, force = false) {
  selectionMode = true;
  const start = items.findIndex((item) => item.sha256 === anchor);
  const end = items.findIndex((item) => item.sha256 === sha);
  if (extend && start >= 0 && end >= 0) {
    for (let index = Math.min(start, end); index <= Math.max(start, end); index++) selected.add(items[index].sha256);
  } else {
    if (selected.has(sha) && !force) selected.delete(sha);
    else selected.add(sha);
    anchor = sha;
  }
  updateSelection();
}

export function clearSelection() {
  const wasSelecting = selectionMode;
  selectionMode = false;
  selected.clear();
  anchor = '';
  updateSelection();
  return wasSelecting;
}

function selectAllCurrent() {
  for (const item of items) selected.add(item.sha256);
  selectionMode = selected.size > 0;
  updateSelection();
}

function entryTitle() {
  return route.title;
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
  $('crumb-label').classList.toggle('location-name', Boolean(route.event || route.placeAlbum));
  $('crumb-count').textContent = total == null ? '' : '(' + total + ' 张)';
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
  grid.append(...newItems.map(card));
  total = result.total || 0;
  cursor = newItems.length ? nextPage(result, previous) : null;
  batches++;
  updateChrome();
  updateSelection();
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
  return api(url('/api/gallery', { ...galleryParams(), limit: pageSize, ...extra }), { signal });
}

function showMore() {
  more.hidden = !wallVisible() || grid.dataset.browse !== 'grid' || !cursor;
  more.disabled = busy;
  more.setAttribute('aria-busy', String(busy));
  more.textContent = busy ? '加载中…' : retryRequired ? '重试加载' : '加载更多';
}

function persistPosition() {
  if (!restoring) rememberPosition(scroller.scrollTop, batches);
}

function loadNearBottom(distance) {
  if (!restoring && !retryRequired && wallVisible() && grid.dataset.browse === 'grid'
      && scroller.scrollHeight - scroller.clientHeight - scroller.scrollTop <= distance) {
    run(loadMore);
  }
}

function onCanvasScroll() {
  const top = scroller.scrollTop;
  const movedDown = top > lastScrollTop;
  lastScrollTop = top;
  persistPosition();
  if (movedDown) loadNearBottom(scroller.clientHeight * 2.5);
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
    const result = await latest('canvas-more', (signal) => query(signal, previous));
    if (result && version === restoreSequence) {
      appendBatch(result, previous);
      layoutCanvas();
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
    }
  }
}

export function leaveCanvas() {
  ++restoreSequence;
  hideOverview();
  restoring = false;
  cancel('canvas');
  cancel('canvas-more');
  clearSelection();
  closeContextMenu();
}

export async function loadCanvas(position = {}) {
  leaveCanvas();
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
  const browse = spectrumVisible() ? 'grid' : route.browse;
  if (spectrumVisible()) spectrumProgress();
  grid.dataset.browse = browse;
  grid.hidden = browse === 'overview';
  if (browse === 'overview') {
    try {
      const count = await showOverview();
      if (version === restoreSequence && count === 0) setStatus('这里还没有图片');
    } catch (error) {
      if (version === restoreSequence) setStatus(error.message);
    } finally {
      if (version === restoreSequence) restoring = false;
    }
    return;
  }
  try {
    const result = await latest('canvas', async (signal) => {
      if (browse === 'timeline') {
        return api(url('/api/gallery/dates', { ...galleryParams(), source: route.sort === 'mtime' ? 'mtime' : 'taken' }), { signal });
      }
      const first = await query(signal, browse === 'grid' ? { cursor: '' } : { offset: (route.page - 1) * pageSize });
      if (signal.aborted) return null;
      const pages = [first];
      if (!spectrumVisible() && route.focus) {
        try { pages.focusItem = await api('/api/items/' + route.focus, { signal }); }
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
      setStatus(spectrumVisible()
        ? (result[0].indexedCount ? '这个颜色下没有图片' : '先提取颜色，才能按颜色找图')
        : result[0]?.ready === false ? '画面和文字搜索暂时用不了' : '这里还没有图片');
    }
    layoutCanvas();
    scroller.scrollTop = position.scroll || 0;
    lastScrollTop = scroller.scrollTop;
    if (locationRequest && locationRequest === route.focus) {
      const target = grid.querySelector('[data-sha="' + CSS.escape(locationRequest) + '"]');
      target?.scrollIntoView({ block: 'center' });
      target?.focus({ preventScroll: true });
      target?.classList.add('flash');
      locationRequest = '';
    }
    showMore();
  } catch (error) {
    if (version === restoreSequence) setStatus(error.message);
  } finally {
    if (version === restoreSequence) {
      restoring = false;
      lastScrollTop = scroller.scrollTop;
      persistPosition();
    }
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
  redrawOverview();
  if (!spectrumVisible()) syncDockPrivacy(total);
  updateChrome();
}

export function initCanvas(handlers) {
  actions = handlers;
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
  $('page-prev').addEventListener('click', () => navigate({ page: route.page - 1 }));
  $('page-next').addEventListener('click', () => navigate({ page: route.page + 1 }));
  $('crumb-pill').addEventListener('click', () => {
    if (route.period) navigate({ period: '', browse: 'timeline', page: 1 }, { replace: true });
    else if (history.state?.fromLobby && history.length > 1) history.back();
    else navigate({ view: route.person ? 'people' : route.title ? 'albums' : 'gallery' }, { clean: true });
  });

  bindContextMenu(scroller, (event) => {
    if (!['gallery', 'albums', 'people', 'spectrum'].includes(route.view) ||
        event.target.closest('button, a, input, select, textarea, summary, #float-dock')) return [];
    return [
      ...(wallVisible() && items.length ? [['全选', selectAllCurrent]] : []),
      ...(wallVisible() ? [['切换信息叠加', actions.cycleOverlay]] : []),
      ['刷新', actions.refreshCurrent],
      ['打开界面设置', actions.openSettings]
    ];
  });
  for (const view of ['output', 'archive']) {
    $('bulk-' + view).addEventListener('click', () => actions.stageToolItems(view, selected));
  }
  $('bulk-transfer').addEventListener('click', () => run(() => actions.openTransfer({ selected: [...selected] })));
  for (const [id, action] of [['bulk-trash', 'move'], ['bulk-purge', 'purge']]) {
    $(id).addEventListener('click', () => run(() => maintainAssets(action, [...selected])));
  }
  $('bulk-exit').addEventListener('click', clearSelection);
  $('bulk-all').addEventListener('click', selectAllCurrent);
  for (const [id, tag] of [['bulk-private', 'nsfw'], ['bulk-safe', 'normal']]) {
    $(id).addEventListener('click', () => run(() => actions.privacy([...selected], tag)));
  }
  $('bulk-cat').addEventListener('click', () => actions.chooseCategory([...selected]));
  $('bulk-compare').addEventListener('click', () => {
    const picked = items.filter((item) => selected.has(item.sha256));
    if (picked.length) run(() => actions.compare(picked));
    else toast('先选几张图');
  });
}

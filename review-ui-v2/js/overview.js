// One ordered grid. Canvas paints the visible pixels at every zoom level.
// The bounded card layer adds captions, keyboard focus and file actions.
import { api, apiBytes, cancel, latest, mediaURL, thumbnail, url } from './api.js';
import { $, button, node, protectedItem } from './dom.js';
import { bindRightWheel } from './context-menu.js';
import { selectionLayer } from './grid-selection.js';
import { selectedOverview } from './gallery-selection.js';
import { gridCache } from './grid-cache.js';
import { zoomGuide, stamp } from './zoom-guide.js';
import { gridRequests } from './grid-requests.js';
import { galleryParams, prefs, rememberPosition, route } from './state.js';

const LEVELS = [3, 4, 5, 6, 8, 10, 13, 16, 20, 25, 32, 40, 50, 64, 80, 100, 128];
const SHEETS = { square: [32, 32, 32], wide: [40, 30, 32] };   // small tiles: width, height, per row
const TILES = { square: { m: 96, l: 240 }, wide: { m: 120, l: 240 } };  // tile widths per size
const HEIGHT = { square: 1, wide: 0.75 };
const SHEET = 1, MEDIUM = 2, LARGE = 3, XL = 4;

const scroller = $('canvas-wrap');
let root;
let stage;
let canvas;
let context;
let selection;
let painted;
let hud;
let shapeButtons;
let options;
let data = null;
let fills = [];
let level = 0;
let shape = readPref('overview-shape', 'wide');
let frame = 0;
let partialFrame = 0;
const dirty = new Set();
let hovered = -1;
let focusPhoto;
let outline;
let active = false;
let version = 0;
let zoomRest = 0;
let gridLevel = 0;
let gridColumns = 0;
let settleTimer;
let layer;
let previousWidth;
let radius;
const mounted = new Map();
const cardDetails = new WeakMap();
let wheelSteps = 0;
let wheelPoint;
let zoomAnchor;
let guide;
let monthLabel;
const bitmaps = gridCache();
const { sheets, tiles, thumbs } = bitmaps;
const requests = gridRequests(loadImages, bitmaps.fail);
export const overviewCacheSnapshot = bitmaps.snapshot;
let places = null;                               // where each picture sits in its small sheet
let background = '#101012';
let loadedScope = null;
let loadedRatingVersion = null;
let observation;

export function startOverviewObservation() {
  observation = {};
  for (const name of ['draw', 'selection', 'batchRequest', 'batchDecode', 'singleRequest', 'singleDecode']) {
    observation[name] = { count: 0, totalMs: 0, maxMs: 0 };
  }
  observation.partialDraw = { count: 0, totalMs: 0, maxMs: 0, cells: 0 };
}

export function stopOverviewObservation() {
  const result = observation;
  observation = undefined;
  return result;
}

function beginTiming(name) {
  if (!observation) return;
  const session = observation;
  const start = performance.now();
  return () => {
    // A pending fetch or decode can outlive the session that started it.
    if (session !== observation) return;
    const elapsed = performance.now() - start;
    const stat = session[name];
    stat.count++;
    stat.totalMs += elapsed;
    stat.maxMs = Math.max(stat.maxMs, elapsed);
  };
}

function readPref(key, fallback) {
  try { return localStorage.getItem(key) ?? fallback; } catch { return fallback; }
}

function writePref(key, value) {
  try { localStorage.setItem(key, String(value)); } catch { /* a private window keeps the default */ }
}

function mount() {
  if (root) return;
  root = node('section', 'overview');
  root.setAttribute('aria-label', '图库');
  stage = node('div', 'overview-stage');
  canvas = node('canvas', 'overview-canvas');
  canvas.tabIndex = -1;
  canvas.addEventListener('blur', () => { focusPhoto = undefined; });
  context = canvas.getContext('2d', { alpha: false });
  hud = node('div', 'overview-hud');
  shapeButtons = [['square', '方形'], ['wide', '4:3']].map(([value, label]) => {
    const control = button(label, () => setShape(value), 'overview-shape');
    control.dataset.shape = value;
    return control;
  });
  const shapes = node('div', 'overview-shapes');
  shapes.append(...shapeButtons);
  monthLabel = node('strong', 'collection-month');
  hud.append(button('恢复大小', () => changeZoom(-100), 'overview-shape'), shapes);
  outline = node('div', 'collection-outline');
  outline.hidden = true;
  layer = node('div', 'grid-captions');
  selection = selectionLayer(canvas, mounted, options);
  const surface = node('div', 'grid-surface');
  surface.append(canvas, selection.overlay, layer, outline);
  stage.append(surface);
  guide = zoomGuide(stage, surface);
  stage.addEventListener('pointerdown', event => {
    zoomAnchor = null;
    guide.stopMotion();
    if (event.button === 2) inspectMonth(event);
    else guide.hide();
  }, true);
  stage.addEventListener('pointermove', event => {
    if (event.buttons & 2) inspectMonth(event);
    else if (zoomAnchor && movedFromAnchor(event)) {
      zoomAnchor = null;
      guide.hide();
    }
  });
  window.addEventListener('pointerup', event => {
    if (event.button === 2) guide.release();
  });
  window.addEventListener('blur', guide.hide);
  const bar = node('div', 'zoom-bar');
  $('float-dock').querySelector('.gallery-tools').prepend(monthLabel);
  bar.append(hud);
  $('photo-canvas').prepend(bar);
  hud.hidden = monthLabel.hidden = true;
  root.append(stage);
  $('photo-grid').after(root);
  root.hidden = true;
  scroller.addEventListener('scroll', () => {
    if (!active) return;
    if (!zoomAnchor || Math.abs(zoomAnchor.top - scroller.scrollTop) >= 1) {
      zoomAnchor = null;
      guide.hide();
    }
    hovered = -1;
    schedule();
    settle();
  }, { passive: true });
  canvas.addEventListener('pointermove', (event) => {
    if (event.buttons & 6 || (zoomAnchor && guide.visible() && !movedFromAnchor(event))) return;
    const index = indexAt(event);
    if (index !== hovered) {
      hovered = index;
      canvas.style.cursor = index >= 0 ? 'pointer' : 'default';
      positionOutline(layout());
    }
  });
  canvas.addEventListener('pointerleave', () => { hovered = -1; outline.hidden = true; });
  canvas.addEventListener('click', (event) => {
    const index = indexAt(event);
    if (index >= 0) options.activate(index, event, canvas);
  });
  new ResizeObserver(() => {
    if (active && (root.clientWidth !== previousWidth || stage.clientHeight !== viewHeight())) resizeGrid();
  }).observe(scroller);
}

// Moving across the grid should never repaint thousands of pictures.
function positionOutline(box) {
  outline.hidden = hovered < 0;
  if (outline.hidden) return;
  const x = (hovered % box.columns) * (box.tileWidth + box.gap);
  const y = Math.floor(hovered / box.columns) * box.rowHeight - offsetOf(box);
  outline.style.transform = `translate(${x}px, ${y}px)`;
  outline.style.width = box.tileWidth + 'px';
  outline.style.height = box.tileHeight + 'px';
  outline.style.borderWidth = box.columns >= 40 ? '1px' : '2px';
}

function layout(width = root.clientWidth) {
  const columns = level === gridLevel && gridColumns ? gridColumns : LEVELS[level];
  const gap = level === gridLevel ? prefs.gap : 0;
  const tileWidth = (width - gap * (columns - 1)) / columns;
  const tileHeight = tileWidth * HEIGHT[shape];
  const rows = Math.ceil((data?.count || 0) / columns);
  return { columns, gap, tileWidth, tileHeight, rowHeight: tileHeight + gap, rows,
           contentHeight: Math.max(0, rows * (tileHeight + gap) - gap) };
}

function viewHeight() {
  return scroller.clientHeight;
}

function offsetOf(box) {
  return Math.min(Math.max(0, scroller.scrollTop - root.offsetTop), Math.max(0, box.contentHeight - viewHeight()));
}

function resize() {
  const box = layout();
  root.style.height = Math.max(box.contentHeight, viewHeight()) + 'px';
  stage.style.height = viewHeight() + 'px';
  schedule();
}

function schedule() {
  discardPartial();
  if (!frame) frame = requestAnimationFrame(() => {
    if (wheelSteps) {
      const steps = wheelSteps;
      wheelSteps = 0;
      changeZoom(steps, wheelPoint);
    }
    draw();
  });
}

function discardPartial() {
  if (!partialFrame) return;
  cancelAnimationFrame(partialFrame);
  partialFrame = 0;
  dirty.clear();
}

function bitmapReady(cache, key) {
  if (frame || !painted) return;
  const { start, end, waiting, quality, size } = painted;
  if (cache === sheets) {
    const indices = waiting.get(key);
    if (!indices) return;
    for (const i of indices) if (!quality[i - start]) dirty.add(i);
    waiting.delete(key);
  } else {
    if (size === 's' || (cache === thumbs && size !== 'xl')) return;
    const i = data.index.get(key);
    if (i == null || i < start || i >= end || (prefs.shield && data.hidden[i])) return;
    const rank = cache === thumbs ? XL : cache === tiles.l ? LARGE : MEDIUM;
    if (rank <= quality[i - start]) return;
    // Keep a newly available fallback through trim() until the next paint.
    bitmaps.use(cache.get(key));
    dirty.add(i);
  }
  if (dirty.size && !partialFrame) partialFrame = requestAnimationFrame(() => {
    partialFrame = 0;
    const endDraw = beginTiming('partialDraw');
    painted.repaint(dirty);
    if (observation) observation.partialDraw.cells += dirty.size;
    endDraw?.();
    dirty.clear();
  });
}

function resolution(box) {
  const width = box.tileWidth * (devicePixelRatio || 1);
  if (width <= SHEETS[shape][0] * 1.3) return 's';
  if (width <= TILES[shape].m * 1.3) return 'm';
  if (width <= TILES[shape].l * 1.3) return 'l';
  return 'xl';
}

// Small-sheet number and offsets for every picture, worked out once per list and shape.
function buildPlaces() {
  const [width, height, columns] = SHEETS[shape];
  const count = columns * columns;
  const sheet = new Int32Array(data.count);
  const sx = new Int32Array(data.count);
  const sy = new Int32Array(data.count);
  for (let index = 0; index < data.count; index++) {
    const tile = data.tiles[index];
    if (tile < 0) {
      sheet[index] = -1;
      continue;
    }
    const cell = tile % count;
    sheet[index] = (tile / count) | 0;
    sx[index] = (cell % columns) * width;
    sy[index] = ((cell / columns) | 0) * height;
  }
  places = { sheet, sx, sy, width, height };
}

function lookup(cache, key, kind, prefetch = false) {
  const entry = bitmaps.acquire(cache, key, prefetch);
  if (entry && !entry.bitmap) requests.want(cache, key, entry, kind, prefetch);
  return entry?.bitmap;
}

function peek(cache, key, keep = false) {
  const entry = cache.get(key);
  if (entry?.bitmap) bitmaps.use(entry);
  else if (keep && entry) requests.want(cache, key, entry);
  return entry?.bitmap;
}

async function loadImages({ kind, items }, signal) {
  if (kind === 'm' || kind === 'l') return loadTiles(kind, items, signal);
  const item = items[0];
  const endRequest = beginTiming('singleRequest');
  const response = kind === 'sheet'
    ? await fetch(mediaURL('/api/overview/' + shape + '/s/' + item.key + '.jpg', { rating: route.rating }),
                  { cache: 'no-store', signal })
    : await fetch(thumbnail(item.key), { signal });
  if (!response.ok) throw new Error(response.status);
  const blob = await response.blob();
  endRequest?.();
  if (signal.aborted) return;
  const endDecode = beginTiming('singleDecode');
  const bitmap = await createImageBitmap(blob);
  endDecode?.();
  bitmaps.store(item, bitmap, bitmapReady);
}

// One batch: 4-byte big-endian length, then the JPEG, per picture in the order asked (length 0: none yet).
async function loadTiles(size, items, signal) {
  const endRequest = beginTiming('batchRequest');
  const buffer = await apiBytes(url('/api/overview/pack', { rating: route.rating }),
                                { shape, size, sha256s: items.map(item => item.key) }, signal);
  endRequest?.();
  if (signal.aborted) return;
  const endDecode = beginTiming('batchDecode');
  const view = new DataView(buffer);
  let at = 0;
  await Promise.all(items.map((item) => {
    const length = view.getUint32(at);
    const start = at + 4;
    at = start + length;
    const { cache, key, entry } = item;
    if (cache.get(key) !== entry) return null;
    if (!length) return bitmaps.fail(item);
    return createImageBitmap(new Blob([new Uint8Array(buffer, start, length)], { type: 'image/jpeg' }))
      .then(bitmap => bitmaps.store(item, bitmap, bitmapReady), () => bitmaps.fail(item));
  }));
  endDecode?.();
}

function drawCover(bitmap, x, y, width, height) {
  const ratio = width / height;
  let sw = bitmap.width;
  let sh = sw / ratio;
  if (sh > bitmap.height) {
    sh = bitmap.height;
    sw = sh * ratio;
  }
  context.drawImage(bitmap, (bitmap.width - sw) / 2, (bitmap.height - sh) / 2, sw, sh, x, y, width, height);
}

function showMonth(month, endMonth) {
  const label = month && endMonth && month !== endMonth && ['taken', 'mtime'].includes(route.sort)
    ? stamp(month) + ' – ' + stamp(endMonth) : stamp(month) || '日期未知';
  if (monthLabel.textContent !== label) monthLabel.textContent = label;
  monthLabel.hidden = false;
}

function captions(box, first, last, offset) {
  const readable = box.tileWidth >= 108 && (last - first + 1) * box.columns <= 220;
  const start = first * box.columns;
  const end = Math.min(data.count, (last + 1) * box.columns);
  for (const [i, element] of mounted) {
    if (!readable || i < start || i >= end || data.concealed.has(i)) {
      element.remove();
      mounted.delete(i);
    }
  }
  if (!readable) return;
  if (!settleTimer) options.loadDetails(start, end);
  for (let i = start; i < end; i++) {
    if (data.concealed.has(i)) continue;
    let element = mounted.get(i);
    const item = options.detail(i);
    if (element && item && item !== cardDetails.get(element)) {
      element.remove();
      mounted.delete(i);
      element = null;
    }
    if (!element) {
      if (!item) continue;
      const sensitive = protectedItem(item);
      if (sensitive) data.hidden[i] = 1;
      if (prefs.shield && data.hidden[i] && !sensitive) continue;
      element = options.card(item);
      cardDetails.set(element, item);
      if (route.focus === item.sha256) element.classList.add('flash');
      mounted.set(i, element);
      layer.append(element);
    }
    const x = (i % box.columns) * (box.tileWidth + box.gap);
    const y = Math.floor(i / box.columns) * box.rowHeight - offset;
    element.style.transform = 'translate(' + x + 'px,' + y + 'px)';
    element.style.width = box.tileWidth + 'px';
    element.style.height = box.tileHeight + 'px';
    if (focusPhoto === data.shas[i] && document.activeElement === canvas) {
      element.focus({ preventScroll: true });
    }
  }
}

function clearCaptions() {
  mounted.clear();
  layer?.replaceChildren();
}

function draw() {
  discardPartial();
  frame = 0;
  if (!active || !data) return;
  const endDraw = beginTiming('draw');
  bitmaps.beginFrame();
  const scale = devicePixelRatio || 1;
  const width = root.clientWidth;
  const height = viewHeight();
  if (canvas.width !== Math.round(width * scale) || canvas.height !== Math.round(height * scale)) {
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
  }
  const box = layout(width);
  const offset = offsetOf(box);
  const rect = stage.getBoundingClientRect();
  const size = box.tileWidth >= 150 ? 'xl' : resolution(box);
  const moving = Boolean(settleTimer);
  const place = places;
  context.fillStyle = background;
  context.fillRect(0, 0, canvas.width, canvas.height);
  const first = Math.max(0, Math.floor(offset / box.rowHeight));
  const last = Math.min(box.rows - 1, Math.floor((offset + height) / box.rowHeight));
  const month = data.months[first * box.columns] || '';
  const endMonth = data.months[Math.min(data.count, (last + 1) * box.columns) - 1] || '';
  showMonth(month, endMonth);
  const seamless = level > gridLevel;
  const dense = box.tileWidth < 74;
  const pad = !dense ? Math.max(1, Math.round(Math.min(3, box.tileWidth * .025) * scale)) : 0;
  layer.classList.toggle('seamless', seamless);
  layer.style.setProperty('--selection-pad', pad / scale + 'px');
  captions(box, first, last, offset);
  const shield = prefs.shield;
  const step = box.tileWidth + box.gap;
  const lefts = new Int32Array(box.columns + 1);
  for (let column = 0; column <= box.columns; column++) lefts[column] = Math.round(column * step * scale);
  // Shared rounded edges avoid hairline gaps at fractional display scales.
  const gap = Math.round(box.gap * scale);
  const rowTop = row => Math.round((row * box.rowHeight - offset) * scale);
  // Only missing sheets need a reverse index. Other bitmaps use the list's SHA index.
  const firstVisible = rowTop(first + 1) - gap <= 0 ? first + 1 : first;
  const lastVisible = rowTop(last) >= canvas.height ? last - 1 : last;
  const start = Math.min(data.count, firstVisible * box.columns);
  const end = Math.min(data.count, (lastVisible + 1) * box.columns);
  const waiting = new Map();
  const quality = new Uint8Array(end - start);
  const dates = prefs.overlay !== 'off' && box.tileWidth >= 74;
  const rounded = !seamless && radius && box.tileWidth >= 108;

  function image(index, left, top, wide, tall, request) {
    if (!data.concealed.has(index) && !(shield && data.hidden[index])) {
      if (size !== 's') {
        const sha = data.shas[index];
        if (size === 'xl') {
          const bitmap = request && !moving ? lookup(thumbs, sha, 'xl') : peek(thumbs, sha, request);
          if (bitmap) {
            if (!request) {
              context.fillStyle = background;
              context.fillRect(left, top, wide, tall);
            }
            if (!seamless && (prefs.fit === 'contain' || (prefs.fit === 'smart' && ['screenshot', 'document'].includes(mounted.get(index)?.dataset.kind)))) {
              const ratio = Math.min(wide / bitmap.width, tall / bitmap.height);
              const w = bitmap.width * ratio, h = bitmap.height * ratio;
              context.drawImage(bitmap, left + (wide - w) / 2, top + (tall - h) / 2, w, h);
            } else drawCover(bitmap, left, top, wide, tall);
            return XL;
          }
        }
        const large = request && !moving && size === 'l' ? lookup(tiles.l, sha, 'l') : peek(tiles.l, sha, request);
        const bitmap = large || (request && !moving && size === 'm' ? lookup(tiles.m, sha, 'm') : peek(tiles.m, sha, request));
        if (bitmap) {
          context.drawImage(bitmap, left, top, wide, tall);
          return large ? LARGE : MEDIUM;
        }
      }
      const number = place.sheet[index];
      if (number >= 0) {
        const bitmap = request ? lookup(sheets, number, 'sheet') : peek(sheets, number);
        if (bitmap) {
          context.drawImage(bitmap, place.sx[index], place.sy[index], place.width, place.height, left, top, wide, tall);
          return SHEET;
        }
        if (request) {
          let indices = waiting.get(number);
          if (!indices) waiting.set(number, indices = []);
          indices.push(index);
        }
      }
    }
    context.fillStyle = data.concealed.has(index) || (shield && data.hidden[index]) ? '#34343a' : fills[index];
    context.fillRect(left, top, wide, tall);
    return 0;
  }

  function cell(i, col, y, h, request) {
    const x = lefts[col], w = lefts[col + 1] - gap - x;
    quality[i - start] = image(i, x, y, w, h, request);
    if (dates && !mounted.has(i) && data.months[i] && !data.concealed.has(i) && !(shield && data.hidden[i])) {
      context.fillStyle = 'rgba(0,0,0,.45)';
      context.fillRect(x, y + h - 18 * scale, w, 18 * scale);
      context.fillStyle = '#fff';
      context.fillText(data.months[i], x + 4 * scale, y + h - 4 * scale);
    }
    if (rounded) {
      context.rect(x, y, w, h);
      context.roundRect(x, y, w, h, radius * scale);
    }
  }

  function repaint(changed) {
    if (dates) context.font = `${Math.round(11 * scale)}px system-ui`;
    if (rounded) context.beginPath();
    if (changed) {
      for (const i of changed) {
        const row = Math.floor(i / box.columns), y = rowTop(row);
        cell(i, i % box.columns, y, rowTop(row + 1) - gap - y, false);
      }
    } else {
      for (let row = firstVisible; row <= lastVisible; row++) {
        const y = rowTop(row), h = rowTop(row + 1) - gap - y;
        const base = row * box.columns, limit = Math.min(end, base + box.columns);
        for (let i = base; i < limit; i++) cell(i, i - base, y, h, true);
      }
    }
    if (rounded) {
      context.fillStyle = background;
      context.fill('evenodd');
    }
    if (changed) selection.refreshCopies(changed);
  }

  painted = { box, offset, rect, start, end, size, waiting, quality, repaint };
  repaint();
  positionOutline(box);
  selection.reset({
    data, columns: box.columns, lefts, rowTop, gap, pad,
    radius: seamless ? 0 : radius * scale, start, end
  });
  // Warm the small sheets one screen above and below, and medium or large tiles half a screen.
  const spare = Math.ceil(height / box.rowHeight);
  for (const row of [first - spare, last + spare]) {
    const index = Math.min(Math.max(0, row), Math.max(0, box.rows - 1)) * box.columns;
    if (index < data.count && place.sheet[index] >= 0) lookup(sheets, place.sheet[index], 'sheet', true);
  }
  if (!moving && (size === 'm' || size === 'l')) {
    const half = Math.ceil(spare / 2);
    const ranges = [[last + 1, last + half], [first - half, first - 1]];
    for (const [from, to] of ranges) {
      for (let row = Math.max(0, from); row <= Math.min(box.rows - 1, to); row++) {
        const end = Math.min(data.count, (row + 1) * box.columns);
        for (let index = row * box.columns; index < end; index++) {
          if (!(shield && data.hidden[index])) lookup(tiles[size], data.shas[index], size, true);
        }
      }
    }
  }
  bitmaps.trim();
  requests.dispatch();
  endDraw?.();
}

function indexAt({ clientX, clientY }) {
  if (!painted) return -1;
  const { box, rect, offset } = painted;
  const x = clientX - rect.left;
  const y = clientY - rect.top + offset;
  const column = Math.floor(x / (box.tileWidth + box.gap));
  const row = Math.floor(y / box.rowHeight);
  if (row < 0 || column < 0 || column >= box.columns || x - column * (box.tileWidth + box.gap) > box.tileWidth) return -1;
  if (y - row * box.rowHeight > box.tileHeight) return -1;
  const index = row * box.columns + column;
  return index < data.count && !data.concealed.has(index) ? index : -1;
}

function movedFromAnchor(event) {
  const tolerance = zoomAnchor.edge ? 24 : 6;
  return Math.hypot(event.clientX - zoomAnchor.clientX, event.clientY - zoomAnchor.clientY) >= tolerance;
}

// A few pixels at overview scale can stand for hundreds of photos. Pin the
// boundary itself across reflows, including an incomplete final row.
function zoomEdge(box, offset, y) {
  if (!data.count || level === gridLevel) return;
  const height = viewHeight();
  const end = Math.min(height, box.contentHeight - offset);
  const band = Math.min(56, height * .055, end / 4);
  const overview = level === LEVELS.length - 1;
  if (y <= band && (overview || offset <= 1)) return 'first';
  if (y >= end - band && (overview || offset + height >= box.contentHeight - 1)) return 'last';
}

function edgeIndex(edge) {
  return edge === 'first' ? 0 : data.count - 1;
}

function inspectMonth(event) {
  if (!painted || !active) return;
  if (zoomAnchor && !movedFromAnchor(event)) return;
  zoomAnchor = null;
  hovered = -1;
  outline.hidden = true;
  const { rect, box, offset } = painted;
  const y = event.clientY - rect.top;
  const edge = zoomEdge(box, offset, y);
  const index = edge ? edgeIndex(edge) : indexAt(event);
  if (index < 0) return guide.hide();
  guide.show(index, data.months[index], box, offset, event.clientX - rect.left, y, true, null, edge);
}

// Keep the same photo through column changes, even when it wraps horizontally.
function zoomTo(next, event) {
  next = Math.min(LEVELS.length - 1, Math.max(0, next));
  if (next === level || !data.count) return;
  const rect = stage.getBoundingClientRect();
  const before = layout();
  const pointerY = event ? event.clientY - rect.top : viewHeight() / 2;
  const pointerX = event ? event.clientX - rect.left : root.clientWidth / 2;
  const offset = offsetOf(before);
  const contentY = offset + pointerY;
  const row = Math.max(0, Math.floor(contentY / before.rowHeight));
  const column = Math.max(0, Math.min(before.columns - 1, Math.floor(pointerX / (before.tileWidth + before.gap))));
  const keepAnchor = zoomAnchor && guide.visible() && Math.abs(zoomAnchor.top - scroller.scrollTop) < 1
    && (event ? !zoomAnchor.toolbar && !movedFromAnchor(event) : zoomAnchor.toolbar);
  const enlarging = next < level;
  let edge = keepAnchor ? zoomAnchor.edge : undefined;
  if (event && enlarging && (!keepAnchor || !zoomAnchor.enlarging)) {
    edge = zoomEdge(before, offset, pointerY) || edge;
  }
  const pointed = Math.min(data.count - 1, row * before.columns + column);
  const index = edge ? edgeIndex(edge) : keepAnchor ? zoomAnchor.index : pointed;
  const within = keepAnchor ? zoomAnchor.within : (contentY - row * before.rowHeight) / before.rowHeight;
  level = next;
  resize();
  const after = layout();
  const targetY = Math.floor(index / after.columns) * after.rowHeight + within * after.rowHeight;
  const limit = Math.max(0, after.contentHeight - viewHeight());
  const top = edge === 'first' ? 0 : edge === 'last' ? limit : Math.max(0, Math.min(limit, targetY - pointerY));
  scroller.scrollTop = root.offsetTop + top;
  zoomAnchor = { index, within, edge, enlarging, toolbar: !event, top: scroller.scrollTop,
    clientX: pointerX + rect.left, clientY: pointerY + rect.top };
  guide.show(index, data.months[index], after, offsetOf(after), pointerX, pointerY,
    guide.held(), { box: before, offset, toolbar: !event }, edge);
  schedule();
  return index;
}

function canZoom() {
  return route.view === 'gallery' && route.browse === 'grid';
}

function settle() {
  clearTimeout(settleTimer);
  settleTimer = setTimeout(() => {
    settleTimer = 0;
    schedule();
    rememberGrid();
  }, 100);
}

function changeZoom(step, event) {
  if (!canZoom()) return;
  if (!active) {
    if (step > 0) options.fromJustified(step, event);
    return;
  }
  const next = Math.max(gridLevel, Math.min(LEVELS.length - 1, level + step));
  if (next === level) return;
  hovered = -1;
  settle();
  zoomTo(next, event);
  hud.hidden = level === gridLevel;
  if (!options.reviewing() && level === gridLevel && prefs.justified && prefs.fit !== 'cover') options.toJustified(currentAnchor());
}

let lastWheel = 0;
function onWheel(event) {
  if (event.defaultPrevented) return;
  event.preventDefault();
  if (event.timeStamp - lastWheel > 180) zoomRest = 0;
  lastWheel = event.timeStamp;
  zoomRest += event.deltaY * (event.deltaMode ? 16 : 1);
  const step = Math.trunc(zoomRest / 24);
  if (!step) return;
  zoomRest -= step * 24;
  wheelSteps += Math.sign(step);
  wheelPoint = { clientX: event.clientX, clientY: event.clientY };
  schedule();
}

function setShape(next) {
  if (next === shape) return;
  const anchor = currentAnchor();
  shape = next;
  writePref('overview-shape', shape);
  requests.reset();
  bitmaps.clear(cache => cache === thumbs);
  buildPlaces();
  resizeGrid(anchor);
}

export function initOverview(config) {
  options = config;
  $('zoom-out').onclick = () => changeZoom(1);
  $('zoom-in').onclick = () => changeZoom(-1);
  const area = $('photo-canvas');
  bindRightWheel(area, canZoom, onWheel);
  area.addEventListener('wheel', event => {
    if (event.ctrlKey && canZoom()) onWheel(event);
  }, { passive: false, capture: true });
  let distance = 0;
  function pinch(event) {
    if (event.touches.length !== 2 || !canZoom()) { distance = 0; return; }
    event.preventDefault();
    const [a, b] = event.touches;
    const next = Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
    if (distance && Math.abs(Math.log(next / distance)) < 0.15) return;
    if (distance) changeZoom(next < distance ? 1 : -1, {
      clientX: (a.clientX + b.clientX) / 2, clientY: (a.clientY + b.clientY) / 2
    });
    distance = next;
  }
  area.addEventListener('touchstart', pinch, { passive: false });
  area.addEventListener('touchmove', pinch, { passive: false });
  area.addEventListener('touchend', () => { distance = 0; });
}

export function inCollection() { return active; }

export function gridIndex(sha) {
  return data.index.get(sha);
}

export function updateGridCard(i, item) {
  data.hidden[i] = Number(protectedItem(item));
  data.concealed.delete(i);
}

// Compact in display order. Sheet slots belong to assets, not display positions.
export function removeGridItems(removed) {
  discardPartial();
  painted = null;
  hovered = -1;
  const { shas, months, tiles, hidden, index, concealed } = data;
  let next = 0;
  for (let i = 0; i < data.count; i++) {
    const sha = shas[i];
    if (removed.has(sha)) {
      index.delete(sha);
      mounted.get(i)?.remove();
      mounted.delete(i);
      concealed.delete(i);
      continue;
    }
    if (next !== i) {
      index.set(sha, next);
      shas[next] = sha;
      months[next] = months[i];
      tiles[next] = tiles[i];
      hidden[next] = hidden[i];
      fills[next] = fills[i];
      if (concealed.delete(i)) concealed.add(next);
      if (mounted.has(i)) {
        mounted.set(next, mounted.get(i));
        mounted.delete(i);
      }
    }
    next++;
  }
  data.count = shas.length = months.length = fills.length = next;
  if (!next) return hideOverview();
  buildPlaces();
  resize();
}

export function concealGridItems(shas) {
  for (const sha of shas) {
    const i = data.index.get(sha);
    if (i != null) data.concealed.add(i);
  }
  cancelAnimationFrame(frame);
  draw();
}

export function locateGridPhoto(sha) {
  const index = data.index.get(sha);
  if (index == null || data.concealed.has(index)) return;
  const box = layout();
  const midRow = (Math.floor(index / box.columns) + .5) * box.rowHeight;
  scroller.scrollTop = root.offsetTop + Math.max(0, midRow - viewHeight() / 2);
  const offset = offsetOf(box);
  const x = index % box.columns * (box.tileWidth + box.gap) + box.tileWidth / 2;
  const y = midRow - offset;
  const rect = stage.getBoundingClientRect();
  zoomAnchor = { index, within: .5, toolbar: true, top: scroller.scrollTop,
    clientX: rect.left + x, clientY: rect.top + y };
  guide.show(index, data.months[index], box, offset, x, y, false);
  // The card may arrive later or be too small to have a DOM representation.
  focusPhoto = sha;
  canvas.focus({ preventScroll: true });
  schedule();
  settle();
}

export function currentAnchor() {
  if (!active) return null;
  const box = layout();
  const y = Math.min(box.contentHeight / 2, viewHeight() / 2);
  const row = Math.floor((offsetOf(box) + y) / box.rowHeight);
  const index = Math.min(data.count - 1, row * box.columns + Math.floor(box.columns / 2));
  return { sha: data.shas[index], zoom: level - gridLevel,
    top: root.offsetTop + row * box.rowHeight - scroller.scrollTop };
}

function rememberGrid() {
  if (active && !options.reviewing()) rememberPosition(scroller.scrollTop, 1, 0, currentAnchor());
}

export function resizeGrid(anchor = currentAnchor()) {
  if (!active) return;
  zoomAnchor = null;
  guide.hide();
  previousWidth = root.clientWidth;
  background = getComputedStyle(root).getPropertyValue('--bg').trim() || background;
  radius = prefs.radius;
  gridColumns = Math.max(1, Math.floor((previousWidth + prefs.gap) / (prefs.thumb + prefs.gap)));
  gridLevel = Math.max(0, LEVELS.findLastIndex(n => n <= gridColumns));
  level = Math.min(LEVELS.length - 1, gridLevel + (anchor?.zoom || 0));
  hud.hidden = level === gridLevel;
  for (const control of shapeButtons) control.setAttribute('aria-pressed', String(control.dataset.shape === shape));
  resize();
  const index = data.index.get(anchor?.sha);
  if (index != null) {
    const box = layout();
    const top = anchor.top ?? (viewHeight() - box.rowHeight) / 2;
    scroller.scrollTop = root.offsetTop + Math.floor(index / box.columns) * box.rowHeight - top;
  }
}

export function refreshGridSelection(changed) {
  const endRefresh = changed && painted ? beginTiming('selection') : undefined;
  selection?.refresh(changed);
  endRefresh?.();
}

// Mouse events can jump over several small tiles between successive samples.
export function gridStroke(from, event, paint) {
  if (!painted) return;
  const { rect } = painted;
  const dx = event.clientX - from.x, dy = event.clientY - from.y;
  const steps = Math.max(1, Math.ceil(2 * Math.hypot(dx, dy) / Math.max(1, painted.box.tileHeight)));
  for (let i = 1; i <= steps; i++) {
    const clientX = from.x + dx * i / steps, clientY = from.y + dy * i / steps;
    // A captured pointer can cross the toolbar or sidebar. Do not extrapolate
    // the grid into off-screen rows.
    if (clientX < rect.left || clientX >= rect.right || clientY < rect.top || clientY >= rect.bottom) continue;
    const index = indexAt({ clientX, clientY });
    if (index >= 0) paint(data.shas[index]);
  }
}

export function gridHit(event) {
  if (!active || !root.contains(event.target)) return -1;
  const sha = event.target.closest('[data-sha]')?.dataset.sha;
  return sha ? data.index.get(sha) ?? -1 : indexAt(event);
}

export function gridRanges(index = -1) {
  if (!active) return [];
  const box = layout();
  const first = Math.floor(offsetOf(box) / box.rowHeight) * box.columns;
  const month = data.months[index < 0 ? first : index];
  const ranges = [];
  if (month) ranges.push([month, data.shas.filter((_, i) => data.months[i] === month)]);
  ranges.push([options.reviewing() ? '这批照片' : '全部结果', data.shas.slice()]);
  return ranges;
}

export async function showGrid(position = {}, reviewKeys) {
  mount();
  const current = version;
  const filters = galleryParams();
  const params = reviewKeys ? { rating: route.rating, classification: 'all', sort: filters.sort } : filters;
  const full = await latest('collection', signal => api(url('/api/gallery/overview', params), { signal }));
  if (!full || current !== version) return;
  const result = reviewKeys ? selectedOverview(full, reviewKeys) : full;
  const scope = mediaURL('/api/overview', { rating: route.rating });
  const index = new Map();
  const hidden = new Uint8Array(result.count);
  const sameScope = active && scope === loadedScope;
  const staleSheets = new Set();
  const sheetSize = SHEETS[shape][2] ** 2;
  result.shas.forEach((sha, i) => {
    index.set(sha, i);
    hidden[i] = result.protected[i] === '1';
    if (sameScope && data.tiles[data.index.get(sha)] !== result.tiles[i]) {
      staleSheets.add(Math.floor(result.tiles[i] / sheetSize));
    }
  });
  if (scope !== loadedScope || result.ratingVersion !== loadedRatingVersion) {
    requests.reset();
    // Individual bitmaps are content-addressed. Sheets are addressed by asset
    // slot. Only draw current members, always applying the new protection bits.
    bitmaps.clear((cache, key) => sameScope && (cache === sheets
      ? !staleSheets.has(key) : index.has(key) && data.index.has(key)));
    loadedScope = scope;
    loadedRatingVersion = result.ratingVersion;
  }
  if (!result.count) {
    if (active) hideOverview();
    return [];
  }
  const scroll = active ? scroller.scrollTop : position.scroll;
  const anchor = active ? { zoom: level - gridLevel }
    : position.gridAnchor || (route.focus ? { sha: route.focus } : null);
  if (active) {
    discardPartial();
    painted = null;
    // Keep hit targets alive while the new detail pages are on their way.
    const previous = [...mounted];
    mounted.clear();
    for (const [i, element] of previous) {
      const next = index.get(data.shas[i]);
      if (sameScope && next != null && data.hidden[i] === hidden[next] && !data.concealed.has(i)) {
        mounted.set(next, element);
      } else element.remove();
    }
  }
  data = { count: result.count, shas: result.shas, months: result.months, tiles: Int32Array.from(result.tiles),
    hidden, index, concealed: new Set() };
  fills = Array.from({ length: result.count }, (_, i) => '#' + result.colors.slice(i * 6, i * 6 + 6));
  buildPlaces();
  active = true;
  root.hidden = false;
  resizeGrid(anchor);
  if (!data.index.has(anchor?.sha)) scroller.scrollTop = scroll || 0;
  return result.shas;
}

export function hideOverview() {
  guide?.hide();
  discardPartial();
  cancel('collection');
  clearTimeout(settleTimer);
  settleTimer = 0;
  cancelAnimationFrame(frame);
  frame = wheelSteps = zoomRest = 0;
  zoomAnchor = null;
  active = false;
  version++;
  data = places = painted = null;
  selection?.reset(null);
  fills = [];
  requests.reset();
  hovered = -1;
  clearCaptions();
  bitmaps.beginFrame();
  bitmaps.trim();
  if (root) {
    root.hidden = monthLabel.hidden = hud.hidden = true;
    context.clearRect(0, 0, canvas.width, canvas.height);
  }
}

export function redrawOverview(rebuild = false) {
  if (!active) return;
  if (!rebuild) return schedule();
  clearCaptions();
  cancelAnimationFrame(frame);
  draw();
}

// Draw-time check used when tuning: paint `frames` frames down the list and report milliseconds.
export function measureOverview(frames = 60) {
  if (!active || !data) return null;
  const box = layout();
  const span = Math.max(1, box.contentHeight - viewHeight());
  const start = scroller.scrollTop;
  const times = [];
  for (let frameIndex = 0; frameIndex < frames; frameIndex++) {
    scroller.scrollTop = root.offsetTop + (span * frameIndex) / frames;
    const begin = performance.now();
    draw();
    times.push(performance.now() - begin);
  }
  scroller.scrollTop = start;
  times.sort((a, b) => a - b);
  return { columns: box.columns, tilesOnScreen: Math.ceil(viewHeight() / box.rowHeight) * box.columns,
           median: +times[frames >> 1].toFixed(2), worst: +times[frames - 1].toFixed(2) };
}

export function zoomOverview(next) {
  if (active && data) changeZoom(next - level);
}

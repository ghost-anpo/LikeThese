// 全景: the whole filtered library on one canvas, from a few large tiles to thousands of small ones.
// Plain wheel scrolls, Ctrl + wheel (or a trackpad pinch) zooms around the picture under the pointer.
// Every tile is painted in its main colour first, then from pre-cut sheets of small tiles; closer in,
// medium and large tiles arrive in batches in display order, and the closest zoom uses thumbnails.
// A sharper tile only replaces a softer one, so scrolling never shows an empty gap.
import { api, apiBytes, mediaURL, thumbnail, url } from './api.js';
import { $, button, node, run } from './dom.js';
import { galleryParams, prefs, route } from './state.js';

const LEVELS = [3, 4, 5, 6, 8, 10, 13, 16, 20, 25, 32, 40, 50, 64, 80, 100, 128];
const SHEETS = { square: [32, 32, 32], wide: [40, 30, 32] };   // small tiles: width, height, per row
const TILES = { square: { m: 96, l: 240 }, wide: { m: 120, l: 240 } };  // tile widths per size
const HEIGHT = { square: 1, wide: 0.75 };
const LIMITS = { m: 3000, l: 400, xl: 160 };
const PARALLEL = 6;
const BATCH = 128;

const scroller = $('canvas-wrap');
let root;
let stage;
let canvas;
let context;
let hud;
let shapeButtons;
let options;
let data = null;
let fills = [];
let level = Number(readPref('overview-level', 9));
let shape = readPref('overview-shape', 'square');
let frame = 0;
let hovered = -1;
let active = false;
let version = 0;
let zoomRest = 0;
const sheets = new Map();                         // small sheet number -> { bitmap, used, failed }
const tiles = { m: new Map(), l: new Map() };    // content hash -> { bitmap, used, failed }
const thumbs = new Map();                        // content hash -> { bitmap, used, failed }
const wanted = { m: [], l: [] };                 // tiles asked for during this frame, in display order
const queue = [];
let inFlight = 0;
let places = null;                               // where each picture sits in its small sheet
let frameNumber = 0;
let background = '#101012';
let loadedRating = null;

function readPref(key, fallback) {
  try { return localStorage.getItem(key) ?? fallback; } catch { return fallback; }
}

function writePref(key, value) {
  try { localStorage.setItem(key, String(value)); } catch { /* a private window keeps the default */ }
}

function mount() {
  if (root) return;
  root = node('section', 'overview');
  root.setAttribute('aria-label', '全景');
  stage = node('div', 'overview-stage');
  canvas = node('canvas', 'overview-canvas');
  context = canvas.getContext('2d', { alpha: false });
  hud = node('div', 'overview-hud');
  shapeButtons = [['square', '方形'], ['wide', '4:3']].map(([value, label]) => {
    const control = button(label, () => setShape(value), 'overview-shape');
    control.dataset.shape = value;
    return control;
  });
  const shapes = node('div', 'overview-shapes');
  shapes.append(...shapeButtons);
  hud.append(node('span', 'overview-count'), node('span', 'overview-hint', 'Ctrl + 滚轮缩放'), shapes);
  stage.append(canvas, hud);
  root.append(stage);
  $('photo-grid').after(root);
  root.hidden = true;
  scroller.addEventListener('scroll', () => active && schedule(), { passive: true });
  canvas.addEventListener('pointermove', (event) => {
    const index = indexAt(event);
    if (index !== hovered) {
      hovered = index;
      canvas.style.cursor = index >= 0 ? 'pointer' : 'default';
      schedule();
    }
  });
  canvas.addEventListener('pointerleave', () => { hovered = -1; schedule(); });
  canvas.addEventListener('click', (event) => {
    const index = indexAt(event);
    if (index >= 0) run(() => open(index));
  });
  new ResizeObserver(() => active && resize()).observe(root);
}

function layout(width = root.clientWidth) {
  const columns = LEVELS[level];
  const gap = columns >= 64 ? 1 : columns >= 25 ? 2 : columns >= 10 ? 4 : 8;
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
  if (!frame) frame = requestAnimationFrame(draw);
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

function clearSheets() {
  for (const cache of [sheets, tiles.m, tiles.l]) {
    for (const entry of cache.values()) entry.bitmap?.close();
    cache.clear();
  }
  wanted.m.length = wanted.l.length = 0;
}

function lookup(cache, key, path) {
  let entry = cache.get(key);
  if (!entry) {
    entry = { bitmap: null, used: frameNumber, failed: 0 };
    cache.set(key, entry);
    queue.push({ cache, key, path, version });
    pump();
  } else if (!entry.bitmap && entry.failed && performance.now() - entry.failed > 5000) {
    entry.failed = 0;
    queue.push({ cache, key, path, version });
    pump();
  }
  entry.used = frameNumber;
  return entry.bitmap;
}

function sheetBitmap(number) {
  return lookup(sheets, number,
                () => mediaURL('/api/overview/' + shape + '/s/' + number + '.jpg', { rating: route.rating }));
}

// A medium or large tile; the ones not loaded yet are collected and fetched after the frame.
function tileBitmap(size, sha) {
  const cache = tiles[size];
  let entry = cache.get(sha);
  if (!entry) {
    entry = { bitmap: null, used: frameNumber, failed: 0 };
    cache.set(sha, entry);
    wanted[size].push(sha);
  } else if (!entry.bitmap && entry.failed && performance.now() - entry.failed > 15000) {
    entry.failed = 0;
    wanted[size].push(sha);
  }
  entry.used = frameNumber;
  return entry.bitmap;
}

function peek(cache, sha) {
  const entry = cache.get(sha);
  if (entry?.bitmap) entry.used = frameNumber;
  return entry?.bitmap;
}

function requestTiles() {
  for (const size of ['m', 'l']) {
    const shas = wanted[size].splice(0);
    for (let start = 0; start < shas.length; start += BATCH) {
      queue.push({ size, shas: shas.slice(start, start + BATCH), shape, version });
    }
  }
  pump();
}

// One batch: 4-byte big-endian length, then the JPEG, per picture in the order asked (length 0: none yet).
async function loadTiles(job) {
  const buffer = await apiBytes(url('/api/overview/pack', { rating: route.rating }),
                                { shape: job.shape, size: job.size, sha256s: job.shas });
  const view = new DataView(buffer);
  const cache = tiles[job.size];
  let at = 0;
  await Promise.all(job.shas.map((sha) => {
    const length = view.getUint32(at);
    const start = at + 4;
    at = start + length;
    const entry = cache.get(sha);
    if (!entry || job.shape !== shape) return null;
    if (!length) {
      entry.failed = performance.now();
      return null;
    }
    return createImageBitmap(new Blob([new Uint8Array(buffer, start, length)], { type: 'image/jpeg' }))
      .then((bitmap) => {
        if (cache.get(sha) === entry) entry.bitmap = bitmap;
        else bitmap.close();
      }, () => { entry.failed = performance.now(); });
  }));
}

function pump() {
  while (inFlight < PARALLEL && queue.length) {
    const job = queue.shift();
    if (job.shas) {
      if (job.version !== version || job.shape !== shape) {
        for (const sha of job.shas) {
          if (!tiles[job.size].get(sha)?.bitmap) tiles[job.size].delete(sha);
        }
        continue;
      }
      inFlight++;
      loadTiles(job).catch(() => {
        for (const sha of job.shas) {
          const entry = tiles[job.size].get(sha);
          if (entry && !entry.bitmap) entry.failed = performance.now();
        }
      }).finally(() => {
        inFlight--;
        trim();
        schedule();
        pump();
      });
      continue;
    }
    const entry = job.cache.get(job.key);
    if (job.version !== version || !entry) {
      if (entry && !entry.bitmap) job.cache.delete(job.key);
      continue;
    }
    inFlight++;
    fetch(job.path()).then((response) => {
      if (!response.ok) throw new Error(response.status);
      return response.blob();
    }).then((blob) => createImageBitmap(blob)).then((bitmap) => {
      if (job.cache.get(job.key) === entry) entry.bitmap = bitmap;
      else bitmap.close();
      trim();
      schedule();
    }).catch(() => {
      entry.failed = performance.now();
    }).finally(() => {
      inFlight--;
      pump();
    });
  }
}

// Every small sheet stays (together they cover the densest zoom); tiles and thumbnails not drawn
// in the latest frame are dropped once there are too many.
function trim() {
  for (const [cache, limit] of [[tiles.m, LIMITS.m], [tiles.l, LIMITS.l], [thumbs, LIMITS.xl]]) {
    if (cache.size <= limit) continue;
    const stale = [...cache.entries()].filter(([, entry]) => entry.used < frameNumber)
      .sort((a, b) => a[1].used - b[1].used);
    for (const [key, entry] of stale.slice(0, cache.size - limit)) {
      entry.bitmap?.close();
      cache.delete(key);
    }
  }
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

function draw() {
  frame = 0;
  if (!active || !data) return;
  frameNumber++;
  const scale = devicePixelRatio || 1;
  const width = root.clientWidth;
  const height = viewHeight();
  if (canvas.width !== Math.round(width * scale) || canvas.height !== Math.round(height * scale)) {
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
  }
  const box = layout(width);
  const offset = offsetOf(box);
  const size = resolution(box);
  const place = places;
  context.fillStyle = background;
  context.fillRect(0, 0, canvas.width, canvas.height);
  const first = Math.max(0, Math.floor(offset / box.rowHeight));
  const last = Math.min(box.rows - 1, Math.floor((offset + height) / box.rowHeight));
  const shield = prefs.shield;
  const step = box.tileWidth + box.gap;
  const lefts = new Int32Array(box.columns + 1);
  for (let column = 0; column <= box.columns; column++) lefts[column] = Math.round(column * step * scale);
  const tileRight = Math.round(box.tileWidth * scale);
  for (let row = first; row <= last; row++) {
    const y = row * box.rowHeight - offset;
    const top = Math.round(y * scale);
    const tall = Math.round((y + box.tileHeight) * scale) - top;
    const base = row * box.columns;
    const end = Math.min(data.count, base + box.columns);
    for (let index = base; index < end; index++) {
      const left = lefts[index - base];
      const wide = Math.min(tileRight, lefts[index - base + 1] - left - (box.gap ? 1 : 0)) || tileRight;
      if (!(shield && data.hidden[index])) {
        if (size !== 's') {
          const sha = data.shas[index];
          let bitmap = null;
          if (size === 'xl') {
            bitmap = lookup(thumbs, sha, () => thumbnail(sha));
            if (bitmap) {
              drawCover(bitmap, left, top, wide, tall);
              continue;
            }
          }
          bitmap = size === 'l' ? tileBitmap('l', sha) : size === 'xl' ? peek(tiles.l, sha) : null;
          bitmap ||= size === 'm' ? tileBitmap('m', sha) : peek(tiles.m, sha);
          if (bitmap) {
            context.drawImage(bitmap, left, top, wide, tall);
            continue;
          }
        }
        const number = place.sheet[index];
        if (number >= 0) {
          const bitmap = sheetBitmap(number);
          if (bitmap) {
            context.drawImage(bitmap, place.sx[index], place.sy[index], place.width, place.height, left, top, wide, tall);
            continue;
          }
        }
      }
      context.fillStyle = fills[index];
      context.fillRect(left, top, wide, tall);
    }
  }
  if (hovered >= 0) {
    const row = Math.floor(hovered / box.columns);
    const y = row * box.rowHeight - offset;
    context.strokeStyle = 'rgba(255,255,255,.85)';
    context.lineWidth = Math.max(1, scale * (box.columns >= 40 ? 1 : 2));
    context.strokeRect(lefts[hovered % box.columns] + .5, Math.round(y * scale) + .5, tileRight - 1,
                       Math.round(box.tileHeight * scale) - 1);
  }
  // Warm the small sheets one screen above and below, and medium or large tiles half a screen.
  const spare = Math.ceil(height / box.rowHeight);
  for (const row of [first - spare, last + spare]) {
    const index = Math.min(Math.max(0, row), Math.max(0, box.rows - 1)) * box.columns;
    if (index < data.count && place.sheet[index] >= 0) sheetBitmap(place.sheet[index]);
  }
  if (size === 'm' || size === 'l') {
    const half = Math.ceil(spare / 2);
    const ranges = [[last + 1, last + half], [first - half, first - 1]];
    for (const [from, to] of ranges) {
      for (let row = Math.max(0, from); row <= Math.min(box.rows - 1, to); row++) {
        const end = Math.min(data.count, (row + 1) * box.columns);
        for (let index = row * box.columns; index < end; index++) {
          if (!(shield && data.hidden[index])) tileBitmap(size, data.shas[index]);
        }
      }
    }
  }
  if (wanted.m.length || wanted.l.length) requestTiles();
}

function indexAt(event) {
  if (!data) return -1;
  const rect = canvas.getBoundingClientRect();
  const box = layout();
  const x = event.clientX - rect.left;
  const y = event.clientY - rect.top + offsetOf(box);
  const column = Math.floor(x / (box.tileWidth + box.gap));
  const row = Math.floor(y / box.rowHeight);
  if (column < 0 || column >= box.columns || x - column * (box.tileWidth + box.gap) > box.tileWidth) return -1;
  if (y - row * box.rowHeight > box.tileHeight) return -1;
  const index = row * box.columns + column;
  return index < data.count ? index : -1;
}

// Zoom keeps the picture under the pointer where it is.
function zoomTo(next, event) {
  next = Math.min(LEVELS.length - 1, Math.max(0, next));
  if (next === level) return;
  const rect = canvas.getBoundingClientRect();
  const before = layout();
  const pointerY = event ? event.clientY - rect.top : viewHeight() / 2;
  const pointerX = event ? event.clientX - rect.left : root.clientWidth / 2;
  const contentY = offsetOf(before) + pointerY;
  const row = Math.floor(contentY / before.rowHeight);
  const column = Math.min(before.columns - 1, Math.floor(pointerX / (before.tileWidth + before.gap)));
  const index = Math.min(data.count - 1, row * before.columns + column);
  const within = (contentY - row * before.rowHeight) / before.rowHeight;
  level = next;
  writePref('overview-level', level);
  resize();
  const after = layout();
  const targetY = Math.floor(index / after.columns) * after.rowHeight + within * after.rowHeight;
  scroller.scrollTop = root.offsetTop + targetY - pointerY;
  schedule();
}

// Ctrl + wheel never zooms the browser over the content area (the left sidebar keeps it);
// over 全景 it zooms the tiles instead. Listening on the window in the capture phase catches the
// wheel wherever it lands, including floating controls drawn over the content.
function onWheel(event) {
  if (!event.ctrlKey || !event.target.closest?.('#canvas-wrap')) return;
  event.preventDefault();
  if (!active || !data || !root.contains(event.target)) return;
  zoomRest += event.deltaY;
  const step = Math.trunc(zoomRest / 60);
  if (!step) return;
  zoomRest -= step * 60;
  zoomTo(level + Math.sign(step), event);
}

function setShape(next) {
  if (next === shape) return;
  const box = layout();
  const index = Math.floor(offsetOf(box) / box.rowHeight) * box.columns;
  shape = next;
  writePref('overview-shape', shape);
  clearSheets();
  buildPlaces();
  for (const control of shapeButtons) control.setAttribute('aria-pressed', String(control.dataset.shape === shape));
  resize();
  scroller.scrollTop = root.offsetTop + Math.floor(index / layout().columns) * layout().rowHeight;
  schedule();
}

async function open(index) {
  const item = await api('/api/items/' + data.shas[index]);
  options.openViewer(item, [item], canvas);
}

export function initOverview(config) {
  options = config;
  window.addEventListener('wheel', onWheel, { passive: false, capture: true });
}

export async function showOverview() {
  mount();
  active = true;
  version++;
  queue.length = 0;
  root.hidden = false;
  for (const control of shapeButtons) control.setAttribute('aria-pressed', String(control.dataset.shape === shape));
  const current = version;
  const result = await api(url('/api/gallery/overview', galleryParams()));
  if (route.rating !== loadedRating) {
    clearSheets();
    loadedRating = route.rating;
  }
  if (current !== version || !active) return 0;
  const hidden = new Uint8Array(result.count);
  for (let index = 0; index < result.count; index++) hidden[index] = result.protected.charCodeAt(index) === 49;
  data = { count: result.count, shas: result.shas, tiles: Int32Array.from(result.tiles), hidden };
  fills = Array.from({ length: result.count }, (_, index) => '#' + result.colors.slice(index * 6, index * 6 + 6));
  background = getComputedStyle(root).getPropertyValue('--bg').trim() || background;
  buildPlaces();
  hud.querySelector('.overview-count').textContent = result.count.toLocaleString() + ' 张';
  resize();
  return result.count;
}

export function hideOverview() {
  active = false;
  version++;
  queue.length = 0;
  for (const cache of [tiles.m, tiles.l]) {
    for (const [sha, entry] of cache) if (!entry.bitmap) cache.delete(sha);
  }
  if (root) root.hidden = true;
}

export function redrawOverview() {
  if (active) schedule();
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
  if (active && data) zoomTo(next);
}

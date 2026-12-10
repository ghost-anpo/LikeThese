import { bindContextMenu, closeContextMenu, fileContextActions, locateFile } from './context-menu.js';
import { api, cancel, latest, mediaURL, thumbnail, url } from './api.js';
import { $, button, fileName, node, protectedItem, run, toast } from './dom.js';
import { createComparison } from './compare.js';
import { renderDetails } from './details.js';
import { videoItem } from './metadata.js';
import { navigate, prefs, route, setPreference } from './state.js';
import { imageZoom } from './zoom.js';

const dialog = $('viewer');
const sidebar = $('viewer-sidebar');
const media = $('viewer-media');
const quality = $('viewer-quality');
const retryOriginal = $('viewer-retry-original');
const zoom = imageZoom(media, $('viewer-zoom'), $('viewer-fit'), $('viewer-original-size'));
let items = [];
let index = 0;
let revealed = false;
let focusReturn;
let actions;
let comparing = false;
let comparison;
let returnState;
let live = false;
let metadataReady = false;
let related;
let previewImage;
let pendingOriginal;
const warmed = new Map();

function hqURL(item) {
  return mediaURL('/api/preview/' + item.sha256, { tier: 'hq', rating: route.rating });
}

function fullSide(item) {
  return Math.max(item.metadata?.width || item.width || 0, item.metadata?.height || item.height || 0);
}

function warmPreview(item, priority = 'low') {
  if (!item || video(item) || (prefs.shield &&
      (!item.visualRating || item.ocrPrivacy !== false || protectedItem(item)))) return;
  const source = hqURL(item);
  if (warmed.has(source)) return;
  const image = new Image();
  image.fetchPriority = priority;
  warmed.set(source, image);
  image.addEventListener('error', () => warmed.delete(source), { once: true });
  image.src = source;
  while (warmed.size > 12) warmed.delete(warmed.keys().next().value);
}

function warmNeighbors() {
  for (const distance of [-1, 1, -2, 2]) warmPreview(items[index + distance]);
}

async function loadOriginal() {
  const item = current();
  const preview = previewImage;
  if (!item || !preview || pendingOriginal || !viewerOpen() || masked(item)) return;

  quality.textContent = '正在加载原图';
  retryOriginal.hidden = true;
  const image = node('img');
  image.alt = '';
  image.fetchPriority = 'low';
  pendingOriginal = image;
  image.src = mediaURL('/original/' + item.sha256);
  try {
    await image.decode();
    if (pendingOriginal !== image || !isCurrent(item.sha256) || masked(current())) return;
    preview.replaceWith(image);
    previewImage = null;
    zoom.replace(image);
    quality.textContent = '原图画质';
  } catch {
    if (pendingOriginal !== image) return;
    quality.textContent = '预览画质';
    retryOriginal.hidden = false;
    toast('原图打不开，先显示预览');
  } finally {
    if (pendingOriginal === image) pendingOriginal = undefined;
  }
}

export function viewerOpen() { return dialog.open; }
const current = () => items[index];

function isCurrent(sha) {
  return viewerOpen() && !comparing && current()?.sha256 === sha;
}

function masked(item) {
  return prefs.shield && !revealed && (!metadataReady || protectedItem(item));
}

function makeImage(item, quality = 'thumb') {
  const image = node('img');
  image.alt = '';
  image.draggable = false;
  if (quality === 'hq') image.addEventListener('error', () => {
    image.src = thumbnail(item.sha256);
  }, { once: true });
  image.src = quality === 'hq' ? hqURL(item) : thumbnail(item.sha256);
  return image;
}

function makeVideo(sha, autoPlay) {
  const video = node('video');
  video.controls = true;
  video.playsInline = true;
  video.preload = 'metadata';
  video.autoplay = autoPlay;
  video.src = mediaURL('/original/' + sha);
  video.addEventListener('error', () => toast('这个浏览器放不了这段视频'));
  return video;
}

function video(item) {
  return videoItem(item) || videoItem({ extension: fileName(item) });
}

function renderInfo() {
  if (sidebar.hidden || comparing || !current()) return;
  renderDetails(sidebar, current(), { related, metadataReady, revealed }, {
    ...actions, isCurrent, open: openViewer, similar: loadSimilar,
    compare: compareFromViewer,
    person: (person) => navigate({ view: 'gallery', person: String(person.id), title: person.name }, { clean: true }),
    tasks: () => navigate({ view: 'tasks' }, { clean: true })
  });
}

async function loadSimilar(item) {
  related = { loading: true };
  renderInfo();
  try {
    const result = await latest('viewer-similar', async (signal) => {
      const path = '/api/items/' + item.sha256 + '/visual-similar';
      const nearest = await api(url(path, { rating: route.rating, limit: 10 }), { signal });
      if (nearest.items?.length) return nearest.items;
      const fallback = await api(url('/api/similar', {
        sha256: item.sha256, rating: route.rating, limit: 10, maxDistance: 16
      }), { signal });
      return fallback.candidates || [];
    });
    if (result && isCurrent(item.sha256)) related = { items: result };
  } catch (error) {
    if (isCurrent(item.sha256)) related = { error: error.message };
  }
  if (isCurrent(item.sha256)) renderInfo();
}

function syncControls() {
  const item = current();
  const privateFile = !item || (prefs.shield && protectedItem(item));
  const visibleActions = !comparing && metadataReady && !privateFile;
  $('viewer-prev').hidden = $('viewer-next').hidden = $('viewer-info').hidden = comparing;
  $('viewer-prev').disabled = comparing || index === 0;
  $('viewer-next').disabled = comparing || index >= items.length - 1;
  $('viewer-info').disabled = comparing;
  $('viewer-info').setAttribute('aria-pressed', String(!sidebar.hidden));
  $('viewer-locate').hidden = !visibleActions;
  const download = $('viewer-download');
  download.hidden = !visibleActions || video(item || {});
  if (download.hidden) download.removeAttribute('href');
  else download.href = mediaURL('/sanitized/' + item.sha256, { download: 1 });
  $('viewer-live').hidden = !visibleActions || !item?.liveVideoSha256 || (prefs.shield && item.liveVideoProtected);
  $('viewer-live').textContent = live ? '返回静态图' : '播放实况';
  $('viewer-return').hidden = !comparing || !returnState;
}

function render() {
  for (const playing of media.querySelectorAll('video')) {
    playing.pause();
    playing.removeAttribute('src');
    playing.load();
  }
  zoom.set(null);
  previewImage = null;
  const priorOriginal = pendingOriginal;
  pendingOriginal = undefined;
  priorOriginal?.removeAttribute('src');
  retryOriginal.hidden = true;
  quality.hidden = true;
  quality.textContent = '';
  media.replaceChildren();
  media.classList.toggle('comparing', comparing);
  $('viewer-reveal').hidden = true;
  syncControls();
  if (comparing) {
    media.append(comparison.root);
    comparison.recloak();
    return;
  }
  const item = current();
  if (!item) return;
  const hidden = masked(item);
  if (hidden) {
    const image = makeImage(item);
    image.classList.add('sensitive-thumb');
    media.append(image);
    $('viewer-reveal').hidden = false;
    $('viewer-reveal').disabled = !metadataReady;
  } else if (live || video(item)) {
    media.append(makeVideo(live ? item.liveVideoSha256 : item.sha256, live));
  } else {
    previewImage = makeImage(item, 'hq');
    quality.hidden = false;
    media.append(previewImage);
    zoom.set(previewImage, fullSide(item));
    loadOriginal();
    warmNeighbors();
  }
  renderInfo();
}

export async function refreshViewer({ recloak = false } = {}) {
  if (!viewerOpen() || !current()) return;
  if (comparison) {
    await comparison.refresh();
    if (viewerOpen() && comparison) render();
    return;
  }
  const sha = current().sha256;
  const prior = masked(current());
  const detail = await latest('viewer-detail', (signal) => api('/api/items/' + sha + '?detail=1', { signal }));
  if (!detail || !isCurrent(sha)) return;
  items[index] = { ...current(), ...detail };
  metadataReady = true;
  if (recloak) {
    revealed = false;
    live = false;
  }
  if (recloak || prior !== masked(current())) render();
  else {
    syncControls();
    $('viewer-reveal').disabled = false;
    if (previewImage) zoom.updateSize(fullSide(current()));
    renderInfo();
  }
}

function cancelReads() {
  cancel('viewer-detail');
  cancel('viewer-similar');
}

export function recloakViewer() {
  revealed = false;
  live = false;
  if (viewerOpen()) render();
}

function begin(list, selected, trigger, compare = false) {
  cancelReads();
  if (!viewerOpen()) {
    focusReturn = trigger;
    dialog.showModal();
  }
  comparison?.dispose();
  items = [...list];
  index = selected;
  comparing = compare;
  comparison = compare ? createComparison(items, actions) : undefined;
  metadataReady = false;
  related = undefined;
  sidebar.hidden = compare || !prefs.viewerDetails;
  recloakViewer();
  if (!compare) {
    if (prefs.shield) warmPreview(current(), 'high');
    run(refreshViewer);
  }
}

export function openViewer(item, list, trigger = document.activeElement) {
  returnState = undefined;
  const selected = list.findIndex((entry) => entry.sha256 === item.sha256);
  begin(selected < 0 ? [item] : list, Math.max(0, selected), trigger);
}

function openComparison(list, back) {
  const unique = [...new Map(list.filter((entry) => entry?.sha256).map((entry) => [entry.sha256, entry])).values()];
  if (unique.length < 2) return toast('\u6ca1\u6709\u53ef\u5bf9\u6bd4\u7684\u5019\u9009\u56fe');
  returnState = back;
  begin(unique, 0, document.activeElement, true);
}

export function compareViewer(list) {
  openComparison(list);
}

function compareFromViewer(list) {
  openComparison(list, { items, index });
}

function move(delta) {
  const next = index + delta;
  if (comparing || next < 0 || next >= items.length) return;
  begin(items, next, focusReturn);
}

function toggleInfo() {
  if (!comparing) setPreference('viewerDetails', sidebar.hidden);
}

export function syncViewerDetails() {
  if (!viewerOpen() || comparing) return;
  sidebar.hidden = !prefs.viewerDetails;
  $('viewer-info').setAttribute('aria-pressed', String(!sidebar.hidden));
  if (!sidebar.hidden) renderInfo();
  else sidebar.replaceChildren();
}

export function viewerShortcut(event, editing) {
  if (!viewerOpen() || editing || event.ctrlKey || event.metaKey || event.altKey) return false;
  if (comparison) return comparison.shortcut(event);
  switch (event.key.toLowerCase()) {
    case 'arrowleft': move(-1); break;
    case 'arrowright': move(1); break;
    case 'i': toggleInfo(); break;
    case 'p':
      if (!comparing && !event.repeat) run(() => actions.privacy([current().sha256], 'nsfw'));
      break;
    case 'c':
      if (!comparing && !event.repeat) actions.chooseCategory([current().sha256]);
      break;
    default: return false;
  }
  return true;
}

export function initViewer(handlers) {
  actions = handlers;
  bindContextMenu(media, () => {
    const item = current();
    if (!item || comparing) return [];
    const menu = [];
    if (!masked(item) && !live && !video(item)) {
      menu.push(zoom.isFitted() ? ['100% 显示', zoom.actual] : ['适应窗口', zoom.fit]);
    }
    menu.push([sidebar.hidden ? '展开详情栏' : '收起详情栏', toggleInfo],
      ['找相似', () => {
        if (sidebar.hidden) toggleInfo();
        return loadSimilar(item);
      }],
      ['设为私密', () => actions.privacy([item.sha256], 'nsfw')],
      ['设为安全', () => actions.privacy([item.sha256], 'normal')]);
    if (metadataReady) menu.push(...fileContextActions(item, video(item)));
    return menu;
  });
  $('viewer-prev').addEventListener('click', () => move(-1));
  $('viewer-next').addEventListener('click', () => move(1));
  $('viewer-close').addEventListener('click', () => dialog.close());
  $('viewer-info').addEventListener('click', toggleInfo);
  retryOriginal.addEventListener('click', loadOriginal);
  $('viewer-reveal').addEventListener('click', () => { revealed = true; render(); });
  $('viewer-live').addEventListener('click', () => { live = !live; render(); });
  $('viewer-return').addEventListener('click', () => {
    const state = returnState;
    returnState = undefined;
    if (state) begin(state.items, state.index, focusReturn);
  });
  const locate = $('viewer-locate');
  locate.addEventListener('click', () => run(async () => {
    const item = current();
    if (!item) return;
    locate.disabled = true;
    try { await locateFile(item); }
    finally { locate.disabled = false; }
  }));
  dialog.addEventListener('close', () => {
    if (dialog.open) return;
    cancelReads();
    $('viewer-toast').classList.remove('show');
    closeContextMenu();
    comparison?.dispose();
    comparison = undefined;
    comparing = false;
    items = [];
    related = undefined;
    returnState = undefined;
    revealed = false;
    live = false;
    render();
    sidebar.replaceChildren();
    if (focusReturn?.isConnected) focusReturn.focus({ preventScroll: true });
  });
}

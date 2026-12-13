import { photoFocusTarget } from './photo-cards.js';
import { matchPercent } from './pattern-bands.js';
import { bindContextMenu, closeContextMenu, copyStaticImage, fileContextActions, showContextMenu } from './context-menu.js';
import { api, cancel, latest, mediaURL, thumbnail, url } from './api.js';
import { $, fileName, node, protectedItem, run, toast } from './dom.js';
import { createComparison } from './compare.js';
import { renderDetails } from './details.js';
import { videoItem } from './metadata.js';
import { linkPhoto, navigate, prefs, route, setPreference } from './state.js';
import { imageZoom } from './zoom.js';
import { editCopy, closeEditor } from './copy-editor.js';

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
let resolveFocus;
let actions;
let comparing = false;
let comparison;
let returnState;
let live = false;
let metadataReady = false;
let related;
let previewImage;
let pendingOriginal;
let review;
const savingSamples = new Set();
const warmed = new Map();
const hold = $('viewer-hold');
let heldView;
let originalTimer;
hold.onclick = () => hold.setAttribute('aria-pressed', String(hold.getAttribute('aria-pressed') !== 'true'));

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
  const src = quality === 'hq' ? hqURL(item) : thumbnail(item.sha256);
  const image = warmed.get(src) || node('img');
  warmed.delete(src);
  image.alt = '';
  image.draggable = false;
  if (quality === 'hq') image.addEventListener('error', () => {
    image.src = thumbnail(item.sha256);
  }, { once: true });
  image.fetchPriority = 'high';
  if (!image.hasAttribute('src')) image.src = src;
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

function syncReview() {
  const item = current();
  const bar = $('viewer-sample');
  bar.hidden = !review || !item || comparing || live || !metadataReady || masked(item);
  if (bar.hidden) return;
  const sha = item.sha256;
  const label = review.label(sha);
  const pending = savingSamples.has(sha);
  $('viewer-sample-title').textContent = review.name +
    (label === 'positive' && item.score === 1 ? ' · 正例' :
      Number.isFinite(item.score) ? ' · ' + matchPercent(item.score) : '');
  $('viewer-sample-count').textContent = pending ? '保存中…' : (index + 1) + ' / ' + items.length;
  for (const type of ['positive', 'negative']) {
    const control = $('viewer-' + type);
    control.setAttribute('aria-pressed', String(label === type));
    control.disabled = pending;
  }
}

async function markSample(type) {
  if ($('viewer-sample').hidden || !review || !viewerOpen()) return;
  const sha = current().sha256;
  const session = review;
  const sequence = items;
  const advance = $('viewer-sample-next').checked && session.label(sha) !== type;
  if (savingSamples.has(sha)) return;
  savingSamples.add(sha);
  syncReview();
  try {
    await session.sample(sha, type);
    if (advance && sequence === items && session === review && viewerOpen() &&
        !live && !comparing && !masked(current()) && session.label(sha) === type &&
        !document.querySelector('.copy-editor[open]')) move(1);
  } finally {
    savingSamples.delete(sha);
    syncReview();
  }
}

function syncControls() {
  syncReview();
  const item = current();
  const privateFile = !item || (prefs.shield && protectedItem(item));
  const visibleActions = !comparing && metadataReady && !privateFile;
  $('viewer-prev').hidden = $('viewer-next').hidden = $('viewer-info').hidden = comparing;
  $('viewer-prev').disabled = comparing || index === 0;
  $('viewer-next').disabled = comparing || index >= items.length - 1;
  $('viewer-info').disabled = comparing;
  $('viewer-info').setAttribute('aria-pressed', String(!sidebar.hidden));
  hold.hidden = comparing || !item || masked(item) || live || video(item);
  $('viewer-position').textContent = !comparing && items.length > 1 ? (index + 1) + ' / ' + items.length : '';
  $('viewer-more').hidden = comparing;
  $('viewer-copy').hidden = $('viewer-edit').hidden = !canCopy(item);
  if ($('viewer-edit').hidden) closeEditor();
  $('viewer-live').hidden = !visibleActions || !item?.liveVideoSha256 || (prefs.shield && item.liveVideoProtected);
  $('viewer-live').textContent = live ? '返回静态图' : '播放实况';
  $('viewer-return').hidden = !comparing || !returnState;
}

function render() {
  closeContextMenu();
  copying?.abort();
  closeEditor();
  for (const playing of media.querySelectorAll('video')) {
    playing.pause();
    playing.removeAttribute('src');
    playing.load();
  }
  clearTimeout(originalTimer);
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
    zoom.set(previewImage, fullSide(item), heldView);
    heldView = undefined;
    // Let rapid navigation settle before asking for a full-resolution decode.
    originalTimer = setTimeout(loadOriginal, 110);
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
  // Private-only results can still show reference samples from other tiers.
  const rating = review && route.view === 'patterns' && route.rating === 'private' ? 'all' : route.rating;
  let detail;
  try {
    detail = await latest('viewer-detail', signal =>
      api(url('/api/items/' + sha, { detail: 1, rating }), { signal }));
  } catch (error) {
    if (!isCurrent(sha)) return;
    // Never repaint stale details after the item leaves the current visibility scope.
    dialog.close();
    toast(error.status === 404 ? '图片已不在当前范围内' : error.message);
    return;
  }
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
    resolveFocus = photoFocusTarget(trigger);
    dialog.showModal();
  }
  comparison?.dispose();
  if (items !== list) items = [...list];
  index = selected;
  if (!compare) linkPhoto(items[index].sha256);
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

export function openViewer(item, list, trigger = document.activeElement, sampleReview) {
  review = sampleReview;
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
  review = undefined;
  openComparison(list);
}

function compareFromViewer(list) {
  openComparison(list, { items, index });
}

function move(delta) {
  const next = index + delta;
  if (comparing || next < 0 || next >= items.length) return;
  if (hold.getAttribute('aria-pressed') === 'true') heldView = zoom.snapshot() || heldView;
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

const command = /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘' : 'Ctrl+';
let copying;
function canCopy(item) {
  return item && isCurrent(item.sha256) && metadataReady && !live && !video(item) &&
    !protectedItem(item) && !masked(item);
}

async function copyImage() {
  const item = current();
  if (!canCopy(item) || !media.firstElementChild || copying) return;
  const controller = new AbortController();
  copying = controller;
  const control = $('viewer-copy');
  control.disabled = true;
  control.textContent = '复制中…';
  try {
    await copyStaticImage(item, () => media.firstElementChild && canCopy(item), controller.signal);
  } finally {
    copying = undefined;
    control.disabled = false;
    control.textContent = '复制图片';
  }
}

function viewerMenu() {
  const item = current();
  if (!item || comparing) return [];
  const menu = [];
  if (canCopy(item)) {
    menu.push(['复制图片', copyImage, command + 'C / Y'], ['复制并编辑', () => $('viewer-edit').click(), 'E']);
  }
  if (metadataReady && !prefs.shield && item.paths?.[0]) {
    menu.push(['复制文件路径', async () => {
      if (prefs.shield || !isCurrent(item.sha256)) return;
      await navigator.clipboard.writeText(item.paths[0]);
      toast('已复制文件路径');
    }]);
  }
  if (!masked(item) && !live && !video(item)) {
    menu.push([hold.getAttribute('aria-pressed') === 'true' ? '取消保持取景' : '保持取景', () => hold.click()],
      ['适应窗口', zoom.fit, '0'], ['原始大小', zoom.actual, 'Z'],
      ['放大', () => zoom.step(1.25), '+'], ['缩小', () => zoom.step(0.8), '−']);
  }
  menu.push([sidebar.hidden ? '展开详情栏' : '收起详情栏', toggleInfo, 'I'],
    ['找相似', () => {
      if (sidebar.hidden) toggleInfo();
      return loadSimilar(item);
    }],
    ['改分类', () => actions.chooseCategory([item.sha256]), 'C'],
    ['设为私密', () => actions.privacy([item.sha256], 'nsfw'), 'P'],
    ['设为安全', () => actions.privacy([item.sha256], 'normal')]);
  if (metadataReady) menu.push(...fileContextActions(item, video(item) || live));
  return menu;
}

function moreActions() {
  const trigger = $('viewer-more');
  const rect = trigger.getBoundingClientRect();
  showContextMenu(trigger, { target: trigger, clientX: rect.left, clientY: rect.bottom + 6 }, viewerMenu());
}

function wantsImageCopy() {
  return canCopy(current()) && !window.getSelection()?.toString() &&
    !document.querySelector('dialog[open]:not(#viewer)') &&
    !document.activeElement?.closest('input, textarea, select, [contenteditable], video');
}

export function viewerShortcut(event, editing) {
  if (!viewerOpen() || editing || event.altKey || event.defaultPrevented ||
      event.target.closest('video, .ctx-menu, [role="slider"]')) return false;
  if (event.ctrlKey || event.metaKey) {
    if (event.shiftKey || (event.key.toLowerCase() !== 'c' && event.code !== 'KeyC') ||
        !wantsImageCopy()) return false;
    if (!event.repeat) run(copyImage);
    return true;
  }
  if (comparison) return comparison.shortcut(event);
  if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) {
    if (!event.repeat) moreActions();
    return true;
  }
  if (event.shiftKey && event.key !== '+') return false;
  if (!hold.hidden) {
    switch (event.key.toLowerCase()) {
      case '+': case '=': zoom.step(1.25); return true;
      case '-': zoom.step(0.8); return true;
      case '0': zoom.fit(); return true;
      case 'z': if (!event.repeat) zoom.actual(); return true;
      case 'y': if (!event.repeat && wantsImageCopy()) run(copyImage); return true;
      case 'e': if (!event.repeat && canCopy(current())) $('viewer-edit').click(); return true;
    }
  }
  switch (event.key.toLowerCase()) {
    case '1':
    case '2':
      if ($('viewer-sample').hidden || event.shiftKey || event.target.closest('video')) return false;
      if (!event.repeat) run(() => markSample(event.key === '1' ? 'positive' : 'negative'));
      break;
    case 'pageup': case 'arrowleft': move(-1); break;
    case 'pagedown': case 'arrowright': move(1); break;
    case 'i': if (!event.repeat) toggleInfo(); break;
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
  for (const type of ['positive', 'negative']) {
    $('viewer-' + type).addEventListener('click', () => run(() => markSample(type)));
  }
  $('viewer-edit').addEventListener('click', () => {
    const item = current();
    if (!item || !metadataReady || protectedItem(item) || live || comparing) return;
    editCopy(item, () => isCurrent(item.sha256) && metadataReady && !protectedItem(current()));
  });
  bindContextMenu(media, viewerMenu);
  $('viewer-more').onclick = moreActions;
  // Browser Edit → Copy and some embedded browsers bypass keydown.
  document.addEventListener('copy', event => {
    if (!event.isTrusted || event.defaultPrevented || !wantsImageCopy()) return;
    event.preventDefault();
    run(copyImage);
  });
  $('viewer-copy').onclick = () => run(copyImage);
  $('viewer-copy').title += ' (' + command + 'C / Y)';
  $('viewer-edit').title = '复制并编辑 (E)';
  $('viewer-prev').title = '上一项 (← / Page Up)';
  $('viewer-next').title = '下一项 (→ / Page Down)';
  $('viewer-fit').title = '适应窗口 (0)';
  $('viewer-original-size').title = '原始大小 (Z)';
  $('viewer-zoom').title = '滚轮缩放 · 双击放大或还原 · 放大后拖动 · Shift + 滚轮翻页';
  let lastTurn = -Infinity;
  media.addEventListener('wheel', event => {
    if (!event.shiftKey || event.ctrlKey || event.metaKey || event.altKey || hold.hidden) return;
    const delta = event.deltaY || event.deltaX;
    if (!delta) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (event.timeStamp - lastTurn < 200) return;
    lastTurn = event.timeStamp;
    move(Math.sign(delta));
  }, { capture: true, passive: false });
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
  dialog.addEventListener('close', () => {
    if (dialog.open) return;
    if (history.state?.photo) history.back();
    cancelReads();
    $('viewer-toast').classList.remove('show');
    closeContextMenu();
    comparison?.dispose();
    comparison = undefined;
    comparing = false;
    review = undefined;
    heldView = undefined;
    clearTimeout(originalTimer);
    warmed.clear();
    hold.setAttribute('aria-pressed', 'false');
    items = [];
    related = undefined;
    returnState = undefined;
    revealed = false;
    live = false;
    render();
    sidebar.replaceChildren();
    resolveFocus?.()?.focus({ preventScroll: true });
    resolveFocus = focusReturn = undefined;
  });
}

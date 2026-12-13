import { restoreCard, syncCardPrivacy } from './photo-cards.js';
import { initBackground, watchOrganizer } from './background.js';
import { initPlugins } from './plugins.js';
import { api, cancel, latest, url } from './api.js';
import { initLobby, leaveLobby, loadLobby, prepareLobby, syncLobbyPrivacy } from './albums.js';
import { changeGridLayout, clearSelection, initCanvas, leaveCanvas, loadCanvas, locateItem, openLinkedPhoto, refreshCanvasRatings, refreshScannedFiles, scheduleCanvasLayout, setCanvasNote, syncCanvasOverlays, syncCanvasPrivacy } from './canvas.js';
import { $, button, run, toast, toggle } from './dom.js';
import { closeDock, focusSearch, initDock, stopPendingSearch } from './dock.js';
import { applyPreferences, closePanels, initPanels, loadHistory, openSettings, syncHistoryPrivacy, undoHistory } from './panels.js';
import { initReview, leaveReview, loadReview, reviewShortcut, syncReviewPrivacy } from './review.js';
import { canLoadTools, initTools, leaveTools, loadTools, loadToolsConfig, stageToolItems, syncToolsPrivacy } from './tools.js';
import { initLibraries, refreshLibraries, watchFolderScan } from './libraries.js';
import { assetChanges, maintainAssets } from './trash.js';
import { initPatterns, leavePatterns, loadPatterns } from './patterns.js';
import { openTransfer, transferChanges } from './transfers.js';
import { initSpectrum, syncSpectrumRoute } from './spectrum.js';
import { changes, cycleOverlay, initState, navigate, prefs, ratings, route, setPreference } from './state.js';
import { compareViewer, initViewer, openViewer, recloakViewer, refreshViewer, syncViewerDetails, viewerOpen, viewerShortcut } from './viewer.js';

let categories = [];
let wdModelKey = "";
let categoryTask;
let mutating = false;
const categoryDialog = $('category-dialog');
const categoryLabel = (key) => categories.find((entry) => entry.key === key)?.label;
const canvasVisible = () => ['gallery', 'spectrum'].includes(route.view);

async function renderRoute(position = {}) {
  const showing = canvasVisible();
  $('photo-canvas').hidden = !showing;
  syncSpectrumRoute();
  $('review-workbench').hidden = route.view !== 'review';
  $('tools-workbench').hidden = !canLoadTools(route.view);
  $('patterns-workbench').hidden = route.view !== 'patterns';
  if (prefs.sidebar >= 112 && ['patterns', 'spectrum'].includes(route.view)) $('explore-nav').open = true;
  if (route.view !== 'patterns') leavePatterns();
  if (route.view !== 'review') leaveReview();
  if (prefs.sidebar >= 112 && ((canLoadTools(route.view) && route.view !== 'tasks') || route.view === 'review')) $('maintenance-nav').open = true;
  if (!canLoadTools(route.view)) leaveTools();
  $('float-dock').hidden = route.view !== 'gallery';
  if (route.view !== 'gallery') closeDock();
  $('lobby-view').hidden = route.view !== 'albums';
  $('people-view').hidden = route.view !== 'people';
  toggle('.nav-item[data-view]', 'view', route.view);
  toggle('.rating-btn', 'rating', route.rating);
  $('rating-caption').textContent = { safe: '仅安全', mild: '含轻微', all: '全部内容', private: '仅私密' }[route.rating];
  if (showing) {
    leaveLobby();
    await loadCanvas(position);
    prepareLobby();
  } else {
    leaveCanvas();
    if (route.view === 'review') {
      leaveLobby();
      await loadReview();
      if (route.view === 'review') $('canvas-wrap').scrollTop = position.scroll || 0;
    } else if (route.view === 'patterns') {
      leaveLobby();
      await loadPatterns({ fromRoute: true });
    } else if (canLoadTools(route.view)) {
      leaveLobby();
      const view = route.view;
      await loadTools(view);
      if (route.view === view) $('canvas-wrap').scrollTop = position.scroll || 0;
    } else await loadLobby(position);
  }
}

async function refreshCurrent() {
  const position = history.state || {};
  if (viewerOpen()) {
    await refreshViewer({ recloak: true });
  }
  await renderRoute(position);
}

async function modify(path, ids, payload) {
  if (mutating || !ids.length) return;
  mutating = true;
  let changed = 0;
  try {
    for (let offset = 0; offset < ids.length; offset += 100) {
      const result = await api(path, {
        method: 'POST', body: { sha256s: ids.slice(offset, offset + 100), ...payload }
      });
      changed += result.updated || 0;
    }
    toast(changed + ' 张已更新');
  } finally {
    mutating = false;
    if (changed) await Promise.all([refreshCurrent(), loadHistory()]);
  }
}

function privacy(ids, tag) {
  // Remove any full-resolution media until the confirmed privacy state arrives.
  if (viewerOpen() && !mutating) {
    $('viewer-media').replaceChildren();
    $('viewer-sidebar').replaceChildren();
  }
  return modify('/api/privacy-decisions', ids, { tag }).finally(() => {
    if (viewerOpen() && !mutating) recloakViewer();
  });
}

function chooseCategory(ids, side) {
  if (!ids.length || categoryDialog.open) return;
  if (!categories.length) return toast('分类还没加载好');
  categoryDialog.querySelector('h3').textContent = '改' + (side || '') + '分类 · ' + ids.length.toLocaleString() + ' 张';
  categoryTask = ids;
  categoryDialog.returnValue = '';
  categoryDialog.showModal();
}

categoryDialog.addEventListener('close', () => {
  const ids = categoryTask;
  categoryTask = null;
  const category = categoryDialog.returnValue;
  if (category && ids) run(() => modify('/api/organization/decisions', ids, { action: 'categorize_complete', category }));
});

async function similar(item) {
  const page = route;
  const data = await latest('similar', (signal) => api(url('/api/items/' + item.sha256 + '/visual-similar', {
    rating: route.rating, limit: 12
  }), { signal }));
  if (!data || route !== page || document.querySelector("dialog[open]")) return;
  if (data.items?.length) compareViewer([item, ...data.items]);
  else toast(data.ready ? '没找到相似的图' : '找相似暂时用不了');
}

async function loadCategories() {
  const data = await api(url('/api/config', { rating: route.rating }));
  loadToolsConfig(data);
  wdModelKey = data.specializedModels?.[0]?.key || "";
  categories = data.organization?.categories || [];
  if (route.view === 'review') syncReviewPrivacy();
  $('category-choices').replaceChildren(...categories.map(({ key, label }) =>
    button(label, () => categoryDialog.close(key))));
}

function compare(items) {
  if (items.length === 1) return similar(items[0]);
  compareViewer(items);
}

initState();
initViewer({
  categories: () => categories, modelKey: () => wdModelKey, chooseCategory, privacy, noteChanged: setCanvasNote,
  trash: (ids, side) => maintainAssets('move', ids, side),
  classify: (sha, category) => modify('/api/organization/decisions', [sha], { action: 'categorize_complete', category })
});
initPanels({
  categoryLabel, locate: locateItem, afterUndo: refreshCurrent,
  rating: (rating) => {
    if (rating === route.rating) return;
    stopPendingSearch();
    setPreference('rating', rating);
    navigate({ rating, page: 1, focus: '' }, {
      replace: true, outputKey: route.view === 'output' ? history.state?.outputKey : null,
    });
  }
});
initDock();
initSpectrum();
initPatterns({ stageToolItems, chooseCategory, openViewer, openTransfer });
initLobby();
initReview({ categories: () => categories, refreshHistory: () => run(loadHistory) });
initTools({ categories: () => categories, compare, openViewer });
initBackground();
initPlugins(refreshCurrent);
initCanvas({ openViewer, privacy, chooseCategory, similar, compare, stageToolItems, cycleOverlay, refreshCurrent, openSettings, openTransfer });
applyPreferences();

document.querySelectorAll('.nav-item[data-view]').forEach((control) => control.addEventListener('click', () => {
  if (route.view === control.dataset.view && !route.title && !route.focus && !route.period && !route.pattern) return;
  navigate({ view: control.dataset.view }, { clean: true });
}));

function restorePhoto(sha) {
  return canvasVisible() ? openLinkedPhoto(sha) : restoreCard(sha, openViewer);
}

changes.addEventListener('photo', ({ detail }) => {
  if (detail) run(() => restorePhoto(detail));
  else if (viewerOpen()) $('viewer').close();
});

async function loadPage(position) {
  await renderRoute(position);
  if (position?.photo && history.state?.photo === position.photo && !viewerOpen()) {
    await restorePhoto(position.photo);
  }
}

changes.addEventListener('route', (event) => {
  cancel('similar');
  if (viewerOpen()) $('viewer').close();
  stopPendingSearch();
  closePanels();
  run(() => loadPage(event.detail));
});
changes.addEventListener('preferences', (event) => {
  applyPreferences();
  if (event.detail === 'viewerDetails') syncViewerDetails();
  if (event.detail === 'overlay') syncCanvasOverlays();
  if (['fit', 'justified'].includes(event.detail) && route.view === 'gallery' && route.browse === 'grid') run(changeGridLayout);
  else if (['theme', 'thumb', 'gap', 'sidebar', 'radius'].includes(event.detail)) scheduleCanvasLayout();
  if (event.detail === 'shield') {
    if (canvasVisible()) syncCanvasPrivacy();
    syncCardPrivacy();
    syncReviewPrivacy();
    syncToolsPrivacy();
    syncLobbyPrivacy();
    syncHistoryPrivacy();
    recloakViewer();
  }
});

document.addEventListener('keydown', (event) => {
  if (event.defaultPrevented || event.isComposing || event.keyCode === 229 ||
      document.querySelector('dialog[open]:not(#viewer)')) return;
  const editing = Boolean(event.target.closest('input, select, textarea, [contenteditable="true"]'));
  if (!editing && !event.shiftKey && (event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'z') {
    event.preventDefault();
    if (!event.repeat) run(undoHistory);
    return;
  }
  if (viewerOpen()) {
    if (viewerShortcut(event, editing)) event.preventDefault();
    return;
  }
  if (!editing && reviewShortcut(event)) { event.preventDefault(); return; }
  if (!editing && !event.ctrlKey && !event.metaKey && !event.altKey && !event.repeat
      && event.key.toLowerCase() === 'o' && route.view === 'gallery') {
    event.preventDefault();
    cycleOverlay();
    return;
  }
  if (!editing && !event.ctrlKey && !event.metaKey && !event.altKey && event.key === '/' && route.view === 'gallery') {
    event.preventDefault();
    focusSearch();
  } else if (event.key === 'Escape') {
    if ($('bulk-more').open) {
      $('bulk-more').open = false;
      $('bulk-more').querySelector('summary').focus();
      return;
    }
    if (!$('library-panel').hidden || closePanels()) return;
    if ($('float-trigger').getAttribute('aria-expanded') !== 'true') clearSelection();
    closeDock();
    $('search-input').blur();
  }
});

function refreshAfterAssetChange() {
  if (viewerOpen()) $('viewer').close();
  clearSelection();
  run(() => Promise.all([refreshCurrent(), loadHistory(), refreshLibraries()]));
}
assetChanges.addEventListener('changed', refreshAfterAssetChange);
transferChanges.addEventListener('changed', refreshAfterAssetChange);

run(async () => {
  if (await initLibraries() === false) return;
  await Promise.all([loadCategories(), loadHistory(), loadPage(history.state)]);
  await watchFolderScan(refreshScannedFiles);
  await watchOrganizer(async () => {
    if (viewerOpen()) await refreshViewer();
    if (canvasVisible()) await refreshCanvasRatings();
    else if (!canLoadTools(route.view)) await renderRoute(history.state || {});
  });
});

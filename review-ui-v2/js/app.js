import { initOverview } from './overview.js';
import { initBackground } from './background.js';
import { api, latest, url } from './api.js';
import { initLobby, leaveLobby, loadLobby, syncLobbyPrivacy } from './albums.js';
import { clearSelection, initCanvas, leaveCanvas, loadCanvas, locateItem, scheduleCanvasLayout, setCanvasNote, syncCanvasOverlays, syncCanvasPrivacy } from './canvas.js';
import { $, button, run, toast, toggle } from './dom.js';
import { closeDock, focusSearch, initDock, stopPendingSearch } from './dock.js';
import { applyPreferences, closePanels, initPanels, loadHistory, openSettings, syncHistoryPrivacy, undoHistory } from './panels.js';
import { initReview, leaveReview, loadReview, reviewShortcut, syncReviewPrivacy } from './review.js';
import { canLoadTools, initTools, leaveTools, loadTools, loadToolsConfig, stageToolItems, syncToolsPrivacy } from './tools.js';
import { initLibraries, refreshLibraries } from './libraries.js';
import { assetChanges, maintainAssets } from './trash.js';
import { initPatterns, leavePatterns, loadPatterns, syncPatternPrivacy } from './patterns.js';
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
  if (['patterns', 'spectrum'].includes(route.view)) $('explore-nav').open = true;
  if (route.view !== 'patterns') leavePatterns();
  if (route.view !== 'review') leaveReview();
  if (canLoadTools(route.view)) $('maintenance-nav').open = true;
  else leaveTools();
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
  } else {
    leaveCanvas();
    if (route.view === 'review') {
      leaveLobby();
      await loadReview();
      if (route.view === 'review') $('canvas-wrap').scrollTop = position.scroll || 0;
    } else if (route.view === 'patterns') {
      leaveLobby();
      await loadPatterns();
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
  categoryDialog.querySelector('h3').textContent = side ? '\u6539' + side + '\u5206\u7c7b' : '\u6539\u5206\u7c7b';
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
  const data = await latest('similar', (signal) => api(url('/api/items/' + item.sha256 + '/visual-similar', {
    rating: route.rating, limit: 12
  }), { signal }));
  if (!data) return;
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
    navigate({ rating, page: 1, focus: '' }, { replace: true });
  }
});
initDock();
initSpectrum();
initPatterns({ chooseCategory, openViewer, openTransfer });
initLobby();
initReview({ categories: () => categories, refreshHistory: () => run(loadHistory) });
initTools({ categories: () => categories, compare, openViewer });
initOverview({ openViewer });
initBackground();
initCanvas({ openViewer, privacy, chooseCategory, similar, compare, stageToolItems, cycleOverlay, refreshCurrent, openSettings, openTransfer });
applyPreferences();

document.querySelectorAll('.nav-item[data-view]').forEach((control) => control.addEventListener('click', () => {
  if (route.view === control.dataset.view && !route.title && !route.focus && !route.period && !route.pattern) return;
  navigate({ view: control.dataset.view }, { clean: true });
}));

changes.addEventListener('route', (event) => {
  if (viewerOpen()) $('viewer').close();
  stopPendingSearch();
  closePanels();
  run(() => renderRoute(event.detail));
});
changes.addEventListener('preferences', (event) => {
  applyPreferences();
  if (event.detail === 'viewerDetails') syncViewerDetails();
  if (event.detail === 'overlay') syncCanvasOverlays();
  if (['fit', 'thumb', 'gap', 'sidebar', 'justified'].includes(event.detail)) scheduleCanvasLayout();
  if (event.detail === 'shield') {
    syncCanvasPrivacy();
    syncPatternPrivacy();
    syncReviewPrivacy();
    syncToolsPrivacy();
    syncLobbyPrivacy();
    syncHistoryPrivacy();
    recloakViewer();
  }
});

document.addEventListener('keydown', (event) => {
  if (event.isComposing || event.keyCode === 229 || categoryDialog.open || $('smart-dialog').open ||
      $('asset-maintenance-dialog').open || $('transfer-dialog').open) return;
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
    closePanels();
    clearSelection();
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
  try { await initLibraries(); }
  finally { await Promise.all([loadCategories(), loadHistory(), renderRoute(history.state)]); }
});

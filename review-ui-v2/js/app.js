import { restoreCard, syncCardPrivacy } from './photo-cards.js';
import { initBackground, watchOrganizer } from './background.js';
import { initPlugins } from './plugins.js';
import { api, cancel, latest, url } from './api.js';
import { initLobby, leaveLobby, loadLobby, prepareLobby, syncLobbyPrivacy } from './albums.js';
import { changeGridLayout, clearSelection, returnFromSelection, viewerSelection, pickedItems, showInGallery, initCanvas, leaveCanvas, loadCanvas, locateItem, openLinkedPhoto, concealCanvasItems, refreshCanvas, refreshScannedFiles, scheduleCanvasLayout, setCanvasNote, syncCanvasOverlays, syncCanvasPrivacy } from './canvas.js';
import { $, button, run, toast, toggle } from './dom.js';
import { closeDock, closeSources, focusSearch, initDock, stopPendingSearch } from './dock.js';
import { beginAction, undoButton, undoLast } from './undo.js';
import { applyPreferences, closePanels, initPanels, loadHistory, openSettings, syncHistoryPrivacy } from './panels.js';
import { initReview, leaveReview, loadReview, undoReview, reviewShortcut, syncReviewPrivacy } from './review.js';
import { canLoadTools, initTools, leaveTools, loadTools, loadToolsConfig, stageToolItems, syncToolsPrivacy } from './tools.js';
import { initLibraries, refreshLibraries, watchFolderScan } from './libraries.js';
import { assetChanges, maintainAssets } from './trash.js';
import { initPatterns, leavePatterns, loadPatterns } from './patterns.js';
import { openTransfer, transferChanges } from './transfers.js';
import { initSpectrum, syncSpectrumRoute } from './spectrum.js';
import { changes, cycleOverlay, initState, navigate, prefs, ratings, route, setPreference } from './state.js';
import { compareViewer, initViewer, openViewer, recloakViewer, refreshViewer, syncViewerDetails, syncViewerSelection, updateViewerAfterTrash, viewerOpen, viewerShortcut } from './viewer.js';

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
  if (route.view !== 'gallery') closeSources();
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

async function refreshCurrent(change) {
  await Promise.all([
    viewerOpen() && refreshViewer({ recloak: true }),
    canvasVisible() ? refreshCanvas({ change }) : renderRoute(history.state || {}),
  ]);
}

async function revertEdits(scope, entries, label) {
  if (mutating) throw new Error('正在更新，请稍后撤回');
  mutating = true;
  let reverted = 0;
  const count = entries.length;
  try {
    if (scope === 'privacy') {
      if (canvasVisible()) concealCanvasItems(entries.map(row => row.sha256));
      if (viewerOpen()) {
        $('viewer-media').replaceChildren();
        $('viewer-sidebar').replaceChildren();
      }
    }
    while (entries.length) {
      const batch = entries.slice(-100);
      const result = await api('/api/undo', { method: 'POST', body: { scope, entries: batch } });
      reverted += result.reverted;
      entries.splice(-batch.length);
    }
    toast('已撤回「' + label + '」' + reverted + ' 张' + (count > reverted ? '，另有 ' + (count - reverted) + ' 张记录已变化' : ''));
  } catch (error) {
    throw new Error('已确认撤回 ' + reverted + ' 张，还有 ' + entries.length + ' 张待核实。' + error.message);
  } finally {
    mutating = false;
    await Promise.all([refreshCurrent(), loadHistory()]);
  }
}

async function modify(path, ids, payload) {
  if (mutating || !ids.length) return;
  mutating = true;
  const scope = location.search;
  const kind = payload.category ? 'organization' : 'privacy';
  const label = payload.category ? '改分类' : payload.tag === 'normal' ? '设为安全' : payload.tag === 'nsfw' ? '设为私密' : '修改隐私';
  const action = beginAction('正在' + label);
  const entries = [];
  let attempted = 0;
  try {
    for (let offset = 0; offset < ids.length; offset += 100) {
      const sha256s = ids.slice(offset, offset + 100);
      attempted += sha256s.length;
      const result = await api(path, { method: 'POST', body: { sha256s, ...payload } });
      for (const sha256 of sha256s) entries.push({ sha256, historyId: result.historyIds[sha256] });
    }
    action.undo = () => revertEdits(kind, entries, label);
    toast(label + ' · ' + entries.length + ' 张', undoButton(action));
  } catch (error) {
    const rejected = error.status >= 400 && error.status < 500;
    const summary = '已完成 ' + entries.length + ' 张 · ' + (rejected ? '被拒绝 ' : '待核实 ') +
      (attempted - entries.length) + ' 张 · 未提交 ' + (ids.length - attempted) + ' 张';
    action.label = summary + '，请核对操作历史';
    if (entries.length && rejected) action.undo = () => revertEdits(kind, entries, label);
    toast(summary + '。' + error.message, action.undo ? undoButton(action) :
      { label: '查看历史', operation: () => { if ($('history-panel').inert) $('open-history').click(); } });
  } finally {
    mutating = false;
    const change = entries.length === ids.length && scope === location.search ? { ids, ...payload } : null;
    await Promise.all([refreshCurrent(change), loadHistory()]);
  }
}

function privacy(ids, tag) {
  if (mutating || !ids.length) return;
  if (canvasVisible() && tag !== 'normal') concealCanvasItems(ids);
  // Remove any full-resolution media until the confirmed privacy state arrives.
  if (viewerOpen() && !mutating) {
    $('viewer-media').replaceChildren();
    $('viewer-sidebar').replaceChildren();
  }
  return modify('/api/privacy-decisions', ids, { tag });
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
  viewerSelection, pickedItems, showInGallery,
  refreshAfterEditor(sha) {
    if (canvasVisible()) concealCanvasItems([sha]);
    run(refreshCurrent);
  },
  categories: () => categories, modelKey: () => wdModelKey, chooseCategory, privacy, noteChanged: setCanvasNote,
  trash: (ids, side) => maintainAssets('move', ids, side),
  classify: (sha, category) => modify('/api/organization/decisions', [sha], { action: 'categorize_complete', category })
});
initPanels({
  categoryLabel, locate: locateItem, afterUndo: refreshCurrent,
  beforePrivacyUndo: sha => { if (canvasVisible()) concealCanvasItems([sha]); },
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
initPlugins(capability => capability === 'rating' && canvasVisible() && !viewerOpen()
  ? refreshCanvas({ keepFrame: false }) : refreshCurrent());
initCanvas({ openViewer, syncViewerSelection, privacy, chooseCategory, similar, compare, stageToolItems, cycleOverlay, refreshCurrent, openSettings, openTransfer });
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
    if (!event.repeat) run(route.view === 'review' && !viewerOpen() ? undoReview : () => undoLast());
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
    if (event.repeat || returnFromSelection()) return;
    if (!closeDock()) clearSelection(true);
    $('search-input').blur();
  }
});

function refreshAfterAssetChange({ detail }) {
  if (detail?.sha) updateViewerAfterTrash(detail.sha, detail.restored);
  else if (viewerOpen()) $('viewer').close();
  const removed = detail?.removed || (detail?.sha && !detail.restored ? [detail.sha] : null);
  run(() => Promise.all([
    canvasVisible() ? refreshCanvas({ change: removed && { removed } }) : renderRoute(history.state || {}),
    loadHistory(), refreshLibraries(),
  ]));
}
assetChanges.addEventListener('changed', refreshAfterAssetChange);
transferChanges.addEventListener('changed', refreshAfterAssetChange);

run(async () => {
  if (await initLibraries() === false) return;
  await Promise.all([loadCategories(), loadHistory(), loadPage(history.state)]);
  await watchFolderScan(refreshScannedFiles);
  await watchOrganizer(async () => {
    if (viewerOpen()) await refreshViewer();
    if (canvasVisible()) await refreshCanvas();
    else if (!canLoadTools(route.view)) await renderRoute(history.state || {});
  });
});

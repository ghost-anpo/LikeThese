import { stopUndo } from './undo.js';
import { api, latest, thumbnail, url } from './api.js';
import { $, button, node, protectedItem, run, toast, toggle } from './dom.js';
import { showTransferHistory } from './transfers.js';
import { cycleOverlay, overlayLabels, prefs, ratings, setPreference } from './state.js';

const settings = $('settings-panel');
const historyPanel = $('history-panel');
const sidebar = $('sidebar');
const rangeVars = { thumb: '--thumb-size', gap: '--grid-gap', radius: '--card-radius', sidebar: '--sidebar-w' };
const privacyLabels = { normal: '安全', nsfw: '私密', private_self: '本人隐私' };
let historyKind = 'all';
let undoPending = false;
let actions;

export function applyPreferences() {
  for (const control of document.querySelectorAll('[data-setting]')) control.checked = prefs[control.dataset.setting];
  document.documentElement.dataset.theme = prefs.theme;
  document.body.dataset.workspace = prefs.workspace;
  document.body.dataset.fit = prefs.fit;
  document.body.dataset.overlay = prefs.overlay;
  for (const control of document.querySelectorAll('[data-overlay-cycle]')) {
    const label = '信息叠加 · ' + overlayLabels[prefs.overlay];
    control.setAttribute('aria-label', label);
    control.title = label + ' (O)';
    control.classList.toggle('active', prefs.overlay !== 'off');
    if (!control.querySelector('svg')) control.textContent = label;
  }
  for (const control of document.querySelectorAll('[data-justified]')) {
    control.disabled = prefs.fit === 'cover';
    control.classList.toggle('active', prefs.justified && !control.disabled);
    control.setAttribute('aria-pressed', String(prefs.justified && !control.disabled));
  }
  document.body.classList.toggle('shield-on', prefs.shield);
  if (prefs.sidebar < 112 && !sidebar.classList.contains('compact')) {
    for (const menu of sidebar.querySelectorAll('.maintenance')) menu.open = false;
  }
  sidebar.classList.toggle('compact', prefs.sidebar < 112);
  $('shield-toggle').classList.toggle('on', prefs.shield);
  $('shield-toggle').setAttribute('aria-pressed', String(prefs.shield));
  toggle('#theme-seg [data-theme]', 'theme', prefs.theme);
  toggle('#shield-seg [data-shield-startup]', 'shieldStartup', prefs.shieldStartup);
  toggle('#fit-seg [data-fit], #quick-fit-pills [data-fit]', 'fit', prefs.fit);
  for (const [key, property] of Object.entries(rangeVars)) {
    document.documentElement.style.setProperty(property, prefs[key] + 'px');
    $('range-' + key).value = prefs[key];
    $('val-' + key).textContent = prefs[key] + ' px';
  }
  $('resizer').setAttribute('aria-valuenow', prefs.sidebar);
}

export function closePanels() {
  const open = [settings, historyPanel].some((panel) => !panel.inert);
  for (const panel of [settings, historyPanel]) {
    panel.classList.remove('open');
    panel.inert = true;
  }
  for (const id of ['open-settings', 'open-history']) $(id).setAttribute('aria-expanded', 'false');
  return open;
}

function togglePanel(panel, trigger) {
  const open = panel.inert;
  closePanels();
  if (!open) return;
  panel.inert = false;
  panel.classList.add('open');
  trigger.setAttribute('aria-expanded', 'true');
  if (panel === historyPanel) run(loadHistory);
}

function historyLabel(row, state) {
  if (row.kind === 'privacy') return privacyLabels[state?.tag] || '自动';
  if (row.scope === 'review') {
    const standard = state?.standard || (state?.standard_json ? JSON.parse(state.standard_json) : null);
    const status = { deferred: '暂缓', approved: '已完成', corrected: '已修正' }[state?.status];
    return actions.categoryLabel(standard?.contentType) || standard?.contentType || status || '待复核';
  }
  return actions.categoryLabel(state?.category) || '未分类';
}

function renderHistory(rows) {
  const list = $('history-list');
  const transfers = $('transfer-history');
  list.hidden = historyKind === 'transfers';
  transfers.hidden = !['all', 'transfers'].includes(historyKind);
  list.replaceChildren(...rows.map((row) => {
    const item = node('div', 'hist-item');
    const thumb = node('img', 'hist-thumb');
    thumb.src = thumbnail(row.sha256);
    thumb.alt = '';
    thumb.loading = 'lazy';
    if (protectedItem(row)) thumb.classList.add('sensitive-thumb');
    const info = node('div', 'hist-info');
    const name = node('strong', '', prefs.shield && protectedItem(row) ? '已遮挡的图片' : row.name);
    const meta = node('div', 'hist-meta');
    const label = historyLabel(row, row.before) + ' → ' + historyLabel(row, row.after);
    const tag = node('span', 'hist-tag' + (row.kind === 'privacy' ? ' priv' : ''), label);
    const timestamp = node('time', '', new Date(row.createdAt).toLocaleString('zh-CN', { dateStyle: 'short', timeStyle: 'short' }));
    timestamp.dateTime = row.createdAt;
    meta.append(tag, timestamp);
    info.append(name, meta);
    const controls = node('div', 'hist-actions');
    controls.append(button('定位', () => { closePanels(); actions.locate(row); }, 'locate-btn'));
    if (row.canUndo) controls.append(button('撤回', () => run(() => undoHistory(row)), 'undo-btn'));
    else if (row.undoneAction) controls.append(node('span', 'history-undone', '已撤回'));
    item.append(thumb, info, controls);
    return item;
  }));
  if (!rows.length) list.append(node('p', 'history-undone', '这里还没有记录'));
  if (historyKind !== 'transfers') {
    $('hist-foot-summary').textContent = '最近 ' + rows.length + ' 条改动 · Ctrl+Z 撤回本页操作';
  }
}

let historyRows = [];
export function syncHistoryPrivacy() {
  if (!historyPanel.inert) renderHistory(historyRows);
}

export async function loadHistory() {
  const result = await latest('history', async (signal) => {
    const all = await api('/api/history/recent?limit=50', { signal });
    const shown = ['all', 'transfers'].includes(historyKind) ? all : await api(url('/api/history/recent', { kind: historyKind, limit: 50 }), { signal });
    return { all, shown };
  });
  if (!result) return;
  const count = result.all.items.filter((row) => row.canUndo).length;
  $('history-count').textContent = count;
  $('history-count').hidden = count === 0;
  historyRows = result.shown.items;
  if (!historyPanel.inert) {
    renderHistory(historyRows);
    if (['all', 'transfers'].includes(historyKind)) {
      const transfers = await latest('transfer-history', (signal) => showTransferHistory($('transfer-history'), signal));
      if (historyKind === 'transfers' && transfers !== undefined) {
        $('hist-foot-summary').textContent = transfers + ' 批移动记录';
      }
    }
  }
}

export async function undoHistory(row) {
  if (undoPending) return;
  undoPending = true;
  try {
    stopUndo('已在历史中手动撤回，请继续从历史选择');
    const { reverted } = await api('/api/history/undo', {
      method: 'POST', body: { scope: row.scope, sha256: row.sha256, historyId: row.historyId }
    });
    if (reverted && row.kind === 'privacy') actions.beforePrivacyUndo(row.sha256);
    await Promise.all([loadHistory(), reverted && actions.afterUndo()]);
    toast(reverted ? '已撤回改动' : '这条已经被改过，撤回不了');
  } finally {
    undoPending = false;
  }
}

export function openSettings() {
  if (settings.inert) $('open-settings').click();
}

export function initPanels(handlers) {
  const menus = [...sidebar.querySelectorAll('.maintenance')];
  function closeMenus(except) {
    if (!sidebar.classList.contains('compact')) return;
    for (const menu of menus) if (menu !== except) menu.open = false;
  }
  function positionMenu() {
    if (!sidebar.classList.contains('compact')) return;
    const menu = menus.find(item => item.open);
    if (!menu) return;
    const bottom = innerHeight - menu.querySelector('nav').offsetHeight - 10;
    menu.style.setProperty('--menu-top', Math.max(10, Math.min(menu.getBoundingClientRect().top, bottom)) + 'px');
  }
  for (const menu of menus) {
    menu.addEventListener('toggle', () => {
      if (!menu.open || !sidebar.classList.contains('compact')) return;
      closeMenus(menu);
      positionMenu();
    });
  }
  document.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || !sidebar.classList.contains('compact')) return;
    const menu = menus.find(item => item.open);
    if (!menu) return;
    event.stopImmediatePropagation();
    closeMenus();
    menu.querySelector('summary').focus();
  }, true);
  document.addEventListener('click', event => closeMenus(event.target.closest('.maintenance > summary')?.parentElement));
  sidebar.addEventListener('scroll', positionMenu);
  window.addEventListener('resize', positionMenu);
  for (const link of settings.querySelectorAll('[data-section]')) {
    link.addEventListener('click', () => {
      if (link.dataset.section === 'settings-models') $('models-settings').open = true;
      const section = $(link.dataset.section);
      section.tabIndex = -1;
      section.focus({ preventScroll: true });
      section.scrollIntoView({ block: 'start' });
    });
  }
  document.querySelectorAll('[data-setting]').forEach((control) =>
    control.addEventListener('change', () => setPreference(control.dataset.setting, control.checked)));
  actions = handlers;
  document.querySelectorAll('[data-overlay-cycle]').forEach((control) =>
    control.addEventListener('click', cycleOverlay));
  document.querySelectorAll('[data-justified]').forEach((control) =>
    control.addEventListener('click', () => setPreference('justified', !prefs.justified)));
  for (const [trigger, panel] of [['open-settings', settings], ['open-history', historyPanel]]) {
    $(trigger).addEventListener('click', () => togglePanel(panel, $(trigger)));
  }
  document.querySelectorAll('[data-close-panel]').forEach((control) => {
    control.setAttribute('aria-label', '关闭面板');
    control.addEventListener('click', closePanels);
  });
  document.addEventListener('pointerdown', (event) => {
    if (!event.target.closest('.anchor-panel, #open-history, #open-settings')) closePanels();
  });
  document.querySelectorAll('[data-hfilter]').forEach((control) => control.addEventListener('click', () => {
    historyKind = control.dataset.hfilter;
    toggle('[data-hfilter]', 'hfilter', historyKind);
    run(loadHistory);
  }));
  for (const [key, selector] of [['fit', '#fit-seg [data-fit]'], ['theme', '#theme-seg [data-theme]'],
                                 ['shieldStartup', '#shield-seg [data-shield-startup]']]) {
    document.querySelectorAll(selector).forEach((control) =>
      control.addEventListener('click', () => setPreference(key, control.dataset[key])));
  }
  for (const key of Object.keys(rangeVars)) $('range-' + key).addEventListener('input', (event) =>
    setPreference(key, Number(event.target.value)));
  const handle = $('resizer');
  handle.setAttribute('aria-valuemin', '68');
  handle.setAttribute('aria-valuemax', '300');
  handle.addEventListener('pointerdown', (event) => {
    if (event.button !== 0) return;
    event.preventDefault();
    handle.classList.add('dragging');
    handle.setPointerCapture(event.pointerId);
  });
  handle.addEventListener('pointermove', (event) => {
    if (handle.hasPointerCapture(event.pointerId)) setPreference('sidebar', event.clientX);
  });
  handle.addEventListener('lostpointercapture', () => handle.classList.remove('dragging'));
  handle.addEventListener('keydown', (event) => {
    if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
    event.preventDefault();
    setPreference('sidebar', prefs.sidebar + (event.key === 'ArrowRight' ? 4 : -4));
  });
  $('shield-toggle').addEventListener('click', () => setPreference('shield', !prefs.shield));
  document.querySelectorAll('.rating-btn').forEach((control) => control.addEventListener('click', () => {
    const rating = control.dataset.rating;
    if (ratings[rating]) actions.rating(rating);
  }));
}

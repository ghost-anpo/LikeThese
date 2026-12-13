import { api, latest, url } from './api.js';
import { bindContextMenu, copyStaticImage, fileContextActions, showContextMenu } from './context-menu.js';
import { videoItem } from './metadata.js';
import { fileName, protectedItem, run, toast } from './dom.js';
import { prefs, route } from './state.js';

// Only actual photo buttons opt in. Covers, previews and review controls have other semantics.
const photos = new WeakMap();

export function photoFocusTarget(trigger) {
  const sha = photos.get(trigger);
  const view = route.view;
  const rating = route.rating;
  return () => {
    if (route.view !== view || route.rating !== rating) return;
    if (trigger?.isConnected && trigger.getClientRects().length) return trigger;
    if (!sha) return;
    return [...document.querySelectorAll('button[data-photo-action]')].find(button =>
      photos.get(button) === sha && button.getClientRects().length);
  };
}

export function bindPhotoActions(media, item, { area = media, open = () => media.click(), extra, files = true } = {}) {
  if (item.previewOnly) return;
  photos.set(media, item.sha256);
  media.dataset.photoAction = '';
  const video = videoItem(item) || videoItem({ extension: fileName(item) });
  const canCopy = () => media.isConnected && media.getClientRects().length > 0 && !video &&
    item.visualRating === 'safe' && !protectedItem(item);
  let copying = false;
  async function copy() {
    if (copying || !canCopy()) return;
    copying = true;
    const page = route;
    media.setAttribute('aria-busy', 'true');
    try { await copyStaticImage(item, () => page === route && canCopy()); }
    finally {
      copying = false;
      media.removeAttribute('aria-busy');
    }
  }
  function entries(event) {
    const menu = [['打开大图', open, 'Enter']];
    if (canCopy()) menu.push(['复制图片', copy, 'Y']);
    if (extra) menu.push(...extra(event));
    if (files) menu.push(...fileContextActions(item, video));
    return menu;
  }
  bindContextMenu(area, entries);
  media.addEventListener('keydown', event => {
    if (event.defaultPrevented || event.isComposing || event.altKey) return;
    const key = event.key.toLowerCase();
    if (key === 'contextmenu' || (event.shiftKey && key === 'f10')) {
      if (!prefs.customContext) return;
      event.preventDefault();
      const rect = media.getBoundingClientRect();
      showContextMenu(media, { target: media, clientX: rect.left, clientY: rect.top }, entries(event));
      return;
    }
    if (event.shiftKey) return;
    if ((event.metaKey || event.ctrlKey ? key === 'c' : key === 'y') && canCopy() && !window.getSelection()?.toString()) {
      event.preventDefault();
      if (!event.repeat) run(copy);
    }
  });
}

// Cards can be detached and reused by the band sampler. Keep private values out of attributes.
const cards = new WeakMap();
const selector = '[data-photo-card]';

export function bindCard(element, item, updatePrivacy, review) {
  cards.set(element, { item, updatePrivacy, review });
  element.dataset.photoCard = '';
  updatePrivacy();
}

export function syncCardPrivacy(root = document) {
  for (const element of root.querySelectorAll(selector)) cards.get(element)?.updatePrivacy();
}

export function openCard(trigger, openViewer) {
  const container = trigger.closest('.pattern-band-review, .pattern-review') || trigger.closest('.pattern-grid, .tool-duplicate-strip');
  const item = cards.get(trigger).item;
  const list = container ? [...container.querySelectorAll(selector)]
    .filter(el => !el.closest('[hidden]')).map(el => cards.get(el)?.item)
    .filter(entry => entry && !entry.previewOnly) : [item];
  openViewer(item, list, trigger, cards.get(trigger).review);
}

export async function restoreCard(sha, openViewer) {
  const root = document.getElementById(route.view === 'patterns' ? 'patterns-workbench' : 'tools-workbench');
  for (const trigger of root.querySelectorAll(selector)) {
    const item = cards.get(trigger)?.item;
    if (item?.sha256 === sha && !item.previewOnly && trigger.getClientRects().length) {
      return openCard(trigger, openViewer);
    }
  }
  // A copied URL or a later page may have no mounted card. Recheck scope and rating.
  const key = history.state?.wallKey;
  const result = await latest('linked-photo', signal => api(url('/api/patterns/cards', { rating: route.rating }), {
    method: 'POST', body: { sha256s: [sha] }, signal
  }));
  if (!result || history.state?.photo !== sha || history.state?.wallKey !== key) return;
  const item = result.items.find(entry => entry.sha256 === sha);
  if (item) openViewer(item, [item], root);
  else {
    toast('当前图库和分级下无法查看这张图片');
    history.back();
  }
}

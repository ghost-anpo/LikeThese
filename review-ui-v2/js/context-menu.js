import { api, mediaURL } from './api.js';
import { button, node, protectedItem, run, toast } from './dom.js';
import { changes, prefs } from './state.js';

import { maintainAssets, maintenanceLabels } from './trash.js';

const menu = node('div', 'ctx-menu');
menu.hidden = true;
menu.setAttribute('role', 'menu');
let invokingElement;

export function closeContextMenu(restoreFocus = false) {
  if (menu.hidden) return;
  menu.hidden = true;
  if (restoreFocus && invokingElement?.isConnected) invokingElement.focus({ preventScroll: true });
  invokingElement = undefined;
}

export function bindContextMenu(element, entries) {
  element.addEventListener('contextmenu', (event) => {
    if (event.defaultPrevented || event.shiftKey || !prefs.customContext) {
      if (!event.defaultPrevented) closeContextMenu();
      return;
    }
    const actions = entries(event);
    if (!actions?.length) return;
    event.preventDefault();
    closeContextMenu();
    invokingElement = event.target.closest('button, a, [tabindex]') || document.activeElement;
    (element.closest('dialog[open]') || document.body).append(menu);
    menu.replaceChildren(...actions.map(([label, handler]) => {
      const control = button(label, () => {
        closeContextMenu(true);
        run(handler);
      }, 'ctx-item');
      control.setAttribute('role', 'menuitem');
      return control;
    }));
    const anchor = element.getBoundingClientRect();
    menu.hidden = false;
    menu.style.left = Math.max(6, Math.min(event.clientX || anchor.left, innerWidth - menu.offsetWidth - 8)) + 'px';
    menu.style.top = Math.max(6, Math.min(event.clientY || anchor.top, innerHeight - menu.offsetHeight - 8)) + 'px';
    menu.firstElementChild.focus({ preventScroll: true });
  });
}

export async function locateFile(item) {
  const result = await api('/api/items/' + item.sha256 + '/reveal-in-explorer', { method: 'POST' });
  if (!result.opened) throw new Error('没找到这个文件');
  toast('已在文件资源管理器里打开');
}

export function fileContextActions(item, video = false) {
  if (prefs.shield && protectedItem(item)) return [];
  const entries = [['定位文件', () => locateFile(item)]];
  if (!video) entries.push(['去掉拍摄信息下载', () => {
    const link = node('a');
    link.href = mediaURL('/sanitized/' + item.sha256, { download: 1 });
    link.download = '';
    link.click();
  }]);
  entries.push([maintenanceLabels.move, () => maintainAssets('move', [item.sha256])]);
  return entries;
}

document.addEventListener('pointerdown', (event) => {
  if (!menu.contains(event.target)) closeContextMenu();
}, true);
document.addEventListener('keydown', (event) => {
  if (menu.hidden) return;
  if (event.key === 'Escape') {
    event.preventDefault();
    event.stopImmediatePropagation();
    closeContextMenu(true);
  } else if (['ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) {
    event.preventDefault();
    event.stopImmediatePropagation();
    const entries = [...menu.children];
    const current = entries.indexOf(document.activeElement);
    const next = { Home: 0, End: entries.length - 1, ArrowUp: current - 1, ArrowDown: current + 1 }[event.key];
    entries[(next + entries.length) % entries.length].focus({ preventScroll: true });
  } else if (event.key === 'Tab') closeContextMenu();
}, true);
document.addEventListener('scroll', () => closeContextMenu(), true);
addEventListener('resize', () => closeContextMenu());
changes.addEventListener('route', () => closeContextMenu());
changes.addEventListener('preferences', (event) => {
  if (event.detail === 'customContext' || event.detail === 'shield') closeContextMenu();
});

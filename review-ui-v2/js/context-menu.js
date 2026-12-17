import { api, mediaURL } from './api.js';
import { button, node, protectedItem, run, toast } from './dom.js';
import { changes, prefs, route } from './state.js';

import { maintainAssets, maintenanceLabels } from './trash.js';

const menu = node('div', 'ctx-menu');
menu.hidden = true;
menu.setAttribute('role', 'menu');
let invokingElement;

export function closeContextMenu(restoreFocus = false) {
  if (menu.hidden) return;
  menu.hidden = true;
  if (invokingElement?.getAttribute('aria-haspopup') === 'menu') invokingElement.setAttribute('aria-expanded', 'false');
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
    const show = () => showContextMenu(element, event, actions);
    // Some platforms send contextmenu on press, others on release.
    if (rightPress && rightPress.area.contains(event.target)) {
      rightPress.show = show;
      return;
    }
    show();
  });
}

export function showContextMenu(element, event, actions) {
  closeContextMenu();
  invokingElement = event.target.closest('button, a, [tabindex]') || document.activeElement;
  if (invokingElement?.getAttribute('aria-haspopup') === 'menu') invokingElement.setAttribute('aria-expanded', 'true');
  (element.closest('dialog[open]') || document.body).append(menu);
  menu.replaceChildren(...actions.map(([label, handler, shortcut]) => {
    const control = button(label, () => {
      closeContextMenu(true);
      run(handler);
    }, 'ctx-item');
    if (shortcut) control.append(node('kbd', '', shortcut));
    control.setAttribute('role', 'menuitem');
    return control;
  }));
  const anchor = element.getBoundingClientRect();
  menu.hidden = false;
  menu.style.left = Math.max(6, Math.min(event.clientX || anchor.left, innerWidth - menu.offsetWidth - 8)) + 'px';
  menu.style.top = Math.max(6, Math.min(event.clientY || anchor.top, innerHeight - menu.offsetHeight - 8)) + 'px';
  menu.firstElementChild.focus({ preventScroll: true });
}

// Only the surface where the right button went down owns its pending menu.
// Browsers can dispatch contextmenu on either press or release.
let rightPress;
function clearRightPress() { rightPress = null; }
window.addEventListener('mousedown', clearRightPress, true);
window.addEventListener('mousemove', event => {
  if (!(event.buttons & 2)) clearRightPress();
}, true);
window.addEventListener('mouseup', event => {
  if (event.button !== 2) return;
  const press = rightPress;
  clearRightPress();
  if (press?.enabled()) press.show?.();
}, true);
window.addEventListener('blur', clearRightPress);
changes.addEventListener('route', clearRightPress);

export function bindRightWheel(area, enabled, zoom) {
  let suppressMenu = false;
  area.addEventListener('mousedown', event => {
    suppressMenu = false;
    if (event.button === 2 && enabled()) rightPress = { area, enabled };
  }, true);
  area.addEventListener('wheel', event => {
    // WheelEvent.buttons can be zero even while the mouse button is down.
    if (!(rightPress?.area === area || (event.buttons & 2)) || !event.deltaY || !enabled()) return;
    suppressMenu = true;
    if (rightPress?.area === area) rightPress.show = null;
    zoom(event);
    event.preventDefault();
  }, { passive: false, capture: true });
  area.addEventListener('contextmenu', event => {
    if (!suppressMenu || event.button !== 2) return;
    event.preventDefault();
    event.stopPropagation();
    suppressMenu = false;
  }, true);
}

export async function copyStaticImage(item, allowed, signal) {
  if (item.previewOnly || protectedItem(item) || !allowed()) return;
  if (!navigator.clipboard?.write || !window.ClipboardItem) {
    return toast('浏览器不支持复制图片，可改用下载');
  }
  try {
    // Start clipboard.write during the gesture, including in Safari.
    const png = async () => {
      const response = await fetch(mediaURL('/sanitized/' + item.sha256, { rating: route.rating, clipboard: 1 }),
        { cache: 'no-store', signal });
      if (!response.ok) throw new Error();
      const blob = await response.blob();
      if (blob.type !== 'image/png' || signal?.aborted || !allowed()) throw new Error();
      return blob;
    };
    await navigator.clipboard.write([new window.ClipboardItem({ 'image/png': png() })]);
    if (!signal?.aborted && allowed()) toast('已复制完整静态图，已去掉拍摄信息');
  } catch {
    if (!signal?.aborted && allowed()) toast('复制失败，请检查剪贴板权限或改用下载');
  }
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
    entries[(next + entries.length) % entries.length].focus();
  } else if (event.key === 'Tab') closeContextMenu();
}, true);
document.addEventListener('scroll', event => { if (event.target !== menu) closeContextMenu(); }, true);
window.addEventListener('resize', () => closeContextMenu());
changes.addEventListener('route', () => closeContextMenu());
changes.addEventListener('preferences', (event) => {
  if (event.detail === 'customContext' || event.detail === 'shield') closeContextMenu();
});

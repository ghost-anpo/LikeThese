import { api, latest } from './api.js';
import { $, button, node, run, toast } from './dom.js';

const dialog = $('asset-maintenance-dialog');
const form = dialog.querySelector('form');
const post = (url, body) => api(url, { method: 'POST', body });

export const maintenanceLabels = { move: '移到回收站', purge: '清除分析记录' };
export const assetChanges = new EventTarget();

function confirmAction(title, description, purge = false) {
  if (dialog.open) return Promise.resolve(null);
  $('maintenance-title').textContent = title;
  $('maintenance-description').textContent = description;
  $('maintenance-move').hidden = !purge;
  $('maintenance-cache').hidden = !purge;
  form.reset();
  dialog.returnValue = '';
  dialog.showModal();
  return new Promise((resolve) => {
    dialog.addEventListener('close', () => resolve(dialog.returnValue === 'confirm'
      ? { confirm: true, moveOriginal: form.elements.move.checked, cleanCache: form.elements.cache.checked }
      : null), { once: true });
  });
}

export async function maintainAssets(action, shas, side) {
  if (!shas.length) return;
  const purge = action === 'purge';
  const options = await confirmAction(side ? side + ' \u00b7 ' + maintenanceLabels[action] : maintenanceLabels[action],
    purge
      ? '会删掉这 ' + shas.length + ' 张的分析结果和手动标记，撤回不了。原文件不动，下次扫描会重新收进来。'
      : '会把这 ' + shas.length + ' 张移进回收站，图库里相同的副本也一起移走，之后可以原样还原。',
    purge);
  if (!options) return;
  const result = await post(purge ? '/api/assets/purge-db' : '/api/trash/move', { sha256s: shas, ...options });
  assetChanges.dispatchEvent(new Event('changed'));
  toast(result.errors?.length ? '有些文件还没处理完，去回收站看看' :
    result.cacheErrors?.length ? '记录已清除，有些缓存没删掉' : '已处理 ' + result.updated + ' 张');
}

const readableBytes = (bytes) => bytes < 1024 * 1024
  ? (bytes / 1024).toFixed(1) + ' KB'
  : (bytes / (1024 * 1024)).toFixed(1) + ' MB';

export async function loadTrash(target) {
  const result = await latest('trash', (signal) => api('/api/trash', { signal }));
  if (!result || !target.isConnected) return;
  const refresh = async (path, body) => {
    const change = await post('/api/trash/' + path, body);
    if (change.errors?.length) toast(change.errors[0].error);
    return loadTrash(target);
  };
  const empty = async (selection) => {
    const options = await confirmAction('彻底删除回收站文件', '文件会被彻底删除，还原不了。');
    if (options) await refresh('empty', { ...selection, confirm: true });
  };
  const summary = node('div', 'trash-summary');
  summary.append(node('p', 'work-muted', result.items.length + ' 张 · ' + readableBytes(result.totalBytes)),
    node('p', 'work-muted trash-path', result.path));
  if (result.items.some((item) => item.state === 'trashed')) {
    summary.append(button('清空回收站', () => run(() => empty({ all: true })), 'cap-btn danger'));
  }
  if (result.items.some((item) => item.state !== 'trashed')) {
    summary.append(button('重试没处理完的', () => run(() => refresh('retry', {})), 'cap-btn'));
  }
  const list = node('ul', 'trash-list');
  for (const item of result.items) {
    const row = node('li', 'trash-row');
    const info = node('div');
    info.append(node('strong', 'trash-path', item.relativePath),
      node('small', 'work-muted', [item.reason, item.movedAt, readableBytes(item.sizeBytes)].filter(Boolean).join(' · ')));
    if (item.error) info.append(node('small', 'work-muted', item.error));
    row.append(info);
    if (item.state === 'trashed') {
      const actions = node('div', 'maintenance-actions');
      actions.append(button('还原', () => run(() => refresh('restore', { ids: [item.id] })), 'cap-btn'),
        button('彻底删除', () => run(() => empty({ ids: [item.id] })), 'cap-btn danger'));
      row.append(actions);
    }
    list.append(row);
  }
  target.replaceChildren(summary, result.items.length ? list : node('p', 'work-muted', '回收站是空的'));
}

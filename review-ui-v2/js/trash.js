import { beginAction, cancelAction, stopUndo, undoButton } from './undo.js';
import { api, latest } from './api.js';
import { $, button, node, run, toast } from './dom.js';

const dialog = $('asset-maintenance-dialog');
const form = dialog.querySelector('form');
const post = (url, body) => api(url, { method: 'POST', body });

export const maintenanceLabels = { move: '移到回收站', purge: '清除识别结果' };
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

const moving = new Set();

async function moveOne(sha, side) {
  if (moving.has(sha)) return;
  moving.add(sha);
  try {
    const action = beginAction('请在回收站核对最近一次移入');
    const body = { sha256: sha };
    let result = await post('/api/trash/move-single', body);
    if (result.confirmFiles) {
      const title = (side ? side + ' · ' : '') + maintenanceLabels.move;
      if (!await confirmAction(title, '这张图有 ' + result.confirmFiles + ' 个相同文件，要一起移到回收站吗？')) return cancelAction(action);
      result = await post('/api/trash/move-single', { ...body, confirmFiles: result.confirmFiles });
      if (result.confirmFiles) return toast('文件数量有变化，请重新选择');
    }
    const { updated, errors, trashIds } = result;
    if (!updated || errors.length) {
      if (updated) assetChanges.dispatchEvent(new Event('changed'));
      toast(errors[0]?.error || '文件未移动，请检查回收站');
      return;
    }
    const notify = restored => assetChanges.dispatchEvent(new CustomEvent('changed', { detail: { sha, restored } }));
    notify(false);
    if (trashIds.length > 1000) return toast('已移走 ' + updated + ' 个文件，可在回收站还原');
    action.undo = async () => {
      const change = await post('/api/trash/restore', { ids: trashIds });
      if (change.updated) notify(true);
      toast(change.errors[0]?.error || '已还原');
    };
    toast(updated === 1 ? '已移到回收站' : '已移走 ' + updated + ' 个文件', undoButton(action));
  } finally {
    moving.delete(sha);
  }
}

export async function maintainAssets(action, shas, side) {
  if (!shas.length) return;
  if (action === 'move' && shas.length === 1) return moveOne(shas[0], side);
  const purge = action === 'purge';
  const options = await confirmAction(side ? side + ' \u00b7 ' + maintenanceLabels[action] : maintenanceLabels[action],
    purge
      ? '会删掉这 ' + shas.length + ' 张的识别结果和手动标记，撤回不了。原文件不动，下次扫描会重新收进来。'
      : '会把这 ' + shas.length + ' 张移进回收站，图库里相同的副本也一起移走，之后可以原样还原。',
    purge);
  if (!options) return;
  const entry = beginAction(purge ? '清除识别结果无法撤回' : '请在回收站核对最近一次移入');
  const result = await post(purge ? '/api/assets/purge-db' : '/api/trash/move', { sha256s: shas, ...options });
  const removed = !result.errors?.length && result.updated >= shas.length ? shas : null;
  assetChanges.dispatchEvent(new CustomEvent('changed', { detail: { removed } }));
  if (!purge && removed && result.trashIds?.length && result.trashIds.length <= 1000) {
    entry.undo = async () => {
      const change = await post('/api/trash/restore', { ids: result.trashIds });
      assetChanges.dispatchEvent(new Event('changed'));
      toast('已还原 ' + change.updated + ' 个文件' + (change.errors.length ? '，部分未完成，请查看回收站' : ''));
    };
  }
  toast(result.errors?.length ? '有些文件还没处理完，去回收站看看' :
    result.cacheErrors?.length ? '记录已清除，有些缓存没删掉' : '已处理 ' + result.updated + (purge ? ' 张' : ' 个文件'), entry.undo ? undoButton(entry) : undefined);
}

const readableBytes = (bytes) => bytes < 1024 * 1024
  ? (bytes / 1024).toFixed(1) + ' KB'
  : (bytes / (1024 * 1024)).toFixed(1) + ' MB';

export async function loadTrash(target) {
  const result = await latest('trash', (signal) => api('/api/trash', { signal }));
  if (!result || !target.isConnected) return;
  const refresh = async (path, body) => {
    stopUndo('请在回收站核对文件状态');
    const change = await post('/api/trash/' + path, body);
    if (change.errors?.length) toast(change.errors[0].error);
    return loadTrash(target);
  };
  const count = result.items.filter(item => item.state === 'trashed').length;
  const empty = async (item) => {
    const options = await confirmAction(item ? '彻底删除这个文件？' : '彻底删除这 ' + count + ' 个文件？',
      item ? item.relativePath + ' 删除后无法还原。' : '只删除列表中可以还原的文件。删除后无法还原。');
    if (!options) return;
    const selection = item ? { ids: [item.id] } : { emptySnapshot: result.emptySnapshot };
    try {
      await refresh('empty', { ...selection, confirm: true });
    } catch (error) {
      if (error.status === 400 && target.isConnected) await loadTrash(target);
      throw error;
    }
  };
  const summary = node('div', 'trash-summary');
  summary.append(node('p', 'work-muted', result.items.length + ' 张 · ' + readableBytes(result.totalBytes)),
    node('p', 'work-muted trash-path', result.path));
  if (count) {
    summary.append(button('清空回收站', () => run(() => empty()), 'cap-btn danger'));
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
        button('彻底删除', () => run(() => empty(item)), 'cap-btn danger'));
      row.append(actions);
    }
    list.append(row);
  }
  target.replaceChildren(summary, result.items.length ? list : node('p', 'work-muted', '回收站是空的'));
}

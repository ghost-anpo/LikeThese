import { beginAction, stopUndo, undoButton } from './undo.js';
import { api, mediaURL, url } from './api.js';
import { $, button, node, protectedItem, run, toast } from './dom.js';
import { refreshLibraries } from './libraries.js';
import { prefs, route } from './state.js';

const dialog = $('transfer-dialog');
export const transferChanges = new EventTarget();
const endpoint = (id, action) => '/api/transfers/' + id + (action ? '/' + action : '');
const post = (path, body = {}) => api(path, { method: 'POST', body });
const action = (label, handler, primary = false) => button(label, () => run(handler), 'cap-btn' + (primary ? ' primary' : ''));
const wait = (size) => new Promise((resolve) => setTimeout(resolve, size > 200 ? 1100 : 350));
const retryable = batch => batch.items.filter(item =>
  item.status === 'failed' && item.target_action !== 'conflict' && item.trash_batch_id == null).length;
const moved = (batch) => batch.states.done || 0;
const completed = (batch) => moved(batch) + (batch.states.failed || 0) + (batch.states.reverted || 0);
const active = ({ job }) => ['queued', 'running'].includes(job?.status);
const number = (value) => (value || 0).toLocaleString('zh-CN');

function label(text, control) {
  const element = node('label', 'work-field');
  control.setAttribute('aria-label', text);
  element.append(node('span', '', text), control);
  return element;
}

function select(options) {
  const control = node('select');
  for (const [value, text] of options) {
    control.append(new Option(text, value));
  }
  return control;
}

function choice(type, name, text, value = '') {
  const element = node('label', 'transfer-choice');
  const input = node('input');
  Object.assign(input, { type, name, value });
  element.append(input, ' ', text);
  return { element, input };
}

function group(title, ...children) {
  const element = node('fieldset', 'transfer-group');
  element.append(node('legend', '', title), ...children);
  return element;
}

function notifyChanged(batch) {
  const query = new URLSearchParams(location.search);
  const sameSource = batch && query.get('library') === String(batch.from_source_id) &&
    (query.get('sub') || '') === batch.from_scope;
  const removed = sameSource && moved(batch) === batch.items.length ? batch.items.map(item => item.sha256) : null;
  transferChanges.dispatchEvent(new CustomEvent('changed', { detail: { removed } }));
}

async function monitor(batch, changed = () => {}) {
  while (active(batch)) {
    changed(batch);
    await wait(batch.items.length);
    batch = await api(endpoint(batch.id));
  }
  changed(batch);
  return batch;
}

async function undo(batch, itemId, fromShortcut = false) {
  if (!fromShortcut) stopUndo('请在操作历史中核对最近的移动');
  const updated = await monitor(await post(endpoint(batch.id, 'revert'), { itemId }));
  notifyChanged();
  if (updated.job?.status === 'failed') {
    const detail = await api('/api/jobs/current?' + new URLSearchParams({ subScope: updated.from_scope }));
    throw new Error(detail.log?.at(-1) || '撤回没有完成，请检查原来的文件夹和项目回收站');
  }
  toast(itemId === undefined ? '这批移动已撤回' : '这项移动已撤回');
}

function completion(batch, entry) {
  const failed = batch.states.failed || 0;
  const text = (moved(batch) ? '已移动 ' + number(moved(batch)) + ' 项到 ' + batch.targetDisplay : '这批图片没有移走') +
    (failed ? ' · ' + number(failed) + ' 张没移动' : '');
  notifyChanged(batch);
  if (moved(batch)) entry.undo = () => undo(batch, undefined, true);
  toast(text, entry.undo ? undoButton(entry) : undefined);
}

function batchProgress(batch) {
  const progress = node('progress');
  progress.max = batch.items.length;
  progress.value = completed(batch);
  progress.setAttribute('aria-label', '移动进度');
  const status = node('p', 'transfer-progress-text');
  status.setAttribute('role', 'status');
  const stop = action('停止', async () => {
    stop.disabled = true;
    try {
      await post(endpoint(batch.id, 'stop'));
    } catch (error) {
      stop.disabled = false;
      throw error;
    }
  });
  const footer = node('footer', 'work-actions transfer-footer');
  footer.append(stop);
  const content = node('section', 'transfer-preview');
  content.append(node('strong', '', batch.targetDisplay), progress, status);
  dialog.replaceChildren(heading(), content, footer);
  dialog.oncancel = (event) => event.preventDefault();
  function update(current) {
    progress.value = completed(current);
    status.textContent = current.job?.status === 'queued' ? '正在等待其他任务完成' :
      '已处理 ' + number(completed(current)) + ' / ' + number(current.items.length) +
      ' · 已移动 ' + number(moved(current)) + ' · 失败 ' + number(current.states.failed);
    const failure = current.items.find(item => item.status === 'failed' && item.error);
    if (failure && !prefs.shield) status.textContent += ' · ' + failure.error.split('：').slice(1).join('：');
  }
  update(batch);
  return update;
}

function heading() {
  const title = node('h2', '', '移到其他图库');
  title.id = 'transfer-title';
  return title;
}

function interrupted(batch) {
  const rest = batch.items.length - completed(batch);
  const footer = node('footer', 'work-actions transfer-footer');
  const retry = retryable(batch);
  const resume = action(retry ? '重试 ' + number(retry) + ' 项' + (rest ? '并继续移动' : '') : '继续移动', async () => {
    resume.disabled = true;
    try {
      await start(batch, false, Boolean(retry));
    } finally {
      resume.disabled = false;
    }
  }, true);
  footer.append(action('关闭', () => dialog.close()), resume);
  const summary = batch.targetDisplay + ' · 已移动 ' + number(moved(batch)) +
    ' · 待处理 ' + number(rest) + ' · 失败 ' + number(batch.states.failed);
  dialog.replaceChildren(heading(), node('p', '', summary),
    node('p', 'work-muted', retry ? '将核对已有副本，成功后把来源文件移入项目回收站。' : '可以从停止的位置继续。'), footer);
  dialog.oncancel = null;
}

async function follow(batch, entry = beginAction('请在操作历史中查看这批移动')) {
  try {
    const finished = await monitor(batch, batchProgress(batch));
    if (finished.status === 'done') {
      dialog.close();
      completion(finished, entry);
    } else {
      interrupted(finished);
      if (finished.job?.status === 'failed') toast('移动暂停了，请检查图库后再继续');
    }
  } catch (error) {
    interrupted(batch);
    throw error;
  }
}

async function start(batch, remember = false, retryFailed = false) {
  const entry = beginAction('请在操作历史中查看这批移动');
  await follow(await post(endpoint(batch.id, 'run'), { remember, retryFailed }), entry);
}

function previewDetails(batch) {
  const ready = batch.items.length - (batch.actions.conflict || 0);
  const content = node('section', 'transfer-preview');
  content.setAttribute('aria-label', '移动预览');
  content.append(node('h3', '', '将 ' + number(ready) + ' 项移到 ' + batch.targetDisplay));
  const counts = node('ul', 'transfer-counts');
  for (const [count, text] of [
    [batch.actions.reuse, '张在目标里已有相同文件，直接沿用'],
    [batch.actions.copy, '张需要复制'],
    [batch.actions.conflict, '张重名'],
  ]) counts.append(node('li', '', number(count) + ' ' + text));
  if (batch.manualConflicts) {
    counts.append(node('li', '', number(batch.manualConflicts) + ' 处人工设置不同，将保留目标里的设置'));
  }
  content.append(counts);
  if (batch.duplicates) content.append(node('p', '', '当前范围里另有 ' + number(batch.duplicates) + ' 份相同副本，会一起移走。'));
  const evidence = [
    ['metadata', '拍摄信息'], ['organization', '人工分类'], ['privacy', '隐私标记'],
    ['notes', '备注'], ['analysis', '模型识别'], ['ocr', '识别出的文字'],
  ];
  const present = (list) => list.filter(([key]) => batch.carryCounts[key])
    .map(([key, text]) => text + ' ' + number(batch.carryCounts[key])).join(' · ');
  const carried = present(evidence);
  if (carried) content.append(node('p', '', '会带过去：' + carried));
  const faces = batch.carryCounts.faces || 0;
  const skipped = [
    ['history', '操作历史'], ['trash', '回收站记录'], ['livePhotos', '实况照片配对'],
  ];
  const left = present(skipped);
  if (left) content.append(node('p', 'work-muted', '不会带过去：' + left));
  if (faces) {
    content.append(node('p', 'work-muted', '人物分组不会带过去：这批有 ' + number(faces) +
      ' 张含人脸，移过去后可以在目标图库重新建立人物分组。'));
  }
  content.append(node('p', 'work-muted', '完成后，这批图片会从来源图库移出。以后再次导入相同图片时会自动跳过。'));

  if (batch.lowest?.length) {
    const low = node('details');
    low.append(node('summary', '', '匹配分最低的 ' + batch.lowest.length + ' 张'));
    const strip = node('div', 'transfer-strip');
    for (const sample of batch.lowest) {
      const masked = prefs.shield && protectedItem(sample);
      const image = node('img');
      image.alt = masked ? '已遮挡的图片' : '';
      image.src = mediaURL('/thumb/' + sample.sha256 + '.jpg', { rating: route.rating });
      image.classList.toggle('sensitive-thumb', protectedItem(sample));
      const figure = node('figure');
      figure.append(image, node('figcaption', '', Math.round(sample.score * 100) + '%'));
      strip.append(figure);
    }
    low.append(strip);
    content.append(low);
  }
  const conflicts = batch.items.filter(({ target_action }) => target_action === 'conflict');
  if (conflicts.length) {
    const details = node('details');
    const list = node('ul', 'transfer-conflicts');
    for (const item of conflicts) list.append(node('li', '', item.from_relative_path + ' → ' + item.to_relative_path + '（已跳过）'));
    details.append(node('summary', '', '冲突明细'), list);
    content.append(details);
  }
  return content;
}

async function configure(context, libraries) {
  const { template, threshold, count, selected = [] } = context;
  const remembered = template?.destination;
  const form = node('form', 'library-form transfer-form');
  const selectedChoice = choice('radio', 'selection', '已选的 ' + number(selected.length) + ' 张', 'selected');
  selectedChoice.input.disabled = !selected.length;
  selectedChoice.input.checked = Boolean(selected.length);
  const templateLabel = '此相册全部匹配（' +
    (threshold === undefined ? '' : Math.round(Number(threshold) * 100) + '%，') + number(count) + ' 张）';
  const templateChoice = choice('radio', 'selection', templateLabel, 'template');
  templateChoice.input.checked = !selected.length;
  form.append(group('范围', selectedChoice.element, ...(template ? [templateChoice.element] : [])));

  const target = select([['', '请选择图库'], ...libraries.map(({ id, name, offline }) =>
    [id, name + (offline ? '（离线）' : '')])]);
  libraries.forEach((entry, index) => { target.options[index + 1].disabled = entry.offline; });
  if (remembered && libraries.some(({ id, offline }) => id === remembered.libraryId && !offline)) {
    target.value = remembered.libraryId;
  }
  const paths = node('div', 'work-actions transfer-folders');
  const create = choice('checkbox', 'create', '新建子文件夹');
  const folderName = node('input');
  folderName.type = 'text';
  folderName.autocomplete = 'off';
  const newFolder = label('新文件夹名称', folderName);
  newFolder.hidden = true;
  const remember = choice('checkbox', 'remember', '记住为 ' + (template?.name || '') + ' 相册的去向');
  remember.input.checked = Boolean(target.value);
  const keep = choice('radio', 'placement', '保留来源目录', 'keep');
  const flat = choice('radio', 'placement', '展平', 'flat');
  (remembered?.placement === 'flat' ? flat : keep).input.checked = true;
  const suffix = choice('checkbox', 'suffix', '重名时自动改名（例如 IMG_1950-3fa2c1.PNG）');
  suffix.element.hidden = true;
  form.append(group('目标', label('图库', target), paths, create.element, newFolder,
    ...(template ? [remember.element] : [])), group('放置', keep.element, flat.element), suffix.element);
  const output = node('div');
  const footer = node('footer', 'work-actions transfer-footer');
  let batch;
  let busy = false;
  let folderVersion = 0;
  let folder = '';
  const add = node('details', 'library-form');
  const path = node('input');
  path.type = 'text';
  path.placeholder = '已有文件夹的完整路径';
  const feedback = node('p', 'work-muted');
  feedback.setAttribute('role', 'status');
  add.open = !libraries.some(({ offline }) => !offline);
  form.hidden = add.open;
  const register = action('添加并选中', async () => {
    if (busy) return;
    if (!path.value.trim()) {
      path.focus();
      return;
    }
    changed();
    busy = true;
    buttons();
    feedback.textContent = '正在添加图库…';
    try {
      const { id } = await post('/api/libraries?sourceId=&subScope=', {
        path: path.value.trim(), independent: true, activate: false,
      });
      run(refreshLibraries);
      if (!add.isConnected) return;
      const name = path.value.trim().split(/[\\/]/).filter(Boolean).pop();
      target.add(new Option(name, id));
      target.value = id;
      path.value = '';
      add.open = false;
      form.hidden = false;
      create.input.checked = false;
      paths.hidden = false;
      newFolder.hidden = true;
      await loadFolders();
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      busy = false;
      buttons();
    }
  }, true);
  add.append(node('summary', '', '添加目标图库'),
    node('p', 'work-muted', '请先在现有图库之外建好文件夹。添加后仍保留当前选择，确认移动前不会改动原件。只需副本可使用「导出」。'),
    label('目标文件夹', path), register);
  const preview = action('预览移动', generate, true);
  const confirmMove = action('', async () => {
    busy = true;
    buttons();
    try {
      await start(batch, remember.input.checked);
    } finally {
      busy = false;
      buttons();
    }
  }, true);
  preview.classList.add('plan-preview');
  footer.append(preview, action('取消', () => dialog.close()), confirmMove);
  form.addEventListener('submit', (event) => { event.preventDefault(); if (!preview.disabled) run(generate); });

  function buttons() {
    const planned = batch?.items.length - (batch?.actions.conflict || 0);
    form.inert = busy;
    add.inert = busy;
    preview.disabled = busy || Boolean(batch) || !target.value || (create.input.checked && !folderName.value.trim());
    preview.hidden = form.hidden;
    confirmMove.hidden = !batch;
    confirmMove.disabled = busy || !planned;
    confirmMove.textContent = '移动 ' + number(planned) + ' 张';
    create.input.disabled = !target.value;
  }
  function changed() {
    batch = null;
    feedback.textContent = '';
    output.replaceChildren();
    buttons();
  }
  async function directory(level, parent, version, rememberedPath = '') {
    const data = await api('/api/libraries/children?' + new URLSearchParams({ sourceId: target.value, subScope: parent }));
    if (version !== folderVersion) return;
    if (!data.children.length && level) return;
    const control = select([[parent, level ? '使用此文件夹' : '图库根目录'],
      ...data.children.map(({ scope, name }) => [scope, name])]);
    const element = label(level ? '下一级文件夹' : '子文件夹', control);
    paths.append(element);
    async function next(restore) {
      while (element.nextElementSibling) element.nextElementSibling.remove();
      folder = control.value;
      changed();
      if (folder !== parent) await directory(level + 1, folder, ++folderVersion, restore);
    }
    control.addEventListener('change', () => run(() => next('')));
    const initial = data.children.find(({ scope }) => rememberedPath === scope || rememberedPath.startsWith(scope + '/'));
    if (initial) {
      control.value = initial.scope;
      await next(rememberedPath);
    }
  }
  async function loadFolders(restore = '') {
    paths.replaceChildren();
    folder = '';
    changed();
    const version = ++folderVersion;
    if (target.value) await directory(0, '', version, restore);
  }
  target.addEventListener('change', () => run(() => loadFolders()));
  create.input.addEventListener('change', () => {
    paths.hidden = create.input.checked;
    newFolder.hidden = !create.input.checked;
  });
  form.addEventListener('change', (event) => {
    if (event.target === remember.input) return;
    changed();
    if (event.target === suffix.input) run(generate);
  });
  folderName.addEventListener('input', changed);

  async function generate() {
    if (busy) return;
    busy = true;
    buttons();
    try {
      feedback.textContent = '正在检查目标文件和重名冲突…';
      const values = new FormData(form);
      batch = await post(url('/api/transfers/preview', { rating: route.rating }), {
        selection: values.get('selection'), sha256s: selected, templateId: template?.id,
        threshold: threshold === undefined ? undefined : Number(threshold), targetLibrary: Number(target.value),
        folder: create.input.checked ? folderName.value.trim() : folder, newFolder: create.input.checked,
        placement: values.get('placement'), conflictMode: suffix.input.checked ? 'suffix' : 'skip',
      });
      suffix.element.hidden = !batch.actions.conflict && !suffix.input.checked;
      feedback.textContent = '';
      if (dialog.open) output.replaceChildren(previewDetails(batch));
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      busy = false;
      buttons();
    }
  }

  dialog.replaceChildren(heading(), add, form, feedback, output, footer);
  dialog.oncancel = null;
  buttons();
  if (target.value) await loadFolders(remembered?.scope);
}

export async function openTransfer(context) {
  if (dialog.open) return;
  const status = node('p', 'work-muted', '正在读取图库…');
  dialog.replaceChildren(heading(), status);
  dialog.showModal();
  try {
    const pending = await api(url('/api/transfers/pending', { templateId: context.template?.id }));
    if (!dialog.open) return;
    if (pending.batch) {
      if (active(pending.batch)) await follow(pending.batch);
      else interrupted(pending.batch);
      return;
    }
    const { libraries } = await api('/api/transfers/targets');
    if (dialog.open) await configure(context, libraries);
  } catch (error) {
    if (dialog.open && status.isConnected) dialog.close();
    throw error;
  }
}

function historyTarget(item) {
  const name = item.destination?.split('/').filter(Boolean).at(-1) || '已移除的图库';
  return [name, item.to_scope].filter(Boolean).join(' / ');
}

export async function showTransferHistory(container, signal) {
  const { items } = await api('/api/transfers/history', { signal });
  const previous = new Set([...container.querySelectorAll('details[open]')].map((item) => item.dataset.batch));
  const cards = items.map((item) => {
    const details = node('details', 'transfer-history-item');
    details.dataset.batch = item.id;
    const status = item.status === 'reverted' ? '已撤回' : item.status === 'done' ?
      '已移动 ' + number(item.moved) + ' 张' : '未完成';
    details.append(node('summary', '', status + ' · ' + historyTarget(item)));
    const date = new Date(item.created_at).toLocaleString('zh-CN', { dateStyle: 'short', timeStyle: 'short' });
    details.append(node('p', 'work-muted', date + (item.failed ? ' · ' + number(item.failed) + ' 张没移动' : '')));
    const actions = node('div', 'work-actions');
    details.append(actions);
    const rows = node('ul', 'transfer-history-rows');
    details.append(rows);
    async function load() {
      const batch = await api(endpoint(item.id));
      const canRevert = ['done', 'stopped'].includes(batch.status) && !active(batch);
      actions.replaceChildren();
      if (canRevert) actions.append(action('撤回整批', () => undo(batch)));
      if (canRevert && batch.status === 'done' && retryable(batch)) {
        actions.append(action('重试失败项', () => {
          if (dialog.open) return;
          dialog.showModal();
          interrupted(batch);
        }));
      }
      if (['stopped', 'running'].includes(batch.status)) {
        actions.append(action(active(batch) ? '查看进度' : '继续移动', async () => {
          if (dialog.open) return;
          dialog.showModal();
          if (active(batch)) await follow(batch);
          else interrupted(batch);
        }));
      }
      rows.replaceChildren(...batch.items.map((entry) => {
        const row = node('li');
        const state = { done: '已移动', failed: '未移动', reverted: '已撤回' }[entry.status] || '待完成';
        row.append(node('span', '', entry.from_relative_path), node('small', 'work-muted', state));
        if (entry.error) row.append(node('small', 'work-muted', entry.error));
        if (canRevert && entry.status === 'done') row.append(action('撤回这项', () => undo(batch, entry.id)));
        return row;
      }));
    }
    details.addEventListener('toggle', () => { if (details.open) run(load); });
    details.open = previous.has(item.id);
    return details;
  });
  container.replaceChildren(...(cards.length ? cards : [node('p', 'history-undone', '暂无图库移动记录')]));
  return cards.length;
}

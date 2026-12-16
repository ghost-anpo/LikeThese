import { api, setRequestLibrary } from './api.js';
import { $, button, node, run, toast } from './dom.js';

const trigger = $('library-trigger');
const panel = $('library-panel');
const form = $('library-form');
const settings = $('trash-settings');
const post = (url, body) => api(url, { method: 'POST', body });

function setOpen(open) {
  panel.hidden = !open;
  trigger.setAttribute('aria-expanded', String(open));
  if (!open) form.hidden = true;
  else api('/api/settings/unrated').then(({ unrated }) => {
    $('library-unrated').textContent = unrated === 'private'
      ? '未分级图片暂时隐藏，判定安全后才会在这里显示。'
      : '未分级图片也会出现在「安全」里。添加私人文件夹前，建议改为默认隐私。';
  }).catch(() => {
    $('library-unrated').textContent = '无法读取分级设置，请先检查服务状态。';
  });
}

function libraryURL(id, sub = '') {
  const pathname = location.pathname;
  const current = new URLSearchParams(location.search);
  const params = new URLSearchParams();
  if (id) params.set('library', id);
  if (sub) params.set('sub', sub);
  for (const key of ['view', 'rating']) {
    if (current.get(key)) params.set(key, current.get(key));
  }
  return pathname + '?' + params;
}

async function switchTo(id, sub) {
  await post('/api/libraries/active?sourceId=' + id + '&subScope=' + encodeURIComponent(sub), { sourceId: id });
  location.assign(libraryURL(id, sub));
}

const stateLabel = { unscanned: '待添加照片', offline: '文件夹不可用' };
let renderTree;
let librariesPresent = false;
const expandedFolders = new Set();
const scanKey = (id, sub = '') => 'folder-scan:' + id + ':' + sub;
let activeScanKey;

async function scanAndOpen(id, sub = '') {
  const target = new URL(libraryURL(id, sub), location.origin);
  target.searchParams.set('view', 'gallery');
  try {
    const job = await post('/api/jobs/queue?sourceId=' + id + '&subScope=' + encodeURIComponent(sub),
      { name: 'scan', parameters: { limit: 0, organize: true } });
    sessionStorage.setItem(scanKey(id, sub), job.id);
  } catch {
    // Registration already succeeded. Keep the new folder accessible for retry.
    sessionStorage.setItem(scanKey(id, sub), 'failed');
  }
  location.assign(target);
}

export async function watchFolderScan(refresh) {
  const key = activeScanKey;
  const id = key && sessionStorage.getItem(key);
  if (!id) return;
  if (id === 'failed') {
    renderTree();
    setOpen(true);
    toast('文件夹已添加，扫描未启动。请在图库菜单重试。');
    return;
  }
  const label = $('library-scan');
  let written = 0;
  try {
    while (key === activeScanKey) {
      let job = await api('/api/jobs/current');
      if (job.id !== id) {
        const { queue } = await api('/api/jobs/queue');
        job = queue.find(entry => entry.id === id);
        if (!job) {
          const snapshot = await api('/api/jobs');
          job = [snapshot.current, ...snapshot.history].find(entry => entry?.id === id);
        }
      }
      if (!job || !['queued', 'running'].includes(job.status)) {
        const retry = job && ['failed', 'stopped', 'interrupted'].includes(job.status);
        if (retry) sessionStorage.setItem(key, 'failed');
        else sessionStorage.removeItem(key);
        await refreshLibraries();
        if (retry) {
          renderTree();
          setOpen(true);
          toast('扫描未完成，可在图库菜单重试并继续自动整理。');
        } else if (!job) toast('无法确认扫描结果，请在「图库状况」中检查任务历史。');
        await refresh(true);
        return;
      }
      label.hidden = false;
      label.textContent = job.status === 'queued' ? '等待扫描…' : '正在扫描文件夹…';
      if (job.counts?.written > written) {
        written = job.counts.written;
        await refresh(false);
      }
      await new Promise(resolve => setTimeout(resolve, 1000));
    }
  } finally {
    label.hidden = true;
  }
}

function folderPath(entry, scope = '') {
  const root = entry.linuxPath || entry.windowsPath;
  if (!scope) return root;
  const separator = root.startsWith('/') ? '/' : '\\';
  return root.replace(/[\\/]$/, '') + separator + scope.replaceAll('/', separator);
}

export async function refreshLibraries() {
  const { activeId, activeSubScope, activeNode, libraries, legacyLibraries } = await api('/api/libraries?tree=0');
  const requested = new URLSearchParams(location.search).get('sub') || '';
  const active = libraries.find(({ id }) => id === activeId);
  const sub = activeNode ? activeSubScope : activeSubScope ||
    (active?.subScopes?.some(({ name }) => name === requested) ? requested : '');
  activeScanKey = active && scanKey(active.id, sub);
  if (active) {
    setRequestLibrary(active.id, sub);
    const label = sub ? active.name + ' / ' + sub.replaceAll('/', ' / ') : active.name;
    $('library-name').textContent = label;
    const path = folderPath(active, sub);
    $('library-path').textContent = path;
    trigger.title = label + ' · ' + path;
    if (new URLSearchParams(location.search).get('library') !== String(active.id) || requested !== sub) {
      const target = new URL(location.href);
      target.searchParams.set('library', active.id);
      target.searchParams.delete('token');
      if (sub) target.searchParams.set('sub', sub);
      else target.searchParams.delete('sub');
      history.replaceState(history.state, '', target);
    }
  }

  const openFolders = new Set(expandedFolders);
  if (active) {
    openFolders.add(active.id + ':');
    const parts = sub.split('/').filter(Boolean);
    for (let depth = 1; depth < parts.length; depth++) {
      openFolders.add(active.id + ':' + parts.slice(0, depth).join('/'));
    }
  }

  function directoryOption(entry, directory, isRoot = false) {
    const scope = directory.scope || '';
    const key = entry.id + ':' + scope;
    const selected = entry.id === activeId && sub === scope;
    const branch = node('div', 'library-branch');
    const row = node('div', 'library-tree-row');
    const children = node('div', 'library-tree-children');
    children.hidden = true;
    let loaded = false;
    async function openChildren() {
      children.hidden = false;
      expand.setAttribute('aria-expanded', 'true');
      expand.setAttribute('aria-label', '收起 ' + directory.name);
      expandedFolders.add(key);
      if (loaded) return;
      children.replaceChildren(node('small', 'library-tree-note', '正在读取文件夹…'));
      try {
        const entries = activeNode
          ? (await api('/api/libraries/children?sourceId=' + entry.id + '&subScope=' + encodeURIComponent(scope))).children
          : scope ? [] : (entry.subScopes || []).map((item) => ({ ...item, scope: item.name }));
        if (!entries.length) {
          children.hidden = true;
          expand.hidden = true;
          expandedFolders.delete(key);
          return;
        }
        loaded = true;
        children.replaceChildren(...entries.map((child) => directoryOption(entry, child)));
      } catch {
        children.replaceChildren(button('读取失败，重试', () => run(openChildren), 'library-tree-note'));
      }
    }
    const expand = button('', () => {
      if (children.hidden) run(openChildren);
      else {
        children.hidden = true;
        expand.setAttribute('aria-expanded', 'false');
        expand.setAttribute('aria-label', '展开 ' + directory.name);
        expandedFolders.delete(key);
        openFolders.delete(key);
      }
    }, 'library-expand');
    expand.setAttribute('aria-label', '展开 ' + directory.name);
    expand.setAttribute('aria-expanded', 'false');
    expand.hidden = directory.state === 'offline' || (!activeNode && (scope || !entry.subScopes?.length));
    const path = folderPath(entry, scope);
    const item = button('', () => run(() => selected ? setOpen(false) : switchTo(entry.id, scope)), 'library-option');
    item.setAttribute('aria-current', String(selected));
    item.title = path;
    const label = directory.state === 'offline' && !isRoot ? '文件夹不可用' : stateLabel[directory.state];
    item.append(node('strong', '', directory.name));
    if (isRoot || label) item.append(node('small', '', [isRoot && path, label].filter(Boolean).join(' · ')));
    item.disabled = directory.state === 'offline' && !isRoot;
    row.append(expand, item);
    branch.append(row, children);
    if (!expand.hidden && openFolders.has(key)) run(openChildren);
    return branch;
  }

  librariesPresent = libraries.length > 0;
  $('library-add').hidden = !librariesPresent;
  trigger.dataset.empty = String(!librariesPresent);
  const list = $('library-list');
  renderTree = () => {
    list.replaceChildren(...(libraries.length
      ? libraries.map((entry) => directoryOption(entry, entry, true))
      : [node('small', 'library-tree-note', '还没有图库')]));
    if (scan) list.append(scan);
  };
  const management = $('library-management');
  management.replaceChildren(...libraries.map((entry) => {
    const group = node('div', 'library-management-item');
    const name = node('strong', '', entry.name);
    const directory = node('small', '', folderPath(entry));
    const actions = node('div', 'library-actions');
    actions.append(button('更换文件夹位置', () => run(async () => {
      const path = prompt('「' + entry.name + '」移到了哪里？', folderPath(entry));
      if (path === null || !path.trim()) return;
      await post('/api/libraries/' + entry.id + '?sourceId=' + entry.id + '&subScope=', { path });
      location.assign(libraryURL(activeId));
    })), button('移除图库', () => run(async () => {
      if (!confirm('从应用移除「' + entry.name + '」？\n这个图库的识别结果和手动标记会被删掉，硬盘上的文件不动。')) return;
      const result = await api('/api/libraries/' + entry.id + '?sourceId=' + entry.id + '&subScope=', { method: 'DELETE', body: { confirm: true } });
      if (entry.id === activeId) location.assign(libraryURL(result.activeId));
      else await refreshLibraries();
    })));
    group.append(name, directory, actions);
    return group;
  }));
  for (const entry of legacyLibraries || []) {
    if (!entry.retainedIndex && !entry.retainedManual && !entry.historyAvailable) continue;
    const row = node('div', 'library-management-item');
    row.append(node('strong', '', '以前单独使用的文件夹'), node('small', '', folderPath(entry)));
    if (entry.historyAvailable) {
      const link = node('a', '', '查看以前的任务');
      const target = new URL(libraryURL(entry.parent_id, entry.scope), location.origin);
      target.searchParams.set('view', 'tasks');
      link.href = target.href;
      row.append(link);
    }
    management.append(row);
  }
  let scan;
  const pending = active && sessionStorage.getItem(activeScanKey);
  const unscanned = activeNode ? activeNode.state === 'unscanned' : active && !active.lastScanAt && !sub;
  if (active && ((unscanned && !pending) || pending === 'failed')) {
    scan = button(pending === 'failed' ? '重试扫描并继续自动整理' : '查找这个文件夹里的照片和视频', () => run(async () => {
      scan.disabled = true;
      try {
        await scanAndOpen(active.id, sub);
      } finally { scan.disabled = false; }
    }), 'library-add');
  }
  if (!panel.hidden) renderTree();
  return libraries.length;
}

export async function initLibraries() {
  $('settings-library-add').addEventListener('click', () => {
    $('settings-panel').querySelector('[data-close-panel]').click();
    setOpen(true);
    form.hidden = false;
    form.elements.path.focus();
  });
  trigger.addEventListener('click', () => {
    setOpen(panel.hidden);
    if (!panel.hidden && !librariesPresent) form.hidden = false;
    if (!panel.hidden && !$('library-list').childElementCount) {
      if (renderTree) renderTree();
      else run(refreshLibraries);
    }
  });
  document.addEventListener('pointerdown', (event) => {
    if (!panel.hidden && !panel.contains(event.target) && !trigger.contains(event.target)) setOpen(false);
  });
  document.addEventListener('keydown', (event) => {
    if (!panel.hidden && event.key === 'Escape') {
      setOpen(false);
      trigger.focus();
    }
  });
  $('library-add').addEventListener('click', () => {
    form.hidden = librariesPresent && !form.hidden;
    if (!form.hidden) form.elements.path.focus();
  });
  $('library-privacy-settings').addEventListener('click', () => {
    setOpen(false);
    if ($('settings-panel').inert) $('open-settings').click();
    const choices = $('unrated-seg');
    choices.tabIndex = -1;
    choices.focus({ preventScroll: true });
    choices.scrollIntoView({ block: 'center' });
  });
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    run(async () => {
      const control = form.querySelector('[type="submit"]');
      control.disabled = true;
      try {
        const { id, subScope } = await post('/api/libraries?sourceId=&subScope=', Object.fromEntries(new FormData(form)));
        await scanAndOpen(id, subScope);
      } finally { control.disabled = false; }
    });
  });
  const loadTrashPath = async () => {
    settings.elements.path.value = (await api('/api/settings/trash')).path;
  };
  $('open-settings').addEventListener('click', () => run(loadTrashPath));
  settings.addEventListener('submit', (event) => {
    event.preventDefault();
    run(async () => {
      const { path } = await post('/api/settings/trash?subScope=', { path: settings.elements.path.value });
      settings.elements.path.value = path;
      toast('回收站目录已保存');
    });
  });
  let count;
  try {
    count = await refreshLibraries();
  } catch (error) {
    if (error.status !== 400) throw error;
    const { libraries } = await api('/api/libraries?picker=1&subScope=&sourceId=');
    librariesPresent = Boolean(libraries.length);
    $('library-name').textContent = '原位置不可用';
    $('library-path').textContent = '请选择图库或重试';
    $('library-list').replaceChildren(
      node('small', 'library-tree-note', '原位置不可用。请选择图库根目录，或重新连接设备后重试。'),
      ...libraries.map(entry => {
        const choice = button('', () => run(() => switchTo(entry.id, '')), 'library-option');
        choice.append(node('strong', '', entry.name), node('small', '', folderPath(entry)));
        if (entry.state === 'offline') choice.append(node('small', '', stateLabel.offline));
        return choice;
      }),
      button('重新连接原位置', () => location.reload(), 'library-add')
    );
    setOpen(true);
    return false;
  }
  if (!count) {
    $('library-name').textContent = '添加第一个文件夹';
    renderTree();
    setOpen(true);
    form.hidden = false;
  }
}

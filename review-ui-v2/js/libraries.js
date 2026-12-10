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
const expandedFolders = new Set();

export async function refreshLibraries() {
  const { activeId, activeSubScope, activeNode, libraries, legacyLibraries } = await api('/api/libraries?tree=0');
  const requested = new URLSearchParams(location.search).get('sub') || '';
  const active = libraries.find(({ id }) => id === activeId);
  const sub = activeNode ? activeSubScope : activeSubScope ||
    (active?.subScopes?.some(({ name }) => name === requested) ? requested : '');
  if (active) {
    setRequestLibrary(active.id, sub);
    const label = sub ? active.name + ' / ' + sub.replaceAll('/', ' / ') : active.name;
    $('library-name').textContent = label;
    const path = sub ? active.windowsPath + '\\' + sub.replaceAll('/', '\\') : active.windowsPath;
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
    const path = scope ? entry.windowsPath + '\\' + scope.replaceAll('/', '\\') : entry.windowsPath;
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
    const directory = node('small', '', entry.windowsPath);
    const actions = node('div', 'library-actions');
    actions.append(button('更换文件夹位置', () => run(async () => {
      const path = prompt('「' + entry.name + '」移到了哪里？', entry.windowsPath);
      if (path === null || !path.trim()) return;
      await post('/api/libraries/' + entry.id + '?sourceId=' + entry.id + '&subScope=', { path });
      location.assign(libraryURL(activeId));
    })), button('移除图库', () => run(async () => {
      if (!confirm('从应用移除「' + entry.name + '」？\n这个图库的分析结果和手动标记会被删掉，硬盘上的文件不动。')) return;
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
    row.append(node('strong', '', '以前单独使用的文件夹'), node('small', '', entry.windowsPath));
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
  if (active && (activeNode ? activeNode.state === 'unscanned' : !active.lastScanAt && !sub)) {
    scan = button('查找这个文件夹里的照片和视频', () => run(async () => {
      scan.disabled = true;
      try {
        await post('/api/jobs', { name: 'scan', parameters: { limit: 0 } });
        const target = new URL(libraryURL(active.id, sub), location.origin);
        target.searchParams.set('view', 'tasks');
        target.searchParams.set('task', 'scan');
        location.assign(target);
      } finally { scan.disabled = false; }
    }), 'library-add');
  }
  if (!panel.hidden) renderTree();
}

export async function initLibraries() {
  trigger.addEventListener('click', () => {
    setOpen(panel.hidden);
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
    form.hidden = !form.hidden;
    if (!form.hidden) form.elements.path.focus();
  });
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    run(async () => {
      const control = form.querySelector('[type="submit"]');
      control.disabled = true;
      try {
        const { id, subScope } = await post('/api/libraries?sourceId=&subScope=', Object.fromEntries(new FormData(form)));
        location.assign(libraryURL(id, subScope));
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
  await Promise.all([refreshLibraries(), loadTrashPath()]);
}

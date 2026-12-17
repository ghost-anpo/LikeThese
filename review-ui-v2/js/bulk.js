import { folderOutput } from './folder-output.js';
import { api, url } from './api.js';
import { navigate, prefs, route } from './state.js';
import { $, button, node, run, toast } from './dom.js';
import { maintainAssets } from './trash.js';

let bulkEnabled;
export function displayBulk(count, actionable, { active, reviewing, canReview, ready, paged }) {
  document.body.classList.toggle('multi-select', active);
  document.body.classList.toggle('reviewing-selection', reviewing);
  $('selection-note').hidden = !reviewing;
  $('bulk-capsule').inert = !active;
  if (!active || !ready) $('bulk-more').open = false;
  $('bulk-count').textContent = reviewing ? '全部已选' : '已选 ' + count + ' 张';
  $('bulk-scope').hidden = ready && !reviewing && count === actionable;
  $('bulk-scope').textContent = !ready ? '正在核对范围…' : !actionable ? '本次没有勾选'
    : (paged ? '本页处理 ' : '本次处理 ') + actionable + ' 张';
  $('bulk-review').hidden = !canReview;
  $('bulk-review').textContent = reviewing ? '返回原位' : '查看全部已选';
  $('bulk-review').disabled = !reviewing && (!ready || !count);
  $('bulk-exit').textContent = count ? '清空整批' : '退出多选';
  $('bulk-all').disabled = !ready;
  $('bulk-compare').textContent = actionable === 1 ? '找相似' : '并排比较';
  if (bulkEnabled !== Boolean(actionable)) {
    bulkEnabled = Boolean(actionable);
    for (const id of ['bulk-pattern', 'bulk-collection', 'bulk-cat', 'bulk-private', 'bulk-safe', 'bulk-compare', 'bulk-output', 'bulk-transfer', 'bulk-trash', 'bulk-purge']) $(id).disabled = !bulkEnabled;
  }
}

async function trainSelection(ids, clearSelection) {
  if (!ids.length || ids.length > 500) return toast('请选 1 到 500 张图片作为例图');
  const page = route;
  const { templates } = await api('/api/patterns');
  if (route !== page) return;
  const panel = node('dialog', 'maintenance-dialog correction-dialog');
  const title = node('h2', '', '找同类 · 已选 ' + ids.length + ' 张');
  const field = node('input');
  field.placeholder = '输入新相册名称，或搜索已有相册';
  field.setAttribute('aria-label', field.placeholder);
  field.maxLength = 80;
  const list = node('div', 'correction-list');
  const feedback = node('p', 'work-muted');
  feedback.setAttribute('role', 'status');
  const actions = node('div', 'work-actions');
  const byId = new Map(templates.map(t => [t.id, t]));
  const groups = new Set(templates.map(t => t.parentId));
  let target, pending = false, hashes;
  function select(album) {
    target = album;
    for (const pick of list.children) pick.setAttribute('aria-pressed', String(pick.dataset.id === String(album?.id)));
    const marked = new Set(album ? [...album.positiveShas, ...album.negativeShas] : []);
    hashes = ids.filter(sha => !marked.has(sha));
    feedback.textContent = album
      ? album.name + ' · 新增 ' + hashes.length + ' 张，保留已有标注 ' + (ids.length - hashes.length) + ' 张'
      : '新建时将所选图片作为正例。也可以选一个已有相册补充例图。';
    create.hidden = Boolean(album);
    create.disabled = !field.value.trim();
    positive.hidden = negative.hidden = !album;
    positive.disabled = negative.disabled = !hashes.length;
  }
  async function save(label) {
    if (pending || route !== page || !hashes.length) return;
    pending = true;
    panel.inert = true;
    const path = target ? '/api/patterns/' + target.id + '/sample-batch' : '/api/patterns/from-selection';
    try {
      const result = await api(url(path, { rating: page.rating }), {
        method: 'POST', body: { label, sha256s: hashes, name: field.value.trim(), shield: prefs.shield }
      });
      panel.close();
      if (route !== page) return;
      clearSelection();
      toast(result.name + ' · 已添加 ' + hashes.length + ' 张' + (label === 'positive' ? '正例' : '负例'));
      navigate({ view: 'patterns', patternAlbum: String(result.id) }, { clean: true });
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      pending = panel.inert = false;
    }
  }
  const create = button('新建并匹配', () => save('positive'));
  const positive = button('添加正例', () => save('positive'));
  const negative = button('添加负例', () => save('negative'));
  actions.append(create, positive, negative, button('取消', () => panel.close()));
  for (const album of templates) {
    const names = [album.name + (groups.has(album.id) ? '（母相册）' : '')];
    for (let t = byId.get(album.parentId); t; t = byId.get(t.parentId)) names.unshift(t.name);
    const pick = button(names.join(' / '), () => select(target === album ? null : album));
    pick.dataset.id = album.id;
    list.append(pick);
  }
  field.oninput = () => {
    const term = field.value.trim().toLowerCase();
    for (const el of list.children) el.hidden = !el.textContent.toLowerCase().includes(term);
    select(null);
  };
  select(null);
  panel.append(title, field, list, feedback, actions);
  panel.onclose = () => panel.remove();
  panel.oncancel = event => { if (pending) event.preventDefault(); };
  panel.onkeydown = event => event.stopPropagation();
  document.body.append(panel);
  panel.showModal();
}

export function initBulk(actions, selected, clearSelection, rangeEntries, pickedItems) {
  const bar = $('bulk-capsule');
  const more = $('bulk-more');
  const options = $('bulk-options');
  const controls = [...bar.querySelectorAll(':scope > .cap-btn:not(#bulk-exit)')];
  const fitControls = () => {
    for (const control of controls) bar.insertBefore(control, more);
    for (const id of ['cat', 'transfer', 'safe', 'output', 'private', 'all', 'review']) {
      if (bar.scrollWidth <= bar.clientWidth) break;
      options.prepend($('bulk-' + id));
    }
  };
  const size = new ResizeObserver(fitControls);
  size.observe(bar);
  size.observe($('bulk-summary'));
  size.observe($('bulk-exit'));
  options.addEventListener('click', event => {
    if (event.target.closest('button')) more.open = false;
  });
  document.addEventListener('pointerdown', event => {
    if (more.open && !more.contains(event.target)) more.open = false;
  });
  $('bulk-pattern').addEventListener('click', () => run(() => trainSelection([...selected], clearSelection)));
  $('bulk-collection').addEventListener('click', () => run(async () => {
    const page = route;
    const ids = [...selected];
    const { collections } = await api('/api/smart-collections');
    if (page !== route || !ids.length) return;
    if (!collections.length) return toast('请先在相册页新建智能相册');
    const panel = node('dialog', 'maintenance-dialog correction-dialog');
    const search = node('input');
    search.type = 'search';
    search.placeholder = '查找智能相册';
    const list = node('div', 'correction-list');
    let target = collections.find(c => String(c.id) === route.collection);
    const summary = node('strong');
    const controls = node('div', 'work-actions');
    let pending = false;
    function select(album) {
      target = album;
      summary.textContent = album ? album.name + ' · ' + ids.length + ' 张' : '请选择智能相册';
      for (const el of list.children) el.setAttribute('aria-pressed', String(el.dataset.id === String(album?.id)));
      for (const el of controls.children) el.disabled = !album;
    }
    for (const album of collections) {
      const pick = button(album.name, () => select(album));
      pick.dataset.id = album.id;
      list.append(pick);
    }
    search.oninput = () => {
      for (const el of list.children) el.hidden = !el.textContent.toLowerCase().includes(search.value.trim().toLowerCase());
      if (target && !list.querySelector('[aria-pressed=true]:not([hidden])')) select(null);
    };
    for (const [mode, label] of [['include', '收录'], ['exclude', '排除'], ['auto', '恢复自动']]) {
      controls.append(button(label, () => run(async () => {
        if (!target || pending || page !== route) return;
        pending = true;
        panel.inert = true;
        try {
          await api('/api/smart-collections/' + target.id + '/corrections',
            { method: 'POST', body: { mode, sha256s: ids } });
          panel.close();
          if (page !== route) return;
          toast(target.name + ' · ' + label + ' ' + ids.length + ' 张');
          if (String(target.id) === route.collection) await actions.refreshCurrent();
        } finally { pending = false; panel.inert = false; }
      })));
    }
    select(target);
    panel.append(node('h2', '', '调整智能相册'), search, list, summary,
      node('p', '', '只影响这个相册。恢复自动后，图片将重新按相册条件匹配。'), controls,
      button('取消', () => panel.close()));
    panel.onclose = () => panel.remove();
    document.body.append(panel);
    panel.showModal();
    list.querySelector('[aria-pressed=true]')?.scrollIntoView({ block: 'nearest' });
  }));
  $('bulk-output').addEventListener('click', () => folderOutput(selected, false));
  $('bulk-transfer').addEventListener('click', () => folderOutput(selected, true, actions.openTransfer));
  for (const [id, action] of [['bulk-trash', 'move'], ['bulk-purge', 'purge']]) {
    $(id).addEventListener('click', () => run(() => maintainAssets(action, [...selected])));
  }
  $('bulk-exit').addEventListener('click', () => clearSelection(true));
  const scope = $('bulk-all');
  function refreshScopes() {
    const entries = rangeEntries();
    scope.replaceChildren(new Option('选择范围', ''), ...entries.map(([label], i) => new Option(label, i)));
    scope.onchange = () => {
      if (scope.value) entries[Number(scope.value)][1]();
      scope.value = '';
    };
  }
  scope.addEventListener('pointerdown', refreshScopes);
  scope.addEventListener('focus', refreshScopes);
  for (const [id, tag] of [['bulk-private', 'nsfw'], ['bulk-safe', 'normal']]) {
    $(id).addEventListener('click', () => run(() => actions.privacy([...selected], tag)));
  }
  $('bulk-cat').addEventListener('click', () => actions.chooseCategory([...selected]));
  $('bulk-compare').addEventListener('click', () => {
    const picked = pickedItems();
    if (picked.length) run(() => actions.compare(picked));
    else toast('先选几张图');
  });
}

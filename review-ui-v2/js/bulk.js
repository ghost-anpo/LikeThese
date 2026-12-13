import { api, url } from './api.js';
import { navigate, prefs, route } from './state.js';
import { $, button, node, run, toast } from './dom.js';
import { maintainAssets } from './trash.js';

let bulkEnabled;
export function displayBulk(selected, selectionMode) {
  document.body.classList.toggle('multi-select', selectionMode);
  $('bulk-capsule').inert = !selectionMode;
  if (!selectionMode) $('bulk-more').open = false;
  $('bulk-count').textContent = '已选 ' + selected.size + ' 张';
  if (bulkEnabled !== Boolean(selected.size)) {
    bulkEnabled = Boolean(selected.size);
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
    more.open = false;
    more.hidden = true;
    for (const control of controls) bar.insertBefore(control, more);
    const available = document.documentElement.clientWidth - document.querySelector('main').getBoundingClientRect().left - 24;
    for (const id of ['purge', 'transfer', 'trash', 'compare', 'output', 'safe', 'private', 'collection', 'cat', 'pattern', 'all']) {
      if (bar.offsetWidth <= available) break;
      more.hidden = false;
      options.prepend($('bulk-' + id));
    }
  };
  new ResizeObserver(fitControls).observe(document.querySelector('main'));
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
          clearSelection();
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
  $('bulk-output').addEventListener('click', () => actions.stageToolItems('output', selected));
  $('bulk-transfer').addEventListener('click', () => run(() => actions.openTransfer({ selected: [...selected] })));
  for (const [id, action] of [['bulk-trash', 'move'], ['bulk-purge', 'purge']]) {
    $(id).addEventListener('click', () => run(() => maintainAssets(action, [...selected])));
  }
  $('bulk-exit').addEventListener('click', clearSelection);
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

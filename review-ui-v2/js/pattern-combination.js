import { api, thumbnail, url } from './api.js';
import { button, node, protectedItem, run, toast } from './dom.js';
import { navigate, patternParams, prefs, route, types } from './state.js';

let active;

export function closeCombination() {
  active?.close();
}

export function openCombination(base, templates, threshold, draft) {
  closeCombination();
  const dialog = node('dialog', 'maintenance-dialog pattern-combination');
  active = dialog;
  dialog.setAttribute('aria-label', '组合查看');
  const rating = route.rating;
  const heading = node('h2', '', '组合查看');
  const mode = node('select');
  mode.setAttribute('aria-label', '匹配方式');
  mode.add(new Option('全部符合', 'all'));
  mode.add(new Option('任一符合', 'any'));
  const type = node('select');
  type.setAttribute('aria-label', '图片类型');
  type.add(new Option('所有类型', ''));
  for (const [key, name] of Object.entries(types)) type.add(new Option(name, key));
  const bar = node('div', 'work-actions');
  bar.append(heading, mode, type);
  const chosen = node('div', 'work-actions combination-chosen');
  const search = node('input');
  search.type = 'search';
  search.placeholder = '搜索相册或分组';
  search.setAttribute('aria-label', search.placeholder);
  const choices = node('div', 'combination-choices');
  const info = node('p');
  info.setAttribute('role', 'status');
  const grid = node('div', 'combination-preview');
  const result = node('section');
  result.append(info, grid);
  const panel = node('section');
  panel.append(search, choices);
  const body = node('div', 'combination-body');
  body.append(result, panel);
  const footer = node('div', 'maintenance-actions');
  const open = button('在图库中查看', () => {
    const combination = target();
    history.replaceState({ ...history.state, combination }, '');
    dialog.close();
    navigate(combination, { clean: true, fromLobby: true });
  }, 'cap-btn primary');
  const save = button('保存为智能相册', () => run(async () => {
    const current = target();
    const name = prompt('智能相册名称（最多 48 字）', (current.title +
      (current.type ? ' · ' + types[current.type] : '')).slice(0, 48))?.trim();
    if (!name) return;
    save.disabled = true;
    try {
      await api('/api/smart-collections', { method: 'POST', body: {
        name, combination: { ...patternParams(current), type: current.type }
      } });
      dialog.close();
      toast('已保存到「相册」 → 「智能相册」');
    } catch (error) {
      info.textContent = error.message;
      save.disabled = false;
    }
  }));
  footer.append(button('取消', () => dialog.close()), save, open);
  dialog.append(bar, chosen, body, node('small', 'work-muted',
    '保存条件后，结果会随例图和当前分级更新。其他相册沿用各自阈值。'), footer);

  const included = new Set([base.id]);
  const excluded = new Set();
  const byId = new Map(templates.map(item => [item.id, item]));
  if (draft) {
    mode.value = draft.patternMode;
    type.value = draft.type;
    for (const id of draft.withinPattern.split(',').filter(Boolean)) included.add(Number(id));
    for (const id of draft.excludePattern.split(',').filter(Boolean)) excluded.add(Number(id));
  }
  const parents = new Set(templates.map(item => item.parentId));
  const candidates = templates.filter(item => item.id !== base.id &&
    (item.positiveShas.length || parents.has(item.id)));
  const name = id => byId.get(id).name;
  const children = candidates.filter(item => item.parentId === base.id);
  if (children.length && children.length <= 12) {
    bar.append(button('只看未细分', () => {
      included.clear();
      included.add(base.id);
      excluded.clear();
      for (const item of children) excluded.add(item.id);
      refresh();
    }));
  }
  let pending;
  let timer;

  function target() {
    const title = [...included].map(name).join(mode.value === 'any' ? ' 或 ' : ' ∩ ') +
      (excluded.size ? ' · 排除 ' + [...excluded].map(name).join('、') : '');
    return {
      view: 'gallery', title: title.length > 290 ? title.slice(0, 289) + '…' : title,
      pattern: String(base.id), patternThreshold: threshold ?? '', patternMode: mode.value,
      withinPattern: [...included].slice(1).join(','), excludePattern: [...excluded].join(','), type: type.value
    };
  }

  function change(id, group) {
    const remove = group.has(id);
    included.delete(id);
    excluded.delete(id);
    if (!remove) group.add(id);
    refresh();
  }

  function renderChoices() {
    const term = search.value.trim().toLowerCase();
    const rows = [];
    for (const item of candidates) {
      const path = [item.name];
      for (let t = byId.get(item.parentId); t; t = byId.get(t.parentId)) path.unshift(t.name);
      const label = path.join(' / ');
      if (!label.toLowerCase().includes(term)) continue;
      const row = node('div');
      row.append(node('span', '', label));
      for (const [group, text] of [[included, '加入'], [excluded, '排除']]) {
        const control = button(text, () => change(item.id, group));
        control.setAttribute('aria-label', text + '「' + label + '」');
        control.setAttribute('aria-pressed', String(group.has(item.id)));
        control.disabled = !group.has(item.id) && group.size >= (group === included ? 13 : 12);
        row.append(control);
      }
      rows.push(row);
    }
    choices.replaceChildren(...(rows.length ? rows : [node('p', '', '没有其他符合条件的相册')]));
  }

  async function preview() {
    const { signal } = pending;
    try {
      const data = await api(url('/api/gallery', {
        ...patternParams(target()), rating, classification: 'all', sort: 'taken_desc', limit: 12
      }), { signal });
      if (signal.aborted || !dialog.open) return;
      info.textContent = '匹配 ' + data.total.toLocaleString() + ' 张' +
        (type.value === 'no-screenshot' ? ' · 仅含类型已明确的图片' : '');
      for (const item of data.items) {
        if (prefs.shield && protectedItem(item)) {
          grid.append(node('span', '', '已遮挡'));
        } else {
          const image = node('img');
          image.alt = '';
          image.src = thumbnail(item.sha256);
          grid.append(image);
        }
      }
      save.disabled = false;
      open.disabled = !data.total;
    } catch (error) {
      if (!signal.aborted) info.textContent = error.message;
    }
  }

  function stop() {
    clearTimeout(timer);
    pending?.abort();
  }

  function refresh() {
    stop();
    pending = new AbortController();
    save.disabled = open.disabled = true;
    grid.replaceChildren();
    info.textContent = '正在预览…';
    chosen.replaceChildren(node('strong', '', base.name));
    for (const group of [included, excluded]) {
      for (const id of group) {
        if (id === base.id) continue;
        chosen.append(button((group === excluded ? '排除 ' : '') + name(id) + ' ×', () => change(id, group)));
      }
    }
    renderChoices();
    timer = setTimeout(preview, 150);
  }

  dialog.addEventListener('keydown', event => event.stopPropagation());
  dialog.addEventListener('close', () => {
    stop();
    if (active === dialog) active = null;
    dialog.remove();
  });
  search.addEventListener('input', renderChoices);
  mode.addEventListener('change', refresh);
  type.addEventListener('change', refresh);
  document.body.append(dialog);
  dialog.showModal();
  refresh();
}

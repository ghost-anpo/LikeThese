import { $, node } from './dom.js';
import { route } from './state.js';

function selectedNames() {
  if (route.app) return [route.app];
  if (!route.apps) return [];
  try {
    const names = JSON.parse(route.apps);
    return Array.isArray(names) ? names.filter(value => typeof value === 'string') : [];
  } catch { return []; }
}

// The route owns the filter. Search, scroll and the picked-only tab belong to the drawer.
export function sourcePicker(apply) {
  const panel = $('source-drawer');
  const trigger = $('source-app');
  const list = $('source-list');
  const search = $('source-search');
  const empty = node('p', 'source-empty');
  let pickedOnly = false;
  let rows = [];
  let scroll = 0;
  let count;
  let loaded = false;

  function sync(total = count) {
    count = total;
    const names = selectedNames();
    const picked = new Set(names);
    const label = picked.size > 1 ? '已选 ' + picked.size : names[0] || '全部';
    $('source-count').textContent = label;
    trigger.classList.toggle('active', Boolean(picked.size));
    $('source-picked').textContent = '已选 ' + picked.size;
    $('source-all').textContent = loaded ? '全部 ' + rows.length : '全部';
    $('source-all').setAttribute('aria-pressed', String(!pickedOnly));
    $('source-picked').setAttribute('aria-pressed', String(pickedOnly));
    $('source-clear').disabled = !picked.size;
    $('source-stat').textContent = (picked.size ? '已选 ' + picked.size + ' 个来源' : '不限来源') +
      (total == null ? '' : ' · ' + total.toLocaleString() + ' 张');
    if (loaded && !panel.hidden) {
      const term = search.value.trim().toLowerCase();
      let visible = 0;
      for (const { row, input } of rows) {
        input.checked = picked.has(input.value);
        row.hidden = (pickedOnly && !input.checked) || !input.value.toLowerCase().includes(term);
        if (!row.hidden) visible++;
      }
      empty.hidden = visible > 0;
      empty.textContent = term ? '没有匹配的来源应用' : pickedOnly ? '还没有勾选来源' : '当前图库没有来源应用信息';
    }
    return picked.size > 2 ? picked.size + ' 个来源' : names.join(' 或 ');
  }

  function reset(message = '正在加载…') {
    rows = [];
    loaded = false;
    list.replaceChildren(node('p', 'source-empty', message));
    sync(null);
  }

  function load(entries) {
    const counts = new Map(entries.map(entry => [entry.sourceApp, entry.count]));
    for (const name of selectedNames()) {
      if (!counts.has(name)) counts.set(name, 0);
    }
    const top = panel.hidden ? scroll : list.scrollTop;
    const order = new Intl.Collator('zh-CN', { numeric: true, sensitivity: 'base' });
    rows = [...counts.keys()].sort(order.compare).map(name => {
      const row = node('label');
      const input = node('input');
      input.type = 'checkbox';
      input.value = name;
      input.setAttribute('aria-label', name);
      const count = counts.get(name);
      const quantity = node('span', 'source-quantity', count == null ? '—' : count.toLocaleString());
      if (count != null) {
        quantity.title = '当前图库和画面分级下共 ' + quantity.textContent + ' 项';
        input.setAttribute('aria-description', quantity.title);
      }
      row.append(input, node('span', '', name), quantity);
      return { row, input };
    });
    list.replaceChildren(...rows.map(({ row }) => row), empty);
    loaded = true;
    sync();
    list.scrollTop = top;
  }

  function close(restoreFocus = false) {
    if (panel.hidden) return false;
    scroll = list.scrollTop;
    panel.hidden = true;
    trigger.setAttribute('aria-expanded', 'false');
    if (restoreFocus) trigger.focus({ preventScroll: true });
    return true;
  }

  function init(request) {
    reset();
    trigger.addEventListener('click', () => {
      if (close(true)) return;
      panel.hidden = false;
      trigger.setAttribute('aria-expanded', 'true');
      sync();
      list.scrollTop = scroll;
      search.focus({ preventScroll: true });
      request();
    });
    $('source-close').onclick = () => close(true);
    document.addEventListener('pointerdown', event => {
      if (!panel.contains(event.target) && !trigger.contains(event.target)) close();
    });
    search.oninput = () => { sync(); list.scrollTop = 0; };
    panel.addEventListener('keydown', event => {
      if (event.key !== 'Escape' || event.isComposing) return;
      event.preventDefault();
      if (search.value) {
        search.value = '';
        search.focus();
        sync();
      } else close(true);
    });
    for (const tab of ['all', 'picked']) {
      $('source-' + tab).onclick = () => {
        pickedOnly = tab === 'picked';
        search.value = '';
        sync();
        list.scrollTop = 0;
      };
    }
    $('source-clear').onclick = () => {
      pickedOnly = false;
      search.value = '';
      apply([]);
    };
    list.onchange = event => {
      const chosen = new Set(selectedNames());
      const input = event.target;
      if (input.checked) chosen.add(input.value);
      else chosen.delete(input.value);
      const i = rows.findIndex(entry => entry.input === input);
      apply([...chosen]);
      sync(null);
      if (pickedOnly && !input.checked) {
        const near = rows.slice(i + 1).find(r => !r.row.hidden) || rows.slice(0, i).findLast(r => !r.row.hidden);
        (near?.input || $('source-all')).focus({ preventScroll: true });
      }
    };
  }

  return { init, close, sync, reset, load, get open() { return !panel.hidden; } };
}

import { bindCard } from './photo-cards.js';
import { api, latest, url } from './api.js';
import { button, node, protectedItem, run } from './dom.js';
import { prefs, route } from './state.js';

const post = (path, body) => api(path, { method: 'POST', body });
const action = (label, operation) => button(label, () => run(operation));
const row = (...items) => {
  const holder = node('div', 'work-actions');
  holder.append(...items);
  return holder;
};

export function createDiscovery({ template, isParent, hasSiblings, sampleCard, fetchCards, isCurrent, openChild }) {
  const pageSize = 120;
  const ignored = new Set();
  let candidateOffset = 0;
  const picker = node('details');
  const search = node('input');
  search.type = 'search';
  search.placeholder = '输入文件名';
  search.setAttribute('aria-label', search.placeholder);
  const candidatesGrid = node('div', 'pattern-grid');
  const candidateMore = action('再看一些', () => candidates(true));
  candidateMore.hidden = true;
  // In a group, start from what the group has in common but no template claims yet:
  // one picture per heap of look-alikes first, so new kinds of pictures surface quickly.
  const canSuggest = template.discoveryEnabled && (isParent || hasSiblings);
  let pickMode = 'all';
  if (canSuggest) pickMode = isParent || !template.positiveShas.length ? 'suggest' : 'unclaimed';
  const pickSuggest = action('按相似画面分组', () => switchPick('suggest'));
  const pickUnclaimed = action('像这一组的', () => switchPick('unclaimed'));
  const pickAll = action('全部图片', () => switchPick('all'));
  const pickModes = row(pickSuggest, pickUnclaimed, pickAll);
  pickModes.classList.add('pattern-pick-modes');
  pickModes.setAttribute('aria-label', '挑选范围');
  pickModes.hidden = !canSuggest;

  const pickHint = node('p', 'work-muted');
  const heapBar = row();
  heapBar.hidden = true;
  const searchRow = row(search, action('查找', () => candidates(false)));
  function syncPick() {
    pickSuggest.setAttribute('aria-pressed', String(pickMode === 'suggest'));
    pickUnclaimed.setAttribute('aria-pressed', String(pickMode === 'unclaimed'));
    pickAll.setAttribute('aria-pressed', String(pickMode === 'all'));
    searchRow.hidden = pickMode !== 'all';
    pickHint.hidden = pickMode === 'all';
    heapBar.hidden = true;
  }
  function switchPick(mode) {
    pickMode = mode;
    syncPick();
    return candidates(false);
  }
  let selectionVersion = 0;
  async function showHeap(heap) {
    const version = ++selectionVersion;
    const shas = heap.shas;
    const cards = new Map();
    for (let offset = 0; offset < shas.length; offset += pageSize) {
      const page = await fetchCards(shas.slice(offset, offset + pageSize));
      if (!isCurrent() || version !== selectionVersion) return;
      for (const item of page) cards.set(item.sha256, item);
    }
    heapBar.replaceChildren(action('← 回到推荐', () => candidates(false)),
      node('span', 'work-muted', '本组可查看 ' + cards.size.toLocaleString() + ' 张'));
    heapBar.hidden = false;
    pickHint.hidden = true;
    const picked = new Set();
    const create = action('新建子相册', async () => {
      if (!isCurrent() || !picked.size) return;
      const name = prompt('将勾选的图片作为新相册的正例', prefs.shield ? '' : heap.title || '')?.trim();
      if (!name) return;
      create.disabled = true;
      try {
        const child = await post(url('/api/patterns/from-selection', { rating: route.rating }), {
          parentId: isParent ? template.id : template.parentId,
          name, sha256s: [...picked], shield: prefs.shield
        });
        if (!isCurrent()) return;
        await openChild(child.id);
      } finally { create.disabled = !picked.size; }
    });
    create.disabled = true;
    heapBar.append(create);
    candidatesGrid.replaceChildren(...shas.filter(sha => cards.has(sha)).map(sha => {
      const item = cards.get(sha);
      const tile = sampleCard(item, false, false);
      const label = node('label', 'work-muted');
      const check = node('input');
      check.type = 'checkbox';
      check.addEventListener('change', () => {
        if (check.checked) picked.add(sha);
        else picked.delete(sha);
        create.disabled = !picked.size;
        create.textContent = '新建子相册 · ' + picked.size + ' 张';
      });
      bindCard(label, null, () => {
        check.disabled = prefs.shield && protectedItem(item);
        if (check.disabled && check.checked) {
          check.checked = false;
          check.dispatchEvent(new Event('change'));
        }
      });
      label.append(check, ' 用作新相册正例');
      tile.append(label);
      return tile;
    }));
    candidateMore.hidden = true;
  }
  function showIgnored() {
    if (!ignored.size) return;
    pickHint.replaceChildren('本次已忽略 ' + ignored.size + ' 组。', action('全部恢复', () => {
      ignored.clear();
      return candidates(false);
    }));
  }

  async function suggestHeaps() {
    const result = await latest('pattern-candidates', (signal) => api(url('/api/patterns/' + template.id + '/suggestions', {
      rating: route.rating,
    }), { signal }));
    if (!result || !isCurrent()) return;
    const heaps = result.heaps.filter(heap => heap.cover && !ignored.has(heap.shas[0]));
    heapBar.hidden = true;
    pickHint.hidden = false;
    pickHint.textContent = heaps.length
      ? '发现 ' + heaps.length + ' 组未归类图片。先查看，再勾选有代表性的例图。'
      : '';
    showIgnored();
    candidatesGrid.replaceChildren(...heaps.map((heap) => {
      const element = sampleCard(heap.cover, false, false);
      if (heap.title) {
        const hint = node('small', 'pattern-heap-title');
        bindCard(hint, null, () => {
          hint.hidden = prefs.shield;
          hint.textContent = prefs.shield ? '' : '文件名多为「' + heap.title + '」';
        });
        element.append(hint);
      }
      element.append(button('查看本组 ' + heap.size.toLocaleString() + ' 张',
        () => run(() => showHeap(heap)), 'pattern-heap-link'));
      element.append(action('暂时忽略', () => {
        ignored.add(heap.shas[0]);
        element.remove();
        showIgnored();
      }));
      return element;
    }));
    if (!heaps.length) candidatesGrid.append(node('p', 'work-muted', '暂无更多分组，可以切换到「像这一组的」逐张挑选'));
    candidateMore.hidden = true;
  }
  async function candidates(append) {
    selectionVersion++;
    if (pickMode === 'suggest') return suggestHeaps();
    const start = append ? candidateOffset : 0;
    const unclaimed = pickMode === 'unclaimed';
    const result = await latest('pattern-candidates', (signal) => api(unclaimed
      ? url('/api/patterns/' + template.id + '/unclaimed', { rating: route.rating, offset: start, limit: pageSize })
      : url('/api/patterns/candidates', { rating: route.rating, offset: start, limit: pageSize, search: search.value }),
    { signal }));
    if (!result || !isCurrent()) return;
    if (!append) candidatesGrid.replaceChildren();
    candidatesGrid.append(...result.items.map((item) => sampleCard(item, false, false)));
    if (!append && !result.items.length) {
      candidatesGrid.append(node('p', 'work-muted', unclaimed ? '当前范围内没有找到未认领的图片' : '没找到能用的图'));
    }
    candidateOffset = start + result.items.length;
    candidateMore.hidden = unclaimed ? candidateOffset >= result.total : !result.more;
    if (unclaimed) {
      pickHint.textContent = '像这一组、但组里还没有相册认领的图，越像越靠前 · 本次推荐 ' + result.total.toLocaleString() + ' 张';
    }
  }

  syncPick();
  picker.append(node('summary', '', isParent ? '母相册例图与未归类图片' : '从图库挑例图'),
    node('p', 'work-muted', isParent
      ? '母相册可单独学习。标记只影响母相册，负例不会移除子相册的结果。推荐按相似度分组，已收录的图片会跳过。'
      : '含有目标的图都可以选为正例。之后用「组合查看」筛选类型或搭配其他相册。'),
    pickModes, pickHint, heapBar, searchRow, candidatesGrid, candidateMore);
  picker.addEventListener('toggle', () => { if (picker.open) run(() => candidates(false)); });
  search.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') run(() => candidates(false));
  });
  return picker;
}

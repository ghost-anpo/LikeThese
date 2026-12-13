import { createDiscovery } from './pattern-discovery.js';
import { bindCard, bindPhotoActions, openCard, syncCardPrivacy } from './photo-cards.js';
import { closeCombination, openCombination } from './pattern-combination.js';
import { api, cancel, latest, mediaURL, thumbnail, url } from './api.js';
import { $, button, fileName, node, protectedItem, run, toast } from './dom.js';
import { createBandReview, matchPercent } from './pattern-bands.js';
import { closePrune, openPrune, restorePruned } from './pattern-prune.js';
import { navigate, prefs, rememberPattern, route } from './state.js';

const root = $('patterns-workbench');
const scroller = $('canvas-wrap');
const pageSize = 120;
let options;
let templates = [];
let selected;
const folded = new Set();
let value;
let versionTimer;
let generation = 0;
let writes = Promise.resolve();
let matchScrolling;
let landed;
let renameSelected;
// Remember only the current workbench, with an opaque key on its history entry.
let workbench;

const post = (path, body) => api(path, { method: 'POST', body });
const action = (label, operation) => button(label, () => run(operation));
const row = (...items) => {
  const holder = node('div', 'work-actions');
  holder.append(...items);
  return holder;
};

export function initPatterns(config) {
  options = config;
}

export function leavePatterns() {
  closeCombination();
  closePrune();
  generation++;
  clearTimeout(versionTimer);
  matchScrolling?.abort();
  for (const channel of ['pattern-tree', 'pattern-matches', 'pattern-candidates', 'pattern-samples', 'pattern-version']) cancel(channel);
}

export async function loadPatterns({ fromRoute = false } = {}) {
  if (route.view !== 'patterns') return;
  if (fromRoute) {
    if (root.dataset.rating !== route.rating || !root.children.length) {
      leavePatterns();
      root.replaceChildren(node('p', 'work-muted', '正在加载相册…'));
    }
  }
  const request = generation;
  let data;
  try {
    data = await latest('pattern-tree', (signal) => api('/api/patterns', { signal }));
  } catch (error) {
    if (fromRoute && request === generation && route.view === 'patterns') {
      root.replaceChildren(action('重新加载相册', () => loadPatterns({ fromRoute: true })));
    }
    throw error;
  }
  if (!data || route.view !== 'patterns') return;
  templates = data.templates;
  const draft = history.state?.combination;
  if (draft) {
    history.replaceState({ ...history.state, combination: null }, '');
    const ids = [draft.pattern, ...draft.withinPattern.split(','), ...draft.excludePattern.split(',')];
    if (ids.filter(Boolean).every(id => templateById(Number(id)))) {
      selected = Number(draft.pattern);
      if (draft.patternThreshold !== '') value = Number(draft.patternThreshold);
      await render(draft.patternThreshold !== '', draft);
      return;
    }
    toast('部分相册已不存在，请重新选择组合条件');
  }
  if (fromRoute && route.patternAlbum) selected = Number(route.patternAlbum);
  if (!templates.some(({ id }) => id === selected)) selected = templates[0]?.id;
  await render();
}

const templateById = (id) => templates.find((item) => item.id === id);

function insideOf(id, ancestor) {
  for (let item = templateById(id); item; item = templateById(item.parentId)) {
    if (item.id === ancestor) return true;
  }
  return false;
}

// Where a dragged template may land: on a group (or an empty template) to go inside it,
// or on the strip under the tree to go back to the top level.
function dropCheck(dragged, target) {
  const item = templateById(dragged);
  if (target === (item.parentId ?? null)) return { ok: false, hint: '已经在这里' };
  if (target === null) return { ok: true, hint: '放到最外层' };
  if (insideOf(target, dragged)) return { ok: false, hint: '不能放进它自己里面' };
  return { ok: true, hint: '放进这里' };
}

async function moveTemplate(id, parentId, undo = false) {
  const result = await post('/api/patterns/' + id + '/move', { parentId });
  landed = id;
  selected = id;
  await loadPatterns();
  if (undo) {
    toast('已移回原处');
    return;
  }
  let message = '已把「' + result.template.name + '」' +
    (parentId === null ? '放到最外层' : '放进「' + templateById(parentId).name + '」');
  const [overlap] = result.overlaps;
  if (overlap) {
    message += '。同组的 ' + overlap.name + ' 把它 ' + overlap.total + ' 张正例里的 ' + overlap.claimed +
      ' 张也认作同类，放在一组会互相压低匹配';
  }
  toast(message, { label: '撤回', operation: () => moveTemplate(id, result.previousParentId, true) });
}

function enableTreeDrag(holder) {
  let dragged = null;
  let hovered = null;
  let ghost = null;
  const targetOf = (event) => event.target.closest('[data-template-id], [data-drop-root]');
  const targetId = (element) => element.dataset.dropRoot !== undefined ? null : Number(element.dataset.templateId);

  function clearHover() {
    if (!hovered) return;
    hovered.classList.remove('drop-ok', 'drop-blocked');
    delete hovered.dataset.dropHint;
    hovered = null;
  }

  holder.addEventListener('dragstart', (event) => {
    const source = event.target.closest('[data-template-id]');
    if (!source) return;
    dragged = Number(source.dataset.templateId);
    const item = templateById(dragged);
    ghost = node('div', 'pattern-drag-ghost');
    ghost.append(node('strong', '', item.name), node('small', '',
      templates.some((entry) => entry.parentId === dragged) ? '分组' :
      item.positiveShas.length + ' 张正例 · ' + item.negativeShas.length + ' 张负例'));
    document.body.append(ghost);
    event.dataTransfer.setData('text/plain', String(dragged));
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setDragImage(ghost, 14, 14);
    // Let the browser capture the ghost before the tree restyles itself.
    requestAnimationFrame(() => {
      holder.classList.add('dragging');
      source.classList.add('drag-source');
      for (const control of holder.querySelectorAll('[data-template-id]')) {
        const id = Number(control.dataset.templateId);
        control.classList.toggle('drop-off', id !== dragged && !dropCheck(dragged, id).ok);
      }
    });
  });

  holder.addEventListener('dragover', (event) => {
    const target = dragged === null ? null : targetOf(event);
    if (!target || target.classList.contains('drag-source')) {
      clearHover();
      return;
    }
    const check = dropCheck(dragged, targetId(target));
    if (target !== hovered) {
      clearHover();
      hovered = target;
    }
    target.classList.toggle('drop-ok', check.ok);
    target.classList.toggle('drop-blocked', !check.ok);
    target.dataset.dropHint = check.hint;
    if (check.ok) {
      event.preventDefault();
      event.dataTransfer.dropEffect = 'move';
    }
  });

  holder.addEventListener('dragleave', (event) => {
    if (hovered && !hovered.contains(event.relatedTarget)) clearHover();
  });

  holder.addEventListener('drop', (event) => {
    const target = targetOf(event);
    if (!target || dragged === null || !dropCheck(dragged, targetId(target)).ok) return;
    event.preventDefault();
    const id = dragged;
    run(() => moveTemplate(id, targetId(target)));
  });

  holder.addEventListener('dragend', () => {
    clearHover();
    holder.classList.remove('dragging');
    for (const control of holder.querySelectorAll('.drag-source, .drop-off')) {
      control.classList.remove('drag-source', 'drop-off');
    }
    ghost?.remove();
    ghost = null;
    dragged = null;
  });
}

function tree(search) {
  const branches = new Map();
  for (const item of templates) {
    const children = branches.get(item.parentId) || [];
    children.push(item);
    branches.set(item.parentId, children);
  }
  function branch(parent) {
    const list = node('ul', parent === null ? 'pattern-tree' : '');
    for (const item of branches.get(parent) || []) {
      const li = node('li');
      const group = branches.has(item.id);
      const control = button('', () => run(async () => {
        selected = item.id;
        await render();
      }), 'pattern-node' + (group ? ' is-group' : ''));
      control.append(node('span', 'node-name', item.name), node('small', 'node-count',
        group ? String(branches.get(item.id).length) : String(item.positiveShas.length || '')));
      control.setAttribute('aria-current', String(item.id === selected));
      control.draggable = true;
      control.dataset.templateId = item.id;
      control.title = group ? '拖动可以移到别处' : '拖动可以放进别的分组，F2 改名';
      if (item.id === landed) control.classList.add('pattern-landed');
      if (group) {
        const children = branch(item.id);
        if (insideOf(selected, item.id) && selected !== item.id) folded.delete(item.id);
        const fold = button('', () => {
          if (children.hidden) folded.delete(item.id);
          else folded.add(item.id);
          updateFold();
        }, 'pattern-fold');
        function updateFold() {
          children.hidden = folded.has(item.id);
          fold.setAttribute('aria-expanded', String(!children.hidden));
          fold.setAttribute('aria-label', (children.hidden ? '展开' : '收起') + control.querySelector('.node-name').textContent);
        }
        updateFold();
        li.append(fold, control, children);
      } else {
        li.append(control);
      }
      list.append(li);
    }
    return list;
  }
  const holder = node('div', 'pattern-tree-holder');
  const rootStrip = node('div', 'pattern-drop-root', '拖到这里，放到最外层');
  rootStrip.dataset.dropRoot = '';
  const list = branch(null);
  const filter = node('input', 'pattern-tree-search');
  filter.type = 'search';
  filter.placeholder = '查找相册或分组';
  filter.setAttribute('aria-label', filter.placeholder);
  const empty = node('p', 'work-muted', '没有匹配的相册');
  empty.hidden = true;
  filter.addEventListener('input', () => {
    const term = filter.value.trim().toLowerCase();
    function filterBranch(branch, includeAll) {
      let found = false;
      for (const li of branch.children) {
        const matches = includeAll || li.querySelector('.node-name').textContent.toLowerCase().includes(term);
        const nested = li.querySelector('ul');
        if (nested) {
          const fold = li.firstElementChild;
          fold.hidden = Boolean(term);
          nested.hidden = !term && fold.getAttribute('aria-expanded') === 'false';
        }
        const childMatch = nested && filterBranch(nested, matches);
        li.hidden = !matches && !childMatch;
        if (!li.hidden) found = true;
      }
      return found;
    }
    empty.hidden = filterBranch(list, !term);
  });
  if (templates.length > 5) {
    holder.append(filter, empty);
    if (search) {
      filter.value = search;
      filter.dispatchEvent(new Event('input'));
      if (list.querySelector('[aria-current="true"]')?.closest('[hidden]')) {
        filter.value = '';
        filter.dispatchEvent(new Event('input'));
      }
    }
  }
  holder.append(list, rootStrip);
  enableTreeDrag(holder);
  holder.addEventListener('keydown', (event) => {
    const target = event.target.closest('[data-template-id]');
    if (event.key === 'F2' && target && Number(target.dataset.templateId) === selected) {
      event.preventDefault();
      renameSelected?.();
    }
  });
  landed = undefined;
  return holder;
}

function createForm(parentId) {
  const form = node('form', 'library-form');
  const name = node('input');
  name.placeholder = '相册名称';
  name.setAttribute('aria-label', name.placeholder);
  name.required = true;
  name.maxLength = 80;
  const submit = node('button', 'cap-btn primary', '创建');
  submit.type = 'submit';
  form.append(name, row(submit, button('取消', () => form.remove())));
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    run(async () => {
      submit.disabled = true;
      try {
        const template = await post('/api/patterns', { name: name.value, parentId });
        selected = template.id;
        await loadPatterns();
      } finally {
        submit.disabled = false;
      }
    });
  });
  return form;
}

function card(item, template, withScore, onSample) {
  const element = node('article', 'pattern-card');
  const sensitive = protectedItem(item);
  const media = item.previewOnly ? node('div', 'pattern-image') :
    button('', (event) => openCard(event.currentTarget, options.openViewer), 'pattern-image');
  if (item.hasPreview === false) {
    media.append(node('small', '', '暂无缩略图'));
  } else {
    const image = node('img');
    image.alt = '';
    image.loading = 'lazy';
    image.src = item.previewOnly ? mediaURL('/api/patterns/' + template.id + '/samples/' + item.sha256 + '.jpg', { rating: route.rating }) :
      thumbnail(item.sha256);
    image.classList.toggle('sensitive-thumb', sensitive);
    media.append(image);
  }
  const label = node('small');
  bindCard(media, item, () => {
    const name = prefs.shield && sensitive ? '已遮挡的图片' : fileName(item) || '图片';
    label.textContent = label.title = name;
    const toggle = element.querySelector('.sample-toggle');
    if (toggle) toggle.hidden = prefs.shield && sensitive;
    if (!item.previewOnly) media.setAttribute('aria-label', '查看' + name);
    else if (media.querySelector('img')) media.querySelector('img').alt = name;
  }, onSample && {
    name: template.name,
    label: sha => template.positiveShas.includes(sha) ? 'positive' :
      template.negativeShas.includes(sha) ? 'negative' : '',
    sample: onSample,
  });
  element.append(media, label);
  if (withScore) {
    const badge = node('span', 'pattern-score', matchPercent(item.score));
    badge.dataset.score = item.score;
    badge.title = '上次匹配分数';
    media.append(badge);
  }
  if (onSample) {
    const controls = node('div', 'sample-toggle');
    controls.append(
      button('✓ 正例', () => run(() => onSample(item.sha256, 'positive')), 'sample-choice'),
      button('✕ 负例', () => run(() => onSample(item.sha256, 'negative')), 'sample-choice'),
    );
    controls.children[0].dataset.kind = 'positive';
    controls.children[1].dataset.kind = 'negative';
    controls.dataset.sampleSha = item.sha256;
    controls.hidden = prefs.shield && sensitive;
    element.append(controls);
    updateSampleButtons(controls, template, false);
  }
  if (!item.previewOnly) {
    const labels = () => [...element.querySelectorAll('.sample-toggle:not([hidden]) button:not(:disabled)')];
    bindPhotoActions(media, item, {
      area: element,
      extra: () => labels().map((control, i) =>
        [control.getAttribute('aria-label'), () => control.click(), String(i + 1)]),
    });
    media.addEventListener('keydown', event => {
      if (event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey ||
          event.metaKey || event.shiftKey || !['1', '2'].includes(event.key)) return;
      event.preventDefault();
      if (!event.repeat) labels()[Number(event.key) - 1]?.click();
    });
  }
  return element;
}

function updateSampleButtons(controls, template, pending) {
  const sha = controls.dataset.sampleSha;
  const [positive, negative] = controls.children;
  const isPositive = template.positiveShas.includes(sha);
  const isNegative = template.negativeShas.includes(sha);
  positive.setAttribute('aria-label', isPositive ? '取消正例' : '设为正例');
  negative.setAttribute('aria-label', isNegative ? '取消负例' : '设为负例');
  positive.title = positive.getAttribute('aria-label');
  negative.title = negative.getAttribute('aria-label');
  positive.setAttribute('aria-pressed', String(isPositive));
  negative.setAttribute('aria-pressed', String(isNegative));
  for (const control of controls.children) control.disabled = pending;
  controls.setAttribute('aria-busy', String(pending));
  const card = controls.closest('.pattern-card');
  if (!card) return;
  card.dataset.label = isPositive ? 'positive' : isNegative ? 'negative' : '';
  const badge = card.querySelector('.pattern-score');
  if (badge?.dataset.score === '1') {
    badge.textContent = isPositive ? '正例' : '100%';
    badge.title = isPositive ? '已标记的正例会直接收录' : '上次匹配分数';
  }
}

function replacement(form, parentId) {
  const next = createForm(parentId);
  form.replaceChildren(next);
  next.querySelector('input').focus();
}

async function render(preserveThreshold = false, draft = null) {
  leavePatterns();
  const current = generation;
  await writes;
  if (current !== generation || route.view !== 'patterns') return;
  const template = templates.find(({ id }) => id === selected);
  const priorSidebar = root.querySelector('.pattern-tree-holder');
  const restoreFocus = priorSidebar?.contains(document.activeElement);
  const priorTop = priorSidebar?.scrollTop || 0;
  const searchTerm = priorSidebar?.querySelector('.pattern-tree-search')?.value;
  const sidebar = node('aside', 'pattern-sidebar');
  const create = node('div');
  sidebar.id = 'pattern-navigation';
  const navigation = row(node('h1', '', '找同类'), action('+ 新建相册', () => replacement(create, null)));
  navigation.classList.add('pattern-navigation');
  const albums = tree(searchTerm);
  sidebar.append(navigation, create, albums);
  const content = node('div', 'pattern-main');
  const layout = node('div', 'pattern-layout');
  layout.append(sidebar, content);
  root.dataset.rating = route.rating;
  if (template) {
    const toggle = action('切换相册', () => {
      const open = layout.classList.toggle('tree-open');
      toggle.setAttribute('aria-expanded', String(open));
      toggle.textContent = open ? '收起相册列表' : '切换相册';
      if (open) revealAlbum();
    });
    toggle.classList.add('pattern-switch');
    toggle.setAttribute('aria-controls', sidebar.id);
    toggle.setAttribute('aria-expanded', 'false');
    layout.prepend(toggle);
  }
  root.replaceChildren(layout);
  revealAlbum();
  if (restoreFocus) {
    const target = sidebar.clientWidth ? albums.querySelector('[aria-current="true"]') : layout.querySelector('.pattern-switch');
    target?.focus({ preventScroll: true });
  }

  function revealAlbum() {
    albums.scrollTop = priorTop;
    const activeNode = albums.querySelector('[aria-current="true"]');
    if (activeNode && albums.scrollHeight > albums.clientHeight) {
      const offset = activeNode.getBoundingClientRect().top - albums.getBoundingClientRect().top;
      if (offset < 54 || offset + activeNode.offsetHeight > albums.clientHeight) {
        albums.scrollTop += offset - albums.clientHeight / 2;
      }
    }
  }
  if (!template) {
    content.append(node('h3', '', '从几张例图开始'),
      node('p', 'work-muted', '1. 新建相册，挑几张符合主题、构图各不相同的图片作为正例。'),
      node('p', 'work-muted', '2. 把容易混淆、确定不属于这个主题的图标为负例。拿不准的先留空。'),
      node('p', 'work-muted', '3. 用「分段抽查」看看阈值两侧的结果。漏得多就调低，混入太多就调高。'),
      button('查看图库状况', () => navigate({ view: 'tasks' }, { clean: true }), 'cap-btn'));
    return;
  }

  const previous = !draft && workbench && workbench.key === history.state?.patternKey &&
    workbench.album === template.id && workbench.rating === route.rating ? workbench : null;
  if (!preserveThreshold) value = previous?.threshold ?? template.threshold;
  const session = workbench = {
    key: previous?.key || crypto.randomUUID(), album: template.id, rating: route.rating,
    picked: new Set(previous?.picked), threshold: value === template.threshold ? null : value,
    scroll: previous?.scroll || 0,
  };
  history.replaceState({ ...history.state, patternKey: session.key }, '');
  const isParent = templates.some((entry) => entry.parentId === template.id);
  const controls = node('div');
  const siblingLeaves = template.parentId == null ? [] : templates.filter((entry) =>
    entry.parentId === template.parentId && entry.id !== template.id && entry.positiveShas.length &&
    !templates.some((child) => child.parentId === entry.id));
  const borrowed = () => {
    if (isParent || !template.borrowEnabled) return 0;
    const shas = new Set(siblingLeaves.flatMap((entry) => entry.positiveShas));
    for (const sha of template.positiveShas) shas.delete(sha);
    return shas.size;
  };
  const counts = () => template.positiveShas.length + ' 张正例 · ' + template.negativeShas.length + ' 张负例' +
    (borrowed() ? ' · 同组另外 ' + borrowed().toLocaleString() + ' 张正例自动当负例' : '');
  const info = node('p', 'work-muted', isParent ? '母相册 · ' + counts() + ' · 合并子相册，自动去重' : counts());
  const examples = node('details');
  const examplesSummary = node('summary');
  const examplesGrid = node('div', 'pattern-grid');
  examples.append(examplesSummary, examplesGrid);
  function titleEditor() {
    const heading = node('h2', 'pattern-heading');
    const show = () => {
      const title = button(template.name, edit, 'pattern-title');
      title.title = '点一下改名';
      heading.replaceChildren(title);
    };
    function edit() {
      const input = node('input', 'pattern-title-input');
      input.value = template.name;
      input.maxLength = 80;
      input.setAttribute('aria-label', isParent ? '分组名称' : '相册名称');
      heading.replaceChildren(input);
      input.focus();
      input.select();
      let finished = false;
      const finish = async (commit) => {
        if (finished) return;
        finished = true;
        const name = input.value.trim();
        try {
          if (commit && name && name !== template.name) {
            await save({ name }, false);
            const label = document.querySelector('[data-template-id="' + template.id + '"] .node-name');
            if (label) label.textContent = template.name;
            const fold = label?.parentElement.previousElementSibling;
            if (fold?.classList.contains('pattern-fold')) {
              fold.setAttribute('aria-label', (fold.getAttribute('aria-expanded') === 'true' ? '收起' : '展开') + template.name);
            }
          }
        } finally {
          show();
        }
      };
      input.addEventListener('keydown', (event) => {
        if (event.isComposing || event.keyCode === 229) return;
        if (event.key === 'Enter') run(() => finish(true));
        if (event.key === 'Escape') run(() => finish(false));
      });
      input.addEventListener('blur', () => run(() => finish(true)));
    }
    renameSelected = edit;
    show();
    return heading;
  }
  function updateExamplesSummary(visible) {
    const count = template.positiveShas.length + template.negativeShas.length;
    examplesSummary.textContent = '例图 · ' + (visible < count ? visible + ' / ' + count : count);
    examples.hidden = !count;
  }
  updateExamplesSummary();
  const sampleNotice = node('p', 'work-muted');
  function updateSampleNotice() {
    const messages = [];
    if (template.staleSamples) messages.push(template.staleSamples + ' 张例图是用旧模型学习的，暂不参与匹配');
    if (template.missingSamples?.length) messages.push(template.missingSamples.length + ' 张例图缺少图片识别结果，暂不参与匹配');
    sampleNotice.hidden = !messages.length;
    sampleNotice.textContent = messages.join('。');
  }
  updateSampleNotice();
  const remove = action(isParent ? '删除分组' : '删除相册', async () => {
    if (!confirm('删除「' + template.name + '」' + (isParent ? '及它的相册' : '') + '？')) return;
    await api('/api/patterns/' + template.id, { method: 'DELETE' });
    await loadPatterns();
  });
  remove.classList.add('pattern-delete');
  const templateActions = row();
  if (!isParent && template.positiveShas.length > 2) {
    templateActions.append(action('精简例图', () => openPrune(template, loadPatterns)));
  }
  if (template.lastPrune) {
    const restore = button('上次精简去掉了 ' + template.lastPrune.count + ' 张 · 恢复',
      () => run(() => restorePruned(template, template.lastPrune.id, loadPatterns)), 'pattern-restore-link');
    templateActions.append(restore);
  }
  if (isParent || template.parentId != null) {
    for (const [key, title, enabled] of [
      ['borrowNegatives', '互借反例', template.borrowEnabled],
      ['discovery', '发现候选', template.discoveryEnabled]
    ]) {
      const policy = node('div', 'pattern-policy');
      const choices = node('div', 'policy-choices');
      choices.setAttribute('role', 'group');
      choices.setAttribute('aria-label', title);
      const parent = templateById(template.parentId);
      const inherited = key === 'borrowNegatives' ? parent?.borrowEnabled ?? false : parent?.discoveryEnabled ?? true;
      const automatic = (parent ? '继承' : '默认') + ' · ' + (inherited ? '开' : '关');
      for (const [label, next] of [[automatic, null], ['开启', true], ['关闭', false]]) {
        const option = button(label, () => run(async () => {
          if (option.getAttribute('aria-pressed') === 'true') return;
          if (key === 'borrowNegatives' && (next ?? inherited) && !enabled &&
            !confirm('同组其他相册的正例可能会成为反例，影响子相册和引用它们的智能相册。继续？')) return;
          for (const el of choices.children) el.disabled = true;
          try {
            await save({ [key]: next }, false);
            await loadPatterns();
          } finally {
            for (const el of choices.children) el.disabled = false;
          }
        }), 'policy-option');
        const setting = template[key] == null ? null : Boolean(template[key]);
        option.setAttribute('aria-pressed', String(setting === next));
        choices.append(option);
      }
      policy.append(node('span', 'work-muted', title), choices);
      templateActions.append(policy);
    }
  }
  if (isParent) {
    const cutoff = node('input');
    cutoff.type = 'number';
    cutoff.min = '0';
    cutoff.max = '100';
    cutoff.value = String(Math.round(100 * template.threshold));
    cutoff.setAttribute('aria-label', '母相册自身阈值百分比');
    templateActions.append(row(node('span', 'work-muted', '母相册自身阈值'), cutoff,
      action('保存阈值（%）', async () => {
        if (!cutoff.value || !cutoff.reportValidity()) return;
        await save({ threshold: Number(cutoff.value) / 100 }, false);
        await loadPatterns();
      })));
  }
  templateActions.append(remove);
  const header = row(titleEditor(), info);
  header.classList.add('pattern-summary');
  const settings = node('details', 'pattern-settings');
  settings.append(node('summary', '', isParent ? '分组设置' : '相册管理'), templateActions);
  const utilities = node('div', 'pattern-utilities');
  utilities.append(settings);
  content.append(header, sampleNotice, utilities, controls);
  if (!template.positiveShas.length && !template.negativeShas.length) {
    content.append(row(action('+ 新建相册', () => replacement(controls, template.id))));
  }

  const status = node('p', 'work-muted');
  status.setAttribute('role', 'status');
  const update = action('更新匹配', () => loadMatches(false, true));
  update.hidden = true;
  const showAll = action('全部', () => changeView(''));
  const showBands = action('分段抽查', () => changeView('bands'));
  showAll.setAttribute('aria-pressed', 'true');
  showBands.setAttribute('aria-pressed', 'false');
  showBands.disabled = true;
  const review = action('待判断', () => changeView('review'));
  review.setAttribute('aria-pressed', 'false');
  review.disabled = true;
  const views = row(showAll, showBands);
  if (!isParent) views.append(review);
  views.setAttribute('aria-label', '匹配视图');
  const context = node('strong', 'pattern-current', template.name);
  const matchBar = row(context, status, views);
  matchBar.classList.add('pattern-match-bar');
  const anchors = node('div', 'pattern-anchors');
  const main = node('div', 'pattern-grid');
  const more = action('加载更多', () => loadMatches(true));
  more.hidden = true;
  const operations = node('div', 'work-actions');
  const heading = node('label', 'pattern-threshold');
  const slider = node('input');
  slider.type = 'range';
  slider.min = '0';
  slider.max = '100';
  slider.value = Math.round(value * 100);
  const percentage = node('output', '', slider.value + '%');
  const saveThreshold = action('保存阈值', () => save({ threshold: value }, false, '阈值已保存'));
  saveThreshold.hidden = value === template.threshold;
  heading.append(node('span', '', '阈值'), slider, percentage);
  const combine = action('组合查看', () => openCombination(template, templates, previewThreshold()));
  const toCanvas = action('在图库中查看', () => navigate({
    view: 'gallery', title: template.name, pattern: String(template.id),
    patternThreshold: previewThreshold() ?? '',
  }, { clean: true }));
  const clearPicked = action('取消选择', clearSelection);
  function clearSelection() {
    selectedMatches.clear();
    for (const input of main.querySelectorAll('.pattern-transfer-select input:checked')) input.checked = false;
    syncMatchControls();
  }
  let lastBatch;
  const batchPositive = action('设为正例', () => labelBatch('positive'));
  const batchNegative = action('设为负例', () => labelBatch('negative'));
  const undoBatch = action('撤销本批', () => labelBatch(lastBatch.label, lastBatch));
  batchPositive.hidden = batchNegative.hidden = undoBatch.hidden = true;
  const toCategory = action('批量改分类', () => options.chooseCategory(
    selectedMatches.size ? [...selectedMatches] : scores.slice(0, matchTotal).map(([sha]) => sha)));
  const toOutput = action('导出', () => {
    if (selectedMatches.size) return options.stageToolItems('output', selectedMatches);
    navigate({ view: 'output', pattern: String(template.id),
      title: template.name, patternThreshold: previewThreshold() ?? '' }, { clean: true });
  });
  const toTransfer = action(template.destination?.label ? '移到 ' + template.destination.label : '移到其他图库…',
    () => options.openTransfer({ template, threshold: previewThreshold(), count: matchTotal, selected: [...selectedMatches] }));

  if (isParent) heading.hidden = true;
  operations.append(combine, toCanvas, clearPicked, batchPositive, batchNegative, toCategory, toOutput, toTransfer);
  operations.classList.add('pattern-operations');
  matchBar.append(heading, saveThreshold, update, undoBatch, operations);
  const diagnosis = node('details', 'pattern-diagnosis');
  if (!isParent && route.rating === 'safe') {
    const body = node('div');
    diagnosis.append(node('summary', '', '训练诊断 · 检查例图与阈值'), body);
    utilities.append(diagnosis);
    diagnosis.ontoggle = () => {
      if (!diagnosis.open) return;
      body.replaceChildren(node('p', 'work-muted', '正在逐张留出例图，检查其余例图能否认出它…'));
      run(async () => {
        const stamp = template.updatedAt;
        const result = await latest('pattern-diagnosis', signal =>
          api(url('/api/patterns/' + template.id + '/diagnosis', { rating: route.rating }), { signal }));
        if (!result || generation !== current || !diagnosis.open || stamp !== template.updatedAt) return;
        if (result.message) {
          body.textContent = result.message;
          return;
        }
        const { examples, suggested, positive, negative } = result;
        const positives = examples.filter(e => e.label === 'positive').sort((a, b) => a.score - b.score);
        const negatives = examples.filter(e => e.label === 'negative').sort((a, b) => b.score - a.score);
        const missed = positives.filter(e => e.score < value);
        const excess = negatives.filter(e => e.score >= value);
        const sections = [
          ['可能漏收 · ' + missed.length + ' 张正例低于阈值', missed.slice(0, 6)],
          ['可能误收 · ' + excess.length + ' 张负例达到阈值', excess.slice(0, 6)]
        ].filter(([, group]) => group.length);
        const cards = await loadBandCards(sections.flatMap(([, group]) => group.map(e => e.sha256)));
        if (generation !== current || !diagnosis.open || stamp !== template.updatedAt) return;
        const summary = row(node('span', '', positive + ' 张正例 · ' + negative + ' 张负例'));
        summary.append(node('span', 'work-muted', '按 ' + matchPercent(value) + ' 试算 · 可能漏收 ' +
          missed.length + ' · 可能误收 ' + excess.length));
        const change = suggested == null ? 0 : thresholdCount(suggested) - thresholdCount(template.threshold);
        if (change) {
          const preview = button('试用 ' + Math.round(suggested * 100) + '%', () => {
            if (slider.disabled || matching) return toast('请先完成重新匹配');
            slider.value = Math.round(suggested * 100);
            slider.dispatchEvent(new Event('input'));
            slider.dispatchEvent(new Event('change'));
            run(async () => {
              await changeView('bands');
              if (generation === current && view === 'bands') bands.jumpToThreshold();
            });
          });
          summary.append(preview, node('span', 'work-muted',
            '比已保存的阈值' + (change > 0 ? '多' : '少') + Math.abs(change).toLocaleString() + ' 张'));
        } else summary.append(node('span', 'work-muted', '附近没有可靠的调节建议，先看分段抽查'));
        body.replaceChildren(summary, node('p', 'work-muted',
          '逐张隐藏答案，用其余安全例图预测。仅比较画面，不含文字、文件名和同组借用。请结合分段抽查判断，试用后需手动保存。'));
        const own = new Set(positives.map(e => e.sha256));
        const shared = templates.filter(t => t.id !== template.id && t.parentId === template.parentId)
          .map(t => [t.name, t.positiveShas.filter(h => own.has(h)).length]).filter(([, n]) => n);
        if (shared.length) body.append(node('p', 'work-muted', '同组共用正例（可重叠） · ' +
          shared.map(([name, n]) => name + ' ' + n + ' 张').join('、')));
        for (const [title, group] of sections) {
          const grid = node('div', 'pattern-grid');
          for (const e of group) {
            const item = cards.get(e.sha256);
            if (!item) continue;
            const tile = sampleCard(item, false);
            tile.append(node('small', 'work-muted', '留出预测 ' + matchPercent(e.score)));
            grid.append(tile);
          }
          body.append(node('h4', '', title), grid);
        }
        syncCardPrivacy(body);
      });
    };
  }
  const bands = createBandReview({
    markBatch: isParent ? null : (label, shown) => {
      if (outdated || matching || pendingSamples.size) return toast('请先完成重新匹配');
      const marked = new Set([...template.positiveShas, ...template.negativeShas]);
      const eligible = shown.filter(sha => !marked.has(sha) && cardCache.has(sha) &&
        !(prefs.shield && protectedItem(cardCache.get(sha))));
      if (!eligible.length) return toast('本批没有可标注的图片');
      if (eligible.length > 500) return toast('请收起全部图片后分批标注');
      if (confirm('将本段当前展示的 ' + eligible.length + ' 张未标注图片设为' +
        (label === 'positive' ? '正例' : '负例') + '？')) return labelBatch(label, null, eligible);
    },
    syncCardPrivacy, loadCards: loadBandCards, makeCard: (item) => sampleCard(item, true, false), current: () => generation === current,
  });
  bands.setThreshold(isParent ? undefined : value);
  const queue = node('section', 'pattern-review');
  queue.hidden = true;
  content.append(anchors, matchBar, main, more, bands.root, queue);
  let scores = [];
  let rendered = [];
  let loaded = 0;
  let matchTotal;
  let corpusVersion;
  let newPictures = false;
  let outdated = false;
  let matching = false;
  let retryMore = false;
  let matchVersion = 0;
  let view = '';
  let reviewVersion = 0;
  let reviewPage = 0;
  let reviewExcluded;
  let reviewTimer;
  let topFirst = false;
  function reviewOrder(top) {
    topFirst = top;
    rememberPattern(template.id, topFirst ? 'top' : 'review');
    return showReview();
  }
  const nearButton = action('阈值附近', () => reviewOrder(false));
  const topButton = action('高分优先', () => reviewOrder(true));
  const orderBar = row(nearButton, topButton);
  const cardCache = new Map();
  const editedSamples = new Set();
  const pendingSamples = new Set();
  const selectedMatches = session.picked;

  async function showReview(page) {
    clearTimeout(reviewTimer);
    nearButton.setAttribute('aria-pressed', String(!topFirst));
    topButton.setAttribute('aria-pressed', String(topFirst));
    // Keep the same page boundaries until a fresh review or re-match.
    if (page == null) reviewExcluded = omittedSamples();
    const version = ++reviewVersion;
    const cutoff = Math.fround(value);
    const minimum = topFirst ? cutoff : Math.fround(value - 0.05);
    const maximum = topFirst ? 1 : Math.fround(value + 0.05);
    const above = [], below = [];
    for (const entry of scores) {
      const [sha, score] = entry;
      if (score < minimum) break;
      if (score > maximum || reviewExcluded.has(sha)) continue;
      (score >= cutoff ? above : below).push(entry);
    }
    if (!topFirst) above.reverse();
    const size = topFirst ? 24 : 12;
    const pages = Math.max(1, Math.ceil(Math.max(above.length, below.length) / size));
    reviewPage = Math.min(page ?? 0, pages - 1);
    const start = reviewPage * size;
    const sections = [above, below].map(list => list.slice(start, start + size));
    const hint = node('p', 'work-muted', '正在查找未标注的图片…');
    queue.replaceChildren(orderBar, hint);
    let cards;
    try {
      cards = await loadBandCards(sections.flat().map(([sha]) => sha));
    } catch (error) {
      if (version !== reviewVersion || current !== generation) return;
      queue.replaceChildren(orderBar, action('重新加载待判断图片', () => showReview(reviewPage)));
      throw error;
    }
    if (version !== reviewVersion || current !== generation || view !== 'review') return;
    const total = above.length + below.length;
    if (topFirst) {
      hint.textContent = total ? '本轮有 ' + total + ' 张未标注的匹配，按分数从高到低排列。'
        : '匹配结果中没有未标注的图片。试试「阈值附近」查看可能漏选的图片。';
    } else {
      hint.textContent = total ? '本轮有 ' + total + ' 张未标注图片在阈值上下 5 个百分点内，最接近的排在前面。'
        : '阈值附近没有待判断的图片，可以切换到「高分优先」。';
    }
    if (pages > 1) {
      const prev = action('上一批', () => showReview(reviewPage - 1));
      const next = action('下一批', () => showReview(reviewPage + 1));
      prev.disabled = !reviewPage;
      next.disabled = reviewPage + 1 >= pages;
      queue.append(row(prev, node('span', 'work-muted', (reviewPage + 1) + ' / ' + pages), next));
    }
    sections.forEach((entries, index) => {
      if (!entries.length) return;
      const grid = node('div', 'pattern-grid');
      for (const [sha, score] of entries) {
        if (cards.has(sha)) grid.append(sampleCard({ ...cards.get(sha), score }, true, false));
      }
      syncCardPrivacy(grid);
      queue.append(node('h3', '', index ? '未收录 · 检查漏选' : '已匹配 · 检查误选'), grid);
    });
  }

  async function changeView(next) {
    view = next;
    clearTimeout(reviewTimer);
    reviewVersion++;
    rememberPattern(template.id, view === 'review' && topFirst ? 'top' : view);
    showAll.setAttribute('aria-pressed', String(!view));
    showBands.setAttribute('aria-pressed', String(view === 'bands'));
    review.setAttribute('aria-pressed', String(view === 'review'));
    main.hidden = Boolean(view);
    more.hidden = Boolean(view) || loaded >= matchTotal;
    queue.hidden = view !== 'review';
    operations.hidden = !queue.hidden;
    bands.setThreshold(isParent ? undefined : value);
    await bands.show(view === 'bands');
    if (view === 'review' && matchTotal != null) await showReview();
    if (!view && !loaded && matchTotal) await loadMatches(true);
    if (!view && examples.open) await loadExamples();
  }

  async function fetchCards(shas, signal) {
    return (await api(url('/api/patterns/cards', { rating: route.rating }), {
      method: 'POST', body: { sha256s: shas }, signal,
    })).items;
  }

  async function loadBandCards(shas) {
    const missing = shas.filter((sha) => !cardCache.has(sha));
    const requests = [];
    for (let offset = 0; offset < missing.length; offset += pageSize) {
      requests.push(fetchCards(missing.slice(offset, offset + pageSize)));
    }
    const version = matchVersion;
    const cards = (await Promise.all(requests)).flat();
    if (version === matchVersion && generation === current) {
      for (const item of cards) cardCache.set(item.sha256, item);
    }
    return cardCache;
  }

  function omittedSamples() {
    const omitted = new Set();
    for (const item of templates) {
      if (!insideOf(item.id, template.id)) continue;
      for (const sha of item.positiveShas) omitted.add(sha);
      for (const sha of item.negativeShas) omitted.add(sha);
    }
    return omitted;
  }

  function previewThreshold() {
    return isParent ? undefined : String(value);
  }

  async function save(body, refresh = true, notice = '', path = '/api/patterns/' + template.id) {
    const write = writes.then(async () => {
      const updated = await post(path, body);
      templates = templates.map((entry) => entry.id === updated.id ? updated : entry);
      Object.assign(template, updated);
      diagnosis.open = false;
    });
    writes = write.catch(() => {});
    await write;
    if (lastBatch && lastBatch.undoVersion !== template.updatedAt) {
      lastBatch = undefined;
      undoBatch.hidden = true;
    }
    if (notice) toast(notice);
    if (generation !== current || route.view !== 'patterns') return;
    if ('threshold' in body) {
      session.threshold = value === body.threshold ? null : value;
      saveThreshold.hidden = session.threshold == null;
    }
    info.textContent = isParent ? '母相册 · ' + counts() + ' · 合并子相册，自动去重' : counts();
    const treeCount = sidebar.querySelector('[data-template-id="' + template.id + '"] .node-count');
    if (treeCount && !isParent) treeCount.textContent = template.positiveShas.length || '';
    updateExamplesSummary();
    updateSampleNotice();
    if (refresh) await loadMatches();
  }

  function syncMatchControls() {
    const pending = pendingSamples.size > 0;
    update.hidden = !outdated && !pending && !newPictures;
    update.textContent = newPictures && !outdated && !pending ? '数据有更新，点此刷新' : '重新匹配';
    update.disabled = pending || matching;
    slider.disabled = outdated || pending;
    more.disabled = outdated || pending || matching;
    more.textContent = matching ? '加载中…' : retryMore ? '重试加载' : '加载更多';
    for (const control of anchors.querySelectorAll('button')) control.disabled = outdated || pending || matching;
    const picked = selectedMatches.size;
    const count = isParent ? 0 : unmarkedSelection().length;
    batchPositive.hidden = batchNegative.hidden = !picked || isParent;
    batchPositive.disabled = batchNegative.disabled = !count || pending || matching || outdated;
    batchPositive.textContent = '正例 +' + count;
    batchNegative.textContent = '负例 +' + count;
    batchPositive.title = batchNegative.title = '只标记选中且未标注的图片，保留已有例图';
    undoBatch.hidden = !lastBatch;
    undoBatch.disabled = pending || matching;
    clearPicked.hidden = !picked;
    clearPicked.textContent = '已选 ' + picked + ' 张 ×';
    clearPicked.setAttribute('aria-label', '取消选择 ' + picked + ' 张');
    toCategory.textContent = picked ? '改所选分类' : '批量改分类';
    toOutput.textContent = picked ? '导出所选' : '导出';
    combine.disabled = outdated || pending || matching;
    for (const control of [toCanvas, toCategory, toOutput, toTransfer]) {
      control.disabled = outdated || pending || matching || !matchTotal;
    }
    status.textContent = pending ? '正在保存…' :
      matching ? '正在匹配…' :
      editedSamples.size ? '例图改了 ' + editedSamples.size + ' 张' :
      outdated ? '例图改过了，点「重新匹配」看结果' :
      matchTotal == null ? '' : '找到 ' + matchTotal.toLocaleString() + ' 张' + (onlyExamples() ? '，都是例图' : '');
  }

  function onlyExamples() {
    if (!matchTotal || matchTotal > template.positiveShas.length) return false;
    const positives = new Set(template.positiveShas);
    return scores.slice(0, matchTotal).every(([sha]) => positives.has(sha));
  }

  function syncSample(sha) {
    for (const controls of content.querySelectorAll('[data-sample-sha="' + sha + '"]')) {
      updateSampleButtons(controls, template, pendingSamples.has(sha));
    }
  }

  function sampleCard(item, scored, selectable = scored) {
    const element = card(item, template, scored, sample);
    if (pendingSamples.has(item.sha256)) updateSampleButtons(element.querySelector('[data-sample-sha]'), template, true);
    if (selectable) {
      const selection = node('label', 'pattern-transfer-select');
      const check = node('input');
      check.type = 'checkbox';
      check.value = item.sha256;
      check.checked = selectedMatches.has(item.sha256);
      check.addEventListener('change', () => {
        if (check.checked) selectedMatches.add(item.sha256);
        else selectedMatches.delete(item.sha256);
        syncMatchControls();
      });
      check.setAttribute('aria-label', '选中这张');
      selection.title = '选中';
      selection.append(check, node('span', 'select-mark'));
      element.append(selection);
    }
    return element;
  }

  function unmarkedSelection() {
    if (!selectedMatches.size) return [];
    const marked = new Set([...template.positiveShas, ...template.negativeShas]);
    return [...selectedMatches].filter(sha => !marked.has(sha));
  }

  async function labelBatch(label, undo, shown) {
    const sha256s = undo?.sha256s || shown || unmarkedSelection();
    if (!sha256s.length || pendingSamples.size || matching) return;
    for (const sha of sha256s) pendingSamples.add(sha);
    syncMatchControls();
    const batch = new Set(sha256s);
    const syncBatch = () => {
      for (const controls of content.querySelectorAll('[data-sample-sha]')) {
        if (batch.has(controls.dataset.sampleSha)) {
          updateSampleButtons(controls, template, pendingSamples.has(controls.dataset.sampleSha));
        }
      }
    };
    syncBatch();
    try {
      const path = url('/api/patterns/' + template.id + '/sample-batch', { rating: route.rating });
      await save({ sha256s, label, shield: prefs.shield, undoVersion: undo?.undoVersion }, false, '', path);
      if (generation !== current) return;
      lastBatch = undo ? undefined : { sha256s, label, undoVersion: template.updatedAt };
      undoBatch.textContent = '撤销本批 ' + sha256s.length + ' 张';
      for (const sha of sha256s) {
        if (undo) editedSamples.delete(sha);
        else editedSamples.add(sha);
      }
      outdated = true;
      if (!undo) {
        for (const sha of batch) selectedMatches.delete(sha);
        for (const input of main.querySelectorAll('.pattern-transfer-select input:checked')) {
          if (batch.has(input.value)) input.checked = false;
        }
      }
      toast(undo ? '已撤销本批标注' : '已标记 ' + sha256s.length + ' 张' + (label === 'positive' ? '正例' : '负例'));
    } finally {
      for (const sha of sha256s) pendingSamples.delete(sha);
      syncBatch();
      syncMatchControls();
      if (examples.open && generation === current) run(loadExamples);
    }
  }

  async function sample(sha, type) {
    if (generation !== current || pendingSamples.has(sha)) return;
    if (matching) {
      matchVersion++;
      cancel('pattern-matches');
      matching = false;
      outdated = true;
    }
    pendingSamples.add(sha);
    syncSample(sha);
    syncMatchControls();
    const label = template[type + 'Shas'].includes(sha) ? 'clear' : type;
    try {
      await save({ sample: { sha256: sha, label } }, false);
      editedSamples.add(sha);
      outdated = true;
    } finally {
      pendingSamples.delete(sha);
      syncSample(sha);
      syncMatchControls();
      if (!view && !pendingSamples.size && examples.open && generation === current) run(loadExamples);
    }
  }

  async function loadExamples() {
    const response = await latest('pattern-samples', (signal) => api(url('/api/patterns/' + template.id + '/samples', {
      rating: route.rating,
    }), { signal }));
    if (!response || generation !== current || !examples.open) return;
    updateExamplesSummary(response.items.length);
    examplesGrid.replaceChildren(...(response.items.length
      ? response.items.map((item) => sampleCard(item, false))
      : [node('p', 'work-muted', '当前分级下没有能显示的例图')]));
  }

  function thresholdCount(cutoff = value) {
    if (isParent) return scores.length;
    const minimum = Math.fround(cutoff);
    let low = 0;
    let high = scores.length;
    while (low < high) {
      const mid = (low + high) >>> 1;
      if (scores[mid][1] >= minimum) low = mid + 1;
      else high = mid;
    }
    return low;
  }

  function applyThreshold() {
    const next = thresholdCount();
    const before = matchTotal ?? 0;
    for (let index = Math.min(before, next); index < Math.min(loaded, Math.max(before, next)); index++) {
      const card = rendered[index];
      if (!card) continue;
      card.hidden = index >= next;
      if (card.hidden && selectedMatches.delete(scores[index][0])) {
        card.querySelector('.pattern-transfer-select input').checked = false;
      }
    }
    // A re-match can move a picked photo past the loaded pages.
    for (let i = Math.max(loaded, next); selectedMatches.size && i < before; i++) {
      selectedMatches.delete(scores[i][0]);
    }
    matchTotal = next;
    more.hidden = Boolean(view) || loaded >= matchTotal;
    bands.setThreshold(isParent ? undefined : value);
    syncMatchControls();
  }

  async function checkVersion() {
    if (generation !== current) return;
    try {
      if (!matching && !slider.matches(':active') && corpusVersion) {
        const result = await latest('pattern-version', (signal) => api('/api/patterns/version', { signal }));
        if (result && generation === current && JSON.stringify(result.version) !== corpusVersion) {
          newPictures = true;
          syncMatchControls();
        }
      }
    } finally {
      if (generation === current) scheduleVersionCheck();
    }
  }

  function scheduleVersionCheck() {
    clearTimeout(versionTimer);
    versionTimer = setTimeout(() => run(checkVersion), 4000);
  }

  async function loadMatches(append = false, confirmed = false) {
    if (pendingSamples.size || (outdated && !confirmed)) return;
    if (append && (matching || more.hidden)) return;
    const version = ++matchVersion;
    retryMore = false;
    matching = true;
    syncMatchControls();
    try {
      const result = await latest('pattern-matches', async (signal) => {
        const next = append ? null : await api(url('/api/patterns/' + template.id + '/scores', {
          rating: route.rating, floor: 0, defaults: isParent ? 1 : undefined,
        }), { signal });
        const start = append ? loaded : 0;
        const slice = view && next ? [] : (next?.scores || scores).slice(start, start + pageSize);
        const cards = slice.length ? await fetchCards(slice.map(([sha]) => sha), signal) : [];
        return { next, start, slice, cards };
      });
      if (!result || generation !== current || version !== matchVersion) return;
      if (result.next) {
        reviewVersion++;
        scores = result.next.scores;
        corpusVersion = JSON.stringify(result.next.version);
        newPictures = false;
        outdated = false;
        // A re-match may reorder results or remove them from this threshold.
        if (selectedMatches.size) {
          const remaining = new Set(selectedMatches);
          const end = thresholdCount();
          for (let i = 0; remaining.size && i < end; i++) remaining.delete(scores[i][0]);
          for (const sha of remaining) selectedMatches.delete(sha);
        }
        editedSamples.clear();
        cardCache.clear();
        rendered = [];
        review.disabled = showBands.disabled = false;
        main.replaceChildren();
        renderClues(result.next.anchors);
      }
      matchTotal = thresholdCount();
      for (const item of result.cards) cardCache.set(item.sha256, item);
      const fragment = document.createDocumentFragment();
      result.slice.forEach(([sha, score], offset) => {
        if (!cardCache.has(sha)) return;
        const index = result.start + offset;
        const element = sampleCard({ ...cardCache.get(sha), score }, true);
        element.hidden = index >= matchTotal;
        rendered[index] = element;
        fragment.append(element);
      });
      main.append(fragment);
      loaded = result.start + result.slice.length;
      more.hidden = Boolean(view) || loaded >= matchTotal;
      if (result.next) {
        await bands.reset(scores, omittedSamples());
        if (view === 'review') await showReview();
      }
    } catch (error) {
      if (append && generation === current && version === matchVersion) retryMore = true;
      throw error;
    } finally {
      if (version === matchVersion) {
        matching = false;
        syncMatchControls();
      }
    }
  }

  // Words in the picture or its file name that the examples showed to point one way.
  // A click cycles 自动 → 一定是 / 一定不是 → 不用 → 自动.
  function renderClues(effect) {
    anchors.replaceChildren();
    anchors.setAttribute('aria-label', '线索');
    for (const [kind, title] of [['text', '图里的字'], ['name', '文件名']]) {
      const clues = effect.clues.filter((clue) => clue.kind === kind);
      if (!clues.length) continue;
      const line = node('div', 'pattern-clue-row');
      line.append(node('span', 'pattern-clue-label', title));
      for (const clue of clues) {
        const up = clue.weight > 0;
        const next = { auto: 'always', always: false, off: true }[clue.state];
        const chip = button('', () => run(() => save({ anchor: { text: clue.key, enabled: next } })), 'pattern-clue');
        chip.dataset.direction = up ? 'up' : 'down';
        chip.dataset.state = clue.state;
        chip.append(node('span', '', clue.text), node('small', '', clue.state === 'off' ? '不用' :
          clue.state === 'always' ? (up ? '一定是' : '一定不是') : (up ? '+' : '−')));
        chip.title = '出现在 ' + clue.positives + ' 张正例、' + clue.negatives + ' 张负例里 · 点一下改成「' +
          (clue.state === 'auto' ? (up ? '一定是' : '一定不是') : clue.state === 'always' ? '不用' : '自动') + '」';
        line.append(chip);
      }
      anchors.append(line);
    }
    const effects = [effect.lifted && '有 ' + effect.lifted + ' 张是靠线索进来的', effect.dropped && effect.dropped + ' 张被线索挡掉了'];
    if (effects.some(Boolean)) anchors.append(node('p', 'work-muted pattern-clue-effect', effects.filter(Boolean).join('，')));
  }

  function loadNearBottom(distance) {
    if (!retryMore && !more.hidden && !more.disabled &&
        scroller.scrollHeight - scroller.clientHeight - scroller.scrollTop <= distance) {
      run(() => loadMatches(true));
    }
  }

  const picker = createDiscovery({
    template, isParent, hasSiblings: siblingLeaves.length > 0, sampleCard, fetchCards,
    isCurrent: () => generation === current,
    openChild: async id => {
      selected = id;
      await loadPatterns();
    }
  });
  utilities.prepend(picker);
  {
    examples.addEventListener('toggle', () => {
      if (examples.open) run(loadExamples);
    });
    utilities.prepend(examples);
    slider.addEventListener('change', () => {
      if (view === 'review') run(() => showReview());
    });
    slider.addEventListener('input', () => {
      diagnosis.open = false;
      value = Number(slider.value) / 100;
      percentage.textContent = slider.value + '%';
      session.threshold = value === template.threshold ? null : value;
      saveThreshold.hidden = session.threshold == null;
      cancel('pattern-version');
      scheduleVersionCheck();
      applyThreshold();
      if (view === 'review') {
        reviewVersion++;
        clearTimeout(reviewTimer);
        queue.replaceChildren(orderBar, node('p', 'work-muted', '正在更新待判断的图片…'));
        reviewTimer = setTimeout(() => {
          if (view === 'review' && generation === current) run(() => showReview());
        }, 200);
      }
    });
  }
  if (scroller) {
    matchScrolling = new AbortController();
    const scrollOptions = { passive: true, signal: matchScrolling.signal };
    let lastScrollTop = scroller.scrollTop;
    context.hidden = true;
    const observer = new IntersectionObserver(([entry]) => {
      context.hidden = entry.isIntersecting || entry.boundingClientRect.top >= scroller.getBoundingClientRect().top;
      context.textContent = template.name;
    }, { root: scroller });
    observer.observe(header);
    matchScrolling.signal.addEventListener('abort', () => observer.disconnect(), { once: true });
    scroller.addEventListener('scroll', () => {
      const top = scroller.scrollTop;
      if (matchTotal != null) session.scroll = top;
      const movedDown = top > lastScrollTop;
      lastScrollTop = top;
      if (movedDown) loadNearBottom(scroller.clientHeight * 2.5);
    }, scrollOptions);
    scroller.addEventListener('wheel', (event) => {
      if (event.defaultPrevented || event.ctrlKey || event.shiftKey || event.deltaY <= Math.abs(event.deltaX) ||
          event.target.closest('input, select, textarea, [contenteditable]')) return;
      loadNearBottom(1);
    }, scrollOptions);
  }
  const restore = !draft && route.patternAlbum === String(template.id) && route.patternView;
  if (restore && (!isParent || restore === 'bands')) {
    topFirst = restore === 'top';
    await changeView(topFirst ? 'review' : restore);
  } else {
    rememberPattern(template.id, '');
  }
  if (generation !== current) return;
  await loadMatches();
  if (generation === current) {
    scheduleVersionCheck();
    if (previous) scroller.scrollTop = previous.scroll;
    if (draft) openCombination(template, templates, previewThreshold(), draft);
  }
}

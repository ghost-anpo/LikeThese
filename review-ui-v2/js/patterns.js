import { api, cancel, latest, mediaURL, thumbnail, url } from './api.js';
import { $, button, fileName, node, protectedItem, run, toast } from './dom.js';
import { createBandReview } from './pattern-bands.js';
import { openPrune, restorePruned } from './pattern-prune.js';
import { navigate, prefs, route } from './state.js';

const root = $('patterns-workbench');
const scroller = $('canvas-wrap');
const pageSize = 120;
let options;
let templates = [];
let selected;
let value;
let versionTimer;
let generation = 0;
let writes = Promise.resolve();
let matchScrolling;
let landed;
let renameSelected;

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
  generation++;
  clearTimeout(versionTimer);
  matchScrolling?.abort();
  for (const channel of ['pattern-tree', 'pattern-matches', 'pattern-candidates', 'pattern-samples', 'pattern-version']) cancel(channel);
}

export async function loadPatterns() {
  const data = await latest('pattern-tree', (signal) => api('/api/patterns', { signal }));
  if (!data || route.view !== 'patterns') return;
  templates = data.templates;
  if (!templates.some(({ id }) => id === selected)) selected = templates[0]?.id;
  await render();
}

const templateById = (id) => templates.find((item) => item.id === id);
const hasSamples = (item) => item.positiveShas.length + item.negativeShas.length > 0;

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
  if (hasSamples(templateById(target))) return { ok: false, hint: '有自己的例图，不能当分组' };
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

function tree() {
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
      li.append(control);
      if (branches.has(item.id)) li.append(branch(item.id));
      list.append(li);
    }
    return list;
  }
  const holder = node('div', 'pattern-tree-holder');
  const rootStrip = node('div', 'pattern-drop-root', '拖到这里，放到最外层');
  rootStrip.dataset.dropRoot = '';
  holder.append(branch(null), rootStrip);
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
  name.placeholder = parentId ? '子模板名称' : '模板名称';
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
  const masked = prefs.shield && protectedItem(item);
  const name = masked ? '已遮挡的图片' : fileName(item) || '图片';
  const media = item.previewOnly ? node('div', 'pattern-image') :
    button('', (event) => options.openViewer(item, [item], event.currentTarget), 'pattern-image');
  if (!item.previewOnly) media.setAttribute('aria-label', '查看' + name);
  if (item.hasPreview === false) {
    media.append(node('small', '', '暂无缩略图'));
  } else {
    const image = node('img');
    image.alt = item.previewOnly ? name : '';
    image.loading = 'lazy';
    image.src = item.previewOnly ? mediaURL('/api/patterns/' + template.id + '/samples/' + item.sha256 + '.jpg', { rating: route.rating }) :
      thumbnail(item.sha256);
    image.classList.toggle('sensitive-thumb', protectedItem(item));
    media.append(image);
  }
  const label = node('small', '', name);
  label.title = name;
  element.append(media, label);
  if (withScore) media.append(node('span', 'pattern-score', Math.round(item.score * 100) + '%'));
  if (onSample) {
    const controls = node('div', 'sample-toggle');
    controls.append(
      button('✓ 正例', () => run(() => onSample(item.sha256, 'positive')), 'sample-choice'),
      button('✕ 负例', () => run(() => onSample(item.sha256, 'negative')), 'sample-choice'),
    );
    controls.children[0].dataset.kind = 'positive';
    controls.children[1].dataset.kind = 'negative';
    controls.dataset.sampleSha = item.sha256;
    element.append(controls);
    updateSampleButtons(controls, template, false);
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
  if (card) card.dataset.label = isPositive ? 'positive' : isNegative ? 'negative' : '';
}

function replacement(form, parentId) {
  const next = createForm(parentId);
  form.replaceChildren(next);
  next.querySelector('input').focus();
}

async function render(preserveThreshold = false) {
  leavePatterns();
  const current = generation;
  await writes;
  if (current !== generation || route.view !== 'patterns') return;
  const template = templates.find(({ id }) => id === selected);
  const sidebar = node('aside');
  const create = node('div');
  sidebar.append(row(action('+ 新建模板', () => replacement(create, null))), create, tree());
  const content = node('div', 'pattern-main');
  const layout = node('div', 'pattern-layout');
  layout.append(sidebar, content);
  root.replaceChildren(node('h1', '', '找同类'), layout);
  if (!template) {
    content.append(node('p', 'work-muted', '先新建一个模板，再挑几张它要找的图当例图。'));
    return;
  }

  if (!preserveThreshold) value = template.threshold;
  const isParent = templates.some((entry) => entry.parentId === template.id);
  const controls = node('div');
  // Leaves beside this one in its group: their positives already act as this template's negatives.
  const siblingLeaves = template.parentId == null ? [] : templates.filter((entry) =>
    entry.parentId === template.parentId && entry.id !== template.id && entry.positiveShas.length &&
    !templates.some((child) => child.parentId === entry.id));
  const borrowed = () => {
    const shas = new Set(siblingLeaves.flatMap((entry) => entry.positiveShas));
    for (const sha of template.positiveShas) shas.delete(sha);
    return shas.size;
  };
  const counts = () => template.positiveShas.length + ' 张正例 · ' + template.negativeShas.length + ' 张负例' +
    (borrowed() ? ' · 同组另外 ' + borrowed().toLocaleString() + ' 张正例自动当负例' : '');
  const info = node('p', 'work-muted', isParent ? '组里各个模板找到的图，合在一起显示' : counts());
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
      input.setAttribute('aria-label', '模板名称');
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
          }
        } finally {
          show();
        }
      };
      input.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') run(() => finish(true));
        if (event.key === 'Escape') run(() => finish(false));
      });
      input.addEventListener('blur', () => run(() => finish(true)));
    }
    renameSelected = edit;
    show();
    return heading;
  }
  function updateExamplesSummary() {
    const count = template.positiveShas.length + template.negativeShas.length;
    examplesSummary.textContent = '例图 · ' + count;
    examples.hidden = !count;
  }
  updateExamplesSummary();
  const sampleNotice = node('p', 'work-muted');
  function updateSampleNotice() {
    const messages = [];
    if (template.staleSamples) messages.push(template.staleSamples + ' 张例图是用旧模型学习的，暂不参与匹配');
    if (template.missingSamples?.length) messages.push(template.missingSamples.length + ' 张例图缺少图片分析结果，暂不参与匹配');
    sampleNotice.hidden = !messages.length;
    sampleNotice.textContent = messages.join('。');
  }
  updateSampleNotice();
  const remove = action('删除模板', async () => {
    if (!confirm('删除「' + template.name + '」' + (isParent ? '及它的子模板' : '') + '？')) return;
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
  templateActions.append(remove);
  content.append(titleEditor(), info, sampleNotice, templateActions, controls);
  if (!template.positiveShas.length && !template.negativeShas.length) {
    content.append(row(action('+ 新建子模板', () => replacement(controls, template.id))));
  }

  const status = node('p', 'work-muted');
  status.setAttribute('role', 'status');
  const update = action('更新匹配', () => loadMatches(false, true));
  update.hidden = true;
  const showAll = action('全部', () => changeView(false));
  const showBands = action('分段抽查', () => changeView(true));
  showAll.setAttribute('aria-pressed', 'true');
  showBands.setAttribute('aria-pressed', 'false');
  showBands.disabled = true;
  const views = row(showAll, showBands);
  views.setAttribute('aria-label', '匹配视图');
  const matchBar = row(status, views);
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
  saveThreshold.hidden = true;
  heading.append(node('span', '', '阈值'), slider, percentage);
  const toCanvas = action('进入画布', () => navigate({ view: 'gallery', title: template.name,
    pattern: String(template.id), patternThreshold: previewThreshold() ?? '' }, { clean: true }));
  const toCategory = action('批量改分类', () =>
    options.chooseCategory(scores.slice(0, matchTotal).map(([sha]) => sha)));
  const toOutput = action('导出', () => navigate({ view: 'output', pattern: String(template.id),
    title: template.name, patternThreshold: previewThreshold() ?? '' }, { clean: true }));
  const toTransfer = action(template.destination?.label ? '移到 ' + template.destination.label : '移到其他图库…',
    () => options.openTransfer({ template, threshold: previewThreshold(), count: matchTotal, selected: [...selectedMatches] }));

  if (isParent) heading.hidden = true;
  operations.append(toCanvas, toCategory, toOutput, toTransfer);
  operations.classList.add('pattern-operations');
  matchBar.append(heading, saveThreshold, update, operations);
  const bands = createBandReview({
    loadCards: loadBandCards, makeCard: (item) => sampleCard(item, true, false), current: () => generation === current,
  });
  bands.setThreshold(isParent ? undefined : value);
  content.append(anchors, matchBar, main, more, bands.root);
  let scores = [];
  let rendered = [];
  let loaded = 0;
  let candidateOffset = 0;
  let matchTotal;
  let corpusVersion;
  let newPictures = false;
  let outdated = false;
  let matching = false;
  let retryMore = false;
  let matchVersion = 0;
  let bandsActive = false;
  const cardCache = new Map();
  const editedSamples = new Set();
  const pendingSamples = new Set();
  const selectedMatches = new Set();

  async function changeView(active) {
    bandsActive = active;
    showAll.setAttribute('aria-pressed', String(!active));
    showBands.setAttribute('aria-pressed', String(active));
    main.hidden = active;
    more.hidden = active || loaded >= matchTotal;
    bands.setThreshold(isParent ? undefined : value);
    await bands.show(active);
    if (!active && !loaded && matchTotal) await loadMatches(true);
    if (!active && examples.open) await loadExamples();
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
    const ids = new Set([template.id]);
    const omitted = new Set();
    // Templates arrive in creation order, so a parent always precedes its children.
    for (const item of templates) {
      if (!ids.has(item.id) && !ids.has(item.parentId)) continue;
      ids.add(item.id);
      for (const sha of item.positiveShas) omitted.add(sha);
      for (const sha of item.negativeShas) omitted.add(sha);
    }
    return omitted;
  }

  function previewThreshold() {
    return isParent ? undefined : String(value);
  }

  async function save(body, refresh = true, notice = '') {
    const write = writes.then(async () => {
      const updated = await post('/api/patterns/' + template.id, body);
      templates = templates.map((entry) => entry.id === updated.id ? updated : entry);
      Object.assign(template, updated);
    });
    writes = write.catch(() => {});
    await write;
    if (notice) toast(notice);
    if (generation !== current || route.view !== 'patterns') return;
    if ('threshold' in body) saveThreshold.hidden = true;
    info.textContent = counts();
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
    for (const control of [toCanvas, toCategory, toOutput, toTransfer]) {
      control.disabled = outdated || pending || matching || !matchTotal;
    }
    status.textContent = pending ? '正在保存…' :
      matching ? '正在匹配…' :
      editedSamples.size ? '例图改了 ' + editedSamples.size + ' 张' :
      outdated ? '例图改过了，点「重新匹配」看结果' :
      matchTotal == null ? '' : '找到 ' + matchTotal.toLocaleString() + ' 张' + (onlyExamples() ? '，都是例图' : '') +
        (selectedMatches.size ? ' · 选中 ' + selectedMatches.size + ' 张' : '');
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
    const element = card(item, template, scored, isParent ? null : sample);
    if (pendingSamples.has(item.sha256)) updateSampleButtons(element.querySelector('[data-sample-sha]'), template, true);
    if (selectable) {
      const selection = node('label', 'pattern-transfer-select');
      const check = node('input');
      check.type = 'checkbox';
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

  async function sample(sha, type) {
    if (pendingSamples.has(sha)) return;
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
      if (!bandsActive && !pendingSamples.size && examples.open && generation === current) run(loadExamples);
    }
  }

  async function loadExamples() {
    const response = await latest('pattern-samples', (signal) => api(url('/api/patterns/' + template.id + '/samples', {
      rating: route.rating,
    }), { signal }));
    if (!response || generation !== current || !examples.open) return;
    examplesGrid.replaceChildren(...(response.items.length
      ? response.items.map((item) => sampleCard(item, false))
      : [node('p', 'work-muted', '当前分级下没有能显示的例图')]));
  }

  function thresholdCount() {
    if (isParent) return scores.length;
    const minimum = Math.fround(value);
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
    matchTotal = next;
    more.hidden = bandsActive || loaded >= matchTotal;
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
        const slice = bandsActive && next ? [] : (next?.scores || scores).slice(start, start + pageSize);
        const cards = slice.length ? await fetchCards(slice.map(([sha]) => sha), signal) : [];
        return { next, start, slice, cards };
      });
      if (!result || generation !== current || version !== matchVersion) return;
      if (result.next) {
        scores = result.next.scores;
        corpusVersion = JSON.stringify(result.next.version);
        newPictures = false;
        outdated = false;
        selectedMatches.clear();
        editedSamples.clear();
        cardCache.clear();
        rendered = [];
        showBands.disabled = false;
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
      more.hidden = bandsActive || loaded >= matchTotal;
      if (result.next) await bands.reset(scores, omittedSamples());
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
  let pickMode = !siblingLeaves.length ? 'all' : template.positiveShas.length ? 'unclaimed' : 'suggest';
  const pickSuggest = action('推荐 · 试用', () => switchPick('suggest'));
  const pickUnclaimed = action('像这一组的', () => switchPick('unclaimed'));
  const pickAll = action('全部图片', () => switchPick('all'));
  const pickModes = row(pickSuggest, pickUnclaimed, pickAll);
  pickModes.classList.add('pattern-pick-modes');
  pickModes.setAttribute('aria-label', '挑选范围');
  pickModes.hidden = !siblingLeaves.length;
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
  async function showHeap(heap) {
    const shas = heap.shas.slice(0, pageSize);
    const cards = new Map((await fetchCards(shas)).map((item) => [item.sha256, item]));
    if (generation !== current || pickMode !== 'suggest') return;
    heapBar.replaceChildren(action('← 回到推荐', () => candidates(false)),
      node('span', 'work-muted', '这一堆共 ' + heap.size.toLocaleString() + ' 张' +
        (heap.size > shas.length ? '，先看最像的 ' + shas.length + ' 张' : '')));
    heapBar.hidden = false;
    pickHint.hidden = true;
    candidatesGrid.replaceChildren(...shas.filter((sha) => cards.has(sha)).map((sha) => sampleCard(cards.get(sha), false, false)));
    candidateMore.hidden = true;
  }
  async function suggestHeaps() {
    const result = await latest('pattern-candidates', (signal) => api(url('/api/patterns/' + template.id + '/suggestions', {
      rating: route.rating,
    }), { signal }));
    if (!result || generation !== current) return;
    const heaps = result.heaps.filter(({ cover }) => cover);
    heapBar.hidden = true;
    pickHint.hidden = false;
    pickHint.textContent = heaps.length
      ? '每张代表一堆长得很像、组里还没有模板认领的图，大的堆排在前面 · 共 ' + heaps.length + ' 堆'
      : '';
    candidatesGrid.replaceChildren(...heaps.map((heap) => {
      const element = sampleCard(heap.cover, false, false);
      if (heap.title) element.append(node('small', 'pattern-heap-title', '文件名多为「' + heap.title + '」'));
      element.append(button('这一堆 ' + heap.size.toLocaleString() + ' 张 · 逐张看',
        () => run(() => showHeap(heap)), 'pattern-heap-link'));
      return element;
    }));
    if (!heaps.length) candidatesGrid.append(node('p', 'work-muted', '没找到成堆的相似图，可以换到「像这一组的」逐张挑'));
    candidateMore.hidden = true;
  }
  async function candidates(append) {
    if (pickMode === 'suggest') return suggestHeaps();
    const start = append ? candidateOffset : 0;
    const unclaimed = pickMode === 'unclaimed';
    const result = await latest('pattern-candidates', (signal) => api(unclaimed
      ? url('/api/patterns/' + template.id + '/unclaimed', { rating: route.rating, offset: start, limit: pageSize })
      : url('/api/patterns/candidates', { rating: route.rating, offset: start, limit: pageSize, search: search.value }),
    { signal }));
    if (!result || generation !== current) return;
    if (!append) candidatesGrid.replaceChildren();
    candidatesGrid.append(...result.items.map((item) => sampleCard(item, false, false)));
    if (!append && !result.items.length) {
      candidatesGrid.append(node('p', 'work-muted', unclaimed ? '像这一组的图都已经被组里的模板认领了' : '没找到能用的图'));
    }
    candidateOffset = start + result.items.length;
    candidateMore.hidden = unclaimed ? candidateOffset >= result.total : !result.more;
    if (unclaimed) {
      pickHint.textContent = '像这一组、但组里还没有模板认领的图，越像越靠前 · 共 ' + result.total.toLocaleString() + ' 张';
    }
  }

  if (!isParent) {
    examples.addEventListener('toggle', () => {
      if (examples.open) run(loadExamples);
    });
    syncPick();
    picker.append(node('summary', '', '从图库挑例图'), pickModes, pickHint, heapBar, searchRow, candidatesGrid, candidateMore);
    picker.addEventListener('toggle', () => { if (picker.open) run(() => candidates(false)); });
    search.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') run(() => candidates(false));
    });
    content.insertBefore(examples, matchBar);
    content.insertBefore(picker, matchBar);
    slider.addEventListener('input', () => {
      value = Number(slider.value) / 100;
      percentage.textContent = slider.value + '%';
      saveThreshold.hidden = value === template.threshold;
      cancel('pattern-version');
      scheduleVersionCheck();
      applyThreshold();
    });
  }
  if (scroller) {
    matchScrolling = new AbortController();
    const scrollOptions = { passive: true, signal: matchScrolling.signal };
    let lastScrollTop = scroller.scrollTop;
    scroller.addEventListener('scroll', () => {
      const top = scroller.scrollTop;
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
  await loadMatches();
  if (generation === current) scheduleVersionCheck();
}

export function syncPatternPrivacy() {
  if (route.view === 'patterns' && selected) run(() => render(true));
}

import { api, cancel, latest, mediaURL, thumbnail, url } from './api.js';
import { $, button, fileName, node, ocrClue, protectedItem, run, toast } from './dom.js';
import { prefs, route } from './state.js';

const host = $('review-workbench');
const queueLabels = { open: '待复核', deferred: '暂缓', completed: '已完成', compare: '模型对比' };
const modelLabels = { nsfw_blue_eye_classifier: 'Blue-Eye', wd_tagger: 'WD', nsfw_image_classifier: 'Marqo' };
const voteLabels = { safe: '安全', suggestive: '轻微', explicit: '高风险', general: '安全', sensitive: '轻微', questionable: '高风险', sfw: '安全', nsfw: '敏感' };
const comparisonOrder = ['blue-eye', 'wd-tagger', 'marqo'];
const comparisonRules = { any: '任一判敏感', majority: '过半判敏感', all: '全都判敏感' };
const pageSize = 24;
let queue = 'open';
let mode = 'single';
let index = 0;
let page;
let batch;
let comparison;
let ratingModels = [];
let checkedModels;
let voteRule = 'any';
let votePattern = '';
let category = '';
let batchOffset = 0;
let excluded = new Set();
let revealed = false;
let original = false;
let zoom = 100;
let saving = false;
let hideDuringSave = false;
let loading = false;
let generation = 0;
let options;
const undoStack = [];

const current = () => page?.items[index - page.offset];
const protectedMedia = (item) => prefs.shield && protectedItem(item);
const action = (label, fn, className = 'cap-btn') => button(label, () => run(fn), className);
const post = (path, body) => api(path, { method: 'POST', body });
const comparing = () => queue === 'compare' && !votePattern;
const batchMode = () => queue !== 'compare' && mode === 'batch';
const checkedRatings = () => ratingModels.filter(({ id }) => checkedModels.has(id));
const modelName = ({ id, name }) => id === 'wd-tagger' ? 'WD' : name;

function suggestion(item) {
  const key = item.organization?.category || item.standard?.contentType || item.model?.contentType;
  return options.categories().find((category) => category.key === key)
    || options.categories().find((category) => category.key === 'other');
}

function switchQueue(next) {
  if (saving || (queue === next && !votePattern)) return;
  queue = next;
  votePattern = '';
  category = '';
  batchOffset = 0;
  return fetchReview(0);
}

function switchMode(next) {
  if (saving || mode === next) return;
  mode = next;
  return fetchReview(index);
}

function changePicture(step) {
  if (saving || loading || !page || index + step < 0 || index + step >= page.total) return;
  return fetchReview(index + step);
}

function clearReveal() {
  revealed = false;
  original = false;
  zoom = 100;
}

async function fetchReview(target = index) {
  const ticket = ++generation;
  clearReveal();
  loading = true;
  page = null;
  batch = null;
  comparison = null;
  render();
  try {
    const data = await latest('review', async (signal) => {
      if (comparing()) {
        const { groups } = await api('/api/plugins', { signal });
        const plugins = groups.find(({ capability }) => capability === 'rating').plugins;
        const models = [
          ...comparisonOrder.flatMap((id) => plugins.filter((plugin) => plugin.id === id)),
          ...plugins.filter(({ id }) => !comparisonOrder.includes(id))
        ];
        const checked = checkedModels ?? new Set(models.map(({ id }) => id));
        const ids = models.filter(({ id }) => checked.has(id)).map(({ id }) => id);
        const result = await api(url('/api/rating-compare', { models: ids.join(','), rule: voteRule }), { signal });
        return { models, checked, result };
      }
      if (batchMode()) {
        return api(url('/api/review/batch-suggestions', {
          queue, category, offset: batchOffset, rating: route.rating, limit: pageSize
        }), { signal });
      }
      const params = votePattern
        ? { votes: checkedRatings().map(({ id }) => id).join(','), pattern: votePattern }
        : { queue, rating: route.rating };
      const request = (offset) => api(url('/api/items', { ...params, offset, limit: pageSize }), { signal });
      let result = await request(Math.floor(target / pageSize) * pageSize);
      if (target >= result.total && result.total > 0) {
        target = result.total - 1;
        if (target < result.offset) result = await request(Math.floor(target / pageSize) * pageSize);
      }
      return result;
    });
    if (!data || ticket !== generation) return;
    if (comparing()) {
      ratingModels = data.models;
      checkedModels = data.checked;
      comparison = data.result;
    } else if (batchMode()) {
      batch = data;
      category = data.selectedCategory || '';
      excluded = new Set();
    } else {
      page = data;
      index = Math.min(target, Math.max(0, data.total - 1));
    }
  } finally {
    if (ticket === generation) {
      loading = false;
      render();
    }
  }
}

function media(item) {
  const stage = node('div', 'review-stage');
  if (hideDuringSave || (protectedMedia(item) && !revealed)) {
    stage.append(action(ocrClue(item) ? '临时查看（文字里可能有隐私）' : '临时查看已遮挡图片', () => {
      revealed = true;
      render();
    }));
    return stage;
  }
  const picture = node('img');
  picture.alt = '';
  picture.style.width = zoom + '%';
  picture.style.height = zoom + '%';
  picture.src = mediaURL(original ? '/original/' + item.sha256 : '/api/items/' + item.sha256 + '/review-preview');
  picture.addEventListener('error', () => {
    picture.src = thumbnail(item.sha256);
    toast(original ? '原图打不开，先显示缩略图' : '高清图打不开，先显示缩略图');
  }, { once: true });
  stage.append(picture);
  return stage;
}

function evidence(item) {
  const panel = node('div', 'work-card review-decisions');
  const masked = hideDuringSave || (protectedMedia(item) && !revealed);
  if (votePattern) {
    panel.append(node('h3', '', masked ? '已遮挡的图片' : fileName(item) || '图片'));
    if (ocrClue(item)) panel.append(node('p', 'work-muted', '文字里可能有隐私'));
    const decisions = node('div', 'work-actions');
    decisions.append(action('S 标安全', () => decide('normal')), action('H 标私密', () => decide('nsfw')),
      action('U 撤回', undoReview));
    panel.append(decisions);
    return panel;
  }
  panel.append(node('h3', '', masked ? '已遮挡的图片' : fileName(item) || '图片'),
    node('p', 'work-muted', '模型建议 · ' + (suggestion(item)?.label || '待确认')));
  const signals = node('div', 'review-evidence');
  for (const [key, label] of Object.entries(modelLabels)) {
    const entry = item.analyses?.find((record) => record.analysisKind === key && record.status === 'succeeded');
    const vote = entry?.rating || entry?.result?.label || entry?.result?.rating;
    const score = entry?.result?.nsfwScore;
    signals.append(node('span', 'work-tag', label + ' · ' + (voteLabels[vote] || vote
      || (Number.isFinite(score) ? Math.round(score * 100) + '%' : '暂无判断'))));
  }
  panel.append(signals);
  if (!masked && item.reviewReasons?.length) {
    const reasons = node('ul', 'review-reasons-list');
    reasons.append(...item.reviewReasons.map((reason) => node('li', '', reason)));
    panel.append(reasons);
  }
  if (ocrClue(item)) panel.append(node('p', 'work-muted', '文字里可能有隐私'));
  const decisions = node('div', 'work-actions');
  decisions.append(action('A 接受建议', () => decide('accept'), 'cap-btn primary'),
    action('S 标安全', () => decide('normal')), action('H 标私密', () => decide('nsfw')),
    action('D 暂缓', () => decide('deferred')), action('U 撤回', undoReview));
  const categories = node('div', 'review-categories');
  categories.append(...options.categories().map((category, offset) =>
    action((offset + 1) + ' ' + category.label, () => decide('category', category.key))));
  panel.append(decisions, categories);
  return panel;
}

function renderSingle() {
  const item = current();
  if (!item) return;
  const workspace = node('div', 'review-layout');
  const left = node('div', 'review-image-column');
  const controls = node('div', 'work-actions');
  const prev = action('← 上一张', () => changePicture(-1));
  const next = action('下一张 →', () => changePicture(1));
  prev.disabled = index <= 0;
  next.disabled = index + 1 >= page.total;
  controls.append(prev, next);
  if (!protectedMedia(item) || revealed) {
    const zoomOut = action('缩小', () => { zoom = Math.max(100, zoom - 25); render(); });
    const zoomIn = action('放大', () => { zoom = Math.min(300, zoom + 25); render(); });
    zoomOut.disabled = zoom <= 100;
    zoomIn.disabled = zoom >= 300;
    controls.append(zoomOut, node('span', 'work-muted', zoom + '%'), zoomIn,
      action(original ? '高清预览' : '查看原图', () => { original = !original; render(); }));
  }
  left.append(media(item), controls);
  workspace.append(left, evidence(item));
  host.append(workspace);
}

function renderBatch() {
  const tabs = node('div', 'work-actions');
  for (const bucket of batch.buckets) {
    const tab = action(bucket.label + ' · ' + bucket.count, () => {
      category = bucket.category;
      batchOffset = 0;
      return fetchReview();
    });
    tab.setAttribute('aria-pressed', String(category === bucket.category));
    tabs.append(tab);
  }
  host.append(tabs);
  if (!batch.items.length) return;
  const gallery = node('div', 'review-batch-grid');
  const submit = action('', confirmBatch, 'cap-btn primary');
  const update = () => {
    const count = batch.items.length - excluded.size;
    submit.textContent = '确认本批 ' + count + ' 张';
    submit.disabled = !count || saving;
  };
  for (const item of batch.items) {
    const card = node('label', 'review-batch-tile');
    const check = node('input');
    check.type = 'checkbox';
    check.checked = !excluded.has(item.sha256);
    check.addEventListener('change', () => {
      if (check.checked) excluded.delete(item.sha256);
      else excluded.add(item.sha256);
      update();
    });
    const image = node('img');
    image.src = thumbnail(item.sha256);
    image.alt = '';
    image.loading = 'lazy';
    const masked = protectedMedia(item);
    image.classList.toggle('sensitive-thumb', masked);
    card.append(image, node('span', 'photo-row-name', masked ? '已遮挡的图片' : fileName(item)), check);
    gallery.append(card);
  }
  const actions = node('div', 'work-actions');
  actions.append(submit, action('U 撤回', undoReview));
  if (batchOffset > 0) actions.append(action('上一批', () => { batchOffset -= pageSize; return fetchReview(); }));
  if (batchOffset + batch.items.length < batch.selectedTotal) {
    actions.append(action('下一批', () => { batchOffset += pageSize; return fetchReview(); }));
  }
  host.append(actions, gallery);
  update();
}

function patternLabel(pattern, models) {
  return pattern.split(',').map((vote, index) =>
    modelName(models[index]) + (vote === '1' ? ' 敏感' : ' 安全')).join(' · ');
}

function compareTable(headings) {
  const table = node('table');
  const header = table.createTHead().insertRow();
  for (const heading of headings) {
    const cell = node('th', '', heading);
    cell.scope = 'col';
    header.append(cell);
  }
  return { table, body: table.createTBody() };
}

async function adoptRatingModels(models) {
  saving = true;
  render();
  try {
    const { ids } = await post('/api/plugins/active', { capability: 'rating', ids: models.map(({ id }) => id) });
    const names = models.filter(({ id }) => ids.includes(id)).map(modelName);
    toast('已改用：' + names.join('、'));
  } finally {
    saving = false;
    render();
  }
}

function renderComparison() {
  const models = checkedRatings();
  const panel = node('section', 'work-card');
  const controls = node('div', 'work-actions');
  for (const model of ratingModels) {
    const label = node('label', 'work-check');
    const check = node('input');
    check.type = 'checkbox';
    check.checked = checkedModels.has(model.id);
    check.disabled = check.checked && models.length <= 2;
    check.addEventListener('change', () => {
      if (check.checked) checkedModels.add(model.id);
      else checkedModels.delete(model.id);
      run(() => fetchReview(0));
    });
    label.append(check, modelName(model));
    controls.append(label);
  }
  const ruleLabel = node('label', 'work-field', '合起来怎么算');
  const select = node('select');
  for (const [key, label] of Object.entries(comparisonRules)) {
    const item = node('option', '', label);
    item.value = key;
    select.append(item);
  }
  select.value = voteRule;
  select.addEventListener('change', () => {
    voteRule = select.value;
    run(() => fetchReview(0));
  });
  ruleLabel.append(select);
  controls.append(ruleLabel);
  panel.append(controls, node('p', 'work-muted',
    `这几个模型都看过的图：${comparison.total} 张，你标过 ${comparison.labelled} 张`));

  if (comparison.labelled) {
    const results = compareTable(['', '判敏感', '误报：你标正常，它判敏感', '漏掉：你标私密，它判安全']);
    for (const [index, result] of comparison.rows.entries()) {
      const row = results.body.insertRow();
      const label = node('th', '', index === models.length ? '合起来' : modelName(models[index]));
      label.scope = 'row';
      row.append(label);
      for (const value of [result.sensitive, result.falsePositive, result.falseNegative]) {
        row.insertCell().textContent = value;
      }
    }
    panel.append(results.table);
  } else {
    panel.append(node('p', 'work-muted', '还没有你标过的图，点下面一行开始标。'));
  }

  const patterns = compareTable(['', '张数', '你标过']);
  for (const result of comparison.patterns) {
    const row = patterns.body.insertRow();
    const open = node('button', 'cap-btn', patternLabel(result.pattern, models));
    open.type = 'button';
    row.addEventListener('click', () => run(() => {
      if (saving) return;
      votePattern = result.pattern;
      return fetchReview(0);
    }));
    row.insertCell().append(open);
    row.insertCell().textContent = result.count;
    row.insertCell().textContent = result.labelled;
  }
  panel.append(node('h3', '', '各模型怎么投'), patterns.table);

  const installed = models.filter((model) => model.installed);
  const adoption = node('div', 'work-actions');
  const adopt = action('用勾选的模型做安全分级', () => adoptRatingModels(installed), 'cap-btn primary');
  adopt.disabled = installed.length === 0;
  adoption.append(adopt);
  for (const model of models) {
    if (!model.installed) adoption.append(node('span', 'work-muted', modelName(model) + ' 没装好，不会用上'));
  }
  panel.append(adoption, node('p', 'work-muted', '图库分级总是取这几个模型里最严的判断。'));
  host.append(panel);
}

function render() {
  if (route.view !== 'review') return;
  const bar = node('div', 'work-toolbar');
  const queues = node('div', 'work-actions');
  for (const [key, label] of Object.entries(queueLabels)) {
    const control = action(label, () => switchQueue(key));
    control.setAttribute('aria-pressed', String(queue === key && !votePattern));
    queues.append(control);
  }
  const modes = node('div', 'work-actions');
  for (const [key, label] of [['single', '逐张手刷'], ['batch', '按建议批量确认']]) {
    const control = action(label, () => switchMode(key));
    control.setAttribute('aria-pressed', String(mode === key));
    modes.append(control);
  }
  const total = batchMode() ? batch?.selectedTotal : page?.total;
  const done = total ? batchMode() ? Math.min(batchOffset + batch.items.length, total) : index + 1 : 0;
  const status = node('div', 'review-progress');
  const meter = node('progress');
  meter.max = total || 1;
  meter.value = done;
  meter.setAttribute('aria-label', '队列当前位置');
  status.append(meter, node('span', 'work-muted', done + ' / ' + (total || 0)));
  bar.append(queues);
  if (queue !== 'compare') bar.append(modes);
  if (votePattern) bar.append(node('span', 'work-muted', patternLabel(votePattern, checkedRatings())));
  if (!comparing()) bar.append(status);
  host.replaceChildren(bar);
  if (loading) host.append(node('p', 'work-muted', '正在加载…'));
  else if (comparing()) {
    if (comparison) renderComparison();
  } else if (current()) renderSingle();
  else if (batch?.items.length) renderBatch();
  else host.append(node('p', 'work-muted', '这个分级下没有要复核的图'));
  if (saving) for (const control of host.querySelectorAll('button, input, select')) control.disabled = true;
}

async function applyOperation(operation, next) {
  if (saving || loading) return;
  saving = true;
  const ticket = generation;
  render();
  try {
    const result = await operation();
    if (!result) return;
    undoStack.push(result);
    await options.refreshHistory();
    if (ticket === generation && route.view === 'review') await next();
  } finally {
    saving = false;
    render();
  }
}

function decide(actionKey, categoryKey) {
  const item = current();
  if (batchMode() || !item || saving || loading) return;
  hideDuringSave = prefs.shield && actionKey === 'nsfw';
  const sha256 = item.sha256;
  const target = index;
  const stayInQueue = queue === 'completed' && ['accept', 'category'].includes(actionKey);
  return applyOperation(async () => {
    if (actionKey === 'normal' || actionKey === 'nsfw') {
      const { historyIds } = await post('/api/privacy-decisions', { sha256s: [sha256], tag: actionKey });
      return { privacyUndo: [{ sha256, historyId: historyIds[sha256] }] };
    }
    if (actionKey === 'deferred') {
      const { historyId } = await post('/api/items/' + sha256 + '/decision', { action: 'deferred' });
      return { reviewUndo: [{ sha256, historyId }] };
    }
    return post('/api/review/fast-confirm', actionKey === 'accept'
      ? { sha256s: [sha256], useSuggestions: true, resolveReview: true }
      : { sha256s: [sha256], category: categoryKey, resolveReview: true });
  }, async () => {
    if (votePattern) return fetchReview(target + 1);
    await fetchReview(stayInQueue ? target + 1 : target);
    if (!stayInQueue && current()?.sha256 === sha256 && index + 1 < page.total) await fetchReview(index + 1);
  }).finally(() => { hideDuringSave = false; render(); });
}

function confirmBatch() {
  if (!batch) return;
  const sha256s = batch.items.filter((item) => !excluded.has(item.sha256)).map((item) => item.sha256);
  if (!sha256s.length) return;
  return applyOperation(() => post('/api/review/fast-confirm', { sha256s, category, resolveReview: true }), () => {
    batchOffset = 0;
    category = '';
    return fetchReview();
  });
}

export async function undoReview() {
  if (saving || loading) return;
  const last = undoStack.at(-1);
  if (!last) return toast('这次复核没有能撤回的');
  saving = true;
  const ticket = generation;
  render();
  try {
    const { organizationUndo, reviewUndo, privacyUndo } = last;
    const result = await post('/api/review/undo', { organizationUndo, reviewUndo, privacyUndo });
    undoStack.pop();
    toast(result.reverted ? '已撤回复核操作' : '这条已经被改过，没撤回');
    await options.refreshHistory();
    if (ticket === generation && route.view === 'review') await fetchReview();
  } finally { saving = false; render(); }
}

export function reviewShortcut(event) {
  if (route.view !== 'review' || comparing() || event.ctrlKey || event.metaKey || event.altKey || event.repeat) return false;
  const key = event.key.toLowerCase();
  if (key === 'u') run(undoReview);
  else if (batchMode()) return false;
  else if (key === 'arrowleft' || key === 'arrowright') run(() => changePicture(key === 'arrowleft' ? -1 : 1));
  else if (key === 's' || key === 'h') run(() => decide(key === 's' ? 'normal' : 'nsfw'));
  else if (votePattern) return false;
  else if (key === 'a' || key === 'd') run(() => decide(key === 'a' ? 'accept' : 'deferred'));
  else if (/^[1-8]$/.test(key) && options.categories()[Number(key) - 1]) {
    run(() => decide('category', options.categories()[Number(key) - 1].key));
  } else return false;
  return true;
}

export function initReview(handlers) { options = handlers; }
export function loadReview() { return fetchReview(index); }
export function leaveReview() { ++generation; cancel('review'); clearReveal(); host.replaceChildren(); }
export function syncReviewPrivacy() { clearReveal(); render(); }

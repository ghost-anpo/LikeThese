import { api, cancel, latest, thumbnail, url } from './api.js';
import { $, button, fileName, node, protectedItem, run, toast } from './dom.js';
import { navigate, prefs, route } from './state.js';

import { loadTrash } from './trash.js';

const root = $('tools-workbench');
const titles = { insights: '概览与去重', tasks: '任务', output: '输出', archive: '归档', trash: '回收站' };
const classifications = { all: '全部内容', categorized: '已分类', uncategorized: '未分类' };
const scopes = { active: '仅在库', all: '在库与归档', archived: '仅归档' };
const retryKeys = new Set(['retry', 'ram-tagger', 'wd-tagger', 'joycaption', 'text-scan', 'text-semantics',
  'nudenet-scan', 'marqo-nsfw', 'blue-eye-nsfw', 'freepik-nsfw', 'photo-safety']);
let config;
let options;
let chosen = [];
let jobTimer;
let preflightTimer;

const post = (path, body) => api(path, { method: 'POST', body });
const action = (label, fn, className = 'cap-btn') => button(label, () => run(fn), className);
const get = (path, params, signal) => api(url(path, params), { signal });
const active = (holder) => root.contains(holder) && route.view in titles;
const note = (text) => node('p', 'work-muted', text);
const scoped = (extra = {}) => ({ rating: route.rating, ...extra });

function field(label, control) {
  const element = node('label', 'work-field');
  element.append(node('span', '', label), control);
  return element;
}

function select(entries, initial) {
  const control = node('select');
  for (const [value, label] of Object.entries(entries)) control.add(new Option(label, value));
  if (initial != null) control.value = initial;
  return control;
}

function input(type, placeholder = '') {
  const control = node('input');
  control.type = type;
  control.placeholder = placeholder;
  return control;
}

function check(label) {
  const element = node('label', 'work-check');
  const control = input('checkbox');
  element.append(control, node('span', '', label));
  return [element, control];
}

function box(title) {
  const element = node('section', 'work-card');
  element.append(node('h3', '', title));
  return element;
}

function line(...children) {
  const row = node('div', 'work-actions');
  row.append(...children);
  return row;
}

function cover(item) {
  const img = node('img', 'tool-thumb');
  img.src = thumbnail(item.sha256);
  img.alt = '';
  img.loading = 'lazy';
  img.classList.toggle('sensitive-thumb', protectedItem(item));
  return img;
}

const safeName = (item) => prefs.shield && protectedItem(item) ? '已遮挡的图片' : fileName(item) || '图片';
const albums = () => ({ '': '全部相册', ...Object.fromEntries((config.albums || []).map((album) => [
  album.path || album.name, album.name || album.path
])) });

export function stageToolItems(view, ids) {
  chosen = [...new Set(ids)];
  navigate({ view }, { clean: true });
}

async function insights() {
  const summary = box('各模型结果');
  const duplicates = box('并排比对');
  root.append(summary, duplicates);
  const stats = latest('insights', (signal) => get('/api/insights', scoped(), signal));

  const mode = select({ phash: '几乎一模一样', semantic: '内容相似' });
  const threshold = input('number');
  threshold.value = '0';
  threshold.min = '0';
  threshold.max = '16';
  const thresholdField = field('允许的差别', threshold);
  const results = node('div', 'tool-groups');
  let offset = 0;
  const limit = 12;
  async function search() {
    const semantic = mode.value === 'semantic';
    const value = Number(threshold.value);
    if (!threshold.checkValidity() || !threshold.value) return toast('请输入一个有效的数字');
    results.replaceChildren(note('正在比对…'));
    const data = await latest('duplicates', (signal) => get('/api/duplicates', scoped({
      mode: mode.value, offset, limit, ...(semantic ? { minSimilarity: value } : { maxDistance: value })
    }), signal));
    if (!data || !active(results)) return;
    const groups = (data.groups || []).map((group) => {
      const element = node('article', 'tool-duplicate-group');
      const picked = new Set();
      const heading = node('div', 'work-toolbar');
      const items = group.items || [];
      heading.append(node('strong', '', group.count + ' 项 · ' + (semantic
        ? '相似度 ' + Math.round(group.maxSimilarity * 100) + '%' : '最大差异 ' + group.maxDistance)),
      action('并排对比', () => {
        const base = items.find((item) => item.isRecommended) || items[0];
        if (base) options.compare([base, ...items.filter((item) => item !== base)]);
      }),
      action('输出所选', () => picked.size ? stageToolItems('output', picked) : toast('请先勾选图片')),
      action('归档所选', () => picked.size ? stageToolItems('archive', picked) : toast('请先勾选图片')));
      const strip = node('div', 'tool-duplicate-strip');
      for (const item of items) {
        const tile = node('div', 'tool-duplicate-tile');
        const preview = action('', () => options.openViewer(item, items), 'tool-preview');
        preview.setAttribute('aria-label', safeName(item));
        preview.append(cover(item));
        const [label, control] = check((item.isRecommended ? '建议保留 · ' : '') + safeName(item));
        control.addEventListener('change', () => control.checked ? picked.add(item.sha256) : picked.delete(item.sha256));
        tile.append(preview, label);
        strip.append(tile);
      }
      element.append(heading, strip);
      return element;
    });
    results.replaceChildren(note('共 ' + data.totalGroups + ' 组 · ' + data.totalItems + ' 项'), ...groups);
    if (!groups.length) results.append(note('这个设置下没找到重复'));
    const previous = action('上一批', () => { offset -= limit; return search(); });
    const next = action('下一批', () => { offset += limit; return search(); });
    previous.disabled = offset === 0;
    next.disabled = offset + groups.length >= data.totalGroups;
    results.append(line(previous, next));
  }
  mode.addEventListener('change', () => {
    const semantic = mode.value === 'semantic';
    thresholdField.firstChild.textContent = semantic ? '最低相似度' : '允许的差别';
    Object.assign(threshold, semantic ? { min: '0.5', max: '1', step: '0.01', value: '0.94' }
      : { min: '0', max: '16', step: '1', value: '0' });
    offset = 0;
    run(search);
  });
  duplicates.append(line(field('比对方式', mode), thresholdField,
    action('查找重复', () => { offset = 0; return search(); })), results);
  run(search);

  const data = await stats;
  if (!data || !active(summary)) return;
  const counts = node('div', 'tool-metrics');
  const models = data.multimodel || {};
  const measures = [
    ['全部内容', data.totalAssets], ['已分析', data.analyzedAssets], ['已分类', data.categorizedAssets],
    ['Blue-Eye 覆盖', models.blueEyeSafety?.covered], ['Freepik 覆盖', models.secondarySafety?.covered],
    ['Blue-Eye 敏感、Marqo 常规', models.blueEyeSafety?.marqoSfwBlueEyeNsfw],
    ['Marqo 敏感、Blue-Eye 安全', models.blueEyeSafety?.marqoOnlyBlueEyeSafe],
    ['WD 高敏候选', models.sensitiveAudit?.sfwButWdExplicit]
  ];
  for (const [label, value] of measures) {
    const metric = node('div', 'tool-metric');
    metric.append(node('strong', '', (value ?? 0).toLocaleString()), note(label));
    counts.append(metric);
  }
  summary.append(counts);
}

const jobStates = {
  idle: '空闲', running: '运行中', queued: '排队中', succeeded: '已完成',
  failed: '失败', stopped: '已停止', interrupted: '已中断', skipped: '已跳过',
  cancelling: '停止中', partial: '部分完成'
};
const jobTime = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'medium', hour12: false });
const formatJobTime = (value) => Number.isFinite(Date.parse(value)) ? jobTime.format(Date.parse(value)) : '';

function duration(seconds) {
  if (seconds == null || !Number.isFinite(seconds)) return '—';
  if (seconds < 60) return seconds.toFixed(1) + ' 秒';
  const minutes = Math.floor(seconds / 60);
  const remainder = Math.floor(seconds % 60);
  return minutes < 60 ? minutes + ' 分 ' + remainder + ' 秒' :
    Math.floor(minutes / 60) + ' 时 ' + (minutes % 60) + ' 分';
}

const reuseResultLabels = {
  specialized_analysis: '图片分析', asset_embeddings: '搜索数据', asset_color_spectrum: '色谱',
  ai_input_provenance: '色谱使用的图片来源', perceptual_hashes: '查重数据', asset_colors: '常规色彩'
};
const stepLabels = {
  scan: '查找照片和视频', thumb_prewarm: '生成缩略图', color_index: '提取色彩',
  metadata_scanner: '读取拍摄信息', perceptual_hash: '准备查重',
  semantic_index: '准备图片搜索', 'zero-shot-triage': '自动初分'
};
const stageLabels = { load: '加载模型', process: '处理内容', cleanup: '清理资源' };
const ocrStates = {
  no_applicable_content: '这个文件夹里没有可处理的图片',
  missing_ocr: '请先运行图片文字识别',
  fully_indexed: '已识别的图片文字都可以搜索'
};
const countSummary = (counts) => ['checked', 'written', 'skipped', 'failed']
  .map((key, index) => ['已检查', '已写入', '跳过', '失败'][index] + ' ' + (counts?.[key] ?? '未知')).join(' · ');
const itemErrors = {
  DecompressionBombError: '图片尺寸超过解码上限', missing_file: '找不到源文件',
  scope_changed: '运行时发现其他文件夹也有这份内容，已跳过',
  shared_sha_outside_scope: '其他文件夹也有这份内容，已跳过',
  metadata_read_failed: '无法读取拍摄信息', fingerprint_read_failed: '无法生成查重数据',
  embedding_input_failed: '无法读取用于搜索的图片', sidecar_unavailable: '已识别的文字暂时不可用'
};
const pipelineDetails = (steps) => (steps || []).map((item) => note([
  stepLabels[item.name] || item.name,
  jobStates[item.state] || ({ done: '已完成', start: '进行中' })[item.state] || item.state,
  countSummary(item),
  item.modelLoadSeconds != null ? '加载模型 ' + duration(item.modelLoadSeconds) : '',
].filter(Boolean).join(' · ')));
const sampleLines = (samples) => (samples || []).map((sample) => note([
  sample.relativePath && !prefs.shield ? sample.relativePath : '路径已遮挡',
  sample.id, sample.mediaKind, itemErrors[sample.errorCode] || sample.errorCode,
].filter(Boolean).join(' · ')));

function badge(state) {
  const element = node('span', 'job-state', jobStates[state] || state);
  element.dataset.state = state;
  return element;
}

function readableJobLine(line) {
  const prefix = '@@image-library-timing@@';
  let event;
  try { event = JSON.parse(line.startsWith(prefix) ? line.slice(prefix.length) : line); }
  catch { return line; }
  if (!event || typeof event !== 'object') return line;
  const state = jobStates[event.status] || event.status;
  const elapsed = event.seconds == null ? '' : ' · ' + duration(event.seconds);
  if (event.type === 'item') return [event.index && event.total ? event.index + ' / ' + event.total : '处理项',
    state, itemErrors[event.errorCode] || event.errorCode].filter(Boolean).join(' · ') + elapsed;
  if (event.type === 'stage') {
    const stage = { load: '加载模型', process: '处理图片', cleanup: '清理资源' }[event.stage] || event.stage || '阶段';
    return stage + (event.state === 'start' ? '开始' : '结束') + elapsed;
  }
  if (event.type === 'run') return '任务结束 · ' + (state || '完成') + ' · ' + duration(event.totalSeconds);
  if (event.current != null && event.total != null) return event.current + ' / ' + event.total +
    (state ? ' · ' + state : '') + elapsed;
  return line;
}

function taskSection(title) {
  const section = node('section', 'task-section');
  const heading = node('header', 'task-heading');
  heading.append(node('h3', '', title));
  section.append(heading);
  return [section, heading];
}

function tasks() {
  const console = node('div', 'task-console');
  const left = node('div', 'task-column');
  const right = node('div', 'task-column');
  const [launch] = taskSection('新任务');
  const [queue, queueHeading] = taskSection('排队中');
  const [retry] = taskSection('重跑失败的');
  const [monitor, monitorHeading] = taskSection('正在运行');
  const [history, historyHeading] = taskSection('历史任务');
  left.append(launch, queue, retry);
  right.append(monitor, history);
  console.append(left, right);
  root.append(console);
  const allowed = config.tasks || [];
  const specs = new Map(allowed.map((item) => [item.name, item]));
  const taskLabel = (job) => specs.get(job.name)?.label || job.label || job.name;
  const task = node('select');
  task.setAttribute('aria-label', '任务');
  const [advancedLabel, advanced] = check('显示备用与旧任务');
  const album = select(albums());
  const classification = select(classifications, 'all');
  let clsTouched = false;
  classification.addEventListener('change', () => { clsTouched = true; });
  const range = select(scopes, 'active');
  const orientation = select({ auto: '自动逐框择优', four_way: '四个方向都识别' });
  const selection = select({ all: '全部符合范围', suspect: '只处理没把握的图' });
  const inputQuality = select({ auto: '自动（先用高清缓存）', original: '用原图（更准，更慢）' });
  const currentSpec = () => specs.get(task.value);
  const manifests = node('textarea');
  manifests.rows = 2;
  manifests.placeholder = '留空会自动查找，也可以每行填一个 JSON 清单路径';
  const isOcr = () => ['text-scan', 'text-scan-random'].includes(task.value);
  const limit = input('number', '全部符合条件的');
  Object.assign(limit, { min: 0, step: 1, value: 0 });
  const params = () => {
    const spec = currentSpec();
    return {
      ...(spec?.hasLimit && { limit: limit.value || '0' }),
      ...(spec?.filters?.album && { album: album.value }),
      ...(spec?.filters?.manifests && { manifestPaths: manifests.value }),
      ...(spec?.filters?.scope && { scope: range.value }),
      ...(spec?.filters?.classification && { classification: classification.value }),
      ...(task.value === 'wd-tagger' && { modelKey: config.specializedModels?.[0]?.key }),
      ...(task.value === 'clipstral-index' && { mediaMode: 'all' }),
      ...(task.value === 'preview' && { previewTotal: true }),
      ...(isOcr() && { orientationMode: orientation.value, ocrSelection: selection.value,
        inputQuality: inputQuality.value })
    };
  };

  let checked;
  let running = false;
  let pending = false;
  const status = node('div', 'task-preflight');
  status.id = 'task-preflight-status';
  status.setAttribute('role', 'status');
  limit.setAttribute('aria-describedby', status.id);
  const limitError = () => {
    const spec = currentSpec();
    if (!spec?.hasLimit) return '';
    if (spec.allowFull === false && Number(limit.value) <= 0) return '这个工具要填处理数量';
    return limit.validity.badInput || !/^\d*$/.test(limit.value) ? '处理数量要填 0 或正整数' : '';
  };
  const submit = async (enqueue) => {
    if (!checked?.supported || checked.blocking || limitError() || (!enqueue && running) || pending) return;
    pending = true;
    sync();
    try {
      const result = await post('/api/jobs', { name: task.value, parameters: params(), enqueue });
      toast(result.status === 'queued' ? '已加入待跑队列' : '任务已启动');
      await poll();
    } finally { pending = false; sync(); }
  };
  const launchBtn = action('立即开始', () => submit(false), 'cap-btn primary');
  const enqueueBtn = action('加入队列', () => submit(true));
  const sync = () => {
    enqueueBtn.disabled = !checked?.supported || checked.blocking || Boolean(limitError()) || pending;
    launchBtn.disabled = enqueueBtn.disabled || running;
  };
  const explanation = note('');
  const workDirectory = note('');
  const inputs = note('');
  const outputs = note('');
  const metrics = node('dl', 'task-plan-metrics');
  const metric = (label) => {
    const group = node('div');
    const value = node('dd');
    group.append(node('dt', '', label), value);
    metrics.append(group);
    return value;
  };
  const speed = metric('平均速度');
  const workload = metric('待处理');
  const estimate = metric('预计耗时');
  const hardware = metric('GPU');
  const number = new Intl.NumberFormat('zh-CN');

  function renderPlan(result) {
    const spec = currentSpec();
    explanation.textContent = spec?.note || '';
    workDirectory.textContent = result ? '文件夹 · ' + (result.workDirectory ?? '未知') : '';
    inputs.textContent = result?.inputs?.length ? '输入 · ' + result.inputs.join(' · ') : '';
    outputs.textContent = result?.outputs?.length ? '产出 · ' + result.outputs.join(' · ') : '';
    for (const line of [workDirectory, inputs, outputs]) line.hidden = !line.textContent;
    const timing = result?.timing || spec?.timing;
    const perSecond = timing?.itemsPerSecond || (timing?.averageSeconds > 0 ? 1 / timing.averageSeconds : null);
    speed.textContent = !spec?.hasLimit ? '—' : !perSecond ? '还没有数据' :
      perSecond > 1 ? perSecond.toFixed(1) + ' 张/秒' : (1 / perSecond).toFixed(2) + ' 秒/张';
    workload.previousElementSibling.textContent = ({
      'hq-cache-build': '待生成缓存',
      'clipstral-index': '待加入搜索',
    })[spec?.name] || '待处理';
    workload.textContent = result?.pendingCount != null ? number.format(result.pendingCount) + ' ' + (result.countUnit || '项') :
      !spec?.hasLimit ? '—' : result ? (['scan', 'ingest'].includes(spec.name) ? '运行时才知道' : '暂不可用') : '—';
    if (ocrStates[result?.ocrState]) workload.textContent += ' · ' + ocrStates[result.ocrState];
    if (result?.plannedCount != null && result.plannedCount < result.pendingCount) {
      workload.textContent += ' · 本次 ' + number.format(result.plannedCount);
    }
    estimate.textContent = !spec?.hasLimit ? '—' : result?.estimatedSeconds != null ?
      duration(result.estimatedSeconds) : result ? '还估不出来' : '—';
    const gpu = result?.gpu;
    hardware.textContent = gpu?.totalMiB != null ?
      [gpu.name, '空闲 ' + (gpu.freeMiB / 1024).toFixed(1) + ' / ' + (gpu.totalMiB / 1024).toFixed(1) + ' GiB'].filter(Boolean).join(' · ') :
      (gpu?.detail || '—');
  }

  function renderPreflight(result) {
    status.replaceChildren(note(result.blocking ? '有问题，暂时不能开始' : result.supported ? '可以开始' : '暂时检查不了'));
    if (result.scopeSkippedCount != null) status.append(note('跳过 ' + number.format(result.scopeSkippedCount) + ' 张'));
    if (result.existingCompatibleCount != null) {
      status.append(note('已有结果 ' + number.format(result.existingCompatibleCount) + ' 张'));
      if (!result.pendingCount) status.append(note(result.scopeSkippedCount
        ? '剩下没处理的图也在别的文件夹里，要在上一级文件夹处理。'
        : result.existingCompatibleCount ? '别的图库里的现成结果都能直接用。' : '别的图库里没有能直接用的结果。'));
    }
    if (task.value === 'ingest') status.append(note('会扫描这个文件夹和里面所有子文件夹，数量只限制扫描后要补处理的图。'));
    if (result.checks?.length) {
      const report = node('details', 'task-preflight-details');
      report.append(node('summary', '', '检查详情'),
        ...result.checks.map((entry) => note([entry.label, entry.detail, entry.fix].filter(Boolean).join(' · '))));
      report.open = result.blocking;
      status.append(report);
    }
  }
  async function preflight(refresh = false) {
    clearTimeout(preflightTimer);
    if (!active(status) || !task.value || limitError()) return;
    status.replaceChildren(note('正在检查…'));
    checked = null;
    sync();
    try {
      const result = await latest('tool-preflight', (signal) => get('/api/preflight',
        { task: task.value, ...params(), plan: 1, refresh: refresh ? 1 : '' }, signal));
      if (!result || !active(status)) return;
      checked = result;
      renderPlan(result);
      renderPreflight(result);
      sync();
    } catch (error) {
      if (active(status)) status.replaceChildren(note('检查没完成 · ' + error.message));
    }
  }
  function invalidate() {
    clearTimeout(preflightTimer);
    cancel('tool-preflight');
    checked = null;
    const error = limitError();
    limit.setAttribute('aria-invalid', String(Boolean(error)));
    status.replaceChildren(note(error || '正在检查…'));
    renderPlan();
    sync();
    if (!error) preflightTimer = setTimeout(preflight, 250);
  }

  const scopeFields = { album: field('相册', album), classification: field('分类', classification), scope: field('范围', range) };
  const ocrFields = [field('OCR 方向', orientation), field('OCR 筛选', selection), field('输入画质', inputQuality)];
  const manifestField = field('相册 JSON 清单', manifests);
  const countField = field('数量（0 表示这个文件夹里全部符合条件的）', limit);
  const classifyTasks = new Set(['classify-next', 'classify-random', 'classify-heic', 'smart-preclassify']);
  let priorTask;
  function syncTask() {
    const spec = currentSpec();
    if (priorTask !== spec && spec?.hasLimit) {
      limit.value = 0;
    }
    priorTask = spec;
    if (!clsTouched && spec?.filters?.classification) {
      classification.value = spec.defaultClassification || (classifyTasks.has(task.value) ? 'uncategorized' : 'all');
    }
    for (const field of ocrFields) field.hidden = !isOcr();
    for (const [key, field] of Object.entries(scopeFields)) field.hidden = !spec?.filters?.[key];
    countField.firstElementChild.textContent = spec?.allowFull === false ? '数量' : '数量（0 表示这个文件夹里全部符合条件的）';
    countField.hidden = !spec?.hasLimit;
    manifestField.hidden = !spec?.filters?.manifests;
    invalidate();
  }
  function fillTaskOptions(selected) {
    const groups = new Map();
    for (const spec of allowed) {
      if (spec.advanced && !advanced.checked) continue;
      let group = groups.get(spec.group);
      if (!group) {
        group = node('optgroup');
        group.label = spec.group;
        groups.set(spec.group, group);
      }
      group.append(new Option(spec.label, spec.name));
    }
    task.replaceChildren(...groups.values());
    if ([...task.options].some((option) => option.value === selected)) task.value = selected;
    syncTask();
  }
  task.addEventListener('change', syncTask);
  advanced.addEventListener('change', () => fillTaskOptions(task.value));
  for (const control of [album, classification, range, limit, orientation, selection, inputQuality, manifests]) {
    control.addEventListener('input', invalidate);
  }
  const selector = node('div', 'task-selector');
  selector.append(field('任务', task), advancedLabel);
  const plan = node('div', 'task-plan');
  plan.append(workDirectory, inputs, outputs, metrics);
  const fields = node('div', 'task-fields');
  fields.append(...Object.values(scopeFields), countField, ...ocrFields, manifestField);
  const refresh = action('重新检查', () => {
    if (currentSpec()?.hasLimit) limit.value = 0;
    invalidate();
    return preflight(true);
  }, 'cap-btn task-refresh');
  launch.append(selector, explanation, fields, line(launchBtn, enqueueBtn, refresh), status);
  fillTaskOptions(route.task);

  const queueList = node('ol', 'task-queue');
  const queueEmpty = note('没有排队的任务');
  const clearQueue = action('清空', async () => {
    if (confirm('清空所有排队的任务？')) await removeQueued();
  });
  clearQueue.disabled = true;
  queueHeading.append(clearQueue);
  queue.append(queueEmpty, queueList);
  async function removeQueued(id) {
    await api('/api/jobs/queue' + (id ? '/' + id : ''), { method: 'DELETE' });
    await poll();
  }

  const stop = action('停止任务', async () => {
    await post('/api/jobs/current/cancel', {});
    await poll();
  });
  stop.disabled = true;
  const currentState = badge('idle');
  const elapsed = node('span', 'work-muted');
  const progress = node('progress');
  progress.setAttribute('aria-label', '当前任务进度');
  progress.hidden = true;
  monitorHeading.append(currentState, progress, elapsed, stop);
  const runInfo = node('div', 'task-log-heading');
  const runningName = node('strong');
  const count = node('span', 'work-muted');
  const [rawLabel, rawLog] = check('原始日志');
  const detailsDialog = node('dialog', 'task-step-dialog');
  const stepsDetails = node('div');
  detailsDialog.append(node('h3', '', '进度详情'), stepsDetails,
    action('关闭', () => detailsDialog.close()));
  const openSteps = action('阶段明细', () => detailsDialog.showModal());
  const log = node('pre', 'job-log task-log');
  log.setAttribute('aria-label', '实时日志');
  log.tabIndex = 0;
  runInfo.append(runningName, count, openSteps, rawLabel);
  monitor.append(plan, runInfo, log, detailsDialog);
  const historyCount = node('span', 'work-muted');
  const historyList = node('div', 'task-history');
  historyHeading.append(historyCount);
  history.append(historyList);
  let logLines = [];
  let renderedQueue;
  let renderedHistory;
  function renderLog() {
    const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 24;
    const visible = rawLog.checked ? logLines : logLines.flatMap((line) => {
      if (line.startsWith('@@image-library-timing@@')) {
        const event = readableJobLine(line);
        return event === line || event.length > 300 ? [] : [event];
      }
      return prefs.shield && /[\/\\]/.test(line) && !/^\d+\s*\/\s*\d+; saved \d+$/.test(line) ? [] : [line];
    });
    const value = visible.join('\n') || '还没有日志';
    if (log.textContent !== value) log.textContent = value;
    if (atBottom) log.scrollTop = log.scrollHeight;
  }
  rawLog.addEventListener('change', () => {
    if (!rawLog.checked) logLines = [];
    renderLog();
    run(poll);
  });

  function renderQueue(items) {
    const signature = items.map((item) => item.id).join();
    if (signature === renderedQueue) return;
    renderedQueue = signature;
    queueEmpty.hidden = Boolean(items.length);
    clearQueue.disabled = !items.length;
    queueList.replaceChildren(...items.map((item, index) => {
      const row = node('li');
      const remove = action('移除', () => removeQueued(item.id));
      remove.setAttribute('aria-label', '移除 ' + taskLabel(item));
      row.append(node('span', 'task-ordinal', String(index + 1)),
        node('span', '', [taskLabel(item), item.target?.label].filter(Boolean).join(' · ')),
        node('span', 'work-muted', item.limit > 0 ? item.limit + ' 项' : specs.get(item.name)?.hasLimit ? '全部' : ''), remove);
      return row;
    }));
  }

  function renderHistory(items) {
    const signature = items.map((item) => item.id + item.status).join();
    if (signature === renderedHistory) return;
    renderedHistory = signature;
    const expanded = new Set([...historyList.querySelectorAll('details[open]')].map((item) => item.dataset.id));
    historyCount.textContent = items.length ? items.length + ' 条' : '';
    historyList.replaceChildren(...(items.length ? items.map((item) => {
      const entry = node('details', 'task-history-entry');
      entry.dataset.id = item.id;
      entry.open = expanded.has(item.id);
      const header = node('summary');
      header.append(node('strong', '', taskLabel(item)), badge(item.partial ? 'partial' : item.status),
        node('span', 'work-muted', formatJobTime(item.startedAt) || '—'),
        node('span', 'work-muted', duration(item.totalSeconds)), node('span', 'task-history-result', item.summary));
      const detail = node('div', 'task-history-detail');
      const finished = formatJobTime(item.finishedAt);
      detail.append(note(finished ? '结束于 ' + finished : '结束时间未知'),
        node('pre', 'job-log', (item.eventSummary || [item.summary]).filter(Boolean).join('\n')));
      detail.append(note(countSummary({ checked: item.checkedCount,
        written: item.countsKnown ? item.successCount : null, skipped: item.countsKnown ? item.skippedCount : null,
        failed: item.countsKnown ? item.failureCount : null })));
      if (item.target?.directory || item.legacyDirectory) {
        detail.append(note('原文件夹 · ' + (item.target?.directory || item.legacyDirectory)));
      }
      if (item.failureStage || item.error) detail.append(note([stepLabels[item.failureStage] ||
        stageLabels[item.failureStage] || item.failureStage, item.error].filter(Boolean).join(' · ')));
      if (item.writtenByType) detail.append(note(Object.entries(item.writtenByType)
        .map(([name, value]) => (reuseResultLabels[name] || name) + ' ' + value).join(' · ')));
      if (item.steps?.length) {
        const stages = node('details');
        stages.append(node('summary', '', '处理步骤'), ...pipelineDetails(item.steps));
        detail.append(stages);
      }
      detail.append(...sampleLines(item.samples));
      if (item.rawLogAvailable) {
        const rawLog = node('pre', 'job-log');
        rawLog.id = 'history-log-' + item.id;
        rawLog.hidden = true;
        let loaded = false;
        const toggleLog = action('查看原始日志', async () => {
          if (!loaded) {
            toggleLog.disabled = true;
            try {
              const raw = await get('/api/jobs/history/' + item.id + '/log', { legacySourceId: item.legacySourceId });
              rawLog.textContent = raw.log || '无日志';
              loaded = true;
            } finally {
              toggleLog.disabled = false;
            }
          }
          rawLog.hidden = !rawLog.hidden;
          toggleLog.textContent = rawLog.hidden ? '查看原始日志' : '收起原始日志';
          toggleLog.setAttribute('aria-expanded', String(!rawLog.hidden));
        });
        toggleLog.setAttribute('aria-controls', rawLog.id);
        toggleLog.setAttribute('aria-expanded', 'false');
        detail.append(toggleLog, rawLog);
      }
      const rerun = async (kind, message) => {
        if (!confirm(message + '「' + taskLabel(item) + '」？')) return;
        const result = await post('/api/jobs/history/' + item.id + '/' + kind, {});
        toast(result.status === 'queued' ? '已加入待跑队列' : '任务已启动');
        await poll();
      };
      if (item.canResumePending) detail.append(action('接着处理剩下的', () => rerun('resume', '继续运行')));
      if (item.canReplay) detail.append(action('按相同参数再跑一次', () => rerun('replay', '重新运行')));
      entry.append(header, detail);
      return entry;
    }) : [note('还没有历史任务')]));
  }

  let pollVersion = 0;
  let lastJob;
  async function poll() {
    clearTimeout(jobTimer);
    const version = ++pollVersion;
    try {
      const data = await latest('tool-job', (signal) => get('/api/jobs', { raw: rawLog.checked ? 1 : '' }, signal));
      if (!data || !active(console)) return;
      const current = data.current || {};
      const localRunning = current.status === 'running';
      running = localRunning || Boolean(data.occupiedBy);
      const finished = lastJob && current.id && !localRunning &&
        (lastJob.id !== current.id || lastJob.status === 'running');
      lastJob = current;
      const state = current.stopRequested && localRunning ? 'cancelling' : current.partial ? 'partial' : current.status || 'idle';
      monitor.dataset.state = state;
      currentState.textContent = jobStates[state] || state;
      currentState.dataset.state = state;
      stop.disabled = !localRunning || current.stopRequested;
      plan.hidden = localRunning;
      const position = current.progress || {};
      progress.hidden = !localRunning;
      progress.max = position.total || 1;
      if (position.total) progress.value = position.current || 0;
      else progress.removeAttribute('value');
      const liveSec = current.totalSeconds != null ? current.totalSeconds :
        (current.startedAt ? Math.max(0, (Date.now() - Date.parse(current.startedAt)) / 1000) : null);
      const step = current.pipelineStep;
      const counter = position.total != null ? (position.current || 0) + ' / ' + position.total :
        position.current != null ? '已检查 ' + position.current : '';
      const phase = current.stage?.state === 'running' ? (stageLabels[current.stage.name] || current.stage.name) : '';
      const etaSeconds = step ? current.overallEtaSeconds :
        !phase && current.timing?.sampleCount >= 32 ? current.timing?.etaSeconds : null;
      const eta = etaSeconds > 0 ? '预计还需 ' + duration(etaSeconds) : '';
      count.textContent = localRunning ? [step ? '第 ' + step.index + ' / ' + step.total + ' 步' : '',
        stepLabels[step?.name], phase || counter, eta].filter(Boolean).join(' · ') :
        current.outcome ? countSummary(current.outcome) : '';
      elapsed.textContent = liveSec != null ? duration(liveSec) : '';
      runningName.textContent = data.occupiedBy ? '运行中 · ' + [data.occupiedBy.target?.label, taskLabel(data.occupiedBy)].filter(Boolean).join(' · ') :
        data.nodeError || taskLabel(current) || '没有正在运行的任务';
      openSteps.hidden = !current.steps?.length && !current.stage && !current.samples?.length && !current.outcome;
      stepsDetails.replaceChildren(...pipelineDetails(current.steps), ...sampleLines(current.samples));
      logLines = current.log || [];
      renderLog();
      renderQueue(data.queue || []);
      renderHistory(data.history || []);
      sync();
      syncRetry();
      if (finished) await preflight();
    } catch (error) {
      if (active(console)) runningName.textContent = error.message;
    } finally {
      if (active(console) && version === pollVersion) jobTimer = setTimeout(poll, running ? 1300 : 3000);
    }
  }

  const retryTask = select(Object.fromEntries(allowed.filter((task) => retryKeys.has(task.name)).map((task) => [task.name, task.label])));
  const retryAlbum = select(albums());
  const retryClass = select(classifications);
  const retryParams = () => ({ album: retryAlbum.value, classification: retryClass.value, scope: 'active' });
  const details = node('div', 'tool-lines');
  const [riskLabel, includeRisk] = check('其中有不建议重跑的');
  let preview;
  const retryBtn = action('按预览重跑', async () => {
    if (!preview || running || pending) return;
    if (!confirm('按刚才的预览重跑失败的图？')) return;
    pending = true;
    syncRetry();
    try {
      await post('/api/jobs/retry', { task: retryTask.value, parameters: retryParams(), fingerprint: preview.fingerprint, includeRisky: includeRisk.checked });
      preview = null;
      await poll();
    } finally { pending = false; syncRetry(); }
  }, 'cap-btn primary');
  function syncRetry() {
    retryBtn.disabled = !preview?.total || preview.executable === false || preview.truncated || pending || running ||
      (!preview.retryable && !includeRisk.checked);
  }
  function invalidateRetry() {
    cancel('retry-preview');
    preview = null;
    includeRisk.checked = false;
    riskLabel.hidden = true;
    details.replaceChildren();
    syncRetry();
  }
  const retryPreview = action('预览失败的图', async () => {
    invalidateRetry();
    const data = await latest('retry-preview', (signal) => api('/api/jobs/retry/preview', {
      method: 'POST', body: { task: retryTask.value, parameters: retryParams() }, signal
    }));
    if (!data || !active(details)) return;
    preview = data;
    riskLabel.hidden = !data.notRecommended;
    details.replaceChildren(note('可以重跑 ' + data.retryable + ' 项 · 不建议 ' + data.notRecommended + ' 项'),
      ...(data.byKind || []).filter((item) => item.retryable || item.notRecommended)
        .map((item) => note(item.label + ' · ' + item.retryable + ' 项')),
      ...[data.executionNote, ...(data.notes || [])].filter(Boolean).map(note));
    syncRetry();
  });
  for (const control of [retryTask, retryAlbum, retryClass]) control.addEventListener('input', invalidateRetry);
  includeRisk.addEventListener('input', syncRetry);
  const retryFields = node('div', 'task-fields');
  retryFields.append(field('失败类型', retryTask), field('相册', retryAlbum), field('分类', retryClass));
  retry.append(retryFields, line(retryPreview, retryBtn), riskLabel, details);
  invalidateRetry();
  poll();
}

function output() {
  const card = box('预览导出');
  const target = input('text', '导出到（不能是图库里的文件夹）');
  const category = select({ '': '全部分类', ...Object.fromEntries(options.categories().map(({ key, label }) => [key, label])) });
  const classification = select(classifications, 'categorized');
  const scope = select(scopes, 'all');
  const band = select({ '': '不限', sfw: '常规', safe: '严格安全', nsfw: '敏感', nsfw_high: '明确敏感及以上', explicit: '高置信敏感' });
  const [grayLabel, gray] = check('去掉拿不准的疑似误报');
  const [wdLabel, wd] = check('补入 WD 漏判的敏感插画');
  const ids = [...chosen];
  const pattern = route.pattern;
  const mode = select({
    ...(pattern ? { pattern: '模板 · ' + route.title } : {}),
    ...(ids.length ? { manual: '所选 ' + ids.length + ' 项' } : {}),
    album: '按筛选规则',
  });
  const result = node('div', 'tool-lines');
  let plan;
  let executing = false;
  const execute = action('开始导出', async () => {
    const pending = plan;
    if (!pending?.readyCount || executing || !confirm('复制 ' + pending.readyCount + ' 项到 ' + (pending.targetDisplay || pending.target) + '？')) return;
    executing = true;
    execute.disabled = true;
    try {
      const { planId, excludeGrayFalsePositives, includeWdMissedNsfw } = pending;
      const done = await post('/api/output/execute', { planId, excludeGrayFalsePositives, includeWdMissedNsfw });
      plan = null;
      result.replaceChildren(note('已复制 ' + done.copied + ' · 跳过 ' + done.skipped + ' · 被拦下 ' + done.blocked + ' · 失败 ' + done.failed));
      if (done.manifestDisplay) result.append(note('清单 · ' + done.manifestDisplay));
    } finally { executing = false; execute.disabled = !plan?.readyCount; }
  }, 'cap-btn primary');
  function invalidate() {
    cancel('output-plan');
    plan = null;
    execute.disabled = true;
    result.replaceChildren();
    for (const control of [category, classification, band, gray, wd]) control.disabled = mode.value !== 'album';
  }
  const preview = action('预览', async () => {
    if (executing) return;
    if (!target.value.trim()) return toast('请填导出位置');
    invalidate();
    result.replaceChildren(note('正在生成预览…'));
    const body = { target: target.value.trim(), scope: scope.value };
    if (mode.value === 'pattern') {
      Object.assign(body, { patternId: Number(pattern), patternThreshold: route.patternThreshold || null, rating: route.rating });
    } else if (mode.value === 'manual') {
      body.sha256s = ids;
    } else {
      Object.assign(body, { category: category.value, classification: classification.value, nsfwLevel: band.value,
        excludeGrayFalsePositives: gray.checked, includeWdMissedNsfw: wd.checked });
    }
    const data = await latest('output-plan', (signal) => api('/api/output/plan', { method: 'POST', body, signal }));
    if (!data || !active(result)) return;
    plan = data;
    execute.disabled = !data.readyCount;
    const counts = data.counts || {};
    result.replaceChildren(note('目标 · ' + (data.targetDisplay || data.target)),
      note('可复制 ' + (counts.copy || 0) + ' · 已存在 ' + (counts.skip_identical || 0) +
        ' · 冲突 ' + (counts.conflict || 0) + ' · 缺失 ' + (counts.missing || 0) + ' · 路径有问题 ' + (counts.unsafe || 0)));
    for (const sample of (data.sample || []).slice(0, 12)) {
      result.append(note(sample.action + ' · ' + (prefs.shield ? '路径已遮挡' : sample.relativePath)));
    }
  });
  for (const control of [mode, target, category, classification, scope, band, gray, wd]) control.addEventListener('input', invalidate);
  card.append(line(field('选择来源', mode), field('目标目录', target)),
    line(field('范围', scope), field('主分类', category), field('整理状态', classification), field('安全分堆', band)),
    line(grayLabel, wdLabel), line(preview, execute), result);
  root.append(card);
  invalidate();
}

const archiveStates = { draft: '草稿', pending: '待执行', archived: '已归档', restored: '已撤回', failed: '失败', excluded: '已移出' };

async function archive() {
  const canManage = config.scopeCapabilities?.archiveWrite !== false;
  if (!canManage) {
    const target = new URL(location.href);
    target.searchParams.delete('sub');
    target.searchParams.set('view', 'archive');
    const overview = node('a', 'cap-btn', '在图库总览里管理归档');
    overview.href = target.href;
    root.append(overview);
  }
  const catalog = box('归档批次');
  const detail = box('批次内容');
  root.append(catalog, detail);
  const selectBatch = select({ '': '选择批次' });
  catalog.append(field('批次', selectBatch));
  async function loadDetail() {
    while (detail.children.length > 1) detail.lastChild.remove();
    const id = selectBatch.value;
    if (!id) return;
    const batch = await latest('archive-detail', (signal) => get('/api/archive/batches/' + id, scoped(), signal));
    if (!batch || !active(detail)) return;
    const counts = batch.counts || {};
    const chosenItems = new Map();
    const controls = node('div', 'work-actions');
    const selection = (state) => [...chosenItems].filter(([, value]) => value === state).map(([key]) => key);
    let pending = false;
    async function operation(key, body, message) {
      if (pending || (message && !confirm(message))) return;
      pending = true;
      sync();
      try {
        await post('/api/archive/batches/' + id + '/' + key, body);
        if (key === 'exclude' && active(detail)) await refresh(id);
        else if (active(detail)) navigate({ view: 'tasks' }, { clean: true });
      } finally { pending = false; sync(); }
    }
    const exclude = action('移出所选', () => operation('exclude', { itemIds: selection('pending') }));
    const execute = action('执行归档', () => operation('execute', {}, '把这一批移到 ' + (batch.archiveRootDisplay || batch.archiveRoot) + '？'));
    const restore = action('撤回所选', () => operation('restore', { itemIds: selection('archived') }, '将所选归档项移回原位置？'));
    const restoreAll = action('撤回整批', () => operation('restore', { itemIds: [] }, '将整批已归档内容移回原位置？'));
    const remove = action('删除草稿', async () => {
      if (pending || !confirm('删除归档草稿「' + batch.name + '」？')) return;
      pending = true;
      sync();
      try {
        await api('/api/archive/batches/' + id, { method: 'DELETE' });
        if (active(detail)) await refresh();
      } finally { pending = false; sync(); }
    });
    function sync() {
      exclude.disabled = pending || !selection('pending').length;
      execute.disabled = pending || !counts.pending;
      restore.disabled = pending || !selection('archived').length;
      restoreAll.disabled = pending || !counts.archived;
      remove.disabled = pending;
    }
    if (canManage && batch.status === 'draft') controls.append(exclude, remove);
    if (canManage && ['draft', 'failed'].includes(batch.status)) controls.append(execute);
    if (canManage && counts.archived) controls.append(restore, restoreAll);
    const items = node('div', 'archive-items');
    for (const item of batch.items || []) {
      const path = item.originalRelativePath || item.originalPath || item.relativePath || item.sha256.slice(0, 12);
      const [label, control] = check((prefs.shield ? '路径已遮挡' : path) + ' · ' + (archiveStates[item.state] || item.state));
      control.disabled = !canManage || !['pending', 'archived'].includes(item.state);
      control.addEventListener('change', () => {
        if (control.checked) chosenItems.set(item.itemId, item.state);
        else chosenItems.delete(item.itemId);
        sync();
      });
      items.append(label);
    }
    detail.append(node('strong', '', batch.name),
      note('待执行 ' + (counts.pending || 0) + ' · 已归档 ' + (counts.archived || 0) + ' · 已撤回 ' + (counts.restored || 0)),
      controls, items);
    sync();
  }
  async function refresh(pick) {
    const data = await latest('archive-list', (signal) => get('/api/archive/batches', {}, signal));
    if (!data || !active(catalog)) return;
    selectBatch.replaceChildren(new Option('选择批次', ''), ...(data.batches || []).map((entry) =>
      new Option(entry.name + ' · ' + (archiveStates[entry.status] || entry.status), entry.batchId)));
    selectBatch.value = String(pick ?? data.batches?.[0]?.batchId ?? '');
    await loadDetail();
    return data;
  }
  selectBatch.addEventListener('change', () => run(loadDetail));
  const data = await refresh();
  const ids = [...chosen];
  if (!canManage || !data || !ids.length) return;
  const draft = box('为所选 ' + ids.length + ' 项创建草稿');
  const name = input('text', '草稿名称');
  const directory = input('text', '归档目录');
  const categories = data.categories || [];
  const type = select(Object.fromEntries(categories.map((entry) => [entry.key, entry.label])));
  function setDirectory() {
    directory.value = categories.find((entry) => entry.key === type.value)?.defaultArchiveRootDisplay ||
      data.defaultArchiveRootDisplay || data.defaultArchiveRoot || '';
  }
  type.addEventListener('change', setDirectory);
  setDirectory();
  const submit = action('创建草稿', async () => {
    if (!name.value.trim() || !directory.value.trim()) return toast('请填写草稿名称和归档目录');
    submit.disabled = true;
    try {
      const result = await post('/api/archive/batches', { name: name.value.trim(), archiveRoot: directory.value.trim(),
        ...(type.value ? { category: type.value } : {}), sha256s: ids });
      chosen = [];
      draft.remove();
      if (active(catalog)) await refresh(result.batchId);
    } finally { submit.disabled = false; }
  }, 'cap-btn primary');
  draft.append(line(field('名称', name), field('类型', type), field('归档目录', directory), submit));
  catalog.after(draft);
}

export function initTools(handlers) { options = handlers; }
export function loadToolsConfig(data) { config = data; }
export function canLoadTools(view) { return Object.hasOwn(titles, view); }
export function leaveTools() {
  clearTimeout(jobTimer);
  clearTimeout(preflightTimer);
  for (const channel of ['insights', 'duplicates', 'tool-job', 'tool-preflight', 'retry-preview', 'output-plan', 'archive-list', 'archive-detail', 'trash']) cancel(channel);
  root.replaceChildren();
}
export async function loadTools(view) {
  leaveTools();
  root.append(node('h2', '', titles[view]));
  if (view === 'trash') {
    const content = node('section', 'trash-content');
    root.append(content);
    return loadTrash(content);
  }
  if (!config) config = await get('/api/config', { rating: route.rating });
  if (route.view !== view) return;
  return { insights, tasks, output, archive }[view]();
}
export function syncToolsPrivacy() {
  if (route.view === 'insights' || route.view === 'archive') run(() => loadTools(route.view));
}

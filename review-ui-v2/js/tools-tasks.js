import { api, cancel, latest } from './api.js';
import { $, node, run, toast } from './dom.js';
import { prefs, route } from './state.js';
import { duration, classifications, post, action, get, active, note, field, select, input, check, line, albums } from './tools-ui.js';
import { libraryHealth } from './tools-health.js';

const retryKeys = new Set(['wd-tagger', 'text-scan', 'marqo-nsfw', 'blue-eye-nsfw']);
let refreshToolPrivacy;
let jobTimer;
let preflightTimer;

export function stopTasks() {
  refreshToolPrivacy = undefined;
  clearTimeout(jobTimer);
  clearTimeout(preflightTimer);
}

export function syncTaskPrivacy() {
  refreshToolPrivacy?.();
}

const jobStates = {
  idle: '空闲', running: '运行中', queued: '排队中', succeeded: '已完成',
  failed: '失败', stopped: '已停止', interrupted: '已中断', skipped: '已跳过',
  cancelling: '停止中', partial: '部分完成'
};
const jobTime = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'medium', hour12: false });
const formatJobTime = (value) => Number.isFinite(Date.parse(value)) ? jobTime.format(Date.parse(value)) : '';

const reuseResultLabels = {
  specialized_analysis: '图片识别', asset_embeddings: '搜索数据', asset_color_spectrum: '色谱',
  ai_input_provenance: '色谱使用的图片来源', perceptual_hashes: '查重数据', asset_colors: '常规色彩'
};
const stepLabels = {
  scan: '查找照片和视频', thumb_prewarm: '生成缩略图', color_index: '提取色彩',
  metadata_scanner: '读取拍摄信息', perceptual_hash: '准备查重'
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
  DecompressionBombError: '图太大', missing_file: '找不到源文件',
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

export function tasks(config) {
  const console = node('div', 'task-console');
  const left = node('div', 'task-column');
  const right = node('div', 'task-column');
  const [launch] = taskSection('新任务');
  const [queue, queueHeading] = taskSection('排队中');
  const [retry] = taskSection('重跑失败的');
  const [monitor, monitorHeading] = taskSection('最近一次');
  const [history, historyHeading] = taskSection('历史任务');
  left.append(launch, queue, retry);
  right.append(monitor, history);
  console.append(left, right);
  const advancedTools = node('details', 'work-card health-advanced');
  advancedTools.open = Boolean(route.task);
  advancedTools.append(node('summary', '', '高级工具 · 手动任务、环境检查与运行记录'), console);
  const updateHealth = libraryHealth(advancedTools, (name, failed) => {
    advancedTools.open = true;
    advanced.checked = true;
    fillTaskOptions(name);
    if (failed && retryKeys.has(name)) {
      retryTask.value = name;
      retryClass.value = 'all';
      invalidateRetry();
      retry.scrollIntoView({ block: 'center' });
    } else (failed ? monitor : launch).scrollIntoView({ block: 'start' });
  });
  const allowed = config.tasks || [];
  const specs = new Map(allowed.map((item) => [item.name, item]));
  const taskLabel = (job) => specs.get(job.name)?.label || job.label || job.name;
  const task = node('select');
  task.setAttribute('aria-label', '任务');
  const [verifyLabel, verify] = check('逐个核对文件内容（较慢，适合迁盘或替换文件后）');
  const [advancedLabel, advanced] = check('显示备用与旧任务');
  const album = select(albums(config));
  const classification = select(classifications, 'all');
  let clsTouched = false;
  classification.addEventListener('change', () => { clsTouched = true; });
  const orientation = select({ auto: '自动逐框择优', four_way: '四个方向都识别' });
  const selection = select({ all: '全部符合范围', suspect: '只处理没把握的图' });
  const inputQuality = select({ auto: '自动（先用高清缓存）', original: '用原图（更准，更慢）' });
  const currentSpec = () => specs.get(task.value);
  const manifests = node('textarea');
  manifests.rows = 2;
  manifests.placeholder = '留空会自动查找，也可以每行填一个 JSON 清单路径';
  const isOcr = () => task.value === 'text-scan';
  const limit = input('number', '全部符合条件的');
  Object.assign(limit, { min: 0, step: 1, value: 0 });
  const params = () => {
    const spec = currentSpec();
    return {
      ...(spec?.hasLimit && { limit: limit.value || '0' }),
      ...(spec?.filters?.album && { album: album.value }),
      ...(spec?.filters?.manifests && { manifestPaths: manifests.value }),
      ...(spec?.filters?.classification && { classification: classification.value }),
      ...(task.value === 'wd-tagger' && { modelKey: config.specializedModels?.[0]?.key }),
      ...(task.value === 'clipstral-index' && { mediaMode: 'all' }),
      ...(task.value === 'scan' && verify.checked && { verifyContent: 1 }),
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
    if ($('library-trigger').dataset.empty === 'true') {
      checked = null;
      status.replaceChildren(note('先添加本地图片文件夹，再检查整理任务。'));
      sync();
      return;
    }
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

  const scopeFields = { album: field('相册', album), classification: field('分类', classification) };
  const ocrFields = [field('OCR 方向', orientation), field('OCR 筛选', selection), field('输入画质', inputQuality)];
  const manifestField = field('相册 JSON 清单', manifests);
  const countField = field('数量（0 表示这个文件夹里全部符合条件的）', limit);
  let priorTask;
  function syncTask() {
    const spec = currentSpec();
    if (priorTask !== spec && spec?.hasLimit) {
      limit.value = 0;
    }
    priorTask = spec;
    if (!clsTouched && spec?.filters?.classification) {
      classification.value = spec.defaultClassification || 'all';
    }
    for (const field of ocrFields) field.hidden = !isOcr();
    for (const [key, field] of Object.entries(scopeFields)) field.hidden = !spec?.filters?.[key];
    countField.firstElementChild.textContent = spec?.allowFull === false ? '数量' : '数量（0 表示这个文件夹里全部符合条件的）';
    countField.hidden = !spec?.hasLimit;
    verifyLabel.hidden = spec?.name !== 'scan';
    if (verifyLabel.hidden) verify.checked = false;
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
  for (const control of [album, classification, limit, verify, orientation, selection, inputQuality, manifests]) {
    control.addEventListener('input', invalidate);
  }
  const selector = node('div', 'task-selector');
  selector.append(field('任务', task), advancedLabel);
  const plan = node('div', 'task-plan');
  plan.append(workDirectory, inputs, outputs, metrics);
  const fields = node('div', 'task-fields');
  fields.append(...Object.values(scopeFields), countField, verifyLabel, ...ocrFields, manifestField);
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
  rawLog.disabled = prefs.shield;
  rawLabel.title = '关闭隐私遮挡后可查看原始日志';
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
  let triageSummary;
  let renderedQueue;
  let renderedHistory;
  function renderLog() {
    const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 24;
    const visible = rawLog.checked ? logLines : logLines.flatMap((line) => {
      if (line.startsWith('@@image-library-timing@@')) {
        const event = readableJobLine(line);
        return event === line || event.length > 300 ? [] : [event];
      }
      if (line === triageSummary) return [line];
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
      if (item.rawLogAvailable && !prefs.shield) {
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
  let lastHistory = [];
  refreshToolPrivacy = () => {
    rawLog.disabled = prefs.shield;
    if (prefs.shield && rawLog.checked) {
      rawLog.checked = false;
      logLines = [];
    }
    renderLog();
    stepsDetails.replaceChildren(...pipelineDetails(lastJob?.steps), ...sampleLines(lastJob?.samples));
    renderedHistory = undefined;
    renderHistory(lastHistory);
    run(poll);
  };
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
      monitorHeading.firstElementChild.textContent = running ? '正在运行' : '最近一次';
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
      triageSummary = current.triageSummary;
      logLines = current.log || [];
      renderLog();
      renderQueue(data.queue || []);
      lastHistory = data.history || [];
      renderHistory(lastHistory);
      await updateHealth(data);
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
  const retryAlbum = select(albums(config));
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

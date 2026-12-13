import { copyText, installHelp } from './plugins.js';
import { api } from './api.js';
import { $, node, run, toast } from './dom.js';
import { setAutomatic } from './background.js';
import { duration, root, post, action, get, active, note, field, select, check, box } from './tools-ui.js';

export function libraryHealth(advancedTools, inspect) {
  const summary = box('自动整理');
  const message = note('正在读取图库状况…');
  const progress = node('progress');
  progress.hidden = true;
  let enabled;
  const toggle = action('暂停', async () => {
    toggle.disabled = true;
    try { renderSwitch(await setAutomatic('enabled', !enabled)); }
    finally { toggle.disabled = false; }
  });
  toggle.disabled = true;
  function renderSwitch(status) {
    enabled = status.settings.enabled;
    toggle.textContent = enabled ? '暂停自动整理' : '开启自动整理';
    toggle.disabled = false;
  }
  const toolbar = node('div', 'work-toolbar');
  toolbar.append(message, toggle);
  summary.append(toolbar, progress);
  const features = box('按功能查看');
  const rows = node('div', 'health-list');
  const optional = node('details', 'health-optional');
  optional.append(node('summary', '', '可选功能与安装'));
  features.append(rows, optional);
  const storage = box('本机存储');
  const detail = node('div', 'work-muted');
  const gib = size => (size / 1073741824).toFixed(2) + ' GiB';
  const formatSize = size => size < 1073741824 ? (size / 1048576).toFixed(1) + ' MiB' : gib(size);
  const policy = node('div');
  let report;
  function renderUsage(data) {
    report = data;
    const sum = items => items.reduce((total, item) => total + item.bytes, 0);
    const derived = sum(data.items.filter(item => ['index', 'cache'].includes(item.group)));
    const percent = size => (100 * derived / size).toFixed(1) + '%';
    detail.replaceChildren(note(data.root + ' · 本盘可用 ' + gib(data.free)),
      note('全部图库文件 ' + gib(data.originalBytes) + '，其中图片 ' + gib(data.imageBytes)));
    if (data.sourcesIncomplete || data.incomplete) {
      detail.append(note('部分目录离线或无法统计，仅列出已读项目。'));
    } else if (data.originalBytes) {
      detail.append(node('strong', '', '目录、索引与缓存 ' + gib(derived) +
        ' · 占图库文件 ' + percent(data.originalBytes) +
        (data.imageBytes ? '，相当于图片体积的 ' + percent(data.imageBytes) : '')));
    }
    for (const [group, label] of Object.entries({
      index: '目录与索引', cache: '预览与缓存', install: '运行环境与模型', extra: '备份、回收站与其他'
    })) {
      const items = data.items.filter(item => item.group === group);
      if (!items.length) continue;
      const section = node('details', 'storage-group');
      section.append(node('summary', '', label + ' · ' + gib(sum(items))));
      for (const item of items) section.append(node('div', '', item.label + '　' + formatSize(item.bytes)));
      detail.append(section);
    }
    detail.append(note('以上应用项目合计 ' + gib(sum(data.items)) +
      '。按文件大小估算，不含原图库、外部导出、另设的回收站和系统共享缓存。' +
      (data.wslOffline ? '未启用 WSL，未计入其中的插件和模型。' :
        data.wslIncomplete ? 'WSL 插件或模型目录不存在或未能完整统计。' : '')));
    renderPolicy(data.detailCache);
  }
  function renderPolicy(cache) {
    const panel = node('section', 'cache-policy');
    const controls = node('div', 'work-actions');
    const choices = node('select');
    for (const [value, label] of [[512, '512 MiB'], [1024, '1 GiB（默认）'], [4096, '4 GiB'], [0, '不限']]) {
      choices.add(new Option(label, String(value)));
    }
    choices.value = String(cache.limitMiB);
    const update = async body => {
      controls.inert = manage.disabled = inspectDisk.disabled = true;
      try {
        const next = await post('/api/detail-cache', body);
        if (!active(policy)) return;
        if (report) {
          report.items = report.items.filter(item => item.kind !== 'detail');
          if (next.bytes) report.items.push({ group: 'cache', kind: 'detail', label: '全尺寸预览', bytes: next.bytes });
          report.detailCache = next;
          renderUsage(report);
        } else renderPolicy(next);
        toast((body.action === 'limit' ? '已保存预算' : '清理完成') + ' · 已释放 ' + formatSize(next.freedBytes));
      } finally {
        controls.inert = manage.disabled = inspectDisk.disabled = false;
      }
    };
    const save = action('应用预算', () => update({ action: 'limit', limitMiB: Number(choices.value) }));
    const over = cache.limitMiB > 0 && cache.bytes > cache.limitMiB * 1048576;
    save.disabled = !over;
    choices.addEventListener('change', () => { save.disabled = !over && Number(choices.value) === cache.limitMiB; });
    const clean = action('清理 7 天未用的预览', () => {
      if (confirm('清理所有图库中超过 7 天未使用的全尺寸预览？再次打开时会从原图重新生成。')) {
        return update({ action: 'cold' });
      }
    });
    clean.disabled = !cache.coldBytes;
    controls.append(field('空间预算', choices), save, clean);
    panel.append(node('strong', '', 'HEIC / HEIF 全尺寸预览 · ' + cache.count + ' 张 · ' + formatSize(cache.bytes)));
    if (cache.limitMiB) {
      const meter = node('progress');
      meter.max = cache.limitMiB * 1048576;
      meter.value = cache.bytes;
      meter.setAttribute('aria-label', '全尺寸预览预算使用量');
      panel.append(meter);
      if (over) panel.append(note('高于预算 ' + formatSize(cache.bytes - meter.max) + '，可立即应用预算整理。'));
    }
    panel.append(note('7 天未用约 ' + formatSize(cache.coldBytes) + '。仅影响全尺寸看图，原图、缩略图和识别缓存保持不变。'),
      controls, note('所有图库共用。应用预算或生成新预览时优先清理最久未用的文件，最近一小时看过的会保留，可能暂时超出预算。'));
    policy.replaceChildren(panel);
    policy.hidden = false;
    manage.textContent = '收起缓存管理';
    manage.setAttribute('aria-expanded', 'true');
  }
  const manage = action('管理看图缓存', async () => {
    if (policy.childElementCount && !policy.hidden) {
      policy.hidden = true;
      manage.textContent = '管理看图缓存';
      manage.setAttribute('aria-expanded', 'false');
      return;
    }
    manage.disabled = inspectDisk.disabled = true;
    try {
      renderPolicy(await api('/api/detail-cache'));
    } finally {
      manage.disabled = inspectDisk.disabled = false;
    }
  });
  manage.setAttribute('aria-expanded', 'false');
  const inspectDisk = action('统计磁盘占用', async () => {
    inspectDisk.disabled = manage.disabled = policy.inert = true;
    report = null;
    detail.textContent = '正在统计本机目录和全部图库文件大小，不读取图片内容…';
    try {
      const data = await api('/api/storage-usage');
      renderUsage(data);
    } catch (error) {
      detail.textContent = '统计失败，请稍后重试。';
      throw error;
    } finally { inspectDisk.disabled = manage.disabled = policy.inert = false; }
  });
  const storageActions = node('div', 'work-actions');
  storageActions.append(manage, inspectDisk);
  storage.append(storageActions, policy, detail);
  root.append(summary, features, storage, advancedTools);
  const entries = new Map();
  const params = { classification: 'all', limit: 0, performanceMode: 'quiet' };
  let jobs;
  async function check(entry) {
    const { plugin, state, controls } = entry;
    if ($('library-trigger').dataset.empty === 'true') {
      state.textContent = '添加图库后即可统计';
      controls.replaceChildren();
      return;
    }
    const name = plugin.task;
    const result = await get('/api/preflight', { ...params, task: name, plan: 1 });
    if (!active(rows)) return;
    controls.replaceChildren();
    const last = jobs?.history.find(job => job.name === name);
    const failed = last?.outcome?.failed || 0;
    const queued = jobs?.queue.some(job => job.name === name);
    const running = jobs?.current?.status === 'running' && jobs.current.name === name;
    const count = result.pendingCount;
    state.textContent = running ? '正在整理' : queued ? '已排队' : !result.supported ? '请在图库根目录运行'
      : result.blocking ? '需要检查环境' : count == null ? '暂时无法统计'
      : count ? '待补齐 ' + count.toLocaleString() + ' 项' : '没有待补齐的内容';
    if (failed || last?.status === 'failed') {
      state.textContent += failed ? ' · 上次失败 ' + failed + ' 项' : ' · 上次运行失败';
      controls.append(action('处理失败项', () => inspect(name, true)));
    }
    if (result.blocking) controls.append(action('检查环境', () => inspect(name)));
    else if (count && result.supported && !running && !queued) {
      const fill = action('补齐', async () => {
        fill.disabled = true;
        try {
          const job = await post('/api/jobs/queue', { name, parameters: params });
          state.textContent = job.status === 'queued' ? '已排队' : '正在整理';
        } catch (error) { fill.disabled = false; throw error; }
      }, 'cap-btn primary');
      controls.append(fill);
    }
  }
  async function populate() {
    const environment = await api('/api/plugins');
    const { groups, platform, python, requiresWsl } = environment;
    if (!active(rows)) return;
    const visual = groups.find(group => group.capability === 'image_embedding');
    const ready = visual?.plugins.some(plugin => plugin.installed && plugin.active);
    rows.before(note(ready
      ? '扫描完成后等画面索引就绪。在图库勾选几张不同构图的同类图片，建立相册，再到「找同类 → 分段抽查」复核。'
      : '想用「找同类」？先安装并启用画面向量插件，等待图库建立索引。文字识别和人物分组可按需安装。'));
    for (const group of groups) for (const plugin of group.plugins) {
      const row = node('div', 'health-row');
      const info = node('div');
      const state = note('正在统计…');
      const controls = node('div', 'work-actions');
      info.append(node('strong', '', group.name), note(plugin.name));
      row.append(info, state, controls);
      if (plugin.active && plugin.installed && plugin.task) {
        rows.append(row);
        entries.set(plugin.task, { plugin, state, controls });
      } else {
        state.textContent = plugin.installed ? '未启用' : '未安装';
        if (plugin.installed) controls.append(action('选择模型', () => {
          $('open-settings').click();
          document.querySelector('[data-section="settings-models"]').click();
        }));
        else controls.append(installHelp(plugin, environment));
        optional.append(row);
      }
    }
    const diagnostics = node('details', 'install-help');
    diagnostics.append(node('summary', '', '反馈问题 · 预览诊断信息'));
    diagnostics.addEventListener('toggle', () => {
      if (!diagnostics.open) return;
      const plugins = groups.flatMap(group => group.plugins);
      const state = jobs?.current?.status;
      const report = [
        '平台 ' + platform + ' / Python ' + python,
        '已安装插件 ' + plugins.filter(plugin => plugin.installed).length + ' / ' + plugins.length,
        '已启用且可用 ' + plugins.filter(plugin => plugin.active && plugin.installed).length,
        '当前任务 ' + (['running', 'failed', 'completed', 'cancelled', 'idle'].includes(state) ? state : '未知')
      ];
      if (platform === 'win32') report.push('WSL 工人 ' + (requiresWsl ? '未启用' : '已启用'));
      const text = report.join('\n');
      diagnostics.replaceChildren(diagnostics.firstChild, node('pre', '', text), copyText('复制以上信息', text));
    });
    summary.append(diagnostics);
    if (!entries.size) rows.append(note('可以直接浏览图库。需要智能整理时，在下方选择要安装的功能。'));
    for (const entry of entries.values()) {
      if (!active(rows)) return;
      await run(() => check(entry));
    }
  }
  run(populate);
  let previous;
  return async data => {
    jobs = data;
    const status = await api('/api/organize');
    if (!active(summary)) return;
    renderSwitch(status);
    const job = data.current;
    const running = job.status === 'running';
    progress.hidden = !running;
    const { current, total } = job.progress || {};
    if (total) { progress.max = total; progress.value = current || 0; }
    else progress.removeAttribute('value');
    const eta = job.pipelineStep ? job.overallEtaSeconds :
      job.stage?.state !== 'running' && job.timing?.sampleCount >= 32 ? job.timing?.etaSeconds : null;
    const count = total ? (current || 0) + ' / ' + total : current ? '已处理 ' + current : '准备中';
    message.textContent = running ? [job.label, count, eta > 0 && '预计还需 ' + duration(eta)].filter(Boolean).join(' · ')
      : data.occupiedBy ? '其他图库正在整理' : !enabled ? '自动整理已暂停' : status.watch ? '等待空闲后继续'
      : job.partial || job.status === 'failed' ? '有项目需要处理' : '当前没有运行中的任务';
    if (previous !== job.id + job.status) {
      previous = job.id + job.status;
      if (entries.has(job.name)) await check(entries.get(job.name));
    }
  };
}

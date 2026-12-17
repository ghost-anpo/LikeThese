import { api, cancel, latest } from './api.js';
import { node, toast } from './dom.js';
import { navigate, prefs, route } from './state.js';
import { loadTrash } from './trash.js';
import { root, titles, classifications, post, action, get, active, note, field, select, input, box, line } from './tools-ui.js';
import { insights } from './tools-insights.js';
import { stopTasks, syncTaskPrivacy, tasks } from './tools-tasks.js';

let config;
let options;
let stagedOutput;
let refreshToolPrivacy;
export function stageToolItems(view, ids) {
  const selection = [...new Set(ids)];
  if (!selection.length) return toast('请先勾选图片');
  // Keep only the latest batch in memory. Never put photo IDs into history.
  stagedOutput = { key: crypto.randomUUID(), ids: selection };
  navigate({ view }, { clean: true, outputKey: stagedOutput.key });
}

function output() {
  const card = box('预览导出');
  const target = input('text', '导出到（不能是图库里的文件夹）');
  const category = select({ '': '全部分类', ...Object.fromEntries(options.categories().map(({ key, label }) => [key, label])) });
  const classification = select(classifications, 'categorized');
  const band = select({ '': '不限', safe: '安全', mild: '安全和轻微', private: '私密' }, route.rating === 'all' ? '' : route.rating);
  const key = history.state?.outputKey;
  if (key && stagedOutput?.key !== key) {
    card.append(note('这次选择已过期，请返回重新勾选图片。'));
    root.append(card);
    return;
  }
  const ids = key ? stagedOutput.ids : [];
  const pattern = route.pattern;
  const mode = select({
    ...(pattern ? { pattern: '相册 · ' + route.title } : {}),
    ...(ids.length ? { manual: '所选 ' + ids.length + ' 项' } : {}),
    album: '按筛选规则',
  });
  const result = node('div', 'tool-lines');
  const samples = node('div', 'tool-lines');
  let plan;
  refreshToolPrivacy = () => {
    samples.replaceChildren(...(plan?.sample || []).slice(0, 12).map(sample =>
      note(sample.action + ' · ' + (prefs.shield ? '路径已遮挡' : sample.relativePath))));
  };
  const filters = line(field('主分类', category), field('整理状态', classification), field('安全分堆', band));
  const controls = [mode, target, category, classification, band];
  result.setAttribute('role', 'status');
  let executing = false;
  const execute = action('开始导出', async () => {
    const pending = plan;
    if (!pending?.readyCount || executing || !confirm('复制 ' + pending.readyCount + ' 项到 ' + (pending.targetDisplay || pending.target) + '？\n原文件可能含有拍摄地点等隐私信息。')) return;
    executing = true;
    preview.disabled = execute.disabled = true;
    for (const control of controls) control.disabled = true;
    result.replaceChildren(note('正在复制 ' + pending.readyCount + ' 项，请勿重复提交…'));
    try {
      const done = await post('/api/output/execute', { planId: pending.planId });
      plan = null;
      result.replaceChildren(note('已复制 ' + done.copied + ' · 跳过 ' + done.skipped + ' · 被拦下 ' + done.blocked + ' · 失败 ' + done.failed));
      if (done.manifestDisplay) result.append(note('清单 · ' + done.manifestDisplay));
    } catch (error) {
      plan = null;
      result.replaceChildren(note('导出中断，请重新预览核对已复制的文件。' + error.message));
    } finally {
      executing = false;
      preview.disabled = false;
      for (const control of controls) control.disabled = false;
    }
  }, 'cap-btn primary');
  function invalidate() {
    cancel('output-plan');
    plan = null;
    execute.disabled = true;
    result.replaceChildren();
    filters.hidden = mode.value !== 'album';
    preview.disabled = false;
  }
  const preview = action('预览', async () => {
    if (executing) return;
    invalidate();
    if (!target.value.trim()) {
      target.focus();
      return result.replaceChildren(note('请输入图库之外的目标目录。'));
    }
    preview.disabled = true;
    result.replaceChildren(note('正在生成预览…'));
    const body = { target: target.value.trim(), scope: "all" };
    if (mode.value === 'pattern') {
      Object.assign(body, { patternId: Number(pattern), patternThreshold: route.patternThreshold || null, rating: route.rating });
    } else if (mode.value === 'manual') {
      body.sha256s = ids;
      body.rating = route.rating;
    } else {
      Object.assign(body, { category: category.value, classification: classification.value, nsfwLevel: band.value });
    }
    let data;
    try {
      data = await latest('output-plan', (signal) => api('/api/output/plan', { method: 'POST', body, signal }));
    } catch (error) {
      preview.disabled = false;
      result.replaceChildren(note('预览失败。' + error.message));
      return;
    }
    if (!data || !active(result)) return;
    preview.disabled = false;
    plan = data;
    execute.disabled = !data.readyCount;
    const counts = data.counts || {};
    result.replaceChildren(note('目标 · ' + (data.targetDisplay || data.target)),
      note('可复制 ' + (counts.copy || 0) + ' · 已存在 ' + (counts.skip_identical || 0) +
        ' · 冲突 ' + (counts.conflict || 0) + ' · 缺失 ' + (counts.missing || 0) + ' · 路径有问题 ' + (counts.unsafe || 0)));
    if (mode.value === 'manual' && data.total < ids.length) {
      result.append(note('另有 ' + (ids.length - data.total) + ' 项不在当前可导出范围内，请核对目录和分级。'));
    }
    syncToolsPrivacy();
    result.append(samples);
  });
  for (const control of controls) control.addEventListener('input', invalidate);
  card.append(line(field('选择来源', mode), field('目标目录', target)),
    filters,
    note('导出保留原文件中的拍摄时间、GPS 坐标等信息。展示保护只影响显示。'),
    line(preview, execute), result);
  root.append(card);
  invalidate();
}

export function initTools(handlers) { options = handlers; }
export function loadToolsConfig(data) { config = data; }
export function canLoadTools(view) { return Object.hasOwn(titles, view); }
export function leaveTools() {
  refreshToolPrivacy = undefined;
  stopTasks();
  for (const channel of ['insights', 'storage', 'storage-cards', 'duplicates', 'tool-job', 'tool-preflight', 'retry-preview', 'output-plan', 'trash']) cancel(channel);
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
  if (view === 'insights') return insights(options, stageToolItems);
  if (view === 'tasks') return tasks(config);
  return output();
}
export function syncToolsPrivacy() {
  syncTaskPrivacy();
  refreshToolPrivacy?.();
}

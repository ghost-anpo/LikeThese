import { assetSize } from './metadata.js';
import { bindCard, bindPhotoActions, openCard } from './photo-cards.js';
import { api, latest, url } from './api.js';
import { node, protectedItem, run, toast } from './dom.js';
import { prefs, route } from './state.js';
import { root, action, get, active, note, scoped, field, select, input, check, box, line, cover, safeName } from './tools-ui.js';

function storagePanel(options) {
  const panel = node('details', 'work-card');
  const body = node('div', 'tool-lines');
  panel.append(node('summary', '', '文件占用与完全重复 · 仅安全且未遮挡'), body);
  panel.ontoggle = () => {
    if (!panel.open) return;
    body.replaceChildren(note('正在按文件指纹汇总…'));
    run(async () => {
      const data = await latest('storage', signal => get('/api/storage', scoped(), signal));
      if (!data || !active(panel)) return;
      const metrics = node('div', 'tool-metrics');
      for (const [title, value] of [['文件总大小', assetSize(data)], ['文件数', data.files],
        ['不同内容', data.contents], ['完全重复组', data.duplicateGroups],
        ['额外副本大小', assetSize({sizeBytes: data.duplicateBytes})]]) {
        const entry = node('div', 'tool-metric');
        entry.append(node('strong', '', value.toLocaleString()), note(title));
        metrics.append(entry);
      }
      const formats = node('details');
      formats.append(node('summary', '', '按格式查看'));
      for (const item of data.formats) {
        formats.append(note(item.extension + ' · ' + item.files.toLocaleString() + ' 个文件 · ' + assetSize(item)));
      }
      body.replaceChildren(note('按最近一次扫描的内容指纹统计。每组保留一份后，其余文件大小相加。硬链接等情况会影响实际占用。'), metrics, formats);
      if (!data.groups.length) return;
      body.append(note('按额外副本大小排列，最多显示 50 组。这里只读展示，无法删除文件。'));
      const strip = node('div', 'tool-duplicate-strip');
      const items = await latest('storage-cards', signal => api(url('/api/patterns/cards', scoped()), {
        method: 'POST', body: { sha256s: data.groups.map(g => g.sha256) }, signal }));
      if (!items || !active(panel)) return;
      const cards = new Map(items.items.map(item => [item.sha256, item]));
      for (const group of data.groups) {
        const item = cards.get(group.sha256);
        if (!item || protectedItem(item)) continue;
        const tile = node('div', 'tool-duplicate-tile');
        const preview = action('', () => openCard(preview, options.openViewer), 'tool-preview');
        preview.append(cover(item));
        bindPhotoActions(preview, item, { files: false });
        bindCard(preview, item, () => preview.setAttribute('aria-label', safeName(item)));
        tile.append(preview, note(group.count + ' 份 · 额外 ' + assetSize(group)));
        strip.append(tile);
      }
      body.append(strip);
    });
  };
  return panel;
}

export async function insights(options, stageToolItems) {
  const summary = box('各模型结果');
  const duplicates = box('并排比对');
  if (route.rating === 'safe') root.append(storagePanel(options));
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
      action('导出所选', () => picked.size ? stageToolItems('output', picked) : toast('请先勾选图片')));
      const strip = node('div', 'tool-duplicate-strip');
      const checks = [];
      heading.append(action('选中其余', () => {
        for (const [control, item] of checks) {
          control.checked = !item.isRecommended && !control.disabled;
          control.dispatchEvent(new Event('change'));
        }
      }), action('清空', () => {
        picked.clear();
        for (const [control] of checks) control.checked = false;
      }));
      for (const item of items) {
        const tile = node('div', 'tool-duplicate-tile');
        const preview = action('', () => openCard(preview, options.openViewer), 'tool-preview');
        preview.append(cover(item));
        bindPhotoActions(preview, item, { files: false });
        const [label, control] = check('');
        checks.push([control, item]);
        bindCard(preview, item, () => {
          control.disabled = prefs.shield && protectedItem(item);
          if (control.disabled) {
            control.checked = false;
            picked.delete(item.sha256);
          }
          const name = safeName(item);
          preview.setAttribute('aria-label', name);
          label.lastElementChild.textContent = (item.isRecommended ? '建议保留 · ' : '') + name;
        });
        control.addEventListener('change', () => control.checked ? picked.add(item.sha256) : picked.delete(item.sha256));
        tile.append(preview, label);
        strip.append(tile);
      }
      element.append(heading, note(semantic
        ? '优先保留分辨率高、文件大的图片，同等条件下参考清晰度和美感。相似画面可能有不同内容。'
        : '优先保留分辨率高、文件大的图片。请对比裁剪和文字差异。'), strip);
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
    ['全部内容', data.totalAssets], ['已识别', data.analyzedAssets], ['已分类', data.categorizedAssets],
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

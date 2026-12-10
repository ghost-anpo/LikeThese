import { api, mediaURL, thumbnail, url } from './api.js';
import { button, fileName, node, ocrClue, protectedItem, run, toast } from './dom.js';
import { analysis, assetSize, colorNames, fileModifiedDate, finite, photographyDetails,
  ratingName, scoreText } from './metadata.js';
import { prefs } from './state.js';

import { maintainAssets, maintenanceLabels } from './trash.js';

const drafts = new Map();
const exifRequests = new Map();
const sectionStorage = 'image-library-v2:detail-sections';
const verdicts = {
  safe: '安全', sfw: '安全', general: '安全', sensitive: '轻微', suggestive: '轻微',
  questionable: '高风险', explicit: '高风险', nsfw: '敏感'
};
const ocrTerms = {
  bank_card: '银行卡', bank_account: '银行账户', phone_number: '电话号码',
  phone_number_candidate: '疑似电话号码', email: '电子邮箱', address: '地址',
  id_card: '证件号码', identity_document: '身份证件', passport: '护照',
  password: '密码', verification_code: '验证码', personal_name: '人名', contact: '联系方式',
  adult: '成人用语', financial: '金融信息', order_number: '订单号码', qr_code: '二维码'
};
const safeExif = new Set(['Make', 'Model', 'LensModel', 'Orientation', 'DateTime', 'DateTimeOriginal',
  'DateTimeDigitized', 'FNumber', 'ExposureTime', 'ISOSpeedRatings', 'PhotographicSensitivity',
  'FocalLength', 'FocalLengthIn35mmFilm', 'ExposureBiasValue', 'WhiteBalance', 'Flash',
  'MeteringMode', 'ExposureProgram', 'ColorSpace', 'ExifImageWidth', 'ExifImageHeight']);
const rescanTasks = [
  ['classify-one', '重新判断分类'], ['wd-tagger-one', '重新打 WD 标签'],
  ['text-scan-one', '四个方向重新识别文字']
];
const post = (path, body) => api(path, { method: 'POST', body });
const action = (text, handler) => button(text, () => run(handler));
const quiet = (text) => node('p', 'viewer-meta', text);

function section(title, id, defaultOpen = true) {
  const element = node(id ? 'details' : 'section', 'detail-section');
  const heading = node(id ? 'summary' : 'h4', '', title);
  element.append(heading);
  if (id) {
    const key = sectionStorage + ':' + id;
    let stored;
    try { stored = localStorage.getItem(key); } catch { /* Storage can be disabled. */ }
    element.open = stored == null ? defaultOpen : stored === 'open';
    heading.addEventListener('click', (event) => {
      event.preventDefault();
      element.open = !element.open;
      try { localStorage.setItem(key, element.open ? 'open' : 'closed'); } catch { /* Storage can be disabled. */ }
    });
  }
  return element;
}

function readExif(sha) {
  if (!exifRequests.has(sha)) {
    if (exifRequests.size >= 16) exifRequests.delete(exifRequests.keys().next().value);
    const request = api(url('/api/items/' + sha + '/exif', { capture: 1, includeGps: 1 }))
      .then(({ tags }) => tags || {})
      .catch((error) => {
        if (exifRequests.get(sha) === request) exifRequests.delete(sha);
        throw error;
      });
    exifRequests.set(sha, request);
  }
  return exifRequests.get(sha);
}

function fields(entries) {
  const list = node('dl', 'detail-fields');
  for (const [label, value, className = ''] of entries) {
    if (value == null || value === '') continue;
    const description = node('dd', className, value);
    if (className === 'location-name' && prefs.shield) description.setAttribute('aria-hidden', 'true');
    list.append(node('dt', '', label), description);
  }
  return list;
}

function selectField(label, entries, value, handler) {
  const field = node('label', 'detail-field');
  const select = node('select');
  for (const [text, key] of entries) select.add(new Option(text, key));
  select.value = value;
  select.addEventListener('change', () => run(async () => {
    const choice = select.value;
    select.disabled = true;
    try { await handler(choice); }
    catch (error) { select.value = value; throw error; }
    finally { select.disabled = false; }
  }));
  field.append(node('span', '', label), select);
  return field;
}

function noteEditor(item, callbacks) {
  const block = section('备注');
  const area = node('textarea');
  area.rows = 3;
  area.maxLength = 1000;
  area.setAttribute('aria-label', '备注');
  area.placeholder = '写点关于这张图的事';
  const saved = item.memoryNote;
  area.value = drafts.get(item.sha256)?.text ?? saved?.note ?? '';
  area.addEventListener('input', () => {
    const entry = drafts.get(item.sha256);
    drafts.set(item.sha256, { text: area.value, revision: entry?.revision ?? item.memoryNote?.revision ?? 0 });
  });
  const status = node('span', 'viewer-meta');
  status.setAttribute('role', 'status');
  const save = action('保存备注', async () => {
    const text = area.value.trim();
    if (!text && !item.memoryNote?.note) return;
    area.disabled = save.disabled = true;
    try {
      const data = await post(text ? '/api/memory-notes' : '/api/memory-notes/clear', {
        sha256: item.sha256, revision: drafts.get(item.sha256)?.revision ?? item.memoryNote?.revision ?? 0,
        ...(text ? { note: text } : {})
      });
      item.memoryNote = { ...data, note: data.note || '' };
      area.value = item.memoryNote.note;
      drafts.delete(item.sha256);
      callbacks.noteChanged(item.sha256, Boolean(area.value));
      status.textContent = '已保存';
      if (callbacks.isCurrent(item.sha256)) toast('备注已保存');
    } catch (error) {
      status.textContent = error.message;
    } finally { area.disabled = save.disabled = false; }
  });
  const footer = node('div', 'viewer-actions');
  footer.append(save, status);
  block.append(area, footer);
  return block;
}

function safetySummary(item, concealed) {
  const box = section('尺度判断');
  const blue = analysis(item, 'nsfw_blue_eye_classifier');
  const wd = analysis(item, 'wd_tagger');
  const marqo = analysis(item, 'nsfw_image_classifier');
  const blueVote = verdicts[blue?.result?.label] || verdicts[blue?.rating];
  const wdVote = verdicts[wd?.result?.rating] || verdicts[wd?.rating];
  const blueScore = scoreText(blue?.result?.nsfwScore, 2);
  const marqoScore = scoreText(marqo?.result?.nsfwScore, 2);
  const wdScore = scoreText(wd?.ratingScores?.find((entry) => entry.name === wd.rating)?.score, 2);
  const highlights = (wd?.result?.generalTags || wd?.generalTags || [])
    .filter((entry) => entry.name && finite(entry.score) >= 0.65)
    .sort((a, b) => b.score - a.score).slice(0, 10);
  const ranks = { 安全: 0, 轻微: 1, 高风险: 2 };
  const sources = [['Blue-Eye', blueVote], ['WD', wdVote]].filter(([, vote]) => vote in ranks);
  const maximum = Math.max(...sources.map(([, vote]) => ranks[vote]));
  const highest = sources.filter(([, vote]) => ranks[vote] === maximum).map(([name]) => name);
  const notes = item.manualPrivacy ? '以你的手动标记为准' : highest.length === 2 ? 'Blue-Eye 与 WD 判断一致'
    : highest.length ? '采用 ' + highest[0] + (sources.length === 2 ? ' 较严的判断' : ' 的有效分级')
      : 'Blue-Eye 和 WD 都还没给出判断';
  box.append(fields([
    ['最终尺度', ratingName(item) && ratingName(item) + ' · ' + notes],
    ['Blue-Eye', [blueVote, blueScore && '敏感分 ' + blueScore].filter(Boolean).join(' · ') || '暂无结果'],
    ['WD Tagger', [wdVote, wdScore && '置信分 ' + wdScore].filter(Boolean).join(' · ') || '暂无结果'],
    ['Marqo', marqoScore ? '敏感分 ' + marqoScore : '暂无结果']
  ]));
  if (highlights.length && !concealed) {
    const tags = node('div', 'detail-tags');
    for (const tag of highlights) {
      tags.append(node('span', 'work-tag', tag.name.replaceAll('_', ' ') + ' ' + Math.round(tag.score * 100) + '%'));
    }
    box.append(quiet('WD 标签'), tags);
  }
  return box;
}

function qualitySummary(item) {
  const quality = analysis(item, 'aesthetic_quality')?.result;
  const box = section('画质与美感');
  const aesthetic = scoreText(quality?.aestheticScore);
  const sharpness = scoreText(quality?.sharpnessScore, 2);
  const palette = colorNames[item.primaryColor];
  const explanations = [
    ['Aesthetic V2.5 美感分', aesthetic],
    ['清晰度', [sharpness, quality?.isBlurry === true ? '偏模糊' : quality?.isBlurry === false ? '不模糊' : '']
      .filter(Boolean).join(' · ')],
    ['主色调', palette]
  ];
  box.append(explanations.some(([, value]) => value) ? fields(explanations) : quiet('还没有画质和颜色结果'));
  return box;
}

function ocrSummary(item, callbacks, allowText) {
  const block = section('图里的文字');
  const result = analysis(item, 'text_safety_ocr')?.result;
  if (!result && !ocrClue(item)) {
    block.append(quiet('还没识别文字'));
    return block;
  }
  const values = [...new Set([
    ...(result?.privacyTags || []), ...(result?.adultTags || []),
    ...(item.projection?.sources?.ocrPrivacyClues || [])
  ])];
  const labels = values.map((key) => ocrTerms[key] || key.replaceAll('_', ' '));
  block.append(quiet(labels.length ? '可能涉及 · ' + labels.join('、') : '识别到文字，没发现隐私信息'));
  const count = result?.ocrStats?.characterCount ?? result?.characterCount;
  if (count != null) block.append(quiet('识别字符 ' + count));
  if (!allowText) return block;
  const body = node('pre', 'detail-ocr');
  body.hidden = true;
  const reveal = action('显示识别文字', async () => {
    if (!body.hidden) {
      body.replaceChildren();
      body.hidden = true;
      reveal.textContent = '显示识别文字';
      return;
    }
    if (prefs.shield && !confirm('这段文字可能有隐私信息，确定临时显示吗？')) return;
    reveal.disabled = true;
    try {
      const { lines } = await api('/api/items/' + item.sha256 + '/ocr-snippets');
      if (!block.isConnected || !callbacks.isCurrent(item.sha256)) return;
      body.textContent = lines?.length ? lines.join('\n') : '没有可显示的文字';
      body.hidden = false;
      reveal.textContent = '隐藏识别文字';
    } finally { reveal.disabled = false; }
  });
  block.append(reveal, body);
  return block;
}

function advanced(item, callbacks, concealed) {
  const panel = section('文件', 'file');
  const paths = (item.paths || []).filter(Boolean);
  if (!concealed) {
    for (const path of paths) {
      panel.append(quiet(prefs.shield ? '路径已遮挡' : path));
      if (!prefs.shield) panel.append(action('复制路径', async () => {
        await navigator.clipboard.writeText(path);
        toast('路径已复制');
      }));
    }
  }
  panel.append(fields([['SHA-256', item.sha256], ['文件修改时间', !concealed ? fileModifiedDate(item) : '']]),
    action('复制 SHA-256', async () => {
      await navigator.clipboard.writeText(item.sha256);
      toast('SHA-256 已复制');
    }));
  if (concealed) return { panel };
  panel.append(...Object.entries(maintenanceLabels).map(([key, label]) =>
    action(label, () => maintainAssets(key, [item.sha256]))));
  const rescan = section('重新分析这张');
  const tools = node('div', 'viewer-actions');
  for (const [name, label] of rescanTasks) {
    if (!paths.length) continue;
    const control = action(label, async () => {
      control.disabled = true;
      try {
        const parameters = { path: paths[0], sha256: item.sha256, force: true, modelKey: callbacks.modelKey() };
        if (name === 'text-scan-one') parameters.orientationMode = 'four_way';
        await post('/api/jobs', { name, parameters });
        toast('已开始重新分析');
      } finally { control.disabled = false; }
    });
    tools.append(control);
  }
  rescan.append(tools, action('查看任务状态', callbacks.tasks));
  const raw = section('原始 EXIF', 'raw-exif', false);
  const rawFields = quiet('正在读取 EXIF…');
  raw.append(rawFields);
  panel.append(rescan, raw);
  return { panel, rawFields };
}

function peopleSection(item, callbacks) {
  const box = section('同图人物');
  const group = node('div', 'detail-people');
  for (const person of item.people) {
    const chip = action('', () => callbacks.person(person));
    if (person.coverUrl) {
      const img = node('img');
      img.src = mediaURL(person.coverUrl);
      img.alt = '';
      img.addEventListener('error', () => img.remove(), { once: true });
      chip.append(img);
    }
    chip.append(node('span', '', person.name));
    group.append(chip);
  }
  box.append(group);
  return box;
}

function similarSection(item, state, callbacks) {
  const panel = section('相似的图');
  if (state.loading) panel.append(quiet('正在找…'));
  else if (state.error) panel.append(quiet(state.error));
  else if (!state.items?.length) panel.append(quiet('没找到相似的图'));
  else {
    panel.append(action('并排对比', () => callbacks.compare([item, ...state.items])));
    const grid = node('div', 'detail-similar');
    for (const candidate of state.items) {
      const masked = prefs.shield && protectedItem(candidate);
      const preview = action('', () => callbacks.compare([item, candidate,
        ...state.items.filter(({ sha256 }) => sha256 !== candidate.sha256)]));
      const thumb = node('img');
      thumb.src = thumbnail(candidate.sha256);
      thumb.alt = '';
      thumb.classList.toggle('sensitive-thumb', masked);
      preview.append(thumb, node('span', '', masked ? '已遮挡的图片' : fileName(candidate)));
      grid.append(preview);
    }
    panel.append(grid);
  }
  return panel;
}

export function renderDetails(sidebar, item, { related, metadataReady, revealed }, callbacks) {
  const protectedMetadata = prefs.shield && (!metadataReady || protectedItem(item));
  sidebar.replaceChildren();
  const core = node('section', 'detail-section detail-core');
  core.append(node('h3', '', protectedMetadata ? '已遮挡的图片' : fileName(item) || '图片'));
  const overview = node('div', 'detail-overview');
  const renderOverview = ({ taken, color, elevation, summary }) => {
    const size = [assetSize(item), color].filter(Boolean).join(' · ');
    const place = item.metadata?.location_label;
    overview.replaceChildren(fields([
      taken ? ['拍摄时间', taken] : ['修改时间', fileModifiedDate(item)],
      ['分辨率 / 体积', size],
      ['拍摄地点', place, 'location-name'],
      ['海拔', elevation, 'location-name']
    ]));
    if (summary) overview.append(node('p', 'detail-capture-summary', summary));
  };
  if (!protectedMetadata) {
    renderOverview(photographyDetails(item));
    core.append(overview);
  }
  const organize = section('整理与备注', 'organize');
  const actions = node('div', 'detail-action-fields');
  actions.append(
    selectField('主分类', [['请选择主分类', ''], ...callbacks.categories().map(({ key, label }) => [label, key])],
      item.organization?.category || '', (category) => category && callbacks.classify(item.sha256, category)),
    selectField('手动隐私', [['恢复自动', 'clear'], ['安全', 'normal'], ['常规私密', 'nsfw'], ['本人隐私', 'private_self']],
      item.manualPrivacy || 'clear', (tag) => callbacks.privacy([item.sha256], tag)),
    action('找相似', () => callbacks.similar(item))
  );
  organize.append(actions);
  if (related) organize.append(similarSection(item, related, callbacks));
  if (item.people?.length && !protectedMetadata) organize.append(peopleSection(item, callbacks));
  if (!metadataReady) organize.append(quiet('正在读取详情…'));
  else if (protectedMetadata) organize.append(quiet('隐私遮挡开着，这张图的文字和文件信息先不显示'));
  else organize.append(noteEditor(item, callbacks));
  sidebar.append(core, organize);
  if (!metadataReady) return;

  const capture = section('拍摄与设备详情', 'capture');
  const captureFields = node('div', 'detail-capture-fields');
  capture.append(captureFields);
  const analyses = section('画面分析与标签', 'analysis');
  analyses.append(safetySummary(item, protectedMetadata), qualitySummary(item),
    ocrSummary(item, callbacks, !protectedMetadata || revealed));
  const florence = item.toolDetails?.find(({ id }) => id === 'florence-tagger');
  if (!protectedMetadata && florence?.tags?.length) {
    const objects = section('Florence-2 物体与场景');
    const tags = node('div', 'detail-tags');
    for (const { en, zh } of florence.tags) {
      tags.append(node('span', 'work-tag', zh ? zh + ' · ' + en : en));
    }
    objects.append(tags);
    analyses.append(objects);
  }
  if (!protectedMetadata && item.toolDetails?.some((tool) => tool.input_provenance)) {
    const diagnostics = section('技术信息');
    const tierNames = { original: '原图', hq_cache: '高清缓存', thumbnail: '缩略图' };
    for (const { label, input_provenance: input } of item.toolDetails) {
      if (!input) continue;
      const side = Math.max(input.source_width || 0, input.source_height || 0);
      const tier = input.source_tier === 'hq_cache' && side ? side + 'px 缓存' : tierNames[input.source_tier];
      const size = input.source_width && input.source_height
        ? ' · ' + input.source_width + '×' + input.source_height : '';
      const processed = size && (input.source_width !== input.processed_width ||
        input.source_height !== input.processed_height)
        ? ' · 处理 ' + input.processed_width + '×' + input.processed_height : '';
      diagnostics.append(quiet(label + '　输入：' + tier + size + processed));
    }
    analyses.append(diagnostics);
  }
  const { panel, rawFields } = advanced(item, callbacks, protectedMetadata);
  sidebar.append(capture, analyses, panel);

  if (protectedMetadata) {
    captureFields.append(quiet('隐私遮挡开着，拍摄信息先不显示'));
    return;
  }
  const renderCapture = (photo, status) => {
    captureFields.replaceChildren(fields(photo.fields));
    if (status) captureFields.append(quiet(status));
  };
  renderCapture(photographyDetails(item), '正在读取 EXIF…');
  const connected = () => capture.isConnected && callbacks.isCurrent(item.sha256);
  readExif(item.sha256).then((tags) => {
    if (!connected()) return;
    const photo = photographyDetails(item, tags);
    renderOverview(photo);
    renderCapture(photo, photo.fields.some(([, value]) => value) ? '' : '没有拍摄信息');
    const visible = Object.entries(tags).filter(([key]) => !prefs.shield || safeExif.has(key));
    rawFields.replaceWith(visible.length ? fields(visible) : quiet('没有可显示的原始 EXIF'));
  }).catch(() => {
    if (!connected()) return;
    renderCapture(photographyDetails(item), '原始 EXIF 读不出来');
    rawFields.textContent = '原始 EXIF 读不出来';
  });
}

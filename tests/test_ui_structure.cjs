const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

// Synthetic frontend acceptance checks for the graphite UI shell.
// No browser, network, database, or real image is used: the sources are read
// statically and the two pure selection/pagination helpers are executed in a
// sandbox with synthetic values.
const uiDir = path.join(__dirname, '..', 'archive', 'review-ui-v1');
const app = fs.readFileSync(path.join(uiDir, 'app.js'), 'utf8');
const index = fs.readFileSync(path.join(uiDir, 'index.html'), 'utf8');
const css = fs.readFileSync(path.join(uiDir, 'styles.css'), 'utf8');

function extractFunction(source, name) {
  const match = source.match(new RegExp(`function ${name}\\([^)]*\\) \\{[\\s\\S]*?\\n\\}`));
  assert(match, `app.js must define ${name}`);
  return match[0];
}

function runPure(source, name) {
  const context = {};
  vm.createContext(context);
  vm.runInContext(`${source}\n;globalThis.__fn = ${name};`, context);
  return context.__fn;
}

function runSandbox(preamble, functions, name) {
  const context = {};
  vm.createContext(context);
  vm.runInContext(`${preamble}\n${functions.join('\n')}\n;globalThis.__fn = ${name};`, context);
  return context.__fn;
}

// 1. Every element id that app.js resolves at load must exist exactly once.
const idsBlock = app.match(/const ids = \[([\s\S]*?)\];/);
assert(idsBlock, 'app.js must declare the ids array');
const appIds = [...idsBlock[1].matchAll(/'([^']+)'/g)].map((match) => match[1]);
const indexIds = [...index.matchAll(/id="([^"]+)"/g)].map((match) => match[1]);
const seen = new Set();
for (const id of indexIds) {
  assert(!seen.has(id), `index.html has a duplicate id: ${id}`);
  seen.add(id);
}
for (const id of appIds) {
  assert(seen.has(id), `index.html is missing id referenced by app.js: ${id}`);
}

// 2. Main navigation, collapsed maintenance, and persistent privacy controls.
for (const view of ['gallery', 'albums', 'review', 'tasks', 'output']) {
  assert(index.includes(`data-view="${view}"`), `index.html must expose data-view="${view}"`);
}
const mainNav = index.match(/<nav class="main-nav" aria-label="浏览相册">([\s\S]*?)<\/nav>/)[1];
assert.deepEqual([...mainNav.matchAll(/data-view="([^"]+)"/g)].map((match) => match[1]),
  ['gallery', 'albums', 'people', 'review']);
const toolsNav = index.match(/<details class="sidebar-overview sidebar-tools">([\s\S]*?)<\/details>/)[1];
assert.deepEqual([...toolsNav.matchAll(/data-view="([^"]+)"/g)].map((match) => match[1]),
  ['insights', 'output', 'tasks']);
const privacyBar = index.match(/<header class="privacy-bar"[^>]*>([\s\S]*?)<\/header>/)[1];
assert(privacyBar.includes('id="space-switch"') && privacyBar.includes('id="privacy-blur-toggle"'));
assert(index.includes('data-org-status="pending"'), 'organize workbench must keep its default pending tab');
assert(index.includes('data-gallery-classification="uncategorized"'), 'gallery must keep the default-uncategorized metric');
assert(index.includes('id="gallery-bulk-toolbar"'), 'gallery needs a dedicated bulk action bar id');
assert(!index.includes('id="category-nav"'), 'duplicate sidebar category entries must be removed');
assert(index.includes('id="detail-sidebar"'), 'detail info sidebar needs an id for collapse');
assert(index.includes('id="detail-basic"'), 'detail basic info needs a container');

// 3. Fully local: no external image, font, script, or stylesheet references.
const resources = [...index.matchAll(/(?:src|href)="([^"]+)"/g)].map((match) => match[1]);
const external = resources.filter((url) => /^(https?:)?\/\//i.test(url));
assert.equal(external.length, 0, `index.html must not reference external resources: ${external.join(', ')}`);
assert(!/@import/i.test(css), 'styles.css must not @import an external stylesheet');

// 4. Static CSS contract kept from the existing suite plus the graphite shell.
for (const [needle, label] of [
  ['[hidden] { display: none !important', 'hidden rule'],
  ['.gallery-media img { position: absolute', 'gallery thumbnail contain rule'],
  ['.image-stage img { position: absolute', 'review stage contain rule'],
  ['.shortcut-help', 'shortcut overlay style'],
  ['.progress-fill', 'review progress style'],
  ['.paint-selecting', 'drag-select style'],
  ['.organize-toolbar', 'organize toolbar style'],
  ['.scope-switch', 'gallery scope switch style'],
  ['.density-switch', 'thumbnail density switch style'],
  ['.info-density', 'independent information density style'],
  ['.filter-hint', 'hide-unanalyzed hint style'],
  ['.card-information', 'card information block style'],
  ['.chip.tone-none', 'neutral no-suggestion chip style'],
  ['.filter-group', 'grouped advanced filters style'],
  ['.card-menu', 'card overflow menu style'],
  ['.media-badge', 'media warning badge style'],
  ['.detail-primary-card', 'detail primary action card style'],
  ['#151515', 'graphite body background'],
  ['#1b1b1b', 'graphite sidebar background'],
  ['#242424', 'graphite floating surface'],
  ['prefers-reduced-motion', 'reduced motion handling'],
  ['object-fit: contain', 'uncropped thumbnail display'],
  ['.app-shell', 'sidebar shell grid'],
  ['.gallery-bulk-toolbar', 'fixed bulk bar style'],
  ['.card-line', 'single-line card summary style'],
  ['.analysis-tools', 'collapsible analysis tools style'],
  ['--thumb-width', 'shared thumbnail density variable']
]) {
  assert(css.toLowerCase().includes(needle.toLowerCase()), `styles.css missing ${label} (${needle})`);
}
assert(/\.gallery-media \{[^}]*overflow:\s*hidden/.test(css), 'gallery media must clip overflow');
assert(/grid-template-columns:\s*repeat\(auto-fill,\s*minmax\(min\(100%,\s*var\(--thumb-width\)\),\s*1fr\)\)/.test(css), 'grid must honor the shared thumbnail density variable');
assert(!/\.album-card\b/.test(css), 'removed album number cards must not leave dead CSS');

// 5. Feature wiring exists in app.js.
for (const needle of [
  'computeSelectionUi', 'syncGallerySelectUI', 'toggleGallerySelection',
  'applyGridFit', 'clearTemporaryReveal', 'gallery-select-toggle',
  'gallery-select-clear', 'detail-sidebar-toggle', 'help-open',
  "'用所选模型分析'", 'setGalleryClassification', 'renderGalleryScopeUI',
  'applyThumbDensity', 'thumbDensityKey', 'galleryCardMenu', 'renderItemCard',
  'cardPrimaryInfo', 'isVideoItem', 'openCardMenu', 'closeCardMenu', 'album-category-select',
  'applyInfoDensity', 'infoDensityKey', 'infoDensities', 'cardInformationNodes',
  'cardAnalysisSummary', 'cardAnalysisDetailRows', 'hideUnanalyzedFallbackText',
  'setHideUnanalyzed', 'renderHideUnanalyzedUI', 'libraryPreferenceKey', 'hideUnanalyzedKey'
]) {
  assert(app.includes(needle), `app.js missing feature wiring: ${needle}`);
}

// 5b. Refined structure: persistent scope toggle, density control, no per-card
//     summary wall, compact album category control, video/loading affordances.
for (const needle of [
  'data-gallery-scope="uncategorized"', 'data-thumb-density="medium"',
  'data-grid-fit="contain"', 'data-grid-fit="cover"', 'data-info-density="standard"', 'id="gallery-title"', 'id="album-category-select"',
  'id="sidebar-menu-toggle"', 'id="gallery-hide-unanalyzed"', 'id="gallery-hide-hint"',
  'id="gallery-hide-restore"', 'id="album-hide-unanalyzed"', 'id="album-hide-hint"',
  'id="detail-media-note"', 'id="detail-image-loading"', 'id="detail-quickmeta"',
  '搜索路径、摘要或标签'
]) {
  assert(index.includes(needle), `index.html missing refined element: ${needle}`);
}
assert(!index.includes('card-more'), 'per-card "更多信息与操作" wall must be removed');
assert(!index.includes('更多信息与操作'), 'per-card summary row label must be removed');
assert(!index.includes('album-cards'), 'duplicated album number cards must be removed');
assert(!index.includes('非自然语言'), 'permanent "非自然语言" wording must be removed from the toolbar');
assert(app.includes('视频'), 'video affordance wording must exist for unsupported video items');
assert(app.includes('暂不支持此类型的分析'), 'unsupported analysis must be explained without claiming preview is impossible');

// 6. Behavior: the pick controls are reachable as soon as selection mode starts,
//    even with zero selected; action buttons require a selection.
const selectionUi = runPure(extractFunction(app, 'computeSelectionUi'), 'computeSelectionUi');
assert.equal(selectionUi(0, false).selecting, false);
assert.equal(selectionUi(0, false).bulkVisible, false);
assert.equal(selectionUi(5, false).bulkVisible, false, 'no bulk bar while selection mode is off');
assert.equal(selectionUi(0, true).bulkVisible, true, 'pick controls appear as soon as select mode starts');
assert.equal(selectionUi(0, true).hasSelection, false, 'zero selected means no bulk action');
assert.equal(selectionUi(5, true).bulkVisible, true, 'bulk bar stays in select mode');
assert.equal(selectionUi(5, true).hasSelection, true, 'a selection enables bulk actions');
assert.equal(selectionUi(5, true).selecting, true, 'select mode adds the checkbox body class');

// 7. Behavior: pagination fallback still lands on the last valid page.
const lastValidOffset = runPure(extractFunction(app, 'lastValidOffset'), 'lastValidOffset');
assert.equal(lastValidOffset(0, 20), 0);
assert.equal(lastValidOffset(1, 20), 0);
assert.equal(lastValidOffset(20, 20), 0);
assert.equal(lastValidOffset(21, 20), 20);
assert.equal(lastValidOffset(60, 20), 40);
assert.equal(lastValidOffset(60, 60), 0);
assert.equal(lastValidOffset(61, 60), 60);
assert.equal(lastValidOffset(100, 100), 0);
assert.equal(lastValidOffset(101, 100), 100);

// 8. Behavior: scope labels stay user-facing and never leak internal statuses.
const scopeLabel = runPure(extractFunction(app, 'galleryScopeLabel'), 'galleryScopeLabel');
assert.equal(scopeLabel('uncategorized'), '未分类');
assert.equal(scopeLabel('categorized'), '已分类');
assert.equal(scopeLabel('all'), '全部内容');
assert.equal(scopeLabel(''), '未分类');

// 9. Behavior: extension based video detection (no fabricated codecs or durations).
const videoFn = runSandbox(
  `const videoExtensions = new Set(['.mov', '.mp4', '.avi']);`,
  ['itemExtension', 'isVideoItem'].map((name) => extractFunction(app, name)),
  'isVideoItem'
);
assert.equal(videoFn({ extension: '.MOV' }), true);
assert.equal(videoFn({ paths: ['clips/a.mp4'] }), true);
assert.equal(videoFn({ paths: ['photos/a.jpg'] }), false);
assert.equal(videoFn({ extension: '' }), false);

// 10. Behavior: card summary never presents a fallback "其他" as a model suggestion.
const cardInfo = runSandbox(
  `const fusionDomainLabels = { photo: '照片', artwork: '绘画', screenshot: '截图', document: '文档', mixed: '混合', unknown: '未知', other: '其他' };\n` +
  `const hideUnanalyzedFallbackText = '暂无分类建议';\n` +
  `function categoryLabel(key) { return { photo: '照片', other: '其他', human: '人体参考' }[key] || key || '未分类'; }\n` +
  `const videoExtensions = new Set(['.mov', '.mp4']);`,
  ['itemExtension', 'isVideoItem', 'organizationFor', 'contentStatusFor', 'meaningfulCategoryLabel', 'cardPrimaryInfo']
    .map((name) => extractFunction(app, name)),
  'cardPrimaryInfo'
);
assert.equal(cardInfo({ status: 'unsupported', extension: '.mov' }, 'gallery').text, '视频');
assert.equal(cardInfo({ status: 'unsupported', extension: '.txt' }, 'gallery').text, '暂不支持分析');
assert.equal(cardInfo({ status: 'classified', standard: { contentType: 'photo' } }, 'gallery').text, '照片 · 已确认');
assert.equal(cardInfo({ status: 'classified', model: { contentType: 'screenshot' } }, 'gallery').text, '建议 · 截图');
assert.equal(cardInfo({ status: 'classified', model: { contentType: 'other' } }, 'gallery').text, '已分类');
assert.equal(cardInfo({ contentStatus: 'pending', categorySource: 'fallback', hasSuggestion: false, category: 'other' }, 'organization').text, '暂无分类建议');
assert.equal(cardInfo({ contentStatus: 'pending', categorySource: 'fallback', hasSuggestion: false, category: 'other' }, 'organization').tone, 'none');
assert.equal(cardInfo({ contentStatus: 'classified', categorySource: 'model', hasSuggestion: true, category: 'photo', categoryLabel: '照片' }, 'organization').text, '建议 · 照片');
assert.equal(cardInfo({ contentStatus: 'classified', categorySource: 'manual', category: 'photo', categoryLabel: '照片' }, 'organization').text, '照片 · 已确认');
assert.equal(cardInfo({ contentStatus: 'pending', categorySource: 'model', hasSuggestion: true, category: 'photo', categoryLabel: '照片' }, 'organization').text, '建议 · 照片');

// 11. Behavior: partial vs complete analysis wording comes from real analysis states.
const analysisSummary = runPure(extractFunction(app, 'cardAnalysisSummary'), 'cardAnalysisSummary');
assert.equal(analysisSummary({ analysisStates: {} }), null, 'no installed models means no fabricated status');
assert.equal(analysisSummary({ analysisStates: { a: 'current', b: 'current' } }).text, '分析完成');
assert.equal(analysisSummary({ analysisStates: { a: 'current', b: 'not_run' } }).text, '已有部分结果');
assert.equal(analysisSummary({ analysisStates: { a: 'needs_rerun' } }).text, '已有部分结果');
assert.equal(analysisSummary({ analysisStates: { a: 'failed' } }).text, '已有部分结果');
assert.equal(analysisSummary({ analysisStates: { a: 'not_run' } }), null, 'queued-only content is not a result');

// 12. Behavior: key tags stay limited, readable and skip empty fallbacks.
const keyTags = runPure(extractFunction(app, 'cardKeyTags'), 'cardKeyTags');
assert.equal(JSON.stringify(keyTags({ model: { subjectTags: ['cat', 'unknown', 'dog'], purposeTags: ['wallpaper'] } })), JSON.stringify(['cat', 'dog', 'wallpaper']));
assert.equal(JSON.stringify(keyTags({ model: { subjectTags: [] } })), '[]');
assert.equal(JSON.stringify(keyTags({ model: { subjectTags: ['a', 'b', 'c', 'd'] } })), JSON.stringify(['a', 'b', 'c']));

// 13. Behavior: information density labels stay independent from thumbnail size names.
assert(!app.includes('data-info-density="small"') && !app.includes('data-info-density="large"'),
  'information density must not reuse the thumbnail 小/中/大 names');
assert(app.includes("const infoDensities = ['concise', 'standard', 'detailed']"));

// 14. Behavior: timing wording distinguishes processing vs inference, shows
//     the sample-count fallback under 10 items and never fabricates an average.
const timingText = runSandbox(
  'const state = { timings: { minSamples: 10 } };',
  ['timingUnitLabel', 'timingAverageText'].map((name) => extractFunction(app, name)),
  'timingAverageText'
);
const timingUnit = runSandbox(
  '',
  ['timingUnitLabel'].map((name) => extractFunction(app, name)),
  'timingUnitLabel'
);
assert.equal(timingUnit('processing'), '处理');
assert.equal(timingUnit('inference'), '推理');
assert.equal(timingText({ averageSeconds: 2.5, windowSize: 10, sampleCount: 12, unit: 'processing' }),
  '预估处理速度 2.5 秒/项（近 10 项）');
assert.equal(timingText({ averageSeconds: 1.2, windowSize: 10, sampleCount: 30, unit: 'inference' }),
  '预估推理速度 1.2 秒/项（近 10 项）');
assert.equal(timingText({ averageSeconds: null, sampleCount: 4, unit: 'processing' }),
  '有效处理样本 4/10，暂无速度估算');
assert.equal(timingText({ averageSeconds: null, sampleCount: 0 }), '');
assert.equal(timingText(null), '');
assert(app.includes('state.timings?.byKind?.[model.analysisKind]'), 'queue cards must index timing by model kind');
assert(app.includes('state.timings?.byTask?.[name]'), 'task form must index timing by task alias');
assert(app.includes('正在加载模型'), 'running job must be able to show the model-loading stage');
assert(app.includes('历史估算'), 'legacy line-interval samples must be labelled as historical estimates');
assert(!app.includes('state.timings.calibrate'), 'unknown timing stages must not be invented');

// 15. Failure diagnosis panel: Chinese reasons, current/historical split, and
//     read-only detail entry (no retry) are wired without per-card requests.
for (const needle of [
  'loadFailures', 'renderFailures', 'openFailureDetail', 'failureCategoryLabels',
  '/api/failures', '历史版本'
]) {
  assert(app.includes(needle) || index.includes(needle), `failure panel missing wiring: ${needle}`);
}
for (const id of ['failures-refresh', 'failures-summary', 'failures-groups', 'failures-advanced', 'failures-empty']) {
  assert(index.includes(`id="${id}"`), `index.html missing failure panel element: ${id}`);
}
const failureKind = runSandbox(
  `const analysisKindLabels = { wd_tagger: 'WD' };`,
  ['failureKindLabel'].map((name) => extractFunction(app, name)),
  'failureKindLabel'
);
assert.equal(failureKind('wd_tagger'), 'WD');
assert.equal(failureKind('wd_tagger') === '未知模型', false, 'known kinds must not fall back to unknown');

// 16. Bounded task history: honest counts, scope restoration, and terminal
//     states are wired without storing logs or images.
for (const needle of ['loadJobHistory', 'renderJobHistory', 'applyHistoryScope', '/api/jobs/history', '回到结果范围']) {
  assert(app.includes(needle), `task history missing wiring: ${needle}`);
}
for (const id of ['job-history-refresh', 'job-history-list', 'job-history-empty']) {
  assert(index.includes(`id="${id}"`), `index.html missing task history element: ${id}`);
}
const historyCounts = runPure(extractFunction(app, 'historyCountsLabel'), 'historyCountsLabel');
assert.equal(historyCounts({ countsKnown: false }), '逐项明细未知');
assert.equal(historyCounts({ countsKnown: true, successCount: 3, failureCount: 1, skippedCount: 2 }), '成功 3 · 失败 1 · 跳过 2');
const historyScope = runPure(extractFunction(app, 'historyScopeLabel'), 'historyScopeLabel');
assert.equal(historyScope({ classification: 'uncategorized', scope: 'active' }), '未分类 · 仅未归档');
assert.equal(historyScope({ classification: 'all', album: '旅行' }), '全部内容 · 相册 旅行');

// 17. Failed-scope retry: preview first, explicit start, no arbitrary SHA.
for (const needle of [
  'previewRetry', 'startRetry', 'renderRetryPreview', 'retryTaskOptions',
  '/api/jobs/retry/preview', '/api/jobs/retry'
]) {
  assert(app.includes(needle), `retry scope missing wiring: ${needle}`);
}
for (const id of ['retry-task', 'retry-classification', 'retry-album', 'retry-preview', 'retry-start', 'retry-include-risky', 'retry-result']) {
  assert(index.includes(`id="${id}"`), `index.html missing retry element: ${id}`);
}
assert(!app.includes('retryParameters().sha256'), 'retry must not send arbitrary SHAs');

// 18. Preflight: lightweight status before start, folded dependency detail,
//     and no start while a blocking problem is present.
for (const needle of ['loadPreflight', 'renderPreflight', '/api/preflight', 'preflightStatusLabels', 'task-preflight']) {
  assert(app.includes(needle), `preflight missing wiring: ${needle}`);
}
assert(index.includes('id="task-preflight"'), 'index.html must expose the preflight panel');
assert(app.includes("state.preflight?.blocking"), 'blocking preflight must gate the start button');


// 19. Theme switcher, Privacy Blur mode, Immersive Lightbox, and Command Palette.
for (const theme of ['graphite', 'midnight', 'paper']) {
  assert(index.includes(`data-theme-choice="${theme}"`), `index.html missing theme choice: ${theme}`);
  assert(css.includes(`body[data-theme="${theme}"]`), `styles.css missing theme block: ${theme}`);
}
for (const id of [
  'command-open', 'command-palette', 'command-input', 'command-list',
  'privacy-blur-toggle', 'privacy-blur-badge',
  'lightbox', 'lightbox-stage', 'lightbox-canvas', 'lightbox-image', 'lightbox-shield', 'lightbox-reveal',
  'detail-lightbox-open'
]) {
  assert(index.includes(`id="${id}"`), `index.html missing new feature element: ${id}`);
}
for (const needle of ['.privacy-shield', '.lightbox', '.command-palette', '.theme-switcher', '.card-lightbox-button']) {
  assert(css.includes(needle), `styles.css missing new feature rule: ${needle}`);
}
const checkSensitive = runPure(extractFunction(app, 'isSensitiveItem'), 'isSensitiveItem');
assert.equal(checkSensitive(null), false);
assert.equal(checkSensitive({ model: { sensitivity: 'normal' } }), false);
assert.equal(checkSensitive({ manualPrivacy: 'private_self' }), true);
assert.equal(checkSensitive({ fusion: { sensitivity: 'adult' } }), true);
assert.equal(checkSensitive({ fusion: { conflict: true } }), true);
assert.equal(checkSensitive({ analyses: { wd_tagger: { result: { rating: 'explicit' } } } }), true);
assert.equal(checkSensitive({ analyses: { nsfw_image_classifier: { result: { label: 'nsfw' } } } }), true);
for (const label of ['explicit', 'suggestive', 'safe']) {
  const result = { label, mediaKind: 'video', framesSampled: 6 };
  assert.equal(checkSensitive({
    extension: '.mp4', analyses: [{ analysisKind: 'nsfw_blue_eye_classifier', status: 'succeeded', result }]
  }), label !== 'safe');
}

const filterCmds = runPure(extractFunction(app, 'filterCommands'), 'filterCommands');
const sampleCmds = [
  { title: '切换隐私遮挡模式', subtitle: '模糊敏感缩略图', group: '隐私', keywords: 'privacy blur' },
  { title: '外观主题：暖纸浅色', subtitle: '浅色相册', group: '主题', keywords: 'paper light' }
];
assert.equal(filterCmds(sampleCmds, '').length, 2);
assert.equal(filterCmds(sampleCmds, 'privacy').length, 1);
assert.equal(filterCmds(sampleCmds, '浅色 主题').length, 1);
assert.equal(filterCmds(sampleCmds, 'nonexistent').length, 0);


// 20. Lightbox Pro (quick categories, privacy toggle, filmstrip) and Visual Insights / Duplicates Workbench.
assert(index.includes('data-view="insights"'), 'index.html must expose insights nav entry');
for (const id of [
  'lightbox-categories', 'lightbox-privacy-btn', 'lightbox-filmstrip',
  'insights-view', 'insights-kpi-grid', 'insights-year-chart', 'insights-category-bars', 'insights-format-bars',
  'duplicates-distance', 'duplicates-groups', 'duplicates-empty', 'duplicates-run-hash'
]) {
  assert(index.includes(`id="${id}"`), `index.html missing Lightbox Pro / Insights element: ${id}`);
}
for (const needle of ['.lightbox-filmstrip', '.lightbox-cat-pill', '.kpi-ring', '.year-chart', '.dup-group', '.dup-card.recommended']) {
  assert(css.includes(needle), `styles.css missing Lightbox Pro / Insights rule: ${needle}`);
}
for (const needle of ['loadInsights', 'renderInsights', 'loadDuplicates', 'renderDuplicates', 'renderLightboxFilmstrip', 'quickCategorizeInLightbox', '/api/insights', '/api/duplicates']) {
  assert(app.includes(needle), `app.js missing Lightbox Pro / Insights wiring: ${needle}`);
}
const covPct = runPure(extractFunction(app, 'computeCoveragePercent'), 'computeCoveragePercent');
assert.equal(covPct(0, 0), 0);
assert.equal(covPct(50, 200), 25);
assert.equal(covPct(300, 200), 100);


// 21. Category-first Review triage, Batch Contact-Sheet Confirm, Real-schema Privacy Blur,
//     Gallery Quick-Filter Ribbon, and Visual Album Cover Strip.
for (const id of [
  'review-mode-single', 'review-mode-batch', 'review-batch-panel', 'review-single-workspace',
  'review-triage-question', 'review-fast-confirm', 'review-category-grid', 'review-toggle-private',
  'review-evidence-drawer', 'review-expert-drawer', 'review-privacy-shield', 'detail-privacy-shield',
  'batch-buckets', 'batch-grid', 'batch-confirm-btn', 'gallery-quick-filters', 'gallery-qf-conflict',
  'gallery-confirm-suggested', 'detail-quick-categories', 'album-cover-strip'
]) {
  assert(index.includes(`id="${id}"`), `index.html missing Sprint 2 element: ${id}`);
}
for (const needle of ['/api/review/fast-confirm', '/api/review/batch-suggestions', 'fastConfirmCurrentReview', 'confirmBatchSelected', 'renderDetailQuickCategories', 'syncQuickFilterRibbon']) {
  assert(app.includes(needle), `app.js missing Sprint 2 wiring: ${needle}`);
}
assert.equal(checkSensitive({ projection: { projectedSensitivity: 'normal', conflicts: [] } }), false);
assert.equal(checkSensitive({ projection: { projectedSensitivity: 'adult' } }), true);
assert.equal(checkSensitive({ projection: { projectedSensitivity: 'financial' } }), true);
assert.equal(checkSensitive({ projection: { projectedSensitivity: 'normal', conflicts: ['visual_adult_not_general'] } }), true);
assert.equal(checkSensitive({ projection: { sources: { ocrPrivacy: ['bank_card'] } } }), true);
assert.equal(checkSensitive({ model: { sensitivity: 'normal', privacySignals: ['phone_number'] } }), true);
assert.equal(checkSensitive({ specialized: { rating: 'questionable' } }), true);
assert.equal(checkSensitive({ specializedAnalyses: [{ analysisKind: 'nsfw_image_classifier', status: 'succeeded', result: { label: 'nsfw' } }] }), true);

const sugCat = runPure(extractFunction(app, 'suggestedCategoryForItem'), 'suggestedCategoryForItem');
assert.equal(sugCat({ organization: { category: 'screenshot' } }), 'screenshot');
assert.equal(sugCat({ model: { contentType: 'artwork' } }), 'artwork');
assert.equal(sugCat({ model: { contentType: 'mixed' } }), 'other');
assert.equal(sugCat({}), 'other');


// 22. Semantic Search Mode, Smart Collections (zero-shot custom themes), and Inline Video Player.
for (const id of [
  'search-mode-keyword', 'search-mode-semantic',
  'smart-collections-section', 'smart-collection-toggle-form', 'smart-collections-list',
  'smart-collection-form', 'smart-collection-name', 'smart-collection-query',
  'detail-video', 'lightbox-video'
]) {
  assert(index.includes(`id="${id}"`), `index.html missing Sprint 3 element: ${id}`);
}
for (const needle of ['/api/semantic-search', '/api/semantic-status', '/api/smart-collections', 'loadSmartCollections', 'openSmartCollection', 'setGallerySearchMode']) {
  assert(app.includes(needle), `app.js missing Sprint 3 wiring: ${needle}`);
}

// Space choice uses the URL first, then the saved preference, then 常规.
const spaceControl = index.match(/<div id="space-switch"[\s\S]*?<\/div>/)[0];
assert.deepEqual([...spaceControl.matchAll(/data-space="([^"]+)"[^>]*>([^<]+)/g)]
  .map(([, key, label]) => [key, label]), [['sfw', '常规'], ['nsfw', '私密'], ['all', '全部']]);
const readSpace = runSandbox(
  `const spaces = new Set(['sfw', 'nsfw', 'all']);
   const spaceKey = 'image-library-space';
   let preference = null;
   const localStorage = { getItem: () => preference };
   function choose(query, saved) { preference = saved; return routeSpace(query); }`,
  [extractFunction(app, 'routeSpace')],
  'choose'
);
assert.equal(readSpace(new URLSearchParams(), null), 'sfw');
assert.equal(readSpace(new URLSearchParams(), 'nsfw'), 'nsfw');
assert.equal(readSpace(new URLSearchParams('space=sfw'), 'nsfw'), 'sfw');
assert.equal(readSpace(new URLSearchParams('space=all'), 'nsfw'), 'all');
assert.equal(readSpace(new URLSearchParams('space=unknown'), 'unknown'), 'sfw');

const browseModes = [...index.matchAll(/<button[^>]+data-browse="([^"]+)"[^>]*>([^<]+)/g)]
  .map(([, key, label]) => [key, label]);
assert.deepEqual(browseModes, [['grid', '网格'], ['timeline', '时间'], ['list', '清单']]);
for (const id of ['gallery-browse-count', 'gallery-load-more', 'gallery-year-links',
  'gallery-timeline', 'gallery-page-number', 'gallery-filter-count']) {
  assert(index.includes('id="' + id + '"'), 'missing gallery browse control ' + id);
}
assert(app.includes("rootMargin: '600px 0px'"));
assert(app.includes("scrollIntoView({ block: 'center'"));
assert(css.includes('content-visibility: auto'));
assert.equal(checkSensitive({
  projection: { projectedSensitivity: 'normal', sources: { ocrPrivacyClues: ['phone_number_candidate'] } },
  analyses: [{ analysisKind: 'text_safety_ocr', status: 'succeeded', tags: ['ocr:privacy:phone_number_candidate'] }]
}), false, 'a weak OCR clue remains visible in details without blurring the card');

const textPrivacy = runPure(extractFunction(app, 'hasTextPrivacy'), 'hasTextPrivacy');
assert.equal(textPrivacy({ manualPrivacy: 'normal', projection: { sources: { ocrPrivacyClues: ['phone_number_candidate'] } } }), true);
assert.equal(textPrivacy({ model: { privacySignals: ['none'] } }), false);

console.log('UI structure and selection behavior checks passed');


const v2 = fs.readFileSync(path.join(__dirname, '../review-ui-v2/index.html'), 'utf8');
const browseStrip = v2.split('data-flyout="browse"')[1].split('data-flyout="sort"')[0];
const sortStrip = v2.split('data-flyout="sort"')[1].split('<span class="rail-sep">')[0];
assert.deepEqual([...browseStrip.matchAll(/data-browse="([^"]+)"/g)].map((match) => match[1]),
  ['grid', 'timeline', 'list', 'overview']);
assert(!browseStrip.includes('data-sort=') && !browseStrip.includes('id="sort-dir-btn"'));
assert.deepEqual([...sortStrip.matchAll(/data-sort="([^"]+)"/g)].map((match) => match[1]),
  ['taken', 'mtime', 'name', 'aesthetic', 'size']);
assert(!sortStrip.includes('data-browse=') && sortStrip.includes('id="sort-dir-btn"'));

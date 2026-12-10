const fieldLabels = {
  contentType: '一级分类', captureType: '获取方式', visualMedium: '视觉媒介',
  artworkPresence: '绘画存在',
  sensitivity: '敏感性质', realPerson: '真人状态', purposeTags: '用途标签',
  subjectTags: '主体标签', sceneTags: '场景标签', documentTags: '文档标签',
  uiTags: '界面标签', privacySignals: '隐私线索', qualityTags: '质量标签',
  artworkTags: '绘画标签'
};
const scalarFields = ['contentType', 'captureType', 'visualMedium', 'artworkPresence', 'sensitivity', 'realPerson'];
const tagFields = ['purposeTags', 'subjectTags', 'sceneTags', 'documentTags', 'uiTags', 'privacySignals', 'qualityTags', 'artworkTags'];
const privacyLabels = { normal: '已确认常规', nsfw: '常规私密', private_self: '本人隐私' };
const privacyMenuLabels = { nsfw: '标为常规私密', private_self: '标为本人隐私', normal: '确认为常规' };
const ocrLabels = {
  dense_text: '文字密集', text_present: '检测到文字',
  'text_amount:low': '少量文字', 'text_amount:medium': '中等文字量', 'text_amount:dense': '文字密集',
  'region_count:few': '少量文字区域', 'region_count:moderate': '多个文字区域', 'region_count:many': '大量文字区域',
  'script:cjk': '中日韩文字', 'script:latin': '拉丁字母', 'script:mixed': '中日韩/拉丁混合', 'script:other': '数字或其他文字',
  conversation: '对话内容', email_address: '电子邮箱',
  credential_value: '凭证内容',
  phone_number_candidate: '电话号码候选', bank_card: '银行卡号', identity_number: '身份证号',
  address: '地址信息', account_identifier: '账户标识', credential: '凭据/密码',
  adult_text_candidate: '成人内容文字', sexual_services: '成人服务文字', sexual_conversation: '成人对话文字',
  explicit_service: '成人服务文字', explicit_anatomy: '成人身体词汇', sexual_activity: '性行为文字'
};
const wdRatingLabels = { general: '普通', sensitive: '敏感', questionable: '可疑', explicit: '露骨', unknown: '未知' };
const appHistoryKey = 'image-library-console';
const savedViewsKey = 'image-library-console-views';
const advancedPanelKey = 'image-library-console-advanced';
const autoAdvanceKey = 'image-library-console-auto-advance';
const pageSizeKey = 'image-library-console-page-size';
const thumbDensityKey = 'image-library-console-thumb-density';
const gridFitKey = 'image-library-gallery-grid-fit';
const infoDensityKey = 'image-library-console-info-density';
const hideUnanalyzedKey = 'image-library-console-hide-unanalyzed';
const themeKey = 'image-library-console-theme';
const themeChoices = ['graphite', 'midnight', 'paper'];
const privacyBlurKey = 'image-library-console-privacy-blur';
const spaceKey = 'image-library-space';
const spaces = new Set(['sfw', 'nsfw', 'all']);
const spaceEndpoints = /^\/api\/(?:stats|overview|gallery|albums|places|events|people|dates|insights|semantic-search|similar|duplicates|archive\/(?:items|batches\/\d+)|organization(?:\/counts)?|review\/batch-suggestions|items(?:\/[0-9a-f]{64}(?:\/(?:visual-similar|ocr-snippets|exif))?)?|smart-collections\/\d+\/items)$/;
const pageSizes = [60, 120, 200];
const browseModes = ['grid', 'timeline', 'list'];
const browseKey = 'image-library-gallery-browse';
const gridBatchSize = 72;
const thumbDensities = ['small', 'medium', 'large'];
const infoDensities = ['concise', 'standard', 'detailed'];
const hideUnanalyzedFallbackText = '暂无分类建议';
const analysisKindLabels = {
  general_vision_classifier: '通用视觉', general_dense_tagger: 'RAM++',
  important_tag_summary: '重要摘要', wd_tagger: 'WD',
  adult_semantic_captioner: 'JoyCaption', text_safety_semantics: '文本安全语义',
  text_privacy_semantics: '隐私语义', text_safety_ocr: 'OCR',
  explicit_region_detector: 'NudeNet', nsfw_image_classifier: 'Marqo',
  nsfw_blue_eye_classifier: 'Blue-Eye 高清安全复核',
  vlm_safety_arbiter: 'Qwen3.6 争议图终审',
  nsfw_secondary_classifier: 'Freepik 安全复核',
  aesthetic_quality: 'Aesthetic V2.5', face_detection: 'InsightFace'
};
const analysisStateLabels = {
  current: '已完成', needs_rerun: '需重跑', failed: '失败', not_run: '未分析'
};
const failureCategoryLabels = {
  missing_file: '文件缺失', decode: '解码失败', environment_config: '环境/配置',
  inference: '推理失败', unknown: '未知失败'
};
const taskStatusLabels = {
  running: '运行中', succeeded: '已完成', failed: '失败', stopped: '已停止',
  interrupted: '中断待核实', unverified: '状态待核实'
};
const preflightStatusLabels = { runnable: '可运行', needs_attention: '需处理', unknown: '信息不全' };
const preflightStateLabels = { ok: '正常', missing: '缺失', unknown: '未知', unavailable: '不可用' };
const retryTaskOptions = {
  retry: '通用分类错误', 'ram-tagger': 'RAM++ 密集标签', 'wd-tagger': 'WD 标签',
  joycaption: 'JoyCaption 语义', 'text-scan': 'OCR 文字识别',
  'text-semantics': '文本安全 + 隐私语义', 'nudenet-scan': 'NudeNet 显式部位',
  'marqo-nsfw': 'Marqo 全图 NSFW', 'blue-eye-nsfw': 'Blue-Eye 高清安全复核',
  'vlm-safety-arbiter': 'Qwen3.6 争议图终审',
  'freepik-nsfw': 'Freepik 通用安全复核',
  'photo-safety': '照片安全（两套模型）'
};
const videoExtensions = new Set([
  '.mov', '.mp4', '.m4v', '.avi', '.mkv', '.webm', '.wmv', '.flv',
  '.3gp', '.3g2', '.mts', '.m2ts', '.mpg', '.mpeg', '.ogv', '.ts'
]);
const galleryDefaults = {
  album: '', classification: 'all', status: 'all', contentType: '', artworkPresence: '',
  manualArtwork: '', manualPrivacy: '', nsfwLevel: '', location: '', camera: '', hasGps: '', sourceApp: '',
  sort: 'taken_desc', model: '', modelStatus: 'all', evidenceTag: '', search: ''
};
const galleryControlIds = {
  album: 'gallery-album', classification: 'gallery-classification', status: 'gallery-status',
  contentType: 'gallery-type',
  artworkPresence: 'gallery-artwork-presence', manualArtwork: 'gallery-manual-artwork',
  manualPrivacy: 'gallery-privacy', nsfwLevel: 'gallery-nsfw', location: 'gallery-location', camera: 'gallery-camera', hasGps: 'gallery-gps', sourceApp: 'gallery-source-app',
  sort: 'gallery-sort', model: 'gallery-model', modelStatus: 'gallery-model-status',
  evidenceTag: 'gallery-tag', search: 'gallery-search'
};
const filterDefaultsByElement = {
  'gallery-album': '', 'gallery-classification': 'all', 'gallery-status': 'all',
  'gallery-type': '', 'gallery-artwork-presence': '',
  'gallery-manual-artwork': '', 'gallery-privacy': '', 'gallery-nsfw': '', 'gallery-location': '', 'gallery-camera': '', 'gallery-gps': '', 'gallery-source-app': '',
  'gallery-sort': 'taken_desc', 'gallery-model': '',
  'gallery-model-status': 'all', 'gallery-tag': '', 'gallery-search': ''
};
const builtinViews = [
  { name: '未人工 artwork', controls: { manualArtwork: 'unset' } },
  { name: '绘画为主体', controls: { artworkPresence: 'dominant' } },
  { name: '敏感冲突', controls: { conflict: '1' } },
  { name: '本人隐私', controls: { manualPrivacy: 'private_self' } },
  { name: '真人参考·NSFW 候选', controls: { contentType: 'photo', evidenceTag: 'marqo:nsfw' } },
  { name: '截图候选', controls: { contentType: 'screenshot' } },
  { name: 'meme 候选', controls: { evidenceTag: 'vision:purpose:meme' } },
  { name: '绘画·露骨候选', controls: { contentType: 'artwork', model: 'wd_tagger', evidenceTag: 'wd:rating:explicit' } },
  { name: '通用模型需重跑', controls: { model: 'general_vision_classifier', modelStatus: 'needs_rerun' } },
  { name: 'OCR 未分析', controls: { model: 'text_safety_ocr', modelStatus: 'not_run' } },
  { name: 'WD 未分析', controls: { model: 'wd_tagger', modelStatus: 'not_run' } },
  { name: 'adult 敏感候选', controls: { evidenceTag: 'vision:sensitivity:adult' } }
];
const artworkActionLabels = {
  artwork: '设为 artwork', not_artwork: '排除 artwork',
  accept_model: '接受模型判断', clear: '恢复模型判断'
};
const fusionDomainLabels = {
  photo: '照片', screenshot: '截图', artwork: '绘画',
  document: '文档', mixed: '混合', unknown: '未知', other: '其他'
};
const fusionConflictLabels = {
  visual_adult_not_general: '视觉模型判成人，通用模型未判',
  screenshot_visual_adult: '截图检测到视觉成人内容，通用未判',
  general_adult_without_visual: '通用判成人但无视觉证据',
  screenshot_context_adult: '截图通用判成人（可能来自文字或语境）',
  ocr_privacy_not_general: 'OCR 命中隐私规则但通用未判',
  wd_adult_not_general: 'WD 判敏感但通用未判'
};
const crossFilterLabels = {
  marqo_gray_wd_general: '灰区中可能误报',
  marqo_gray_wd_sensitive: '灰区中确认敏感',
  marqo_sfw_wd_nsfw: '整图漏判的敏感内容',
  marqo_sfw_freepik_nsfw: 'Marqo 漏检候选',
  both_nsfw: '双模型一致敏感',
  marqo_only_freepik_neutral: '仅 Marqo 报警',
  freepik_low: 'Freepik 低风险提示',
  vlm_arbiter_pending: '待审分歧',
  vlm_arbiter_safe: '终审正常',
  vlm_arbiter_suggestive: '终审偏敏',
  vlm_arbiter_explicit: '终审高敏',
  marqo_sfw_blue_eye_explicit: 'Marqo 漏检候选（高敏）',
  marqo_sfw_blue_eye_suggestive: 'Marqo 漏检候选（偏敏）',
  marqo_sfw_blue_eye_nsfw: 'Marqo 漏检候选',
  both_marqo_blue_eye_nsfw: '双模型一致敏感',
  marqo_only_blue_eye_safe: '仅 Marqo 报警',
  aesthetic_best_sharp: '观感好且清晰',
  aesthetic_low_blurry: '观感偏低或模糊',
  has_face: '检测到人脸',
  portrait_best: '优质人像',
  portrait_blurry: '模糊人像',
  has_ocr_text: '含有文字',
  ocr_with_nsfw: '含文字且有敏感信号'
};
const queueKindTasks = {
  general_dense_tagger: 'ram-tagger',
  important_tag_summary: 'ram-tagger',
  wd_tagger: 'wd-tagger',
  adult_semantic_captioner: 'joycaption',
  text_safety_ocr: 'text-scan',
  text_safety_semantics: 'text-semantics',
  text_privacy_semantics: 'text-semantics',
  explicit_region_detector: 'nudenet-scan',
  nsfw_image_classifier: 'marqo-nsfw',
  nsfw_blue_eye_classifier: 'blue-eye-nsfw',
  vlm_safety_arbiter: 'vlm-safety-arbiter',
  nsfw_secondary_classifier: 'freepik-nsfw',
  aesthetic_quality: 'aesthetic-scan',
  face_detection: 'face-scan'
};
const taskOptions = {
  doctor: [], scan: [], test: [],
  'semantic-index': ['limit', 'performance'],
  'zero-shot-triage': [],
  ingest: ['performance'],
  'hq-cache-build': ['scope', 'limit', 'extension', 'performance'],
  'ocr-semantic-index': ['limit', 'performance', 'force'],
  'clipstral-index': ['mediaMode', 'scope', 'limit', 'performance', 'clipstralForce'],
  preview: ['previewLimit'],
  classify: ['album', 'limit', 'depth', 'extension'],
  'classify-random': ['album', 'limit', 'depth', 'extension'],
  heic: ['album', 'limit', 'depth'],
  retry: ['album', 'limit', 'depth', 'extension'],
  'wd-tagger': ['album', 'scope', 'limit', 'model', 'extension', 'performance'],
  'joycaption-install': [],
  joycaption: ['album', 'scope', 'limit', 'extension'],
  'ram-tagger': ['album', 'scope', 'limit', 'extension'],
  'ram-install': [],
  'text-scan': ['album', 'scope', 'limit', 'extension', 'ocrMaxSide', 'gpuLimit', 'performance'],
  'text-scan-random': ['album', 'scope', 'limit', 'extension', 'ocrMaxSide', 'gpuLimit', 'performance'],
  'text-semantics': ['album', 'scope', 'limit', 'extension'],
  'text-semantics-random': ['album', 'scope', 'limit', 'extension'],
  'photo-safety': ['album', 'scope', 'limit', 'extension', 'gpuLimit'],
  'nudenet-scan': ['album', 'scope', 'limit', 'extension', 'gpuLimit'],
  'marqo-nsfw': ['album', 'scope', 'limit', 'extension', 'gpuLimit', 'performance'],
  'blue-eye-nsfw': ['album', 'scope', 'blueEyeMedia', 'limit', 'extension', 'gpuLimit', 'performance'],
  'vlm-safety-arbiter': ['scope', 'limit', 'disputeMode', 'vlmForce'],
  'freepik-nsfw': ['album', 'scope', 'limit', 'extension', 'gpuLimit', 'performance'],
  'aesthetic-scan': ['scope', 'limit', 'performance'],
  'face-scan': ['scope', 'limit', 'performance'],
  'classify-one': [], 'wd-tagger-one': [], 'ram-tagger-one': []
};
const state = {
  token: '', config: null, taxonomy: null, view: 'gallery', space: 'sfw',
  filters: { crossFilter: '' },
  gallery: {
    items: [], total: 0, offset: 0, limit: 60, selected: new Set(),
    browse: 'grid', timeBasis: 'taken', batches: [], nextCursor: null, restoreBatches: 1, loadingMore: false,
    timeline: null, sort: 'taken_desc',
    classification: 'uncategorized', selectMode: false, hideUnanalyzed: false,
    hasNote: false, color: '', date: { source: 'metadata', year: '', month: '', unknown: false },
    painting: null, paintScrollTimer: null, paintScrollSpeed: 0
  },
  output: {
    mode: 'album', category: '', classification: 'categorized', target: '', scope: 'all',
    excludeGrayFalsePositives: false, includeWdMissedNsfw: false, preferVlmArbiter: false, planRequest: 0,
    plan: null, planId: '', selected: new Set()
  },
  organize: {
    items: [], total: 0, offset: 0, limit: 60, status: 'pending', category: '',
    search: '', selected: new Set()
  },
  albums: { cards: [], items: [], total: 0, offset: 0, limit: 60, category: '', search: '',
    date: { source: 'metadata', year: '', month: '', unknown: false } },
  evidenceTags: [], evidenceTagValues: new Set(),
  detail: null, detailImageObjectUrl: '', detailZoom: 'fit',
  queue: 'open', items: [], total: 0, selected: 0, offset: 0, limit: 50, search: '',
  imageLoadSequence: 0, imageObjectUrl: '', jobStatus: 'idle', jobTimer: null, albumTimer: null,
  timings: {}, failures: null, jobHistory: [], retry: { preview: null }, preflight: null,
  undoStack: [], toastUndo: null, reviewTiming: [], savedViews: [],
  infoDensity: 'standard',
  theme: 'graphite',
  privacyBlur: true,
  revealedShas: new Set(),
  lightbox: { open: false, items: [], index: 0, zoom: 1, fit: true, panX: 0, panY: 0, drag: null, objectUrl: '', loadSeq: 0 },
  commandPalette: { open: false, activeIndex: 0, items: [] },
  insights: null,
  duplicates: null,
  reviewMode: 'single',
  batchTriage: { queue: 'open', category: '', data: null, excluded: new Set() },
  searchMode: 'keyword',
  semanticStatus: null,
  smartCollections: { list: [], activeId: null },
  ignoreSelectorChangeUntil: 0,
  archive: {
    batches: [], batch: null, selected: new Set(), categories: [], categoryFilter: '',
    categoryCounts: {}, itemOffset: 0, itemTotal: 0, itemLimit: 60,
    itemFilters: { search: '', tag: '', sensitivity: '', conflict: false, manualPrivacy: '' }
  }
};
const ids = [
  'library-name', 'shutdown', 'metric-unique', 'metric-pending', 'metric-error', 'metric-uncategorized', 'metric-categorized',
  'metric-review', 'metric-paths', 'gallery-album', 'gallery-status', 'gallery-type', 'gallery-artwork-presence', 'gallery-manual-artwork', 'gallery-sort',
  'gallery-model', 'gallery-model-status', 'gallery-tag', 'gallery-tag-options', 'gallery-search', 'gallery-refresh', 'gallery-count', 'gallery-grid', 'gallery-empty',
  'gallery-date', 'gallery-has-note', 'gallery-browse-count', 'gallery-grid-options',
  'gallery-view', 'gallery-quick-filters', 'gallery-timeline', 'gallery-timeline-options', 'gallery-year-links',
  'gallery-pager', 'gallery-more', 'gallery-load-more', 'gallery-filter-count',
  'gallery-page-size', 'gallery-page-number',
  'gallery-saved-view', 'gallery-view-save', 'gallery-view-delete', 'gallery-more-toggle', 'gallery-advanced', 'gallery-conflict', 'gallery-privacy', 'gallery-nsfw',
  'gallery-location', 'gallery-camera', 'gallery-gps', 'gallery-source-app',
  'gallery-bulk-privacy',
  'gallery-active-filters', 'gallery-filter-chips', 'gallery-clear-filters',
  'gallery-select-page', 'gallery-select-all-filter', 'gallery-output-selected', 'gallery-selection-count', 'gallery-accept-artwork-model', 'gallery-set-artwork', 'gallery-set-not-artwork', 'gallery-clear-artwork',
  'gallery-bulk-toolbar',
  'gallery-classification', 'gallery-org-category', 'gallery-org-categorize', 'gallery-org-reopen',
  'output-mode', 'output-category', 'output-classification', 'output-nsfw', 'output-exclude-gray-false-positives', 'output-include-wd-missed-nsfw', 'output-prefer-vlm-arbiter', 'output-target', 'output-scope', 'output-summary', 'output-selected-count',
  'output-plan', 'output-execute', 'output-plan-summary', 'output-result',
  'task-classification', 'task-dispute-mode', 'task-vlm-force',
  'gallery-previous', 'gallery-next', 'queue', 'search', 'queue-list', 'queue-count', 'review-panel',
  'review-progress-fill', 'review-progress-text', 'review-auto-advance',
  'detail-back', 'detail-path', 'detail-full-path', 'detail-text-privacy', 'detail-text-clues', 'detail-text-evidence', 'detail-resolution', 'detail-viewer', 'detail-image', 'detail-image-error',
  'detail-retry-image', 'detail-fit', 'detail-actual', 'detail-zoom-out', 'detail-zoom-in', 'detail-zoom-label',
  'detail-review', 'detail-copy-path', 'detail-copy-sha', 'detail-artwork-check', 'detail-artwork-source', 'detail-artwork-clear', 'detail-privacy-actions', 'detail-privacy-source', 'detail-classify', 'detail-ram', 'detail-wd', 'detail-ocr',
  'detail-joycaption', 'detail-nudenet', 'detail-marqo', 'detail-refresh', 'detail-job-status', 'detail-job-actions',
  'detail-view-task', 'detail-cancel-task', 'detail-sha', 'detail-metadata',
  'detail-memory-note', 'detail-memory-save', 'detail-memory-clear', 'detail-memory-status',
  'detail-similar', 'similar-panel', 'similar-status', 'similar-list', 'similar-select', 'similar-close',
  'empty-state', 'review-image', 'image-error', 'paths', 'reasons', 'model-tags', 'model-summary',
  'confidence', 'wd-block', 'wd-tags', 'wd-meta', 'ocr-block', 'ocr-tags', 'ocr-meta',
  'nudenet-block', 'nudenet-tags', 'nudenet-meta', 'marqo-block', 'marqo-tags', 'marqo-meta',
  'wd-current', 'approve', 'edit-standard', 'defer', 'standard-form', 'scalar-fields', 'tag-fields',
  'custom-tags', 'summary', 'note', 'reset-model', 'cancel-edit', 'decision-banner',
  'completed-actions', 'reopen', 'previous-page', 'next-page', 'retry-image', 'toast', 'toast-message', 'toast-undo',
  'shortcut-help', 'shortcut-close',
  'task-form', 'task-name', 'task-model', 'task-album', 'task-limit', 'task-depth', 'task-extension',
  'task-ocr-max-side', 'task-gpu-limit', 'task-preview-limit', 'task-performance', 'task-force',
  'task-media-mode', 'task-clipstral-force', 'task-blue-eye-media',
  'task-command', 'task-run', 'task-cancel', 'job-title', 'job-meta', 'job-log', 'task-note',
  'task-scope',
  'queue-cards', 'queue-refresh', 'legacy-queue-drawer', 'legacy-queue-summary', 'legacy-queue-cards',
  'failures-refresh', 'failures-summary', 'failures-groups', 'failures-advanced', 'failures-empty',
  'job-history-refresh', 'job-history-list', 'job-history-empty',
  'retry-task', 'retry-classification', 'retry-album', 'retry-preview', 'retry-start',
  'retry-include-risky', 'retry-risky-wrap', 'retry-result', 'task-preflight',
  'archive-summary', 'archive-refresh', 'archive-batches', 'archive-empty', 'archive-detail-body',
  'archive-categories', 'archive-dialog', 'archive-dialog-form', 'archive-dialog-category',
  'archive-dialog-name', 'archive-dialog-root', 'archive-dialog-count', 'archive-dialog-cancel',
  'archive-items-search', 'archive-items-tag', 'archive-tag-options', 'archive-items-sensitivity',
  'archive-items-privacy', 'archive-items-conflict', 'archive-items-clear', 'archive-items-status',
  'archive-previous', 'archive-next', 'archive-operations', 'archive-batch-items',
  'archive-detail-name', 'archive-detail-meta', 'archive-items', 'archive-exclude', 'archive-execute',
  'archive-restore-selected', 'archive-restore-all', 'archive-delete',
  'org-count-pending', 'org-count-deferred', 'org-count-done', 'org-count-all',
  'organize-category', 'organize-search', 'organize-refresh', 'organize-select-page',
  'organize-selection-count', 'organize-category-select', 'organize-categorize', 'organize-complete',
  'organize-defer', 'organize-reopen', 'organize-count', 'organize-grid', 'organize-empty',
  'organize-previous', 'organize-next',
  'people-section', 'people-summary', 'people-pinned-empty', 'people-grid',
  'people-other', 'people-other-summary', 'people-other-grid', 'people-hidden', 'people-hidden-summary', 'people-hidden-grid',
  'album-title', 'album-summary', 'album-refresh', 'album-search', 'album-view-title', 'album-category-select',
  'album-cover-strip', 'album-grid', 'album-empty', 'album-previous', 'album-next', 'album-date',
  'detail-organization-source', 'detail-organization-category', 'detail-organization-categorize',
  'detail-organization-reopen',
  'gallery-select-toggle', 'gallery-select-clear', 'detail-basic', 'detail-sidebar',
  'gallery-hide-unanalyzed', 'gallery-hide-hint', 'gallery-hide-hint-text',
  'gallery-hide-restore', 'gallery-hide-clear-selection',
  'album-hide-unanalyzed', 'album-hide-hint', 'album-hide-hint-text', 'album-hide-restore',
  'detail-sidebar-toggle', 'detail-layout', 'help-open', 'gallery-title',
  'sidebar-menu-toggle', 'sidebar-nav', 'detail-image-loading', 'detail-media-note', 'detail-image-error-text',
  'detail-quickmeta', 'detail-summary-line', 'analysis-tools',
  'command-open', 'privacy-blur-toggle', 'privacy-blur-badge', 'detail-lightbox-open',
  'lightbox', 'lightbox-counter', 'lightbox-title', 'lightbox-zoom-out', 'lightbox-zoom-fit',
  'lightbox-zoom-in', 'lightbox-zoom-label', 'lightbox-detail', 'lightbox-close', 'lightbox-stage',
  'lightbox-prev', 'lightbox-next', 'lightbox-canvas', 'lightbox-image', 'lightbox-loading',
  'lightbox-shield', 'lightbox-reveal', 'lightbox-badges', 'lightbox-summary',
  'command-palette', 'command-input', 'command-list',
  'lightbox-categories', 'lightbox-privacy-actions', 'lightbox-note-btn', 'lightbox-note-bar', 'lightbox-note-input', 'lightbox-note-save', 'lightbox-filmstrip',
  'insights-subtitle', 'insights-refresh', 'insights-kpi-grid', 'insights-unknown-date',
  'insights-multimodel-summary', 'insights-multimodel-grid',
  'insights-year-chart', 'insights-category-bars', 'insights-format-bars', 'insights-places-bars', 'insights-cameras-bars',
  'duplicates-summary', 'duplicates-mode', 'duplicates-distance', 'duplicates-similarity', 'duplicates-refresh',
  'duplicates-empty', 'duplicates-empty-text', 'duplicates-run-hash', 'duplicates-groups',
  'scroll-top-btn',
  'gallery-confirm-suggested', 'gallery-qf-conflict', 'gallery-qf-camera', 'gallery-qf-sfw', 'gallery-qf-nsfw', 'search-mode-keyword', 'search-mode-semantic',
  'insights-nsfw-summary', 'insights-nsfw-ratio', 'insights-nsfw-tiers', 'insights-nsfw-categories', 'insights-export-sfw', 'insights-export-nsfw',
  'events-section', 'events-summary', 'events-grid', 'smart-collections-section', 'smart-collection-toggle-form', 'smart-collections-list', 'smart-collection-status', 'smart-collection-form', 'smart-collection-name', 'smart-collection-query', 'smart-collection-cancel', 'places-section', 'places-summary', 'places-breadcrumb', 'places-grid', 'detail-video', 'lightbox-video', 'detail-reveal-explorer', 'detail-sanitized-download', 'detail-live-play', 'context-menu', 'gallery-save-smart', 'detail-visual-similar', 'batch-move-group', 'batch-move-target', 'batch-move-btn', 'detail-privacy-shield', 'detail-privacy-reveal', 'detail-quick-categories',
  'review-mode-single', 'review-mode-batch', 'review-batch-panel', 'review-single-workspace',
  'batch-summary', 'batch-queue-scope', 'batch-refresh', 'batch-buckets', 'batch-action-bar',
  'batch-selection-info', 'batch-select-all', 'batch-clear-all', 'batch-confirm-btn', 'batch-empty', 'batch-grid',
  'review-image-stage', 'review-privacy-shield', 'review-privacy-reveal',
  'blue-eye-block', 'blue-eye-tags', 'blue-eye-meta',
  'vlm-arbiter-block', 'vlm-arbiter-meta',
  'freepik-block', 'freepik-tags', 'freepik-meta',
  'review-evidence-drawer', 'review-expert-drawer',
  'review-triage-question', 'review-triage-sub', 'review-fast-confirm', 'review-fast-confirm-label',
  'review-category-grid', 'review-toggle-private', 'review-open-lightbox'
];
const elements = Object.fromEntries(ids.map((id) => [id, document.getElementById(id)]));

function showToast(message, error = false, undo = null) {
  elements['toast-message'].textContent = message;
  elements.toast.style.borderColor = error ? '#84454d' : '#49637a';
  state.toastUndo = undo;
  elements['toast-undo'].hidden = !undo;
  elements.toast.hidden = false;
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => { elements.toast.hidden = true; state.toastUndo = null; }, undo ? 8000 : 3600);
}

function pushUndo(entries, scope, label) {
  const check = (list) => (Array.isArray(list) ? list : []).filter((entry) => entry && entry.sha256 && Number.isFinite(Number(entry.historyId)));
  if (scope === 'fast-confirm' && entries && !Array.isArray(entries)) {
    const organizationUndo = check(entries.organizationUndo);
    const reviewUndo = check(entries.reviewUndo);
    if (!organizationUndo.length && !reviewUndo.length) return;
    state.undoStack.push({ entries: { organizationUndo, reviewUndo }, scope, label });
  } else {
    const valid = check(entries);
    if (!valid.length) return;
    state.undoStack.push({ entries: valid, scope, label });
  }
  if (state.undoStack.length > 50) state.undoStack.shift();
}

async function undoLastAction() {
  const entry = state.undoStack.pop();
  if (!entry) { showToast('没有可撤销的人工操作', true); return; }
  let reverted = 0;
  if (entry.scope === 'fast-confirm' && entry.entries && !Array.isArray(entry.entries)) {
    const { organizationUndo = [], reviewUndo = [] } = entry.entries;
    if (organizationUndo.length) {
      const r1 = await api('/api/undo', { method: 'POST', body: JSON.stringify({ entries: organizationUndo, scope: 'organization' }) });
      reverted += Number(r1.reverted || 0);
    }
    if (reviewUndo.length) {
      const r2 = await api('/api/undo', { method: 'POST', body: JSON.stringify({ entries: reviewUndo, scope: 'review' }) });
      reverted += Number(r2.reverted || 0);
    }
  } else {
    const result = await api('/api/undo', {
      method: 'POST', body: JSON.stringify({ entries: entry.entries, scope: entry.scope })
    });
    reverted = Number(result.reverted || 0);
  }
  showToast(
    reverted > 0 ? `已撤销：${entry.label}` : '该操作已经撤销或状态已变化，未恢复任何内容',
    reverted === 0
  );
  if (entry.scope === 'privacy' && reverted) {
    const shas = new Set(entry.entries.map(({ sha256 }) => sha256));
    for (const sha of shas) state.revealedShas.delete(sha);
    await refreshLightboxPrivacy(shas);
  }
  await Promise.all([
    loadItems(state.selected), loadOverview(), loadGallery(),
    loadOrganize(), loadAlbums(),
    state.reviewMode === 'batch' ? loadBatchSuggestions() : Promise.resolve(),
    state.detail ? refreshDetailData() : Promise.resolve()
  ]);
}

let spaceVersion = 0;

async function api(path, options = {}) {
  const version = spaceVersion;
  const url = new URL(path, window.location.origin);
  const scoped = (!options.method || options.method === 'GET') && spaceEndpoints.test(url.pathname);
  if (scoped) url.searchParams.set('space', state.space);
  const headers = { ...(options.headers || {}), 'X-Review-Token': state.token };
  if (options.body) headers['Content-Type'] = 'application/json';
  const response = await fetch(scoped ? url : path, { ...options, headers, cache: 'no-store' });
  const payload = await response.json().catch(() => ({}));
  if (scoped && version !== spaceVersion) throw new DOMException('空间已切换', 'AbortError');
  if (!response.ok) {
    if (response.status === 403) {
      throw new Error('本地令牌已失效：服务可能已重启；请重新运行 make console，并打开命令输出的新地址。');
    }
    throw Object.assign(new Error(payload.error || `请求失败：${response.status}`), { status: response.status });
  }
  return payload;
}

const routedViews = new Set(['gallery', 'albums', 'people', 'review', 'insights', 'output', 'tasks', 'organize', 'archive']);
let routeReady = false;
let routeWritePending = false;

function routeSpace(query) {
  const requested = query.get('space');
  const saved = localStorage.getItem(spaceKey);
  return spaces.has(requested) ? requested : spaces.has(saved) ? saved : 'sfw';
}

function applySpace(space) {
  const changed = space !== state.space;
  state.space = space;
  localStorage.setItem(spaceKey, space);
  document.querySelectorAll('#space-switch [data-space]').forEach((button) => {
    button.setAttribute('aria-pressed', String(button.dataset.space === space));
  });
  if (!changed) return false;
  spaceVersion++;
  galleryAbortController?.abort();
  ++albumRequest;
  clearTemporaryReveal();
  closeCardMenu();
  closeLightbox();
  closeExpandedPreview();
  state.lightbox.items = [];
  state.gallery.items = [];
  state.gallery.total = 0;
  lastGalleryDatesKey = '';
  state.gallery.selected.clear();
  state.albums.items = [];
  state.albums.cards = [];
  state.albums.total = 0;
  state.organize.items = [];
  state.organize.total = 0;
  state.organize.selected.clear();
  state.output.selected.clear();
  state.items = [];
  state.total = 0;
  state.selected = 0;
  state.batchTriage.data = null;
  state.batchTriage.excluded.clear();
  state.duplicates = null;
  state.archive.batch = null;
  state.archive.selected.clear();
  state.archive.itemOffset = 0;
  people = [];
  for (const id of [
    'gallery-grid', 'gallery-timeline', 'gallery-year-links', 'album-grid', 'album-cover-strip', 'organize-grid', 'events-grid',
    'people-grid', 'people-other-grid', 'people-hidden-grid', 'batch-grid', 'batch-buckets',
    'duplicates-groups', 'archive-items', 'archive-batch-items'
  ]) elements[id].replaceChildren();
  elements['events-section'].hidden = true;
  elements['batch-confirm-btn'].disabled = true;
  elements['batch-summary'].textContent = '';
  placesNavState.tree = [];
  placesNavState.gpsCount = 0;
  renderPlacesDrilldown();
  renderArchiveDetail();
  if (state.view === 'review') {
    renderReview();
  }
  return true;
}

function loadSpaceSidebar(view) {
  const loads = [loadOverview()];
  if (view !== 'review') loads.push(api('/api/stats').then(renderStats));
  if (view !== 'albums') {
    loads.push(loadPlaces());
  }
  return Promise.all(loads);
}

document.getElementById('space-switch').addEventListener('click', (event) => {
  const space = event.target.closest('button[data-space]')?.dataset.space;
  if (!routeReady || !spaces.has(space) || space === state.space || !guardUnsavedMemory()) return;
  if (state.view === 'detail') showView(history.state?.origin?.view || 'gallery');
  applySpace(space);
  state.gallery.offset = state.albums.offset = state.organize.offset = state.offset = 0;
  state.batchTriage.category = '';
  routeWritePending = false;
  writeRoute();
  guarded(() => Promise.all([loadNavigationView(state.view, false), loadSpaceSidebar(state.view)]));
});

function showView(name) {
  if (name !== state.view) {
    closeLightbox();
    clearTemporaryReveal();
  }
  if (state.view === 'gallery' && name !== 'gallery') {
    galleryAbortController?.abort();
    galleryObserver?.disconnect();
  }
  if (state.view === 'detail' && name !== 'detail') {
    releaseDetailImageObjectUrl();
    state.detail = null;
  }
  state.view = name;
  document.querySelectorAll('.view').forEach((view) => { view.hidden = view.id !== `${name}-view`; });
  document.querySelectorAll('.nav-button').forEach((button) => button.classList.toggle('active', button.dataset.view === name));
}

function switchView(name) {
  if (name !== state.view && history.state?.app === appHistoryKey && history.state.view === state.view) {
    history.replaceState({ ...history.state, scrollY: window.scrollY }, '');
  }
  showView(name);
  queueRouteWrite();
}

function routeURL() {
  const url = new URL(window.location.href);
  url.searchParams.delete('token');
  url.searchParams.delete('detail');
  const values = {
    view: state.view,
    space: state.space,
    category: state.view === 'albums' ? state.albums.category : elements['gallery-type'].value,
    personId: state.gallery.personId,
    place: elements['gallery-location'].value,
    crossFilter: state.filters.crossFilter,
    nsfwLevel: elements['gallery-nsfw'].value,
    q: elements['gallery-search'].value.trim(),
    browse: state.gallery.browse,
    sort: gallerySort(),
    withinDate: state.gallery.date.within || '',
    page: state.gallery.browse === 'list' ? Math.floor(state.gallery.offset / state.gallery.limit) + 1 : '',
    pageSize: state.gallery.browse === 'list' ? state.gallery.limit : '',
    time: state.gallery.browse === 'timeline' ? state.gallery.timeBasis : '',
    month: state.gallery.date.unknown ? 'unknown' : [state.gallery.date.year, state.gallery.date.month].filter(Boolean).join('-'),
    dateSource: state.gallery.date.year && state.gallery.date.source === 'file-mtime' ? 'mtime' : '',
    searchMode: state.searchMode === 'semantic' ? 'semantic' : '',
    smartCollection: state.view === 'albums' ? state.smartCollections.activeId : ''
  };
  for (const [key, value] of Object.entries(values)) {
    if (value) url.searchParams.set(key, value);
    else url.searchParams.delete(key);
  }
  return url;
}

function writeRoute(replace = false) {
  if (!routedViews.has(state.view)) return;
  const url = routeURL();
  const snapshot = viewHistorySnapshot();
  if (replace || url.href === window.location.href) history.replaceState(snapshot, '', url);
  else history.pushState(snapshot, '', url);
}

function queueRouteWrite() {
  if (!routeReady || routeWritePending || !routedViews.has(state.view)) return;
  routeWritePending = true;
  queueMicrotask(() => {
    if (!routeWritePending) return;
    routeWritePending = false;
    writeRoute();
  });
}

function galleryHistorySnapshot() {
  return {
    offset: state.gallery.offset, batches: state.gallery.batches.length, hideUnanalyzed: state.gallery.hideUnanalyzed,
    hasNote: state.gallery.hasNote, color: state.gallery.color,
    personName: state.gallery.personName, date: { ...state.gallery.date },
    controls: {
      ...Object.fromEntries(Object.entries(galleryControlIds).map(([key, id]) => [key, elements[id].value])),
      sort: gallerySort(), conflict: elements['gallery-conflict'].checked ? '1' : ''
    }
  };
}

function selectRouteValue(id, value) {
  const element = elements[id];
  if (element.tagName === 'SELECT' && value && ![...element.options].some((option) => option.value === value)) {
    element.append(new Option(value, value));
  }
  element.value = value;
}

function restoreRoute(query, snapshot) {
  const requestedView = query.get('view') || snapshot?.view;
  const view = routedViews.has(requestedView) ? requestedView : 'gallery';
  const gallery = snapshot?.gallery || {};
  const controls = gallery.controls || {};
  for (const [key, id] of Object.entries(galleryControlIds)) {
    const value = controls[key] ?? filterDefaultsByElement[id];
    elements[id].value = key === "sort" ? normalizeGallerySort(value) : value;
  }
  if (view !== 'albums') elements['gallery-type'].value = query.get('category') || '';
  for (const key of ['location', 'camera', 'sourceApp']) {
    selectRouteValue(galleryControlIds[key], key === 'location' ? query.get('place') || '' : controls[key] || '');
  }
  elements['gallery-nsfw'].value = query.get('nsfwLevel') || '';
  elements['gallery-search'].value = query.get('q') || '';
  elements['gallery-conflict'].checked = controls.conflict === '1';
  state.filters.crossFilter = query.get('crossFilter') || '';
  const personId = query.get('personId') || '';
  state.gallery.personId = /^[0-9]{1,18}$/.test(personId) ? personId : '';
  state.gallery.personName = state.gallery.personId ? gallery.personName || '' : '';
  state.gallery.offset = gallery.offset || 0;
  state.gallery.restoreBatches = gallery.batches || 1;
  const browse = query.get('browse') || localStorage.getItem(browseKey);
  state.gallery.browse = browseModes.includes(browse) ? browse : 'grid';
  const pageSize = Number(query.get('pageSize'));
  if (pageSizes.includes(pageSize)) state.gallery.limit = pageSize;
  elements['gallery-page-size'].value = String(state.gallery.limit);
  const page = Number(query.get('page'));
  if (state.gallery.browse === 'list' && Number.isSafeInteger(page) && page > 0 && page <= 10000000) {
    state.gallery.offset = (page - 1) * state.gallery.limit;
  }
  const time = query.get('time');
  state.gallery.timeBasis = ['taken', 'unknown', 'mtime'].includes(time) ? time : 'taken';
  if (query.has('sort')) {
    elements['gallery-sort'].value = normalizeGallerySort(query.get('sort'));
    if (!elements['gallery-sort'].value) elements['gallery-sort'].value = 'taken_desc';
  }
  state.gallery.sort = elements['gallery-sort'].value || 'taken_desc';
  state.gallery.hideUnanalyzed = gallery.hideUnanalyzed ?? readHideUnanalyzedPreference();
  state.gallery.hasNote = Boolean(gallery.hasNote);
  state.gallery.color = gallery.color || '';
  state.gallery.date = gallery.date ? { ...gallery.date } : { source: 'metadata', year: '', month: '', unknown: false };
  const month = query.get('month');
  if (month === 'unknown') state.gallery.date = { source: 'metadata', year: '', month: '', unknown: true };
  else if (/^\d{4}(?:-(?:0[1-9]|1[0-2]))?$/.test(month || '')) {
    const [year, selectedMonth = ''] = month.split('-');
    state.gallery.date = { source: query.get('dateSource') === 'mtime' ? 'file-mtime' : 'metadata', year, month: selectedMonth, unknown: false };
  }
  const within = query.get('withinDate');
  if (within) state.gallery.date.within = within;
  restoreDateControl('gallery-date', state.gallery.date);
  renderBrowseControls();
  elements['gallery-has-note'].classList.toggle('active', state.gallery.hasNote);
  elements['gallery-has-note'].setAttribute('aria-pressed', String(state.gallery.hasNote));
  setGallerySearchMode(query.get('searchMode'), { reload: false });
  const albums = snapshot?.albums || {};
  const category = view === 'albums' ? query.get('category') : albums.category;
  state.albums.category = (state.config?.organization?.categories || []).some((entry) => entry.key === category) ? category : '';
  state.albums.offset = albums.offset || 0;
  state.albums.search = albums.search || '';
  state.albums.date = albums.date || { source: 'metadata', year: '', month: '', unknown: false };
  elements['album-search'].value = state.albums.search;
  restoreDateControl('album-date', state.albums.date);
  if (view === 'albums') {
    const collectionId = query.get('smartCollection') || '';
    state.smartCollections.activeId = /^[0-9]{1,18}$/.test(collectionId) ? collectionId : null;
  }
  updateModelStatusControl();
  renderEvidenceTagOptions();
  renderGalleryScopeUI();
  renderHideUnanalyzedUI();
  renderActiveFilters();
  showView(view);
  return view;
}

function normalizeGallerySort(value) {
  return ({ recent: 'taken_desc', oldest: 'taken_asc', 'aesthetic-desc': 'aesthetic_desc' })[value] || value;
}

function restoreDateControl(id, date) {
  const value = date.unknown ? 'unknown' : [date.year, date.month].filter(Boolean).join('-');
  selectRouteValue(id, value);
  const option = elements[id].selectedOptions[0];
  if (option && date.year && !option.textContent.includes('年')) {
    option.textContent = date.month ? date.year + ' 年 ' + Number(date.month) + ' 月' : date.year + ' 年';
  } else if (option && date.unknown) {
    option.textContent = '拍摄日期未知';
  }
}

async function loadNavigationView(view, updateHistory = true) {
  if (view === 'gallery') await loadGallery(false, { updateHistory });
  if (view === 'people') await loadPeople();
  if (view === 'albums') {
    await Promise.all([loadPlaces(), loadEvents(), loadAlbumRoute(updateHistory)]);
  }
  if (view === 'archive') await refreshArchive();
  if (view === 'organize') await loadOrganize();
  if (view === 'review') await Promise.all([
    loadItems(state.selected), state.reviewMode === 'batch' ? loadBatchSuggestions() : null
  ]);
  if (view === 'output') await loadOutputView();
  if (view === 'tasks') await Promise.all([loadFailures(), loadJobHistory()]);
  if (view === 'insights') await Promise.all([loadInsights(), loadDuplicates()]);
}

async function loadAlbumRoute(updateHistory) {
  const id = state.smartCollections.activeId;
  const collections = loadSmartCollections();
  if (!id) {
    await Promise.all([collections, loadAlbums(false, { updateHistory })]);
    return;
  }
  const counts = api('/api/albums').then((data) => {
    if (state.view !== 'albums' || state.smartCollections.activeId !== id) return;
    state.albums.cards = data.categories || [];
    renderAlbumCards(state.albums.cards, data.allCover);
  });
  const results = collections.then(() => {
    if (state.view !== 'albums' || state.smartCollections.activeId !== id) return;
    const collection = state.smartCollections.list.find((entry) => String(entry.id) === id);
    return openSmartCollection(collection || { id }, { updateHistory });
  });
  await Promise.all([counts, results]);
}

function applyAdvancedPanel(open) {
  elements['gallery-advanced'].hidden = !open;
  elements['gallery-more-toggle'].setAttribute('aria-expanded', String(open));
  elements['gallery-quick-filters'].hidden = !open;
}

function toggleAdvancedPanel() {
  const open = elements['gallery-advanced'].hidden;
  applyAdvancedPanel(open);
  if (open) loadGalleryDates().catch(() => {});
  localStorage.setItem(advancedPanelKey, open ? '1' : '0');
  renderActiveFilters();
}

function activeFilterChips() {
  const chips = [];
  const selectedText = (id) => elements[id].selectedOptions[0]?.textContent || elements[id].value;
  if (elements['gallery-album'].value) chips.push({ label: `相册：${selectedText('gallery-album')}`, id: 'gallery-album' });
  if (elements['gallery-classification'].value !== 'all') chips.push({ label: `整理状态：${selectedText('gallery-classification')}`, id: 'gallery-classification' });
  if (elements['gallery-status'].value !== 'all') chips.push({ label: `模型状态：${selectedText('gallery-status')}`, id: 'gallery-status' });
  if (elements['gallery-type'].value) chips.push({ label: `类型：${selectedText('gallery-type')}`, id: 'gallery-type' });
  if (elements['gallery-artwork-presence'].value) chips.push({ label: `绘画存在：${selectedText('gallery-artwork-presence')}`, id: 'gallery-artwork-presence' });
  if (elements['gallery-manual-artwork'].value) chips.push({ label: `人工绘画标记：${selectedText('gallery-manual-artwork')}`, id: 'gallery-manual-artwork' });
  if (elements['gallery-privacy'].value) chips.push({ label: `隐私：${selectedText('gallery-privacy')}`, id: 'gallery-privacy' });
  if (elements['gallery-nsfw'].value) chips.push({ label: `安全分级：${selectedText('gallery-nsfw')}`, id: 'gallery-nsfw' });
  if (elements['gallery-location'].value) chips.push({ label: `地点：${elements['gallery-location'].value}`, id: 'gallery-location' });
  if (elements['gallery-camera'].value) chips.push({ label: `设备：${elements['gallery-camera'].value}`, id: 'gallery-camera' });
  if (elements['gallery-source-app'].value) chips.push({ label: `来源：${elements['gallery-source-app'].value}`, id: 'gallery-source-app' });
  if (elements['gallery-gps'].value) chips.push({ label: `定位：${selectedText('gallery-gps')}`, id: 'gallery-gps' });
  if (elements['gallery-model'].value) chips.push({ label: `模型：${selectedText('gallery-model')}`, id: 'gallery-model' });
  if (elements['gallery-model'].value && elements['gallery-model-status'].value !== 'all') {
    chips.push({ label: `模型状态：${selectedText('gallery-model-status')}`, id: 'gallery-model-status' });
  }
  if (elements['gallery-tag'].value.trim()) chips.push({ label: `标签：${elements['gallery-tag'].value.trim()}`, id: 'gallery-tag' });
  if (elements['gallery-conflict'].checked) chips.push({ label: '仅敏感冲突', id: 'gallery-conflict' });
  if (state.gallery.date.year || state.gallery.date.unknown) chips.push({ label: galleryDateLabel(state.gallery.date), id: 'gallery-date' });
  if (state.gallery.hasNote) chips.push({ label: '仅看有备注', id: 'gallery-has-note' });
  if (state.gallery.personId) chips.push({ label: `人物：${state.gallery.personName || ('#' + state.gallery.personId)}`, id: 'gallery-person' });
  if (state.gallery.color) chips.push({ label: `色系：${colorBucketLabels[state.gallery.color] || state.gallery.color}`, id: 'gallery-color' });
  if (elements['gallery-search'].value.trim()) chips.push({ label: `搜索：${elements['gallery-search'].value.trim()}`, id: 'gallery-search' });
  if (state.filters.crossFilter) chips.push({
    label: `联合筛选：${crossFilterLabels[state.filters.crossFilter] || '交叉线索'}`,
    id: 'gallery-cross-filter'
  });
  return chips;
}

function renderActiveFilters() {
  const chips = activeFilterChips();
  elements['gallery-filter-chips'].replaceChildren(...chips.map((entry) => {
    const item = document.createElement('button');
    item.className = 'chip';
    item.type = 'button';
    item.textContent = entry.label + ' ×';
    item.setAttribute('aria-label', '移除筛选 ' + entry.label);
    const clear = () => {
      if (entry.id === 'gallery-conflict') {
        elements['gallery-conflict'].checked = false;
      } else if (entry.id === 'gallery-date') {
        elements['gallery-date'].value = '';
        state.gallery.date = { source: 'metadata', year: '', month: '', unknown: false };
      } else if (entry.id === 'gallery-has-note') {
        state.gallery.hasNote = false;
        elements['gallery-has-note'].setAttribute('aria-pressed', 'false');
        elements['gallery-has-note'].classList.remove('active');
      } else if (entry.id === 'gallery-color') {
        state.gallery.color = '';
      } else if (entry.id === 'gallery-person') {
        state.gallery.personId = '';
        state.gallery.personName = '';
      } else if (entry.id === 'gallery-cross-filter') {
        state.filters.crossFilter = '';
      } else {
        elements[entry.id].value = filterDefaultsByElement[entry.id];
      }
      updateModelStatusControl();
      renderEvidenceTagOptions();
      guarded(() => loadGallery(true));
    };
    item.addEventListener('click', clear);
    return item;
  }));
  elements['gallery-active-filters'].hidden = chips.length === 0;
  const count = elements['gallery-filter-count'];
  count.hidden = chips.length === 0;
  count.textContent = chips.length;
  syncQuickFilterRibbon();
}

function resetGalleryFilters() {
  for (const [id, value] of Object.entries(filterDefaultsByElement)) elements[id].value = value;
  elements['gallery-conflict'].checked = false;
  elements['gallery-date'].value = '';
  state.gallery.date = { source: 'metadata', year: '', month: '', unknown: false };
  state.gallery.hasNote = false;
  state.gallery.color = '';
  state.gallery.personId = '';
  state.gallery.personName = '';
  state.filters.crossFilter = '';
  elements['gallery-has-note'].setAttribute('aria-pressed', 'false');
  elements['gallery-has-note'].classList.remove('active');
  updateModelStatusControl();
  renderEvidenceTagOptions();
  renderGalleryScopeUI();
}

function clearAllGalleryFilters() {
  resetGalleryFilters();
  guarded(() => loadGallery(true));
}

function loadSavedViews() {
  try {
    const value = JSON.parse(localStorage.getItem(savedViewsKey) || '[]');
    state.savedViews = Array.isArray(value)
      ? value.filter((view) => view && typeof view.name === 'string' && view.controls)
      : [];
  } catch (_) {
    state.savedViews = [];
  }
}

function renderSavedViews() {
  const select = elements['gallery-saved-view'];
  const previous = select.value;
  select.replaceChildren(new Option('筛选视图…', ''));
  const builtinGroup = document.createElement('optgroup'); builtinGroup.label = '预置视图';
  builtinViews.forEach((view, index) => builtinGroup.append(new Option(view.name, `builtin:${index}`)));
  select.append(builtinGroup);
  if (state.savedViews.length) {
    const savedGroup = document.createElement('optgroup'); savedGroup.label = '我的视图';
    state.savedViews.forEach((view, index) => savedGroup.append(new Option(view.name, `saved:${index}`)));
    select.append(savedGroup);
  }
  if (Array.from(select.options).some((option) => option.value === previous)) select.value = previous;
  updateSavedViewControls();
}

function updateSavedViewControls() {
  const value = elements['gallery-saved-view'].value || '';
  elements['gallery-view-delete'].disabled = !value.startsWith('saved:');
}

function applyGalleryView(controls) {
  const merged = { ...galleryDefaults, ...(controls || {}) };
  for (const [key, id] of Object.entries(galleryControlIds)) elements[id].value = key === 'sort' ? normalizeGallerySort(merged[key]) : merged[key];
  const conflictValue = merged.conflict;
  elements['gallery-conflict'].checked = conflictValue === true || String(conflictValue || '') === '1';
  updateModelStatusControl();
  renderEvidenceTagOptions();
  renderGalleryScopeUI();
  guarded(() => loadGallery(true));
}

function saveCurrentView() {
  const name = (prompt('视图名称') || '').trim();
  if (!name) return;
  const controls = galleryHistorySnapshot().controls;
  const existing = state.savedViews.findIndex((view) => view.name === name);
  const entry = { name, controls, updatedAt: new Date().toISOString() };
  if (existing >= 0) state.savedViews[existing] = entry; else state.savedViews.push(entry);
  localStorage.setItem(savedViewsKey, JSON.stringify(state.savedViews));
  renderSavedViews();
  showToast(`已保存筛选视图：${name}`);
}

function deleteCurrentView() {
  const value = elements['gallery-saved-view'].value;
  if (!value.startsWith('saved:')) { showToast('请先在下拉框选择一个“我的视图”', true); return; }
  const view = state.savedViews[Number(value.split(':')[1])];
  if (!view) return;
  state.savedViews = state.savedViews.filter((item) => item !== view);
  localStorage.setItem(savedViewsKey, JSON.stringify(state.savedViews));
  elements['gallery-saved-view'].value = '';
  renderSavedViews();
  showToast(`已删除筛选视图：${view.name}`);
}

async function selectAllFiltered() {
  const params = galleryParams();
  params.set('shaOnly', '1');
  const result = await api(`/api/gallery?${params}`);
  for (const sha256 of result.sha256s || []) state.gallery.selected.add(sha256);
  renderGallery();
  showToast(`已选择 ${state.gallery.selected.size} 张唯一内容（每次上限 200）`);
}

function archiveDefaultName() {
  const now = new Date();
  const pad = (value) => String(value).padStart(2, '0');
  return `batch-${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
}

function archiveStatusLabel(status) {
  return {
    draft: '草稿', executing: '执行中', completed: '已归档',
    failed: '部分失败', restored: '已撤销'
  }[status] || status;
}

async function loadArchiveBatches() {
  const result = await api('/api/archive/batches');
  state.archive.batches = result.batches || [];
  state.archive.ignoredCount = result.ignoredCount || 0;
  state.archive.categoryCounts = result.categoryCounts || {};
  state.archive.categories = result.categories || [];
  state.archive.defaultRoot = result.defaultArchiveRootDisplay || result.defaultArchiveRoot || '';
  populateArchiveCategories();
  if (state.archive.batch && !state.archive.batches.some((batch) => batch.batchId === state.archive.batch.batchId)) {
    state.archive.batch = null;
  }
  renderArchiveCategories();
  renderArchiveBatches();
  renderArchiveDetail();
  await loadArchiveItems();
}

function renderArchiveCategories() {
  const counts = state.archive.categoryCounts || {};
  const total = Object.values(counts).reduce((sum, value) => sum + Number(value || 0), 0);
  const cards = [
    { value: '', label: '全部', count: total },
    ...(state.archive.categories || []).map((category) => ({
      value: category.value, label: category.label, count: Number(counts[category.value] || 0)
    }))
  ];
  elements['archive-categories'].replaceChildren(...cards.map((card) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = `archive-category${state.archive.categoryFilter === card.value ? ' active' : ''}`;
    const value = document.createElement('strong'); value.textContent = String(card.count);
    const label = document.createElement('span'); label.textContent = card.label;
    button.append(value, label);
    button.addEventListener('click', () => guarded(async () => {
      state.archive.categoryFilter = card.value;
      renderArchiveCategories();
      renderArchiveBatches();
      await loadArchiveItems(true);
    }));
    return button;
  }));
  const ignored = state.archive.ignoredCount || 0;
  elements['archive-summary'].textContent = `已归档 ${total} 项${ignored ? ` · 已忽略重现 ${ignored} 项` : ''} · ${state.archive.batches.length} 个批次记录`;
}

function populateArchiveCategories() {
  const categories = state.archive.categories || [];
  const dialogSelect = elements['archive-dialog-category'];
  const dialogPrevious = dialogSelect.value;
  dialogSelect.replaceChildren(...categories.map((category) => new Option(category.label, category.value)));
  if (Array.from(dialogSelect.options).some((option) => option.value === dialogPrevious)) {
    dialogSelect.value = dialogPrevious;
  }
  elements['archive-tag-options'].replaceChildren(...(state.evidenceTags || []).map((tag) => {
    const option = document.createElement('option');
    option.value = tag.value; option.label = `${tag.value} (${tag.count})`;
    return option;
  }));
}

function archiveItemFiltersActive() {
  const filters = state.archive.itemFilters;
  return Boolean(filters.search || filters.tag || filters.sensitivity || filters.conflict || filters.manualPrivacy);
}

async function loadArchiveItems(reset = false) {
  if (reset) state.archive.itemOffset = 0;
  const filters = state.archive.itemFilters;
  const params = new URLSearchParams({
    category: state.archive.categoryFilter,
    search: filters.search,
    evidenceTag: filters.tag,
    sensitivity: filters.sensitivity,
    conflict: filters.conflict ? '1' : '',
    manualPrivacy: filters.manualPrivacy || '',
    limit: state.archive.itemLimit,
    offset: state.archive.itemOffset
  });
  const result = await api(`/api/archive/items?${params}`);
  state.archive.itemTotal = result.total;
  renderArchiveItems(result.items);
}

function renderArchiveItems(items) {
  elements['archive-items'].replaceChildren(...items.map((item) => renderArchiveAlbumCard(item)));
  if (!items.length) {
    const empty = document.createElement('p'); empty.className = 'inline-empty';
    empty.textContent = state.archive.batches.length
      ? '当前分类与筛选下没有归档内容。'
      : '还没有归档内容；到图库勾选后创建归档批次。';
    elements['archive-items'].append(empty);
  }
  const first = state.archive.itemTotal ? state.archive.itemOffset + 1 : 0;
  const last = Math.min(state.archive.itemOffset + items.length, state.archive.itemTotal);
  elements['archive-items-status'].textContent = `${first}–${last} / ${state.archive.itemTotal} 项归档内容${archiveItemFiltersActive() ? '（已应用筛选）' : ''}`;
  elements['archive-previous'].disabled = state.archive.itemOffset === 0;
  elements['archive-next'].disabled = state.archive.itemOffset + items.length >= state.archive.itemTotal;
}

function renderArchiveAlbumCard(item) {
  const card = document.createElement('article');
  card.className = 'archive-item archive-album-card';
  card.dataset.sha = item.sha256;
  card.classList.toggle('is-sensitive', hasScreenPrivacy(item));
  const media = document.createElement('button');
  media.type = 'button';
  media.className = 'archive-item-media archive-album-thumb';
  media.setAttribute('aria-label', '查看归档内容详情');
  const image = document.createElement('img'); image.loading = 'lazy'; image.alt = ''; image.src = thumbUrl(item.sha256);
  media.append(image);
  media.addEventListener('click', () => guarded(() => openArchiveItemDetail(item)));
  const body = document.createElement('div'); body.className = 'archive-item-body';
  const path = document.createElement('code'); path.textContent = item.relativePath;
  const tags = [{ text: item.categoryLabel, raw: `archive:${item.category}` }];
  if (item.projection) {
    tags.push({
      text: item.projection.projectedSensitivity,
      raw: `fusion:sensitivity:${item.projection.projectedSensitivity}`,
      sensitive: item.projection.projectedSensitivity !== 'normal'
    });
    for (const tag of item.projection.sources?.ocrPrivacy || []) {
      tags.push({ text: `隐私:${ocrLabels[tag] || tag}`, raw: `ocr:privacy:${tag}`, sensitive: true });
    }
    if (item.projection.conflicts?.length) {
      tags.push({ text: `冲突×${item.projection.conflicts.length}`, raw: 'conflict:sensitivity', sensitive: true });
    }
  }
  const privacy = manualPrivacyTag(item);
  if (privacyLabels[privacy]) {
    tags.push({ text: privacyLabels[privacy], raw: `privacy:${privacy}`, sensitive: privacy !== 'normal' });
  }
  const meta = document.createElement('span'); meta.className = 'muted';
  meta.textContent = `${item.batchName} · ${item.contentType}`;
  body.append(path, sourceTagGroup('归档标签', 'main', tags), meta);
  card.append(media, body);
  card.addEventListener('contextmenu', (event) => {
    if (event.shiftKey) return;
    event.preventDefault();
    openContextMenu(event.clientX, event.clientY, item);
  });
  card.draggable = true;
  card.addEventListener('dragstart', (event) => {
    if (state.gallery.painting) { event.preventDefault(); return; }
    const shas = (kind === 'gallery' && state.gallery.selected.has(item.sha256) && state.gallery.selected.size > 1)
      ? [...state.gallery.selected]
      : [item.sha256];
    state.dragShas = shas;
    card.classList.add('is-dragging');
    if (event.dataTransfer) {
      event.dataTransfer.effectAllowed = 'move';
      event.dataTransfer.setData('text/plain', shas.join(','));
    }
  });
  card.addEventListener('dragend', () => {
    card.classList.remove('is-dragging');
    state.dragShas = null;
    document.querySelectorAll('.drop-target-active').forEach((n) => n.classList.remove('drop-target-active'));
  });
  return card;
}

async function openArchiveItemDetail(item) {
  const detail = await api(`/api/items/${item.sha256}`);
  await openDetail(detail);
}

function categoryLabel(key) {
  const entry = (state.config?.organization?.categories || []).find((item) => item.key === key);
  return entry ? entry.label : (key || '未分类');
}

function organizationStatusLabel(key) {
  const entry = (state.config?.organization?.statuses || []).find((item) => item.key === key);
  return entry ? entry.label : (key || '');
}

function organizationSourceLabel(organization) {
  if (organization.categorySource === 'manual') return '人工大类';
  if (organization.categorySource === 'archive') return '归档大类';
  return '建议大类';
}

function organizationChips(organization) {
  if (!organization) return [];
  const source = organization.categorySource;
  const label = organization.categoryLabel || categoryLabel(organization.category);
  const chips = [];
  if (source === 'manual') chips.push({ text: `人工 · ${label}`, tone: 'manual' });
  else if (source === 'archive') chips.push({ text: `归档 · ${label}`, tone: 'archive' });
  else if (organization.hasSuggestion !== false) chips.push({ text: `建议 · ${label}`, tone: 'suggested' });
  else chips.push({ text: '未分类', tone: 'none' });
  if (organization.isArchived) chips.push({ text: '物理已归档', tone: 'archive' });
  return chips;
}

function organizationReason(item) {
  const organization = item.organization || {};
  const parts = [];
  if (item.contentStatus === 'classified') parts.push(`模型主类：${item.contentType}`);
  else parts.push(`分析状态：${item.contentStatus}`);
  if (!organization.hasSuggestion && organization.status === 'pending') parts.push('尚无有效建议，需人工选类并完成');
  if (organization.basis === 'accepted_model') parts.push('已接受建议');
  if (item.summary) parts.push(item.summary.slice(0, 60));
  return parts.join(' · ') || '暂无补充信息';
}

function itemExtension(item) {
  if (item && typeof item.extension === 'string' && item.extension.trim()) return item.extension.trim().toLowerCase();
  const candidate = (item?.paths && item.paths[0]) || item?.relativePath || '';
  const dot = candidate.lastIndexOf('.');
  return dot >= 0 ? candidate.slice(dot).toLowerCase() : '';
}

function isVideoItem(item) {
  return videoExtensions.has(itemExtension(item));
}

function organizationFor(item) {
  if (!item) return null;
  if (item.organization) return item.organization;
  if (typeof item.categorySource === 'string') return item;
  return null;
}

function contentStatusFor(item, kind) {
  if (kind === 'organization' || typeof item.contentStatus === 'string') return item.contentStatus;
  return item.status;
}

function meaningfulCategoryLabel(label) {
  const text = String(label || '').trim();
  return Boolean(text) && !['其他', '未知', '未分类', 'other', 'unknown'].includes(text);
}

function cardPrimaryInfo(item, kind) {
  const status = contentStatusFor(item, kind);
  const organization = organizationFor(item);
  if (status === 'unsupported') {
    return isVideoItem(item)
      ? { text: '视频', tone: 'video', title: '视频文件' }
      : { text: '暂不支持分析', tone: 'unsupported', title: '暂不支持此类型的分析' };
  }
  if (status === 'error') return { text: '分析错误', tone: 'error' };
  if (status === 'pending') {
    const suggested = organization?.categorySource === 'model' && organization.hasSuggestion !== false
      ? (organization.categoryLabel || categoryLabel(organization.category)) : '';
    if (meaningfulCategoryLabel(suggested)) return { text: `建议 · ${suggested}`, tone: 'suggested' };
    return { text: hideUnanalyzedFallbackText, tone: 'none' };
  }
  if (organization) {
    const label = organization.categoryLabel || categoryLabel(organization.category);
    if (organization.categorySource === 'manual') {
      return { text: meaningfulCategoryLabel(label) ? `${label} · 已确认` : '已确认', tone: 'manual' };
    }
    if (organization.categorySource === 'archive') return { text: `归档 · ${label}`, tone: 'archive' };
    if (organization.hasSuggestion !== false && meaningfulCategoryLabel(label)) {
      return { text: `建议 · ${label}`, tone: 'suggested' };
    }
    return { text: hideUnanalyzedFallbackText, tone: 'none' };
  }
  const effective = item.standard || item.model;
  const label = fusionDomainLabels[effective?.contentType] || '';
  if (item.standard) {
    return { text: meaningfulCategoryLabel(label) ? `${label} · 已确认` : '已确认', tone: 'manual' };
  }
  if (meaningfulCategoryLabel(label)) return { text: `建议 · ${label}`, tone: 'suggested' };
  return { text: '已分类', tone: 'classified' };
}

function cardWarningBadges(item) {
  const badges = [];
  if (isVideoItem(item)) badges.push({ text: '视频', tone: 'video', title: '视频文件' });
  const privacy = manualPrivacyTag(item);
  if (privacyLabels[privacy]) badges.push({ text: privacyLabels[privacy], tone: privacy === 'normal' ? 'manual' : 'private' });
  const conflicts = item.projection?.conflicts?.length || 0;
  if (conflicts) badges.push({ text: `敏感冲突×${conflicts}`, tone: 'conflict', title: `${conflicts} 项模型敏感判断冲突` });
  if (item.reviewRequired) badges.push({ text: '需复核', tone: 'review' });
  return badges;
}

const cardMenu = document.createElement('div');
cardMenu.className = 'card-menu';
cardMenu.setAttribute('role', 'menu');
cardMenu.hidden = true;
let cardMenuAnchor = null;

function closeCardMenu({ focus = false } = {}) {
  if (cardMenu.hidden) return;
  cardMenu.hidden = true;
  cardMenu.replaceChildren();
  const anchor = cardMenuAnchor;
  cardMenuAnchor = null;
  if (anchor) {
    anchor.setAttribute('aria-expanded', 'false');
    if (focus) anchor.focus();
  }
}

function openCardMenu(anchor, entries) {
  closeCardMenu();
  const items = (entries || []).filter(Boolean);
  if (!items.length) return;
  if (!cardMenu.isConnected) document.body.append(cardMenu);
  for (const entry of items) {
    const button = document.createElement('button');
    button.type = 'button'; button.className = 'card-menu-item'; button.setAttribute('role', 'menuitem');
    button.textContent = entry.label;
    if (entry.disabled) button.disabled = true;
    button.addEventListener('click', () => {
      if (entry.disabled) return;
      closeCardMenu({ focus: true });
      entry.run();
    });
    cardMenu.append(button);
  }
  cardMenu.hidden = false;
  cardMenu.style.visibility = 'hidden';
  cardMenu.style.left = '0px'; cardMenu.style.top = '0px';
  const rect = anchor.getBoundingClientRect();
  const menuRect = cardMenu.getBoundingClientRect();
  let left = rect.right - menuRect.width;
  let top = rect.bottom + 4;
  if (top + menuRect.height > window.innerHeight - 8) top = rect.top - menuRect.height - 4;
  left = Math.max(8, Math.min(left, window.innerWidth - menuRect.width - 8));
  top = Math.max(8, top);
  cardMenu.style.left = `${left}px`;
  cardMenu.style.top = `${top}px`;
  cardMenu.style.visibility = '';
  cardMenuAnchor = anchor;
  anchor.setAttribute('aria-expanded', 'true');
  const first = cardMenu.querySelector('button:not(:disabled)') || cardMenu.firstElementChild;
  first?.focus();
}

function cardSummaryText(item) {
  return String(
    item?.standard?.summary || item?.model?.summary || item?.summary || item?.organization?.summary || ''
  ).trim();
}

function cardKeyTags(item, maximum = 3) {
  const source = item?.standard || item?.model;
  if (!source) return [];
  const excluded = new Set(['unknown', 'none', 'ordinary', 'clear', '其他', '未知', '未分类']);
  const tags = [];
  for (const field of ['subjectTags', 'purposeTags', 'sceneTags', 'documentTags', 'uiTags', 'qualityTags']) {
    for (const value of source[field] || []) {
      const text = String(value || '').trim();
      if (!text || excluded.has(text) || tags.includes(text)) continue;
      tags.push(text);
      if (tags.length >= maximum) return tags;
    }
  }
  return tags;
}

function cardAnalysisSummary(item) {
  const states = Object.values(item?.analysisStates || {});
  if (!states.length) return null;
  const completed = states.filter((state) => state === 'current').length;
  const attempted = states.filter((state) => ['current', 'needs_rerun', 'failed'].includes(state)).length;
  if (completed > 0 && completed === states.length) return { text: '分析完成', tone: 'classified' };
  if (attempted > 0) return { text: '已有部分结果', tone: 'pending' };
  return null;
}

function cardAnalysisDetailRows(item) {
  const states = item?.analysisStates || {};
  const rows = [];
  for (const [kind, state] of Object.entries(states)) {
    if (state === 'not_run') continue;
    rows.push(`${analysisKindLabels[kind] || kind} · ${analysisStateLabels[state] || state}`);
  }
  return rows;
}

function cardDateText(item) {
  const raw = item?.classifiedAt || item?.lastSeenAt || item?.organization?.classifiedAt
    || item?.organization?.lastSeenAt || '';
  return raw ? String(raw).slice(0, 10) : '';
}

function cardFileName(item) {
  const path = (item?.paths && item.paths[0]) || item?.relativePath || '';
  const parts = String(path).split(/[\\/]/);
  return parts[parts.length - 1] || '';
}

function cardInformationNodes(item, density) {
  if (density === 'concise') return [];
  const nodes = [];
  const summary = cardSummaryText(item);
  if (summary) {
    const line = document.createElement('p'); line.className = 'card-summary'; line.textContent = summary;
    nodes.push(line);
  } else {
    const tags = cardKeyTags(item, 3);
    if (tags.length) {
      const row = document.createElement('div'); row.className = 'card-tags';
      for (const tag of tags) row.append(chip(tag, 'card-tag'));
      nodes.push(row);
    }
  }
  if (density === 'detailed') {
    const metaText = [cardDateText(item), cardFileName(item)].filter(Boolean).join(' · ');
    if (metaText) {
      const line = document.createElement('p'); line.className = 'card-meta'; line.textContent = metaText;
      nodes.push(line);
    }
  }
  const analysis = cardAnalysisSummary(item);
  if (analysis) {
    const row = document.createElement('div'); row.className = 'card-status-line';
    row.append(chip(analysis.text, `tone-${analysis.tone}`));
    nodes.push(row);
  }
  if (density === 'detailed') {
    const rows = cardAnalysisDetailRows(item);
    if (rows.length) {
      const line = document.createElement('p'); line.className = 'card-meta card-analysis-detail';
      line.textContent = rows.join(' · ');
      nodes.push(line);
    }
  }
  return nodes;
}

function renderItemCard(item, options = {}) {
  const { kind = 'gallery', listRow = false, menu = [], selectable = false, selected = false, onToggleSelect = null, onActivate = null } = options;
  const browseCard = !listRow && (kind === 'gallery' || kind === 'album');
  const card = document.createElement('article');
  card.className = listRow ? 'gallery-card gallery-list-row' : 'gallery-card';
  card.dataset.sha = item.sha256;
  card.draggable = true;
  card.addEventListener('dragstart', (event) => {
    if (state.gallery.painting) { event.preventDefault(); return; }
    const shas = (kind === 'gallery' && state.gallery.selected.has(item.sha256) && state.gallery.selected.size > 1)
      ? [...state.gallery.selected]
      : [item.sha256];
    state.dragShas = shas;
    card.classList.add('is-dragging');
    if (event.dataTransfer) {
      event.dataTransfer.effectAllowed = 'move';
      event.dataTransfer.setData('text/plain', shas.join(','));
    }
  });
  card.addEventListener('dragend', () => {
    card.classList.remove('is-dragging');
    state.dragShas = null;
    document.querySelectorAll('.drop-target-active').forEach((n) => n.classList.remove('drop-target-active'));
  });
  const media = document.createElement('div'); media.className = 'gallery-media';
  if (selectable) {
    const selector = document.createElement('label'); selector.className = 'card-selector';
    selector.title = '加入批量分类或输出（按住拖过其他卡片可连续选择）';
    const input = document.createElement('input'); input.type = 'checkbox'; input.checked = selected;
    input.addEventListener('change', () => {
      if (Date.now() < (state.ignoreSelectorChangeUntil || 0)) return;
      onToggleSelect?.(item, input.checked);
    });
    const text = document.createElement('span'); text.textContent = '选择';
    selector.append(input, text); media.append(selector);
  }
  const image = document.createElement('img'); image.loading = 'lazy'; image.alt = ''; image.src = thumbUrl(item.sha256);
  const failure = document.createElement('div'); failure.className = 'thumb-failure'; failure.textContent = '缩略图失败'; failure.hidden = true;
  image.addEventListener('error', () => { image.hidden = true; failure.hidden = false; });
  media.append(image, failure);
  if (item.liveVideoSha256) {
    const liveBadge = document.createElement('span');
    liveBadge.className = 'live-badge';
    liveBadge.textContent = '实况';
    liveBadge.title = '苹果实况照片（点击进入详情可播放动态）';
    media.append(liveBadge);
  }
  if (hasScreenPrivacy(item)) {
    card.classList.add('is-sensitive');
    if (state.revealedShas.has(item.sha256)) card.classList.add('is-revealed');
    const shield = document.createElement('div');
    shield.className = 'privacy-shield';
    const revealBtn = document.createElement('button');
    revealBtn.type = 'button';
    revealBtn.className = 'privacy-shield-btn';
    revealBtn.textContent = '点击临时查看';
    revealBtn.addEventListener('click', (event) => {
      event.stopPropagation();
      revealSensitiveItem(item.sha256);
    });
    const shieldHint = document.createElement('span');
    shieldHint.className = 'privacy-shield-hint';
    shieldHint.textContent = privacyPlaceholder(item);
    shield.addEventListener('click', (event) => {
      event.stopPropagation();
      revealSensitiveItem(item.sha256);
    });
    shield.append(revealBtn, shieldHint);
    media.append(shield);
  }
  const lightboxBtn = document.createElement('button');
  lightboxBtn.type = 'button';
  lightboxBtn.className = 'card-lightbox-button';
  lightboxBtn.title = '沉浸大图预览';
  lightboxBtn.setAttribute('aria-label', '沉浸大图预览');
  lightboxBtn.innerHTML = '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 3h6v6"/><path d="M9 21H3v-6"/><path d="M21 3l-7 7"/><path d="M3 21l7-7"/></svg>';
  lightboxBtn.addEventListener('click', (event) => {
    event.stopPropagation();
    const list = kind === 'album' ? state.albums.items : (kind === 'organize' ? state.organize.items : state.gallery.items);
    openLightbox(item, list, card);
  });
  if (!listRow) media.append(lightboxBtn);
  const orgInfo = organizationFor(item);
  if (kind === 'gallery' && !listRow && orgInfo?.status !== 'done' && orgInfo?.categorySource === 'model' && orgInfo.hasSuggestion !== false) {
    const sugKey = suggestedCategoryForItem(item);
    const sugLabel = categoryLabel(sugKey);
    const qcBtn = document.createElement('button');
    qcBtn.type = 'button';
    qcBtn.className = 'card-quick-confirm';
    qcBtn.textContent = `✓ 确认「${sugLabel}」`;
    qcBtn.title = `一键确认归入「${sugLabel}」`;
    qcBtn.addEventListener('click', (event) => {
      event.stopPropagation();
      guarded(async () => {
        const result = await api('/api/review/fast-confirm', {
          method: 'POST',
          body: JSON.stringify({ sha256s: [item.sha256], category: sugKey, resolveReview: true })
        });
        if ((result.organizationUndo?.length || 0) + (result.reviewUndo?.length || 0) > 0) {
          pushUndo({ organizationUndo: result.organizationUndo || [], reviewUndo: result.reviewUndo || [] }, 'fast-confirm', `归入「${sugLabel}」`);
        }
        showToast(`已确认归入「${sugLabel}」`, false, { label: '撤销' });
        await Promise.all([loadOverview(), loadGallery(), refreshOrganizationViews()]);
      });
    });
    media.append(qcBtn);
  }
  const badges = browseCard || listRow ? [] : cardWarningBadges(item);
  if (!listRow && isVideoItem(item)) badges.push({ text: videoDurationText(item), tone: 'none' });
  if (badges.length) {
    const badgeRow = document.createElement('div'); badgeRow.className = 'media-badges';
    for (const badge of badges) {
      const span = document.createElement('span'); span.className = `chip media-badge tone-${badge.tone}`;
      span.textContent = badge.text; if (badge.title) span.title = badge.title;
      badgeRow.append(span);
    }
    media.append(badgeRow);
  }
  if (!listRow && menu.length) {
    const button = document.createElement('button'); button.type = 'button';
    button.className = 'card-menu-button'; button.setAttribute('aria-haspopup', 'menu');
    button.setAttribute('aria-expanded', 'false'); button.setAttribute('aria-label', '更多操作');
    button.innerHTML = '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor" aria-hidden="true"><circle cx="12" cy="5" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="12" cy="19" r="1.6"/></svg>';
    button.addEventListener('click', (event) => {
      event.stopPropagation();
      if (cardMenuAnchor === button) { closeCardMenu({ focus: true }); return; }
      openCardMenu(button, menu);
    });
    media.append(button);
  }
  const primary = cardPrimaryInfo(item, kind);
  card.append(media);
  if (listRow) card.append(...galleryListCells(item, primary));
  else if (!browseCard) {
    const details = document.createElement('div'); details.className = 'gallery-details';
    const line = document.createElement('div'); line.className = 'card-line';
    const primaryChip = chip(primary.text, 'card-primary tone-' + primary.tone);
    if (primary.title) primaryChip.title = primary.title;
    line.append(primaryChip);
    details.append(line);
    const density = state.infoDensity || 'standard';
    const information = cardInformationNodes(item, density);
    if (information.length) {
      const box = document.createElement('div'); box.className = 'card-information info-' + density;
      box.append(...information);
      details.append(box);
    }
    card.append(details);
  }
  card.tabIndex = 0;
  card.setAttribute('role', 'link');
  cardPrivacyItems.set(card, item);
  syncCardPrivacyLabel(card, item);
  card.addEventListener('click', (event) => {
    if (Date.now() < (state.suppressCardClickUntil || 0)) return;
    if (event.target.closest('input, label, .card-selector, .card-menu-button')) return;
    if (event.target.closest('button, summary, a')) return;
    onActivate?.(item);
  });
  card.addEventListener('keydown', (event) => {
    if (event.target.closest('summary, button, input, label, a')) return;
    if (event.key === ' ') {
      event.preventDefault();
      const list = kind === 'album' ? state.albums.items : (kind === 'organize' ? state.organize.items : state.gallery.items);
      openLightbox(item, list, card);
      return;
    }
    if (event.key !== 'Enter') return;
    onActivate?.(item);
  });
  return card;
}

function galleryCardMenu(item) {
  const entries = [
    { label: '打开大图与详情', run: () => guarded(() => openDetail(item)) },
    { label: '在资源管理器中打开文件位置', run: () => guarded(() => revealInExplorer(item.sha256)) }
  ];
  if (item.status === 'classified') {
    const active = item.effectiveArtwork === true;
    entries.push({
      label: active ? '排除 artwork（非纯下载绘画）' : '设为纯下载绘画作品',
      run: () => guarded(async () => { await saveArtworkDecisions([item.sha256], active ? 'not_artwork' : 'artwork'); await loadGallery(); })
    });
    if (item.manualArtwork) {
      entries.push({ label: '恢复模型 artwork 判断', run: () => guarded(async () => { await saveArtworkDecisions([item.sha256], 'clear'); await loadGallery(); }) });
    }
    entries.push({ label: '打开人工复核', run: () => openGalleryItemInReview(item) });
  } else if ((item.status === 'pending' || item.status === 'error') && !elements['gallery-model'].value) {
    entries.push({
      label: item.status === 'error' ? '重试分析此图' : '分析此图',
      run: () => startTask('classify-one', { path: item.paths[0], retry: item.status === 'error' }, true)
    });
  }
  const selectedAction = selectedAnalysisAction(item);
  if (selectedAction) {
    const stateLabel = modelStateLabel(item, elements['gallery-model'].value);
    entries.push({
      label: `${selectedAction.existing ? '用所选模型重扫' : '用所选模型分析'}${stateLabel ? ` · ${stateLabel}` : ''}`,
      run: () => startTask(selectedAction.task, selectedAction.parameters, true)
    });
  }
  for (const [action, label] of Object.entries(privacyMenuLabels)) {
    entries.push({ label, run: () => guarded(() => applyItemPrivacyAction(item, action)) });
  }
  if (manualPrivacyTag(item)) {
    entries.push({ label: '恢复自动', run: () => guarded(() => applyItemPrivacyAction(item, 'clear')) });
  }
  if (isVideoItem(item)) entries.push({ label: '暂不支持分析（视频）', disabled: true });
  return entries;
}

async function applyItemPrivacyAction(item, action) {
  if (!item) return;
  await savePrivacyDecisions([item.sha256], action);
  await Promise.all([
    loadGallery(),
    state.detail?.sha256 === item.sha256 ? refreshDetailData() : Promise.resolve()
  ]);
}

function organizationCard(item, viewKey, onOpen) {
  const view = state[viewKey];
  const selectable = Boolean(view.selectable && view.selected);
  const open = (entry) => onOpen(entry);
  return renderItemCard(item, {
    kind: 'organization',
    selectable,
    selected: selectable ? view.selected.has(item.sha256) : false,
    onToggleSelect: (entry, checked) => {
      if (!selectable) return;
      if (checked) view.selected.add(entry.sha256); else view.selected.delete(entry.sha256);
      renderOrganizeSelection();
    },
    onActivate: open,
    menu: [
      { label: '打开大图与详情', run: () => open(item) },
      { label: '在资源管理器中打开文件位置', run: () => guarded(() => revealInExplorer(item.sha256)) }
    ]
  });
}

function renderOrganizeCounts(counts) {
  const statusCounts = Object.fromEntries((counts.statuses || []).map((item) => [item.key, item.count]));
  elements['org-count-pending'].textContent = String(statusCounts.pending || 0);
  elements['org-count-deferred'].textContent = String(statusCounts.deferred || 0);
  elements['org-count-done'].textContent = String(statusCounts.done || 0);
  elements['org-count-all'].textContent = String(counts.total || 0);
}

function renderOrganizeSelection() {
  const view = state.organize;
  const selectedOnPage = view.items.filter((item) => view.selected.has(item.sha256)).length;
  elements['organize-selection-count'].textContent = `已选择 ${view.selected.size} 张`;
  elements['organize-select-page'].checked = Boolean(view.items.length) && selectedOnPage === view.items.length;
  elements['organize-select-page'].indeterminate = selectedOnPage > 0 && selectedOnPage < view.items.length;
  for (const id of ['organize-categorize', 'organize-complete', 'organize-defer', 'organize-reopen']) {
    elements[id].disabled = view.selected.size === 0;
  }
}

function renderOrganize() {
  elements['organize-grid'].replaceChildren();
  for (const item of state.organize.items) {
    elements['organize-grid'].append(organizationCard(item, 'organize', (entry) => guarded(() => openDetail(entry, { origin: 'organize' }))));
  }
  const first = state.organize.total ? state.organize.offset + 1 : 0;
  const last = Math.min(state.organize.offset + state.organize.items.length, state.organize.total);
  elements['organize-count'].textContent = `${first}–${last} / ${state.organize.total} 项内容`;
  elements['organize-empty'].hidden = state.organize.items.length > 0;
  elements['organize-previous'].disabled = state.organize.offset === 0;
  elements['organize-next'].disabled = state.organize.offset + state.organize.items.length >= state.organize.total;
  renderOrganizeSelection();
}

function lastValidOffset(total, limit) {
  if (!Number.isFinite(total) || total <= 0) return 0;
  return Math.floor((total - 1) / limit) * limit;
}

async function loadOrganize(reset = false) {
  if (reset) { state.organize.offset = 0; state.organize.selected.clear(); }
  const params = new URLSearchParams({
    scope: 'all', sort: 'recent',
    limit: String(state.organize.limit), offset: String(state.organize.offset)
  });
  if (state.organize.status !== 'all') params.set('status', state.organize.status);
  if (state.organize.category) params.set('category', state.organize.category);
  if (state.organize.search) params.set('search', state.organize.search);
  const [result, counts] = await Promise.all([
    api(`/api/organization?${params}`), api('/api/organization/counts?scope=all')
  ]);
  // A bulk completion or reopen can empty the current last page; fall back to the last valid page.
  if (state.organize.offset > 0 && state.organize.offset >= result.total) {
    state.organize.offset = lastValidOffset(result.total, state.organize.limit);
    return loadOrganize();
  }
  state.organize.items = result.items; state.organize.total = result.total;
  renderOrganizeCounts(counts); renderOrganize();
}

function renderAlbumCards(cards, allCover) {
  const select = elements['album-category-select'];
  const previous = state.albums.category;
  const total = (cards || []).reduce((sum, item) => sum + Number(item.count || 0), 0);
  select.replaceChildren(new Option(`全部（${total}）`, ''));
  for (const entry of cards || []) {
    select.append(new Option(`${entry.label}（${entry.count}）`, entry.key));
  }
  select.value = Array.from(select.options).some((option) => option.value === previous) ? previous : '';
  const strip = elements['album-cover-strip'];
  if (!strip) return;
  const allEntries = [{ key: '', label: '全部', count: total, ...allCover }, ...(cards || [])];
  strip.replaceChildren(...allEntries.map((entry) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    const isActive = (state.albums.category || '') === (entry.key || '');
    btn.className = `album-cover-card${isActive ? ' active' : ''}`;
    btn.setAttribute('role', 'tab');
    btn.setAttribute('aria-selected', String(isActive));
    if (entry.coverSha256) {
      btn.classList.toggle('is-sensitive', entry.coverSensitive !== false);
      const bg = document.createElement('img');
      bg.className = 'album-cover-bg'; bg.loading = 'lazy'; bg.alt = ''; bg.src = thumbUrl(entry.coverSha256);
      const scrim = document.createElement('span');
      scrim.className = 'album-cover-scrim';
      btn.append(bg, scrim);
    }
    const content = document.createElement('span');
    content.className = 'album-cover-content';
    const title = document.createElement('span'); title.className = 'album-cover-title'; title.textContent = entry.label;
    const count = document.createElement('span'); count.className = 'album-cover-count'; count.textContent = `${entry.count || 0} 项`;
    content.append(title, count);
    btn.append(content);
    btn.addEventListener('click', () => {
      state.smartCollections.activeId = null;
      renderSmartCollections();
      state.albums.category = entry.key || '';
      elements['album-category-select'].value = entry.key || '';
      guarded(() => loadAlbums(true));
    });
    if (entry.key) bindCategoryDropTarget(btn, entry.key, entry.label);
    return btn;
  }));
}

function renderAlbumGrid() {
  elements['album-grid'].replaceChildren();
  for (const item of state.albums.items) {
    elements['album-grid'].append(organizationCard(item, 'albums', (entry) => guarded(() => openDetail(entry, { origin: 'albums' }))));
  }
  const first = state.albums.total ? state.albums.offset + 1 : 0;
  const last = Math.min(state.albums.offset + state.albums.items.length, state.albums.total);
  elements['album-summary'].textContent = `${first}–${last} / ${state.albums.total} 项内容`;
  const categoryName = state.albums.category ? categoryLabel(state.albums.category) : '';
  elements['album-title'].textContent = categoryName ? `分类相册 · ${categoryName}` : '分类相册';
  if (!state.smartCollections.activeId) elements['album-view-title'].textContent = categoryName ? `当前：${categoryName}` : '当前：全部大类';
  elements['album-empty'].hidden = state.albums.items.length > 0;
  elements['album-previous'].disabled = state.albums.offset === 0;
  elements['album-next'].disabled = state.albums.offset + state.albums.items.length >= state.albums.total;
}

let albumRequest = 0;

async function loadAlbums(reset = false, { updateHistory = true } = {}) {
  if (reset) {
    state.albums.offset = 0;
    state.smartCollections.activeId = null;
    renderSmartCollections();
  } else if (state.smartCollections.activeId) {
    return;
  }
  const request = ++albumRequest;
  elements['album-grid'].removeAttribute('aria-busy');
  elements['smart-collection-status'].textContent = '';
  if (updateHistory && state.view === 'albums') queueRouteWrite();
  const params = new URLSearchParams({
    scope: 'all', sort: 'category',
    limit: String(state.albums.limit), offset: String(state.albums.offset)
  });
  if (state.albums.category) params.set('category', state.albums.category);
  if (state.albums.search) params.set('search', state.albums.search);
  if (state.gallery.hideUnanalyzed) params.set('hideUnanalyzed', '1');
  const date = state.albums.date;
  if (date.year) {
    params.set('dateSource', date.source);
    params.set('dateYear', date.year);
    if (date.month) params.set('dateMonth', date.month);
  } else if (date.unknown) {
    params.set('dateSource', 'metadata');
    params.set('dateUnknown', '1');
  }
  loadAlbumDates().catch(() => {});
  const [counts, result] = await Promise.all([
    api('/api/albums'), api(`/api/organization?${params}`)
  ]);
  if (request !== albumRequest) return;
  // Reclassifying the last page away can leave offset past the end; fall back to the last valid page.
  if (state.albums.offset > 0 && state.albums.offset >= result.total) {
    state.albums.offset = lastValidOffset(result.total, state.albums.limit);
    return loadAlbums();
  }
  state.albums.cards = counts.categories || [];
  state.albums.items = result.items; state.albums.total = result.total;
  renderAlbumCards(state.albums.cards, counts.allCover);
  renderAlbumGrid();
}

async function loadAlbumDates() {
  const params = new URLSearchParams({ source: state.albums.date.source || 'metadata' });
  if (state.albums.category) params.set('category', state.albums.category);
  params.set('classification', 'all');
  if (state.gallery.hideUnanalyzed) params.set('hideUnanalyzed', '1');
  const dates = await api(`/api/dates?${params}`);
  const select = elements['album-date'];
  if (!select) return;
  const current = select.value;
  select.replaceChildren(new Option('全部日期', ''));
  for (const entry of dates.months || []) {
    select.append(new Option(`${entry.year}年${entry.month}月 (${entry.count})`, `${entry.year}-${entry.month}`));
  }
  if (dates.unknown) select.append(new Option(`日期未知 (${dates.unknown})`, 'unknown'));
  select.value = current;
}

async function refreshOrganizationViews() {
  await Promise.all([loadOrganize(), loadAlbums()]);
}

async function saveOrganizationDecisions(sha256s, action, category = null) {
  const body = { sha256s, action };
  if (category) body.category = category;
  const result = await api('/api/organization/decisions', { method: 'POST', body: JSON.stringify(body) });
  const entries = Object.entries(result.historyIds || {}).map(([sha256, historyId]) => ({ sha256, historyId }));
  const labels = {
    categorize_complete: `放入分类：${categoryLabel(category)}并完成`,
    complete: '分类并完成', defer: '稍后处理', reopen: '返回待整理'
  };
  pushUndo(entries, 'organization', labels[action] || '整理');
  showToast(`已更新 ${result.updated} 张图片的整理状态`, false, { label: '撤销' });
  return result;
}

async function applyOrganizeAction(action, category = null) {
  const sha256s = [...state.organize.selected];
  if (!sha256s.length) { showToast('请先选择图片', true); return; }
  if (action === 'categorize_complete' && !category) { showToast('请先选择大类', true); return; }
  await saveOrganizationDecisions(sha256s, action, category);
  state.organize.selected.clear();
  await refreshOrganizationViews();
}

function populateOrganizationControls() {
  const categories = state.config?.organization?.categories || [];
  const filter = elements['organize-category'];
  const action = elements['organize-category-select'];
  const detail = elements['detail-organization-category'];
  const galleryAction = elements['gallery-org-category'];
  for (const select of [filter, action, detail, galleryAction]) {
    const previous = select.value;
    select.querySelectorAll('option[data-org-option]').forEach((option) => option.remove());
    for (const entry of categories) {
      const option = document.createElement('option'); option.dataset.orgOption = 'true';
      option.value = entry.key; option.textContent = entry.label; select.append(option);
    }
    if (Array.from(select.options).some((option) => option.value === previous)) select.value = previous;
  }
}

function renderDetailOrganization(item) {
  renderDetailQuickCategories(item);
  const organization = item.organization;
  const source = elements['detail-organization-source'];
  if (!organization) {
    source.textContent = '尚未建立整理状态';
  } else {
    const note = organization.hasSuggestion ? '' : ' · 尚无有效建议';
    source.textContent = `${organization.statusLabel || organizationStatusLabel(organization.status)} · ${organizationSourceLabel(organization)}：${categoryLabel(organization.category)}${organization.isArchived ? ' · 已归档' : ''}${note}`;
  }
  const select = elements['detail-organization-category'];
  select.value = organization?.manualCategory || organization?.category || '';
  if (!select.value) select.value = '';
}

function organizeHistorySnapshot() {
  return {
    app: appHistoryKey, view: 'organize', scrollY: window.scrollY,
    status: state.organize.status, category: state.organize.category,
    search: state.organize.search, offset: state.organize.offset
  };
}

function viewHistorySnapshot() {
  return {
    app: appHistoryKey, view: state.view, scrollY: window.scrollY,
    gallery: galleryHistorySnapshot(),
    albums: {
      category: state.albums.category, search: state.albums.search, offset: state.albums.offset,
      date: { ...state.albums.date }
    },
    organize: organizeHistorySnapshot()
  };
}

async function restoreOrganizeSnapshot(snapshot) {
  state.organize.status = ['pending', 'deferred', 'done', 'all'].includes(snapshot.status) ? snapshot.status : 'pending';
  state.organize.category = typeof snapshot.category === 'string' ? snapshot.category : '';
  state.organize.search = typeof snapshot.search === 'string' ? snapshot.search : '';
  state.organize.offset = Number.isInteger(snapshot.offset) && snapshot.offset >= 0 ? snapshot.offset : 0;
  elements['organize-category'].value = state.organize.category;
  elements['organize-search'].value = state.organize.search;
  document.querySelectorAll('[data-org-status]').forEach((button) => button.classList.toggle('active', button.dataset.orgStatus === state.organize.status));
  showView('organize');
  await loadOrganize();
  requestAnimationFrame(() => window.scrollTo({ top: Number(snapshot.scrollY) || 0, behavior: 'auto' }));
}

function archiveDefaultRoot(category) {
  const entry = (state.archive.categories || []).find((item) => item.value === category);
  return entry?.defaultArchiveRootDisplay || state.archive.defaultRoot || '';
}

function renderArchiveBatches() {
  const filter = state.archive.categoryFilter;
  const visible = state.archive.batches.filter((batch) => !filter || batch.category === filter);
  elements['archive-batches'].replaceChildren(...visible.map((batch) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = `archive-batch${state.archive.batch?.batchId === batch.batchId ? ' active' : ''}`;
    const counts = batch.counts || {};
    const title = document.createElement('strong'); title.textContent = `${batch.categoryLabel} · ${batch.name}`;
    const meta = document.createElement('span');
    meta.textContent = `${archiveStatusLabel(batch.status)} · 待执行 ${counts.pending || 0} · 已归档 ${counts.archived || 0} · 失败 ${counts.failed || 0} · 已撤销 ${counts.restored || 0}`;
    const root = document.createElement('code');
    root.textContent = batch.archiveRootDisplay || batch.archiveRoot;
    button.append(title, meta, root);
    button.addEventListener('click', () => guarded(() => loadArchiveBatch(batch.batchId)));
    return button;
  }));
  if (!visible.length) {
    const empty = document.createElement('p'); empty.className = 'muted';
    empty.textContent = state.archive.batches.length ? '当前分类下没有批次记录。' : '还没有归档批次。';
    elements['archive-batches'].append(empty);
  }
}

async function loadArchiveBatch(batchId) {
  const batch = await api(`/api/archive/batches/${batchId}`);
  state.archive.batch = batch;
  state.archive.selected.clear();
  renderArchiveBatches();
  renderArchiveDetail();
}

function renderArchiveItem(item, isDraft) {
  const card = document.createElement('article');
  card.className = `archive-item archive-item-${item.state}`;
  const media = document.createElement('div'); media.className = 'archive-item-media';
  const image = document.createElement('img'); image.loading = 'lazy'; image.alt = ''; image.src = thumbUrl(item.sha256);
  media.append(image);
  const body = document.createElement('div'); body.className = 'archive-item-body';
  const path = document.createElement('code'); path.textContent = item.relativePath;
  const stateLabels = { pending: '待执行', archived: '已归档', restored: '已撤销', failed: '失败' };
  const meta = document.createElement('span'); meta.className = 'muted';
  meta.textContent = `${stateLabels[item.state] || item.state}${item.error ? ` · ${item.error}` : ''}`;
  const selectable = (isDraft && item.state === 'pending') || item.state === 'archived';
  const label = document.createElement('label'); label.className = 'bulk-select';
  const checkbox = document.createElement('input'); checkbox.type = 'checkbox'; checkbox.disabled = !selectable;
  checkbox.addEventListener('change', () => {
    if (checkbox.checked) state.archive.selected.add(item.itemId);
    else state.archive.selected.delete(item.itemId);
    renderArchiveSelection();
  });
  const caption = document.createElement('span'); caption.textContent = isDraft ? '选择剔除' : '选择撤销';
  label.append(checkbox, caption);
  body.append(path, meta, label);
  card.append(media, body);
  return card;
}

function renderArchiveSelection() {
  const batch = state.archive.batch;
  const selected = state.archive.selected;
  const items = batch?.items || [];
  const isDraft = batch?.status === 'draft';
  const selectedPending = items.filter((item) => selected.has(item.itemId) && item.state === 'pending').length;
  const selectedArchived = items.filter((item) => selected.has(item.itemId) && item.state === 'archived').length;
  elements['archive-exclude'].hidden = !isDraft;
  elements['archive-exclude'].disabled = selectedPending === 0;
  elements['archive-exclude'].textContent = `剔除所选${selectedPending ? `（${selectedPending}）` : ''}`;
  elements['archive-restore-selected'].disabled = selectedArchived === 0;
  elements['archive-restore-selected'].textContent = `撤销所选归档${selectedArchived ? `（${selectedArchived}）` : ''}`;
  const archivedCount = batch?.counts?.archived || 0;
  elements['archive-restore-all'].textContent = `撤销整批归档（${archivedCount}）`;
}

function renderArchiveDetail() {
  const batch = state.archive.batch;
  const hasBatch = Boolean(batch);
  elements['archive-empty'].hidden = hasBatch;
  elements['archive-detail-body'].hidden = !hasBatch;
  if (!batch) return;
  const counts = batch.counts || {};
  elements['archive-detail-name'].textContent = `${batch.categoryLabel} · ${batch.name} · ${archiveStatusLabel(batch.status)}`;
  elements['archive-detail-meta'].textContent = `${batch.archiveRootDisplay || batch.archiveRoot} · 待执行 ${counts.pending || 0} · 已归档 ${counts.archived || 0} · 失败 ${counts.failed || 0} · 已撤销 ${counts.restored || 0} · 创建于 ${batch.createdAt}`;
  const isDraft = batch.status === 'draft';
  elements['archive-execute'].hidden = !(isDraft || batch.status === 'failed');
  elements['archive-execute'].disabled = !((counts.pending || 0) > 0);
  elements['archive-execute'].textContent = batch.status === 'failed' ? '重试待执行项' : '执行归档';
  elements['archive-delete'].hidden = !isDraft;
  elements['archive-restore-all'].hidden = !(counts.archived > 0);
  elements['archive-restore-selected'].hidden = !(counts.archived > 0);
  renderArchiveSelection();
  const items = (batch.items || []).slice(0, 500);
  elements['archive-batch-items'].replaceChildren(...items.map((item) => renderArchiveItem(item, isDraft)));
  if ((batch.items || []).length > items.length) {
    const note = document.createElement('p'); note.className = 'muted';
    note.textContent = `仅显示前 ${items.length} 项，共 ${batch.items.length} 项。`;
    elements['archive-batch-items'].append(note);
  }
}

async function refreshArchive() {
  const currentId = state.archive.batch?.batchId || null;
  await loadArchiveBatches();
  if (currentId && state.archive.batches.some((batch) => batch.batchId === currentId)) {
    await loadArchiveBatch(currentId);
  }
}

function openArchiveDialog() {
  const sha256s = [...state.gallery.selected];
  if (!sha256s.length) return;
  state.archive.pendingShas = sha256s;
  elements['archive-dialog-count'].textContent = `已选择 ${sha256s.length} 个唯一内容；创建草稿后仍可逐项剔除。`;
  elements['archive-dialog-name'].value = archiveDefaultName();
  if (!elements['archive-dialog-category'].value && (state.archive.categories || []).length) {
    elements['archive-dialog-category'].value = state.archive.categories[0].value;
  }
  const category = elements['archive-dialog-category'].value || 'artwork';
  const defaultRoot = archiveDefaultRoot(category);
  state.archive.lastDialogRoot = defaultRoot;
  elements['archive-dialog-root'].value = defaultRoot;
  elements['archive-dialog'].hidden = false;
  elements['archive-dialog-name'].focus();
  elements['archive-dialog-name'].select();
}

function closeArchiveDialog() {
  elements['archive-dialog'].hidden = true;
  state.archive.pendingShas = null;
}

async function submitArchiveDialog(event) {
  event.preventDefault();
  const sha256s = state.archive.pendingShas || [];
  if (!sha256s.length) { closeArchiveDialog(); return; }
  const result = await api('/api/archive/batches', {
    method: 'POST',
    body: JSON.stringify({
      name: elements['archive-dialog-name'].value.trim(),
      sha256s,
      archiveRoot: elements['archive-dialog-root'].value.trim(),
      category: elements['archive-dialog-category'].value,
      note: ''
    })
  });
  state.gallery.selected.clear();
  renderGallerySelection();
  closeArchiveDialog();
  showToast(`已创建${result.categoryLabel}草稿批次：${result.name}（${result.itemCount} 个路径）`);
  switchView('archive');
  elements['archive-operations'].open = true;
  await loadArchiveBatches();
  await loadArchiveBatch(result.batchId);
  await loadGallery();
}

async function excludeArchiveSelection() {
  const batch = state.archive.batch; if (!batch) return;
  const itemIds = [...state.archive.selected];
  if (!itemIds.length) return;
  const result = await api(`/api/archive/batches/${batch.batchId}/exclude`, {
    method: 'POST', body: JSON.stringify({ itemIds })
  });
  showToast(`已从草稿剔除 ${result.removed} 项`);
  await loadArchiveBatch(batch.batchId);
  await loadArchiveBatches();
}

async function deleteArchiveBatch() {
  const batch = state.archive.batch; if (!batch) return;
  if (!confirm(`删除草稿批次“${batch.name}”？不会改动任何图片文件。`)) return;
  await api(`/api/archive/batches/${batch.batchId}`, { method: 'DELETE' });
  state.archive.batch = null;
  showToast('已删除草稿批次');
  await loadArchiveBatches();
}

async function executeArchiveBatch() {
  const batch = state.archive.batch; if (!batch) return;
  const pending = batch.counts?.pending || 0;
  if (!pending) { showToast('没有待执行的项目', true); return; }
  if (!confirm(`执行归档：移动 ${pending} 个路径到\n${batch.archiveRootDisplay || batch.archiveRoot}\n\n逐文件 SHA-256 校验，失败自动跳过；之后可单张撤销。`)) return;
  await startTask('archive-execute', { batchId: batch.batchId }, true);
}

async function restoreArchiveSelection(all = false) {
  const batch = state.archive.batch; if (!batch) return;
  const archived = batch.counts?.archived || 0;
  if (!archived) return;
  const itemIds = all ? [] : [...state.archive.selected];
  if (!all && !itemIds.length) { showToast('请先选择要撤销的归档项', true); return; }
  const scope = all ? `整批 ${archived} 项` : `所选 ${itemIds.length} 项`;
  if (!confirm(`撤销归档：把${scope}校验后移回原路径？`)) return;
  await startTask('archive-restore', { batchId: batch.batchId, itemIds }, true);
}

function populateOutputControls() {
  const categories = state.config?.organization?.categories || [];
  const select = elements['output-category'];
  const previous = select.value;
  select.querySelectorAll('option[data-org-option]').forEach((option) => option.remove());
  for (const entry of categories) {
    const option = document.createElement('option'); option.dataset.orgOption = 'true';
    option.value = entry.key; option.textContent = entry.label; select.append(option);
  }
  if (Array.from(select.options).some((option) => option.value === previous)) select.value = previous;
}

function resetOutputPlan() {
  state.output.planRequest += 1;
  state.output.planId = '';
  state.output.plan = null;
  elements['output-execute'].disabled = true;
  elements['output-plan-summary'].hidden = true;
  elements['output-plan-summary'].replaceChildren();
  elements['output-result'].hidden = true;
  elements['output-result'].replaceChildren();
}

function renderOutputSelection() {
  const manual = elements['output-mode'].value === 'manual';
  elements['output-category'].disabled = manual;
  elements['output-classification'].disabled = manual;
  elements['output-nsfw'].disabled = manual;
  elements['output-exclude-gray-false-positives'].disabled = manual;
  elements['output-include-wd-missed-nsfw'].disabled = manual;
  elements['output-prefer-vlm-arbiter'].disabled = manual;
  elements['output-selected-count'].textContent = manual
    ? `已勾选 ${state.gallery.selected.size} 张（在图库选择后回到本页）`
    : '';
}

function renderOutputPlan(plan) {
  const counts = plan.counts || {};
  elements['output-plan-summary'].hidden = false;
  const heading = document.createElement('p'); heading.className = 'muted';
  heading.textContent = `计划 ${plan.planId.slice(0, 12)}… · 目标 ${plan.targetDisplay || plan.target} · 共 ${plan.total} 项 / ${formatBytes(plan.bytes)}`;
  const countsLine = document.createElement('p');
  countsLine.textContent = `可复制 ${counts.copy || 0} · 已存在相同内容 ${counts.skip_identical || 0} · 冲突 ${counts.conflict || 0} · 缺失 ${counts.missing || 0} · 不安全 ${counts.unsafe || 0}`;
  const activeRules = [];
  if (plan.excludeGrayFalsePositives) activeRules.push('排除灰区疑似误报');
  if (plan.includeWdMissedNsfw) activeRules.push('补入可能漏判的敏感插画');
  if (plan.preferVlmArbiter) activeRules.push('优先采用 Qwen3.6 终审结论');
  const rulesLine = document.createElement('p'); rulesLine.className = 'muted';
  rulesLine.textContent = activeRules.length ? `已启用纠正规则：${activeRules.join('、')}` : '未启用分堆纠正规则';
  const list = document.createElement('ul'); list.className = 'output-plan-list';
  for (const item of (plan.sample || []).slice(0, 20)) {
    const row = document.createElement('li');
    row.textContent = `${item.action === 'copy' ? '复制' : item.action === 'skip_identical' ? '跳过' : '阻断'} · ${item.relativePath}${item.note ? ` · ${item.note}` : ''}`;
    list.append(row);
  }
  elements['output-plan-summary'].replaceChildren(heading, countsLine, rulesLine, list);
  elements['output-execute'].disabled = !(plan.readyCount > 0);
}

function renderOutputResult(result) {
  elements['output-result'].hidden = false;
  const line = document.createElement('p');
  line.textContent = `复制 ${result.copied} · 跳过相同 ${result.skipped} · 阻断 ${result.blocked} · 失败 ${result.failed} · 目标 ${result.targetDisplay || result.target}`;
  const manifest = document.createElement('p'); manifest.className = 'muted';
  manifest.textContent = result.manifestDisplay ? `清单：${result.manifestDisplay}` : '';
  elements['output-result'].replaceChildren(line, manifest);
}

async function loadOutputView() {
  elements['output-target'].value = state.output.target || elements['output-target'].value;
  elements['output-mode'].value = state.output.mode;
  elements['output-scope'].value = state.output.scope;
  elements['output-classification'].value = state.output.classification || 'categorized';
  elements['output-nsfw'].value = state.output.nsfwLevel || '';
  elements['output-exclude-gray-false-positives'].checked = Boolean(state.output.excludeGrayFalsePositives);
  elements['output-include-wd-missed-nsfw'].checked = Boolean(state.output.includeWdMissedNsfw);
  elements['output-prefer-vlm-arbiter'].checked = Boolean(state.output.preferVlmArbiter);
  renderOutputSelection();
}

async function planOutput() {
  const mode = elements['output-mode'].value;
  const target = elements['output-target'].value.trim();
  if (!target) { showToast('请先填写图片源之外的输出位置', true); return; }
  const body = {
    target, scope: elements['output-scope'].value,
    excludeGrayFalsePositives: mode === 'album' && elements['output-exclude-gray-false-positives'].checked,
    includeWdMissedNsfw: mode === 'album' && elements['output-include-wd-missed-nsfw'].checked,
    preferVlmArbiter: mode === 'album' && elements['output-prefer-vlm-arbiter'].checked
  };
  if (mode === 'manual') {
    if (!state.gallery.selected.size) { showToast('请先在图库勾选要输出的图片', true); return; }
    body.sha256s = [...state.gallery.selected];
  } else {
    body.classification = elements['output-classification'].value;
    if (elements['output-category'].value) {
      body.category = elements['output-category'].value;
    }
    if (elements['output-nsfw'].value) {
      body.nsfwLevel = elements['output-nsfw'].value;
    }
  }
  state.output.target = target; state.output.mode = mode; state.output.scope = body.scope;
  state.output.classification = elements['output-classification'].value;
  state.output.nsfwLevel = elements['output-nsfw'].value;
  state.output.excludeGrayFalsePositives = body.excludeGrayFalsePositives;
  state.output.includeWdMissedNsfw = body.includeWdMissedNsfw;
  state.output.preferVlmArbiter = body.preferVlmArbiter;
  const planRequest = ++state.output.planRequest;
  const plan = await api('/api/output/plan', { method: 'POST', body: JSON.stringify(body) });
  if (planRequest !== state.output.planRequest) return;
  state.output.plan = plan; state.output.planId = plan.planId;
  renderOutputPlan(plan);
  showToast(`已生成计划：可复制 ${plan.counts.copy} 项`, false);
}

async function executeOutput() {
  if (!state.output.planId) { showToast('请先生成计划', true); return; }
  const plan = state.output.plan || {};
  if (!confirm(`按计划复制 ${plan.readyCount || 0} 项到\n${plan.targetDisplay || plan.target}？只复制，不改动原图与人工分类。`)) return;
  const result = await api('/api/output/execute', { method: 'POST', body: JSON.stringify({
    planId: state.output.planId,
    excludeGrayFalsePositives: Boolean(plan.excludeGrayFalsePositives),
    includeWdMissedNsfw: Boolean(plan.includeWdMissedNsfw),
    preferVlmArbiter: Boolean(plan.preferVlmArbiter)
  }) });
  renderOutputResult(result);
  showToast(result.failed ? '复制完成，但有个别项目失败；可再次生成计划续跑' : '复制输出完成', Boolean(result.failed));
}

function preloadReviewNeighbor() {
  for (const index of [state.selected + 1, state.selected - 1]) {
    const item = state.items[index];
    if (!item?.sha256) continue;
    const image = new Image(); image.src = thumbUrl(item.sha256);
  }
}

function closeExpandedPreview() {
  const stage = document.querySelector('.image-stage.expanded');
  if (!stage) return;
  stage.classList.remove('expanded');
  document.body.classList.remove('preview-open');
}

function toggleExpandedPreview() {
  const stage = document.querySelector('.image-stage');
  if (!stage) return;
  const expanded = stage.classList.toggle('expanded');
  document.body.classList.toggle('preview-open', expanded);
}

function toggleShortcutHelp(force) {
  const show = force === undefined ? elements['shortcut-help'].hidden : force;
  elements['shortcut-help'].hidden = !show;
}

function returnFromDetail() {
  if (history.state?.returnToEntry) {
    history.back();
    return;
  }
  if (!guardUnsavedMemory()) return;
  const destination = history.state?.origin;
  const view = restoreRoute(new URLSearchParams(window.location.search), destination);
  writeRoute(true);
  guarded(async () => {
    await loadNavigationView(view, false);
    restoreBrowsePosition(destination);
  });
}

function chip(text, className = '', rawValue = '') {
  const value = document.createElement('span');
  value.className = `chip ${className}`; value.textContent = text;
  if (rawValue && rawValue !== text) value.title = rawValue;
  return value;
}

function standardTags(standard) {
  if (!standard) return [];
  const values = [standard.contentType, `capture:${standard.captureType}`, `medium:${standard.visualMedium}`,
    `artwork:${standard.artworkPresence || 'unknown'}`];
  for (const field of tagFields) for (const value of standard[field] || []) {
    if (!['ordinary', 'none', 'clear'].includes(value)) values.push(value);
  }
  if (standard.sensitivity && standard.sensitivity !== 'normal') values.push(standard.sensitivity);
  return values;
}

async function loadOverview() {
  const result = await api('/api/overview');
  elements['metric-unique'].textContent = result.uniqueContent;
  const scope = result.classificationScope || {};
  elements['metric-uncategorized'].textContent = scope.uncategorized ?? 0;
  elements['metric-categorized'].textContent = scope.categorized ?? 0;
  elements['metric-pending'].textContent = result.classification.pending;
  elements['metric-error'].textContent = result.classification.error;
  elements['metric-review'].textContent = result.review.open;
  elements['metric-paths'].textContent = result.activePaths;
  renderStats(result.review);
}

function galleryParams() {
  const params = new URLSearchParams({
    classification: elements['gallery-classification'].value,
    status: elements['gallery-status'].value,
    contentType: elements['gallery-type'].value,
    artworkPresence: elements['gallery-artwork-presence'].value,
    manualArtwork: elements['gallery-manual-artwork'].value,
    privacy: elements['gallery-privacy'].value,
    nsfwLevel: elements['gallery-nsfw'].value,
    location: elements['gallery-location'].value,
    camera: elements['gallery-camera'].value,
    sourceApp: elements['gallery-source-app'].value,
    hasGps: elements['gallery-gps'].value,
    conflict: elements['gallery-conflict'].checked ? '1' : '',
    album: elements['gallery-album'].value,
    sort: gallerySort(), searchMode: state.searchMode,
    analysisKind: elements['gallery-model'].value,
    analysisStatus: elements['gallery-model-status'].value,
    evidenceTag: elements['gallery-tag'].value.trim(),
    search: elements['gallery-search'].value.trim(),
    limit: state.gallery.limit, offset: state.gallery.offset
  });
  if (state.gallery.hideUnanalyzed) params.set('hideUnanalyzed', '1');
  if (state.gallery.hasNote) params.set('hasNote', '1');
  if (state.gallery.personId) params.set('personId', String(state.gallery.personId));
  if (state.gallery.color) params.set('color', state.gallery.color);
  if (state.filters.crossFilter) params.set('crossFilter', state.filters.crossFilter);
  if (state.gallery.date.within) params.set('withinDate', state.gallery.date.within);
  if (state.gallery.date.year) {
    params.set('dateSource', state.gallery.date.source);
    params.set('dateYear', state.gallery.date.year);
    if (state.gallery.date.month) params.set('dateMonth', state.gallery.date.month);
  } else if (state.gallery.date.unknown) {
    params.set('dateSource', 'metadata');
    params.set('dateUnknown', '1');
  }
  return params;
}

function thumbUrl(sha256, refresh = false) {
  const params = new URLSearchParams({ token: state.token });
  if (refresh) {
    params.set('refresh', '1');
    params.set('t', String(Date.now()));
  }
  return `/thumb/${sha256}.jpg?${params}`;
}

function galleryScopeLabel(value) {
  return { uncategorized: '未分类', categorized: '已分类', all: '全部内容' }[value] || '未分类';
}

function renderGalleryScopeUI() {
  const value = elements['gallery-classification'].value || 'uncategorized';
  state.gallery.classification = value;
  elements['gallery-title'].textContent = galleryScopeLabel(value);
  document.querySelectorAll('[data-gallery-scope]').forEach((button) => {
    const active = button.dataset.galleryScope === value;
    button.classList.toggle('active', active);
    button.setAttribute('aria-pressed', String(active));
  });
  document.querySelectorAll('[data-gallery-classification]').forEach((button) => {
    button.classList.toggle('active', button.dataset.galleryClassification === value);
  });
}

function setGalleryClassification(value, { reload = true } = {}) {
  const allowed = ['uncategorized', 'categorized', 'all'];
  elements['gallery-classification'].value = allowed.includes(value) ? value : 'all';
  renderGalleryScopeUI();
  if (reload) guarded(() => loadGallery(true));
}

function applyThumbDensity(value) {
  const next = thumbDensities.includes(value) ? value : 'medium';
  document.body.classList.remove('density-small', 'density-medium', 'density-large');
  document.body.classList.add(`density-${next}`);
  document.querySelectorAll('[data-thumb-density]').forEach((button) => {
    const active = button.dataset.thumbDensity === next;
    button.classList.toggle('active', active);
    button.setAttribute('aria-pressed', String(active));
  });
  return next;
}

function libraryPreferenceKey(base) {
  const library = String(state.config?.library || 'default').trim() || 'default';
  return `${base}:${library}`;
}

function applyInfoDensity(value) {
  const next = infoDensities.includes(value) ? value : 'standard';
  state.infoDensity = next;
  document.body.classList.remove('info-concise', 'info-standard', 'info-detailed');
  document.body.classList.add(`info-${next}`);
  document.querySelectorAll('[data-info-density]').forEach((button) => {
    const active = button.dataset.infoDensity === next;
    button.classList.toggle('active', active);
    button.setAttribute('aria-pressed', String(active));
  });
  return next;
}

function rerenderLoadedCards() {
  if (state.gallery.items.length) renderGallery();
  if (state.albums.items.length) renderAlbumGrid();
  if (state.organize.items.length) renderOrganize();
}

function readHideUnanalyzedPreference() {
  return localStorage.getItem(libraryPreferenceKey(hideUnanalyzedKey)) === '1';
}

function renderHideUnanalyzedUI() {
  const active = Boolean(state.gallery.hideUnanalyzed);
  for (const id of ['gallery-hide-unanalyzed', 'album-hide-unanalyzed']) {
    const button = elements[id];
    if (!button) continue;
    button.classList.toggle('active', active);
    button.setAttribute('aria-pressed', String(active));
  }
  for (const id of ['gallery-hide-hint', 'album-hide-hint']) {
    const hint = elements[id];
    if (hint) hint.hidden = !active;
  }
  const selectionCount = state.gallery.selected.size;
  const base = '已隐藏未分析内容';
  elements['gallery-hide-hint-text'].textContent = selectionCount
    ? `${base} · 已选 ${selectionCount} 张仍参与批量操作` : base;
  elements['album-hide-hint-text'].textContent = base;
  elements['gallery-hide-clear-selection'].hidden = !(active && selectionCount > 0);
}

async function setHideUnanalyzed(value, { reload = true } = {}) {
  state.gallery.hideUnanalyzed = Boolean(value);
  localStorage.setItem(libraryPreferenceKey(hideUnanalyzedKey), state.gallery.hideUnanalyzed ? '1' : '0');
  renderHideUnanalyzedUI();
  if (!reload) return;
  state.gallery.offset = 0;
  state.albums.offset = 0;
  if (state.view === 'albums') await loadAlbums(true);
  else if (state.view === 'gallery') await loadGallery();
}

function galleryBadge(text, className = '') { return chip(text, className); }

function activeWdModelKey() {
  return elements['task-model'].value || (state.config?.specializedModels || []).find((model) => model.installed)?.key || '';
}

function wdTagNames(result, maximum = 8) {
  if (!result || result.status !== 'succeeded') return [];
  return [...(result.characterTags || []), ...(result.generalTags || [])].slice(0, maximum).map((item) => item.name);
}

function analysisByKind(item, kind) {
  return (item.analyses || []).find((analysis) => analysis.analysisKind === kind) || null;
}

function selectedAnalysisAction(item) {
  const kind = elements['gallery-model'].value;
  if (!kind) return null;
  const path = item.paths[0] || '';
  const analysisState = item.analysisStates?.[kind] || (analysisByKind(item, kind) ? 'current' : 'not_run');
  const existing = analysisState !== 'not_run';
  const actions = {
    general_vision_classifier: { task: 'classify-one', parameters: { path, force: Boolean(existing) } },
    general_dense_tagger: { task: 'ram-tagger-one', parameters: { sha256: item.sha256, force: Boolean(existing) } },
    important_tag_summary: { task: 'ram-tagger-one', parameters: { sha256: item.sha256, force: true } },
    wd_tagger: { task: 'wd-tagger-one', parameters: { sha256: item.sha256, modelKey: activeWdModelKey(), force: Boolean(existing) } },
    adult_semantic_captioner: { task: 'joycaption-one', parameters: { sha256: item.sha256, force: Boolean(existing) } },
    text_safety_ocr: { task: 'text-pipeline-one', parameters: { path } },
    text_safety_semantics: { task: 'text-semantics-one', parameters: { path } },
    text_privacy_semantics: { task: 'text-semantics-one', parameters: { path } },
    explicit_region_detector: { task: 'nudenet-one', parameters: { path } },
    nsfw_image_classifier: { task: 'marqo-one', parameters: { path } }
  };
  const action = actions[kind];
  if (!action || (kind === 'wd_tagger' && !action.parameters.modelKey)) return null;
  return { ...action, existing: Boolean(existing) };
}

function generalVisionGroups(result) {
  if (!result) return { dimensions: [], semantics: [], safeguards: [] };
  const scalar = [
    ['content', result.contentType, '内容'], ['capture', result.captureType, '获取方式'],
    ['medium', result.visualMedium, '媒介'], ['artwork-presence', result.artworkPresence, '绘画存在（目录派生）'],
    ['sensitivity', result.sensitivity, '敏感性'],
    ['person', result.realPerson, '真人'], ['metadata', result.metadataStatus, '元信息']
  ].filter(([, value]) => value).map(([prefix, value, label]) => ({
    text: `${label}：${value}`, raw: `vision:${prefix}:${value}`,
    sensitive: prefix === 'sensitivity' && value !== 'normal'
  }));
  const mappings = [
    ['purpose', 'purposeTags'], ['subject', 'subjectTags'], ['scene', 'sceneTags'],
    ['document', 'documentTags'], ['ui', 'uiTags'], ['artwork', 'artworkTags']
  ];
  const semantics = mappings.flatMap(([prefix, field]) => (result[field] || []).map((value) => ({
    text: value, raw: `vision:${prefix}:${value}`
  })));
  const safeguards = [
    ...(result.privacySignals || []).map((value) => ({ text: `隐私：${value}`, raw: `vision:privacy:${value}`, sensitive: value !== 'none' })),
    ...(result.qualityTags || []).map((value) => ({ text: `质量：${value}`, raw: `vision:quality:${value}` }))
  ];
  return { dimensions: scalar, semantics, safeguards };
}

function textSafetyTags(analysis) {
  if (!analysis || analysis.status !== 'succeeded') return [];
  const severity = analysis.result?.severity || 'unknown';
  return [
    { text: `安全级别：${severity}`, raw: `textsafe:severity:${severity}`, sensitive: ['unsafe', 'controversial'].includes(severity) },
    ...(analysis.result?.categories || []).map((value) => ({
      text: value, raw: `textsafe:category:${value}`, sensitive: value !== 'none'
    }))
  ];
}

function textPrivacyTags(analysis) {
  if (!analysis || analysis.status !== 'succeeded') return [];
  const level = analysis.result?.privacyLevel || 'unknown';
  return [
    { text: `隐私级别：${level}`, raw: `textprivacy:level:${level}`, sensitive: !['none', 'low'].includes(level) },
    ...(analysis.result?.categories || []).map((value) => ({
      text: value, raw: `textprivacy:category:${value}`, sensitive: value !== 'none'
    }))
  ];
}

function scoredModelTags(analysis, field, prefix, maximum = 200) {
  if (!analysis || analysis.status !== 'succeeded') return [];
  return (analysis.result?.[field] || []).slice(0, maximum).map((tag) => ({
    text: `${tag.nameZh || tag.name} · ${Math.round((tag.score || 0) * 100)}%`,
    raw: `${prefix}:${tag.name}`,
    sensitive: tag.facet === 'safety'
  }));
}

function modelStateLabel(item, kind) {
  return {
    current: '当前版本', not_run: '未分析', needs_rerun: '需重跑', failed: '当前版本失败'
  }[item.analysisStates?.[kind]] || '';
}

function ocrTagNames(analysis, maximum = 8) {
  if (!analysis || analysis.status !== 'succeeded' || !analysis.result) return [];
  return [
    ...(analysis.result.privacyTags || []).map((tag) => `ocr:privacy:${tag}`),
    ...(analysis.result.adultTags || []).map((tag) => `ocr:adult:${tag}`),
    ...(analysis.result.contentTags || []).map((tag) => `ocr:content:${tag}`)
  ].slice(0, maximum);
}

function readableOcrTag(rawTag) {
  const parts = rawTag.split(':');
  const group = { privacy: '隐私', adult: '成人文字', content: '内容' }[parts[1]] || 'OCR';
  const key = parts.slice(2).join(':') || parts[1];
  const value = ocrLabels[key] || key || rawTag;
  return `${group} · ${value}`;
}

function ocrStatusText(analysis) {
  if (!analysis || analysis.status !== 'succeeded') return 'OCR 分析失败。';
  const stats = analysis.result?.ocrStats || {};
  if (!(stats.acceptedRegionCount > 0)) return '扫描完成；未检测到达到置信阈值的文字。';
  const privacyCount = (analysis.result?.privacyTags || []).length;
  const adultCount = (analysis.result?.adultTags || []).length;
  if (privacyCount || adultCount) return `识别到文字，并命中 ${privacyCount + adultCount} 项隐私/成人文字规则。`;
  return '识别到文字；未命中隐私或成人文字规则（不等同于安全结论）。';
}

function ocrDetailGroups(analysis) {
  const result = analysis?.result || {};
  const profile = []; const scripts = [];
  for (const tag of result.contentTags || []) {
    const raw = `ocr:content:${tag}`;
    const item = { text: ocrLabels[tag] || tag, raw };
    if (tag.startsWith('script:')) scripts.push(item); else profile.push(item);
  }
  return {
    profile,
    scripts,
    privacy: (result.privacyTags || []).map((tag) => ({ text: ocrLabels[tag] || tag, raw: `ocr:privacy:${tag}`, sensitive: true })),
    adult: (result.adultTags || []).map((tag) => ({ text: ocrLabels[tag] || tag, raw: `ocr:adult:${tag}`, sensitive: true }))
  };
}

function sourceTagGroup(label, source, tags) {
  if (!tags.length) return null;
  const group = document.createElement('div'); group.className = `tag-source-group tag-source-${source}`;
  const heading = document.createElement('div'); heading.className = 'tag-source-heading'; heading.textContent = label;
  const values = document.createElement('div'); values.className = 'chips';
  for (const tag of tags) {
    const item = typeof tag === 'string' ? { text: tag, raw: tag } : tag;
    values.append(chip(item.text, `${item.sensitive ? 'sensitive ' : ''}source-${source}`, item.raw));
  }
  group.append(heading, values); return group;
}

function sourceStatusGroup(label, source, status) {
  const group = document.createElement('div'); group.className = `tag-source-group tag-source-${source}`;
  const heading = document.createElement('div'); heading.className = 'tag-source-heading'; heading.textContent = label;
  const message = document.createElement('p'); message.className = 'tag-source-status'; message.textContent = status;
  group.append(heading, message); return group;
}

function nudenetTagNames(analysis, maximum = 8) {
  if (!analysis || analysis.status !== 'succeeded' || !analysis.result) return [];
  const values = (analysis.result.detections || []).map((item) => `nudenet:${item.type}`);
  if (analysis.result.explicitCandidate) values.unshift('nudenet:explicit');
  return [...new Set(values)].slice(0, maximum);
}

function marqoTagNames(analysis) {
  if (!analysis || analysis.status !== 'succeeded' || !analysis.result?.label) return [];
  return [`marqo:${analysis.result.label}`];
}

function freepikLabelText(label) {
  return ({ neutral: '安全', low: '低风险提示', medium: '中等敏感', high: '高度敏感' })[label] || '未返回结果';
}

function vlmArbiterSummary(analysis) {
  if (analysis.status !== 'succeeded') return '终审失败，可在任务页重试。';
  const result = analysis.result || {};
  const labels = { safe: '正常', suggestive: '偏敏', explicit: '高敏' };
  const verdict = labels[result.verdict || analysis.rating] || '未能分级';
  const confidence = Number.isFinite(result.confidence) ? ` · 把握 ${Math.round(result.confidence * 100)}%` : '';
  return [verdict + confidence, result.reason].filter(Boolean).join('\n');
}

function blueEyeLabelText(label) {
  return ({ safe: '安全', suggestive: '偏敏感', explicit: '高敏感' })[label] || '未返回结果';
}

function joyCaptionTagNames(analysis, maximum = 8) {
  if (!analysis || analysis.status !== 'succeeded') return [];
  return (analysis.result?.detailedTags || []).slice(0, maximum).map((item) => item.name);
}

function artworkDecisionLabel(item) {
  if (!item.manualArtwork) return item.modelArtwork === null ? '尚无通用模型判断' : '沿用通用模型候选';
  return item.manualArtwork.basis === 'accepted_general_model'
    ? '人工已接受通用模型判断'
    : '人工直接判断（优先于模型）';
}

async function saveArtworkDecisions(sha256s, action) {
  const result = await api('/api/artwork-decisions', {
    method: 'POST', body: JSON.stringify({ sha256s, action })
  });
  for (const sha of sha256s) state.gallery.selected.delete(sha);
  const entries = Object.entries(result.historyIds || {}).map(([sha256, historyId]) => ({ sha256, historyId }));
  pushUndo(entries, 'artwork', artworkActionLabels[action] || 'artwork 判断');
  showToast(`已更新 ${result.updated} 张图片的 artwork 判断`, false, { label: '撤销' });
  return result;
}

function manualPrivacyTag(item) {
  return item?.manualPrivacy?.tag || item?.manualPrivacy || '';
}

async function savePrivacyDecisions(sha256s, action) {
  const tag = action === 'clear' ? '' : action;
  const result = await api('/api/privacy-decisions', {
    method: 'POST', body: JSON.stringify({ sha256s, tag })
  });
  state.gallery.selected.clear();
  const entries = Object.entries(result.historyIds || {}).map(([sha256, historyId]) => ({ sha256, historyId }));
  const label = privacyLabels[tag] || '恢复自动判断';
  pushUndo(entries, 'privacy', label);
  showToast(`${result.updated} 张图片 · ${label}`, false, { label: '撤销' });

  const updatedShas = new Set(sha256s);
  for (const sha of updatedShas) state.revealedShas.delete(sha);
  if (tag) {
    for (const item of [...state.gallery.items, ...state.items, ...state.lightbox.items, state.detail]) {
      if (item && updatedShas.has(item.sha256)) item.manualPrivacy = tag;
    }
    if (state.detail && updatedShas.has(state.detail.sha256)) renderDetailPrivacy(state.detail);
    if (state.view === 'gallery') renderGallery();
    syncActiveViewPrivacyClasses();
  }
  await refreshLightboxPrivacy(updatedShas, tag);
  if (state.space !== 'all') guarded(() => loadSpaceSidebar(state.view));
  return result;
}

async function applySelectedPrivacyAction(action) {
  const sha256s = [...state.gallery.selected];
  if (!sha256s.length) return;
  await applyGalleryBatches(sha256s, (batch) => savePrivacyDecisions(batch, action));
}

async function applyGalleryBatches(sha256s, apply) {
  try {
    for (let index = 0; index < sha256s.length; index += 200) {
      const batch = sha256s.slice(index, index + 200);
      await apply(batch);
      for (const sha of batch) state.gallery.selected.delete(sha);
    }
  } finally {
    await loadGallery();
  }
}

function computeSelectionUi(selectedCount, selectMode) {
  return {
    selecting: Boolean(selectMode),
    bulkVisible: Boolean(selectMode),
    hasSelection: Boolean(selectMode) && Number(selectedCount) > 0
  };
}

function syncGallerySelectUI() {
  const ui = computeSelectionUi(state.gallery.selected.size, state.gallery.selectMode);
  document.body.classList.toggle('gallery-selecting', ui.selecting);
  document.body.classList.toggle('bulk-active', ui.bulkVisible);
  elements['gallery-bulk-toolbar'].hidden = !ui.bulkVisible;
  elements['gallery-select-toggle'].classList.toggle('active', ui.selecting);
  elements['gallery-select-toggle'].setAttribute('aria-pressed', String(ui.selecting));
  elements['gallery-select-toggle'].textContent = ui.selecting ? '退出选择' : '选择';
  const hasCategory = Boolean(elements['gallery-org-category'].value);
  elements['gallery-org-categorize'].disabled = !ui.hasSelection || !hasCategory;
  elements['gallery-org-categorize'].title = hasCategory ? '' : '请先选择大类';
  if (elements['gallery-confirm-suggested']) elements['gallery-confirm-suggested'].disabled = !ui.hasSelection;
}

function toggleGallerySelection(sha256) {
  if (state.gallery.selected.has(sha256)) state.gallery.selected.delete(sha256);
  else state.gallery.selected.add(sha256);
  const card = elements['gallery-grid'].querySelector('[data-sha="' + CSS.escape(sha256) + '"]');
  const input = card?.querySelector('.card-selector input');
  if (input) input.checked = state.gallery.selected.has(sha256);
  renderGallerySelection();
}

function galleryListRange() {
  const { offset, items, total, selected } = state.gallery;
  const first = total && items.length ? offset + 1 : 0;
  const last = Math.min(offset + items.length, total);
  return '第 ' + first + '–' + last + ' 项 / 共 ' + total + ' 项 · 已选 ' + selected.size + ' 项';
}

function renderGallerySelection() {
  const selectable = state.gallery.items;
  const selected = state.gallery.selected;
  const selectedOnPage = selectable.filter((item) => selected.has(item.sha256)).length;
  if (state.gallery.browse === 'list') elements['gallery-browse-count'].textContent = galleryListRange();
  elements['gallery-select-page'].disabled = !selectable.length;
  elements['gallery-selection-count'].textContent = `已选择 ${selected.size} 张`;
  elements['gallery-select-page'].checked = Boolean(selectable.length) && selectedOnPage === selectable.length;
  elements['gallery-select-page'].indeterminate = selectedOnPage > 0 && selectedOnPage < selectable.length;
  for (const id of ['gallery-accept-artwork-model', 'gallery-set-artwork', 'gallery-set-not-artwork', 'gallery-clear-artwork', 'gallery-output-selected', 'gallery-org-reopen']) {
    elements[id].disabled = selected.size === 0;
  }
  for (const button of elements['gallery-bulk-privacy'].querySelectorAll('[data-privacy-action]')) {
    button.disabled = selected.size === 0;
  }
  syncGallerySelectUI();
  renderHideUnanalyzedUI();
}

async function applySelectedArtworkAction(action) {
  const sha256s = [...state.gallery.selected];
  if (!sha256s.length) return;
  await applyGalleryBatches(sha256s, (batch) => saveArtworkDecisions(batch, action));
}

function applyPaintToCard(card) {
  const painting = state.gallery.painting;
  if (!painting?.active || !card) return;
  const input = card.querySelector('.card-selector input');
  if (!input || input.disabled) return;
  const sha256 = card.dataset.sha;
  if (!sha256) return;
  if (painting.value) state.gallery.selected.add(sha256);
  else state.gallery.selected.delete(sha256);
  input.checked = painting.value;
  card.classList.toggle('paint-hit', painting.value);
  renderGallerySelection();
}

function startPaintAutoScroll() {
  stopPaintAutoScroll();
  state.gallery.paintScrollTimer = setInterval(() => {
    const speed = state.gallery.paintScrollSpeed || 0;
    if (speed) window.scrollBy(0, speed);
  }, 30);
}

function stopPaintAutoScroll() {
  if (state.gallery.paintScrollTimer) {
    clearInterval(state.gallery.paintScrollTimer);
    state.gallery.paintScrollTimer = null;
  }
  state.gallery.paintScrollSpeed = 0;
}

function updatePaintAutoScroll(clientY) {
  const margin = 90;
  if (clientY < margin) {
    state.gallery.paintScrollSpeed = -Math.max(6, Math.ceil((margin - clientY) / 5));
  } else if (clientY > window.innerHeight - margin) {
    state.gallery.paintScrollSpeed = Math.max(6, Math.ceil((clientY - (window.innerHeight - margin)) / 5));
  } else {
    state.gallery.paintScrollSpeed = 0;
  }
}

function beginPaintSelection(event) {
  const selector = event.target.closest('.card-selector');
  if (!selector || event.button !== 0) return;
  const card = selector.closest('.gallery-card');
  const input = selector.querySelector('input');
  if (!card || !input || input.disabled) return;
  event.preventDefault();
  state.gallery.painting = {
    active: true,
    value: !input.checked,
    pointerId: event.pointerId,
    startX: event.clientX,
    startY: event.clientY,
    moved: false
  };
  document.body.classList.add('paint-selecting');
  applyPaintToCard(card);
  startPaintAutoScroll();
  try { elements['gallery-grid'].setPointerCapture(event.pointerId); } catch (_) { /* pointer already gone */ }
}

function movePaintSelection(event) {
  const painting = state.gallery.painting;
  if (!painting?.active || painting.pointerId !== event.pointerId) return;
  if (!painting.moved && Math.abs(event.clientX - painting.startX) + Math.abs(event.clientY - painting.startY) > 4) {
    painting.moved = true;
  }
  const target = document.elementFromPoint(event.clientX, event.clientY);
  const card = target?.closest('.gallery-card');
  if (card) applyPaintToCard(card);
  updatePaintAutoScroll(event.clientY);
}

function endPaintSelection(event) {
  const painting = state.gallery.painting;
  if (!painting?.active) return;
  if (event && painting.pointerId !== event.pointerId) return;
  state.ignoreSelectorChangeUntil = Date.now() + 300;
  if (painting.moved) state.suppressCardClickUntil = Date.now() + 250;
  state.gallery.painting = null;
  document.body.classList.remove('paint-selecting');
  elements['gallery-grid'].querySelectorAll('.gallery-card.paint-hit')
    .forEach((card) => card.classList.remove('paint-hit'));
  stopPaintAutoScroll();
  renderGallerySelection();
}

function renderDetailArtworkDecision(item) {
  const checkbox = elements['detail-artwork-check'];
  checkbox.checked = item.effectiveArtwork === true;
  checkbox.disabled = item.status !== 'classified';
  elements['detail-artwork-source'].textContent = artworkDecisionLabel(item);
  elements['detail-artwork-clear'].hidden = !item.manualArtwork;
  elements['detail-artwork-clear'].disabled = item.status !== 'classified';
}

function renderPrivacyActions(group, item) {
  const tag = manualPrivacyTag(item);
  for (const button of group.querySelectorAll('[data-privacy-action]')) {
    const active = button.dataset.privacyAction === tag;
    button.setAttribute('aria-pressed', String(active));
    button.title = active ? '再次点击恢复自动判断' : button.textContent;
  }
}

function renderDetailPrivacy(item) {
  renderPrivacyActions(elements['detail-privacy-actions'], item);
  const tag = manualPrivacyTag(item);
  const badge = elements['detail-privacy-source'];
  badge.textContent = privacyLabels[tag] || (hasScreenPrivacy(item) ? '自动 · 有隐私线索' : '自动 · 常规');
  badge.classList.toggle('tone-manual', tag === 'normal');
  badge.classList.toggle('tone-private', tag === 'nsfw' || tag === 'private_self');
}

function videoDurationText(item) {
  if (!(item.durationSeconds > 0)) return '视频';
  const seconds = Math.round(item.durationSeconds);
  return Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0');
}

function galleryListCells(item, primary) {
  const cell = (className, title, subtitle) => {
    const container = document.createElement('div');
    container.className = className;
    const text = document.createElement('div');
    text.textContent = title;
    container.append(text);
    if (subtitle) {
      const secondary = document.createElement('small');
      secondary.textContent = subtitle;
      container.append(secondary);
    }
    return container;
  };
  const path = item.paths?.[0] || '';
  const slash = path.lastIndexOf('/');
  const name = cell('gallery-list-name', path.slice(slash + 1) || item.sha256, slash < 0 ? '图库根目录' : path.slice(0, slash));
  name.title = protectedOnScreen(item) ? '' : path;
  const placeholder = document.createElement('div');
  placeholder.className = 'gallery-list-placeholder';
  placeholder.textContent = privacyPlaceholder(item);
  const modified = Number(item.mtimeNs) > 0 ? new Date(item.mtimeNs / 1e6).toISOString().slice(0, 16).replace('T', ' ') : '';
  const taken = item.takenAt?.slice(0, 16).replace('T', ' ');
  const dates = cell('gallery-list-dates', taken ? '拍摄 ' + taken : '拍摄日期未知', modified && '修改 ' + modified);
  const dimensions = item.width && item.height ? item.width + ' × ' + item.height : '尺寸未知';
  const stats = cell('gallery-list-stats', dimensions, item.sizeBytes != null ? formatBytes(item.sizeBytes) : '');
  const status = document.createElement('div');
  status.className = 'gallery-list-status';
  status.append(chip(primary.text, 'tone-' + primary.tone));
  const manual = manualPrivacyTag(item);
  const conflict = item.projection?.reviewRequired;
  const privacy = manual === 'normal' ? '已确认常规' : manual === 'private_self' ? '本人隐私'
    : manual === 'nsfw' ? '已标记私密' : conflict ? '有敏感线索待复核'
    : isSensitiveItem(item) ? '有敏感线索' : '常规';
  status.append(chip(privacy, isSensitiveItem(item) ? 'sensitive' : ''));
  const actions = document.createElement('div');
  actions.className = 'gallery-list-actions';
  const buttons = [
    ['打开详情', () => openDetail(item)],
    ['比较相似项', async () => {
      await openDetail(item);
      if (state.detail?.sha256 !== item.sha256) return;
      await loadSimilar();
      if (state.detail?.sha256 === item.sha256) elements['similar-panel'].scrollIntoView({ block: 'nearest' });
    }],
    ['标记常规', () => applyItemPrivacyAction(item, 'normal'), manual === 'normal'],
    ['标记私密', () => applyItemPrivacyAction(item, 'nsfw'), manual === 'nsfw' || manual === 'private_self'],
  ];
  for (const [label, action, disabled] of buttons) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'quiet';
    button.textContent = label;
    button.disabled = Boolean(disabled);
    button.addEventListener('click', () => guarded(action));
    actions.append(button);
  }
  return [name, placeholder, dates, stats, status, actions];
}

function renderGalleryCard(item) {
  return renderItemCard(item, {
    kind: 'gallery', listRow: state.gallery.browse === 'list',
    selectable: state.gallery.selectMode,
    selected: state.gallery.selected.has(item.sha256),
    onToggleSelect: (entry, checked) => {
      if (checked) state.gallery.selected.add(entry.sha256); else state.gallery.selected.delete(entry.sha256);
      renderGallerySelection();
    },
    onActivate: (entry) => {
      if (state.gallery.selectMode) toggleGallerySelection(entry.sha256);
      else guarded(() => openDetail(entry));
    },
    menu: galleryCardMenu(item)
  });
}

function appendGalleryBatch(items) {
  if (!items.length) return;
  const batch = document.createElement('div');
  batch.className = state.gallery.browse === 'list' ? 'gallery-list' : 'gallery-grid gallery-batch';
  batch.append(...items.map(renderGalleryCard));
  elements['gallery-grid'].append(batch);
}

function renderBrowseControls() {
  const { browse } = state.gallery;
  elements['gallery-view'].dataset.browse = browse;
  document.querySelectorAll('[data-browse]').forEach((button) => {
    button.setAttribute('aria-pressed', String(button.dataset.browse === browse));
  });
  elements['gallery-grid-options'].hidden = browse !== 'grid';
  elements['gallery-timeline-options'].hidden = browse !== 'timeline';
  elements['gallery-timeline'].hidden = browse !== 'timeline';
  elements['gallery-grid'].hidden = browse === 'timeline';
  const sort = elements['gallery-sort'];
  if (semanticGalleryActive()) {
    if (sort.value !== 'relevance') state.gallery.sort = sort.value || 'taken_desc';
    sort.value = 'relevance';
  } else if (sort.value === 'relevance') sort.value = state.gallery.sort;
  sort.disabled = browse === 'timeline' || semanticGalleryActive();
  elements['gallery-pager'].hidden = browse !== 'list';
}

function renderGallery({ append = null } = {}) {
  renderBrowseControls();
  elements['gallery-save-smart'].hidden = !semanticGalleryActive();
  const { browse, batches, items, total, offset } = state.gallery;
  if (browse === 'timeline') {
    renderTimeline();
    renderGallerySelection();
    renderActiveFilters();
    return;
  }
  if (append) appendGalleryBatch(append);
  else {
    const grid = elements['gallery-grid'];
    const focusedCard = document.activeElement.closest('.gallery-card');
    const focusedSha = grid.contains(focusedCard) ? focusedCard.dataset.sha : '';
    grid.replaceChildren();
    for (const batch of browse === 'grid' && batches.length ? batches : [items]) appendGalleryBatch(batch);
    if (focusedSha) grid.querySelector('.gallery-card[data-sha="' + CSS.escape(focusedSha) + '"]')?.focus({ preventScroll: true });
  }
  const last = Math.min(offset + items.length, total);
  elements['gallery-count'].textContent = galleryScopeLabel(elements['gallery-classification'].value);
  elements['gallery-browse-count'].textContent = browse === 'grid'
    ? '已加载 ' + items.length + ' / ' + total + ' 项' : galleryListRange();
  elements['gallery-empty'].textContent = '当前筛选条件下没有内容。';
  elements['gallery-empty'].hidden = items.length > 0;
  const pageNumber = elements['gallery-page-number'];
  pageNumber.value = String(Math.floor(offset / state.gallery.limit) + 1);
  pageNumber.max = String(Math.max(1, Math.ceil(total / state.gallery.limit)));
  elements['gallery-previous'].disabled = offset === 0;
  elements['gallery-next'].disabled = last >= total;
  const more = elements['gallery-more'];
  more.hidden = browse !== 'grid' || !state.gallery.nextCursor;
  elements['gallery-load-more'].disabled = state.gallery.loadingMore;
  galleryObserver?.disconnect();
  if (!more.hidden && !semanticGalleryActive()) galleryObserver?.observe(more);
  renderGallerySelection();
  renderActiveFilters();
}

function formatBytes(value) {
  if (!Number.isFinite(Number(value)) || Number(value) < 0) return '';
  const units = ['B', 'KiB', 'MiB', 'GiB']; let size = Number(value); let unit = 0;
  while (size >= 1024 && unit < units.length - 1) { size /= 1024; unit++; }
  return `${size.toFixed(unit ? 1 : 0)} ${units[unit]}`;
}

function detailCard(title, count = '') {
  const card = document.createElement('details'); card.className = 'detail-card'; card.open = true;
  const heading = document.createElement('summary'); heading.textContent = title;
  if (count !== '') { const small = document.createElement('small'); small.textContent = `${count} 个标签`; heading.append(small); }
  card.append(heading); return card;
}

function appendDetailMeta(card, text) {
  const meta = document.createElement('p'); meta.className = 'detail-meta'; meta.textContent = text; card.append(meta);
}

function analysisVersion(analysis) {
  return `${analysis.modelId}@${analysis.modelRevision.slice(0, 12)} · ${analysis.provider} · ${analysis.analyzedAt}`;
}

function appendTextRecognitionEvidence(item) {
  const textSafety = analysisByKind(item, 'text_safety_semantics');
  const textPrivacy = analysisByKind(item, 'text_privacy_semantics');
  const ocr = analysisByKind(item, 'text_safety_ocr');
  if (!textSafety && !textPrivacy && !ocr) return;
  const safetyTags = textSafetyTags(textSafety);
  const privacyTags = textPrivacyTags(textPrivacy);
  const groups = ocr ? ocrDetailGroups(ocr) : { profile: [], scripts: [], privacy: [], adult: [] };
  const ocrTagCount = Object.values(groups).reduce((total, tags) => total + tags.length, 0);
  const card = document.createElement('div');
  const sources = item.projection?.sources;
  const clues = [
    ...(sources?.ocrPrivacy || []).map((tag) => (readableOcrTag('ocr:privacy:' + tag)) + ' · 已检出'),
    ...(sources?.ocrPrivacyClues || []).map((tag) => (readableOcrTag('ocr:privacy:' + tag)) + ' · 待核实')
  ];
  const confidence = ocr?.result?.ocrStats?.meanConfidence;
  if (!clues.length && privacyTags.length) clues.push(...privacyTags.slice(0, 3).map((tag) => tag.text));
  if (typeof confidence === 'number') clues.push('文字识别 ' + Math.round(confidence * 100) + '%');
  elements['detail-text-clues'].textContent = [...new Set(clues)].join(' / ');
  if (textSafety) {
    if (safetyTags.length) card.append(sourceTagGroup('文本安全区域', 'text-safety', safetyTags));
    appendDetailMeta(card, `文本安全 · ${analysisVersion(textSafety)}`);
  } else {
    card.append(sourceStatusGroup('文本安全区域', 'text-safety', '尚未分析'));
  }
  if (textPrivacy) {
    if (privacyTags.length) card.append(sourceTagGroup('隐私语义区域', 'text-privacy', privacyTags));
    appendDetailMeta(card, `隐私语义 · ${analysisVersion(textPrivacy)}`);
  } else {
    card.append(sourceStatusGroup('隐私语义区域', 'text-privacy', '尚未分析'));
  }
  const rawOcr = document.createElement('details'); rawOcr.className = 'detail-subcard raw-ocr'; rawOcr.open = false;
  const rawHeading = document.createElement('summary'); rawHeading.textContent = `OCR 文字区域（${ocrTagCount} 个派生标签）`;
  rawOcr.append(rawHeading);
  if (ocr) {
    if (groups.profile.length) rawOcr.append(sourceTagGroup('文字概况', 'ocr', groups.profile));
    if (groups.scripts.length) rawOcr.append(sourceTagGroup('文字体系', 'ocr', groups.scripts));
    const clues = new Set(item.projection?.sources?.ocrPrivacyClues || []);
    const needsCheck = (tag) => clues.has(tag.raw.split(':').at(-1));
    const privacy = groups.privacy.filter((tag) => !needsCheck(tag));
    const unverified = groups.privacy.filter(needsCheck);
    if (privacy.length) rawOcr.append(sourceTagGroup('文字隐私证据', 'ocr', privacy));
    if (unverified.length) rawOcr.append(sourceTagGroup('待核实线索', 'ocr', unverified));
    if (groups.adult.length) rawOcr.append(sourceTagGroup('规则成人文字候选', 'ocr', groups.adult));
    const status = document.createElement('p'); status.className = 'detail-summary ocr-status'; status.textContent = ocrStatusText(ocr); rawOcr.append(status);
    const stats = ocr.result?.ocrStats || {};
      const sidecar = ocr.result?.ocrSidecar;
      const textStorage = ocr.result?.recognizedTextPersisted && sidecar?.relativePath
        ? `OCR sidecar：${sidecar.relativePath}` : '旧结果没有 OCR sidecar';
      const resizeInfo = Number(stats.gpuMemoryRetryCount || 0) > 0
        ? ` · 显存自适应 ${stats.requestedMaxSide}→${stats.appliedMaxSide}（重试 ${stats.gpuMemoryRetryCount} 次）`
        : '';
      appendDetailMeta(rawOcr, `候选区域 ${stats.regionCount || 0} · 已采纳 ${stats.acceptedRegionCount || 0} · 字符数 ${stats.characterCount || 0} · 平均置信度 ${Math.round((stats.meanConfidence || 0) * 100)}%${resizeInfo} · ${textStorage} · ${analysisVersion(ocr)}`);
  } else {
    appendDetailMeta(rawOcr, '尚未执行 OCR 提取。');
  }
  card.append(rawOcr);
  const snippets = document.createElement('p');
  snippets.id = 'detail-ocr-snippets';
  snippets.textContent = ocr?.result?.recognizedTextPersisted ? '展开后读取已识别文字。' : '暂无可读取的文字片段。';
  elements['detail-text-evidence'].append(snippets, card);
  elements['detail-text-privacy'].hidden = false;
}

function renderDetailQuickMeta(item) {
  const list = elements['detail-quickmeta'];
  list.replaceChildren();
  const metadata = item.metadata;
  const modified = Number(item.mtimeNs);
  const taken = metadata?.taken_at || item.takenAt;
  const rows = [
    ['拍摄日期', taken ? String(taken).slice(0, 10) : '未知'],
    ['修改日期', modified > 0 ? new Date(modified / 1e6).toISOString().slice(0, 10) : '未知']
  ];
  const width = metadata?.width || item.width;
  const height = metadata?.height || item.height;
  if (width && height) rows.push(['像素尺寸', width + ' × ' + height]);
  if (isVideoItem(item)) rows.push(['时长', videoDurationText({ durationSeconds: metadata?.duration_seconds ?? item.durationSeconds })]);
  for (const [label, value] of rows) {
    const term = document.createElement('dt'); term.textContent = label;
    const description = document.createElement('dd'); description.textContent = value;
    list.append(term, description);
  }
  list.hidden = rows.length === 0;
  const summaryLine = elements['detail-summary-line'];
  const summaryText = item.standard?.summary || item.model?.summary || item.summary || '';
  if (summaryText) { summaryLine.textContent = summaryText; summaryLine.hidden = false; }
  else { summaryLine.textContent = ''; summaryLine.hidden = true; }
}

function renderDetailMetadata(item) {
  if (elements['detail-live-play']) {
    elements['detail-live-play'].hidden = !item.liveVideoSha256;
    elements['detail-live-play'].dataset.playing = '0';
    elements['detail-live-play'].textContent = '▶ 实况 LIVE';
  }
  renderDetailArtworkDecision(item);
  renderDetailPrivacy(item);
  renderDetailOrganization(item);
  renderDetailQuickMeta(item);
  elements['detail-metadata'].replaceChildren();
  elements['detail-basic'].replaceChildren();
  const metadata = item.metadata;
  if (metadata) {
    const values = [];
    if (metadata.taken_at) values.push(['拍摄时间', String(metadata.taken_at).replace('T', ' ')]);
    if (metadata.source_app) values.push(['来源应用', metadata.source_app]);
    if (metadata.location_label || (metadata.gps_lat != null && metadata.gps_lon != null)) {
      if (state.privacyBlur) {
        values.push(['拍摄地点', '📍 地点已隐私隐藏（关闭隐私遮挡可见）']);
      } else {
        const locText = metadata.location_label || `${Number(metadata.gps_lat).toFixed(4)}, ${Number(metadata.gps_lon).toFixed(4)}`;
        values.push(['拍摄地点', `📍 ${locText}`]);
        if (metadata.gps_lat != null && metadata.gps_lon != null) {
          const altPart = metadata.gps_alt != null ? ` · 海拔 ${metadata.gps_alt}m` : '';
          values.push(['GPS 坐标', `${Number(metadata.gps_lat).toFixed(5)}, ${Number(metadata.gps_lon).toFixed(5)}${altPart}`]);
        }
      }
    }
    if (metadata.camera_make || metadata.camera_model) {
      values.push(['相机', [metadata.camera_make, metadata.camera_model].filter(Boolean).join(' ')]);
    }
    if (metadata.lens_model) values.push(['镜头', metadata.lens_model]);
    if (metadata.width && metadata.height) values.push(['像素尺寸', `${metadata.width} × ${metadata.height}`]);
    if (metadata.duration_seconds != null && Number.isFinite(Number(metadata.duration_seconds))) {
      const secs = Math.max(0, Math.round(Number(metadata.duration_seconds)));
      const mm = Math.floor(secs / 60);
      const ss = String(secs % 60).padStart(2, '0');
      values.push(['视频时长', `${mm}:${ss}`]);
    }
    const exposure = [];
    if (metadata.focal_length) exposure.push(`${Math.round(Number(metadata.focal_length))}mm`);
    if (metadata.f_number) exposure.push(`f/${Number(metadata.f_number).toFixed(1)}`);
    if (metadata.exposure_time) {
      const seconds = Number(metadata.exposure_time);
      exposure.push(seconds >= 1 ? `${seconds} 秒` : `1/${Math.round(1 / seconds)} 秒`);
    }
    if (metadata.iso) exposure.push(`ISO ${metadata.iso}`);
    if (exposure.length) values.push(['曝光', exposure.join(' · ')]);
    if (metadata.software) values.push(['软件', metadata.software]);
    const card = detailCard('拍摄元信息');
    if (values.length) {
      const list = document.createElement('dl'); list.className = 'metadata-list';
      for (const [label, value] of values) {
        const term = document.createElement('dt'); term.textContent = label;
        const description = document.createElement('dd'); description.textContent = value;
        list.append(term, description);
      }
      card.append(list);
    }
    const gpsHint = metadata.gps_lat != null ? '含离线解析 GPS（仅本地存储）' : '无 GPS 坐标';
    appendDetailMeta(card, metadata.status === 'ok'
      ? `本地 EXIF 提取 · ${gpsHint} · ${metadata.extracted_at || ''}`
      : `提取状态：${metadata.status}${metadata.error ? ` · ${metadata.error}` : ''}`);
    elements['detail-basic'].append(card);
  }
  const projection = item.projection;
  if (projection) {
    const tags = [
      { text: `域：${fusionDomainLabels[projection.domain] || projection.domain}`, raw: `fusion:domain:${projection.domain}` },
      {
        text: `投影敏感性：${projection.projectedSensitivity}`,
        raw: `fusion:sensitivity:${projection.projectedSensitivity}`,
        sensitive: projection.projectedSensitivity !== 'normal'
      }
    ];
    for (const [source, value] of Object.entries(projection.sources || {})) {
      if (source === 'general') continue;
      tags.push({
        text: `${source}：${Array.isArray(value) ? value.join('、') : value}`,
        raw: `fusion:source:${source}`
      });
    }
    const card = detailCard('敏感性融合投影', tags.length);
    card.append(sourceTagGroup('版本化融合证据', 'safety', tags));
    if (projection.conflicts?.length) {
      card.append(sourceTagGroup('冲突', 'safety', projection.conflicts.map((kind) => ({
        text: fusionConflictLabels[kind] || kind, raw: `fusion:conflict:${kind}`, sensitive: true
      }))));
    }
    appendDetailMeta(card, `策略 ${projection.policyVersion} · ${projection.reviewRequired ? '建议人工复核' : '无冲突'}`);
    elements['detail-metadata'].append(card);
  }
  if (item.standard) {
    const tags = standardTags(item.standard).map((tag) => ({ text: tag, raw: tag, sensitive: tag === 'adult' }));
    const card = detailCard('人工标准分类（当前主分类）', tags.length);
    card.append(sourceTagGroup('人工确认', 'main', tags));
    if (item.standard.summary) { const summary = document.createElement('p'); summary.className = 'detail-summary'; summary.textContent = item.standard.summary; card.append(summary); }
    appendDetailMeta(card, `人工复核状态 ${item.reviewStatus || 'open'}`);
    elements['detail-metadata'].append(card);
  }
  const generalVision = analysisByKind(item, 'general_vision_classifier');
  const generalResult = generalVision?.result
    ? { ...generalVision.result, artworkPresence: item.model?.artworkPresence || 'unknown' }
    : item.model;
  if (generalResult) {
    const groups = generalVisionGroups(generalResult);
    const tagCount = groups.dimensions.length + groups.semantics.length + groups.safeguards.length;
    const card = detailCard(`通用视觉模型证据${item.standard ? '' : '（当前主分类）'}`, tagCount);
    if (groups.dimensions.length) card.append(sourceTagGroup('分类维度', 'vision', groups.dimensions));
    if (groups.semantics.length) card.append(sourceTagGroup('语义标签', 'vision', groups.semantics));
    if (groups.safeguards.length) card.append(sourceTagGroup('隐私与质量', 'vision', groups.safeguards));
    if (generalResult.summary) { const summary = document.createElement('p'); summary.className = 'detail-summary'; summary.textContent = generalResult.summary; card.append(summary); }
    const confidence = `内容判断 ${Math.round((generalResult.contentConfidence ?? item.contentConfidence ?? 0) * 100)}% · 敏感判断 ${Math.round((generalResult.sensitivityConfidence ?? item.sensitivityConfidence ?? 0) * 100)}%`;
    appendDetailMeta(card, generalVision
      ? `${confidence} · ${analysisVersion(generalVision)}`
      : `${confidence} · 旧数据兼容视图`);
    elements['detail-metadata'].append(card);
  }
  const importantSummary = analysisByKind(item, 'important_tag_summary');
  if (importantSummary) {
    const tags = scoredModelTags(importantSummary, 'summaryTags', 'summary:tag');
    const card = detailCard('确定性重要摘要', tags.length);
    if (tags.length) card.append(sourceTagGroup('重要摘要标签', 'summary', tags));
    appendDetailMeta(card, `${modelStateLabel(item, 'important_tag_summary') || '历史证据'} · ${analysisVersion(importantSummary)}`);
    elements['detail-metadata'].append(card);
  }
  const ram = analysisByKind(item, 'general_dense_tagger');
  if (ram) {
    const selected = scoredModelTags(ram, 'selectedTags', 'ram:selected');
    const candidates = scoredModelTags(ram, 'candidateTags', 'ram:candidate');
    const card = detailCard('RAM++ 通用密集标签', selected.length + candidates.length); card.open = false;
    if (selected.length) card.append(sourceTagGroup('正式命中（官方逐类阈值）', 'ram', selected));
    if (candidates.length) card.append(sourceTagGroup('低阈值候选（不是正式命中）', 'ram-candidate', candidates));
    const stats = ram.result?.tagStats || {};
    appendDetailMeta(card, `${modelStateLabel(item, 'general_dense_tagger') || '历史证据'} · 正式命中 ${stats.selectedCount ?? selected.length} · 候选 ${stats.candidateCount ?? candidates.length} · ${analysisVersion(ram)}`);
    elements['detail-metadata'].append(card);
  }
  const wd = item.specialized;
  if (wd) {
    const general = (wd.generalTags || []).map((tag) => ({ text: tag.name, raw: `wd:general:${tag.name}` }));
    const characters = (wd.characterTags || []).map((tag) => ({ text: tag.name, raw: `wd:character:${tag.name}` }));
    const total = 1 + general.length + characters.length;
    const card = detailCard('WD 动漫/漫画标签', total); card.open = false;
    card.append(sourceTagGroup('内容评级', 'wd', [{
      text: wdRatingLabels[wd.rating] || wd.rating, raw: `wd:rating:${wd.rating}`,
      sensitive: !['general', 'unknown'].includes(wd.rating)
    }]));
    if (general.length) card.append(sourceTagGroup('通用标签', 'wd', general));
    if (characters.length) card.append(sourceTagGroup('角色标签', 'wd', characters));
    const artworkPresence = (item.standard || item.model)?.artworkPresence || 'unknown';
    const applicability = ['dominant', 'embedded'].includes(artworkPresence)
      ? `绘画适用域：${artworkPresence === 'dominant' ? '主体绘画' : '嵌入绘画'}`
      : '训练域外证据：标签与评级不参与主分类或照片 NSFW 结论';
    appendDetailMeta(card, `${applicability} · ${analysisVersion(wd)}`); elements['detail-metadata'].append(card);
  }
  const joyCaption = analysisByKind(item, 'adult_semantic_captioner');
  if (joyCaption) {
    const result = joyCaption.result || {};
    const tags = joyCaptionTagNames(joyCaption, 256).map((tag) => ({ text: tag, raw: `joy:tag:${tag}` }));
    const card = detailCard('JoyCaption 成人内容语义描述', tags.length); card.open = true;
    if (joyCaption.status === 'succeeded') {
      const descriptionHeading = document.createElement('div'); descriptionHeading.className = 'tag-source-heading'; descriptionHeading.textContent = '原始事实描述（模型原文）';
      const description = document.createElement('p'); description.className = 'detail-summary verbatim-output'; description.textContent = result.factualDescription || '模型没有返回事实描述。';
      card.append(descriptionHeading, description);
      if (tags.length) card.append(sourceTagGroup('规范化详细标签', 'joy', tags));
      const rawTags = document.createElement('details'); rawTags.className = 'detail-subcard'; rawTags.open = false;
      const rawHeading = document.createElement('summary'); rawHeading.textContent = '原始 Rule34 标签输出（模型原文）';
      const rawOutput = document.createElement('p'); rawOutput.className = 'detail-summary verbatim-output'; rawOutput.textContent = result.rawTagOutput || '模型没有返回标签文本。';
      rawTags.append(rawHeading, rawOutput); card.append(rawTags);
      appendDetailMeta(card, `生成式语义证据，不是校准评级 · greedy / 4-bit NF4 · ${analysisVersion(joyCaption)}`);
    } else {
      appendDetailMeta(card, `${joyCaption.modelId}@${joyCaption.modelRevision.slice(0, 12)} · ${joyCaption.error}`);
    }
    elements['detail-metadata'].append(card);
  }
  const nudenet = analysisByKind(item, 'explicit_region_detector');
  if (nudenet) {
    const rawTags = nudenetTagNames(nudenet, 200); if (!rawTags.length) rawTags.push('nudenet:no_detection');
    const tags = rawTags.map((tag) => ({ text: tag.replace('nudenet:', ''), raw: tag, sensitive: tag === 'nudenet:explicit' }));
    const card = detailCard('NudeNet 显式部位证据', tags.length); card.open = false;
    card.append(sourceTagGroup('部位检测', 'safety', tags));
    appendDetailMeta(card, `最高显式分数 ${Math.round((nudenet.result?.maxExplicitScore || 0) * 100)}% · ${analysisVersion(nudenet)}`);
    elements['detail-metadata'].append(card);
  }
  const marqo = analysisByKind(item, 'nsfw_image_classifier');
  if (marqo) {
    const tags = marqoTagNames(marqo).map((tag) => ({ text: tag.replace('marqo:', '').toUpperCase(), raw: tag, sensitive: tag === 'marqo:nsfw' }));
    const card = detailCard('Marqo 全图 NSFW', tags.length); card.open = false;
    card.append(sourceTagGroup('全图判断', 'safety', tags));
    appendDetailMeta(card, `NSFW ${Math.round((marqo.result?.nsfwScore || 0) * 100)}% · SFW ${Math.round((marqo.result?.sfwScore || 0) * 100)}% · ${analysisVersion(marqo)}`);
    elements['detail-metadata'].append(card);
  }
  const vlmArbiter = analysisByKind(item, 'vlm_safety_arbiter');
  if (vlmArbiter) {
    const card = detailCard('Qwen3.6 争议图终审');
    appendDetailMeta(card, vlmArbiterSummary(vlmArbiter));
    card.lastElementChild.classList.add('vlm-arbiter-result');
    elements['detail-metadata'].append(card);
  }
  const blueEye = analysisByKind(item, 'nsfw_blue_eye_classifier');
  if (blueEye) {
    const label = String(blueEye.result?.label || blueEye.rating || '未返回结果');
    const sensitive = ['suggestive', 'explicit'].includes(label);
    const tags = [{ text: blueEyeLabelText(label), raw: `blue_eye:${label}`, sensitive }];
    const card = detailCard('Blue-Eye 高清安全复核', tags.length); card.open = false;
    card.append(sourceTagGroup('复核结果', 'safety', tags));
    if (blueEye.result?.mediaKind === 'video') {
      appendDetailMeta(card, `抽查了 ${blueEye.result.framesSampled} 个画面，以最敏感的画面为准。`);
    }
    appendDetailMeta(card, `敏感合计 ${Math.round((blueEye.result?.nsfwScore || 0) * 100)}% · 高敏感 ${Math.round((blueEye.result?.explicitScore || 0) * 100)}% · 偏敏感 ${Math.round((blueEye.result?.suggestiveScore || 0) * 100)}% · ${analysisVersion(blueEye)}`);
    elements['detail-metadata'].append(card);
  }
  const freepik = analysisByKind(item, 'nsfw_secondary_classifier');
  if (freepik) {
    const label = String(freepik.result?.label || freepik.rating || '未返回结果');
    const sensitive = ['medium', 'high'].includes(label);
    const tags = [{ text: freepikLabelText(label), raw: `freepik:${label}`, sensitive }];
    const card = detailCard('Freepik 通用安全复核', tags.length); card.open = false;
    card.append(sourceTagGroup('复核结果', 'safety', tags));
    appendDetailMeta(card, `敏感分数 ${Math.round((freepik.result?.nsfwScore || 0) * 100)}% · 低风险提示 ${Math.round((freepik.result?.suggestiveScore || 0) * 100)}% · ${analysisVersion(freepik)}`);
    elements['detail-metadata'].append(card);
  }
  elements['detail-text-evidence'].replaceChildren();
  elements['detail-text-clues'].textContent = '';
  elements['detail-text-privacy'].hidden = true;
  appendTextRecognitionEvidence(item);
}

function releaseDetailImageObjectUrl() {
  elements['detail-image'].removeAttribute('src');
  elements['detail-viewer'].style.backgroundImage = '';
  if (elements['detail-video']) {
    elements['detail-video'].pause();
    elements['detail-video'].removeAttribute('src');
    elements['detail-video'].load();
    elements['detail-video'].hidden = true;
  }
  if (!state.detailImageObjectUrl) return;
  URL.revokeObjectURL(state.detailImageObjectUrl); state.detailImageObjectUrl = '';
}

function applyDetailZoom(value) {
  const viewer = elements['detail-viewer']; const image = elements['detail-image'];
  state.detailZoom = value;
  if (value === 'fit') {
    viewer.classList.add('fit-mode'); viewer.classList.remove('zoom-mode');
    image.style.width = ''; image.style.height = ''; elements['detail-zoom-label'].textContent = '适应';
    viewer.scrollTo(0, 0); return;
  }
  const zoom = Math.min(8, Math.max(.1, Number(value) || 1)); state.detailZoom = zoom;
  viewer.classList.remove('fit-mode'); viewer.classList.add('zoom-mode');
  image.style.width = `${Math.max(1, image.naturalWidth * zoom)}px`; image.style.height = 'auto';
  elements['detail-zoom-label'].textContent = `${Math.round(zoom * 100)}%`;
}

async function loadDetailImage(sha256, refresh = false) {
  const sequence = (state.detailLoadSequence || 0) + 1;
  state.detailLoadSequence = sequence;
  const current = () => state.view === 'detail' && state.detail?.sha256 === sha256 && state.detailLoadSequence === sequence;
  const viewer = elements['detail-viewer'];
  const image = elements['detail-image'];
  const loading = elements['detail-image-loading'];
  const errorBox = elements['detail-image-error'];
  const errorText = elements['detail-image-error-text'];
  const note = elements['detail-media-note'];
  errorBox.hidden = true;
  image.hidden = true;
  image.onload = null;
  image.onerror = null;
  releaseDetailImageObjectUrl();
  image.removeAttribute('src');
  note.hidden = true;
  note.textContent = '';
  loading.hidden = true;
  viewer.style.backgroundImage = '';
  if (protectedOnScreen(state.detail)) {
    elements['detail-resolution'].textContent = '';
    return;
  }
  const video = isVideoItem(state.detail);
  const unsupported = state.detail?.status === 'unsupported';
  // Reuse the existing thumbnail as an immediate preview while the original decodes.
  viewer.classList.add('has-preview');
  viewer.style.backgroundImage = `url("${thumbUrl(sha256, refresh)}")`;
  if (video) {
    const vid = elements['detail-video'];
    vid.poster = thumbUrl(sha256, refresh);
    vid.src = `/original/${sha256}?token=${encodeURIComponent(state.token)}`;
    vid.hidden = false;
    viewer.classList.remove('has-preview');
    viewer.style.backgroundImage = '';
    loading.hidden = true;
    elements['detail-resolution'].textContent = '本地视频 · 可直接播放与拖动进度';
    if (unsupported) {
      note.hidden = false;
      note.textContent = '视频可直接播放。当前分析模型不支持此格式。';
    }
    return;
  }
  if (unsupported) {
    note.hidden = false;
    note.textContent = '暂不支持此类型的分析；仍可尝试加载原图预览。';
  }
  loading.hidden = false;
  try {
    const suffix = refresh ? '?refresh=1' : '';
    const response = await fetch(`/original/${sha256}${suffix}`, { headers: { 'X-Review-Token': state.token }, cache: 'no-store' });
    if (!response.ok) throw new Error(`原图请求失败：${response.status}`);
    const blob = await response.blob();
    if (!current() || protectedOnScreen(state.detail)) return;
    if (!blob.size || !blob.type.startsWith('image/')) throw new Error('原图响应不是浏览器可显示的图像');
    const objectUrl = URL.createObjectURL(blob);
    image.onload = () => {
      if (!current() || protectedOnScreen(state.detail)) return;
      state.detailImageObjectUrl = objectUrl;
      loading.hidden = true; image.hidden = false;
      viewer.classList.remove('has-preview'); viewer.style.backgroundImage = '';
      applyDetailZoom('fit');
      const fileSize = formatBytes(state.detail?.fileSize);
      elements['detail-resolution'].textContent = `${image.naturalWidth} × ${image.naturalHeight}${fileSize ? ` · ${fileSize}` : ''} · 原始分辨率`;
    };
    image.onerror = () => {
      URL.revokeObjectURL(objectUrl); loading.hidden = true; image.hidden = true;
      errorBox.hidden = false;
      errorText.textContent = '原图读取或 HEIC/HEIF 本地解码失败；已保留缩略图预览。';
    };
    state.detailImageObjectUrl = objectUrl;
    image.src = objectUrl;
  } catch (error) {
    if (!current() || protectedOnScreen(state.detail)) return;
    loading.hidden = true; image.hidden = true; errorBox.hidden = false;
    errorText.textContent = `原图加载失败：${error.message}。已保留缩略图预览，可重试。`;
    showToast(error.message, true);
  }
}

async function openDetail(item, { pushHistory = true, origin = '', fresh = false } = {}) {
  if (state.detail && state.detail.sha256 !== item.sha256 && !guardUnsavedMemory()) return;
  const fromView = origin || (state.view === 'detail' ? 'gallery' : state.view);
  if (pushHistory) {
    const fromDetail = state.view === 'detail';
    const url = fromDetail ? new URL(window.location.href) : routeURL();
    const origin = fromDetail ? history.state?.origin : viewHistorySnapshot();
    if (!fromDetail && fromView === 'gallery') {
      origin.gallery.anchor = item.sha256;
      rememberGalleryGrid();
    }
    if (!fromDetail) history.replaceState(origin, '', url);
    url.searchParams.set('detail', item.sha256);
    history[fromDetail ? 'replaceState' : 'pushState'](
      { app: appHistoryKey, view: 'detail', sha256: item.sha256, fromView, origin,
        returnToEntry: fromDetail ? Boolean(history.state?.returnToEntry) : true },
      '', url
    );
  }
  clearTemporaryReveal();
  state.detail = item;
  showView('detail');
  window.scrollTo({ top: 0, behavior: 'auto' });
  elements['analysis-tools'].open = false;
  elements['detail-text-privacy'].open = false;
  document.getElementById('detail-exif').open = false;
  document.getElementById('detail-exif-values').textContent = '';
  setDetailActionPanel('');
  updateDetailData(item, { forceMedia: true });
  const updated = fresh ? item : await api('/api/items/' + item.sha256);
  if (state.view !== 'detail' || state.detail !== item) return;
  updateDetailData(updated);
}

async function refreshDetailData() {
  if (!state.detail) return;
  const sha = state.detail.sha256;
  let fresh;
  try {
    fresh = await api(`/api/items/${sha}`);
  } catch (error) {
    if (error.status !== 404) throw error;
    if (state.detail?.sha256 === sha) {
      const view = history.state?.origin?.view || 'gallery';
      showView(view);
      writeRoute(true);
      await loadNavigationView(view, false);
    }
    return;
  }
  if (state.detail?.sha256 !== sha) return;
  updateDetailData(fresh);
}

function updateDetailData(item, { forceMedia = false } = {}) {
  const keepNote = !forceMedia && memoryNoteDirty();
  state.detail = item;
  renderDetailMetadata(item);
  if (!keepNote) renderDetailMemory(item);
  elements['detail-review'].disabled = item.status !== 'classified';
  elements['detail-wd'].disabled = !activeWdModelKey();
  syncDetailPrivacy({ forceMedia });
}

function setDetailActionPanel(id) {
  for (const button of document.querySelectorAll('.detail-action-tabs button')) {
    const panel = document.getElementById(button.getAttribute('aria-controls'));
    panel.hidden = panel.id !== id;
    button.setAttribute('aria-expanded', String(!panel.hidden));
  }
}

document.querySelector('.detail-action-tabs').addEventListener('click', (event) => {
  const button = event.target.closest('button');
  if (button) setDetailActionPanel(button.getAttribute('aria-expanded') === 'true' ? '' : button.getAttribute('aria-controls'));
});

function syncDetailPrivacy({ forceMedia = false } = {}) {
  const item = state.detail;
  const viewer = elements['detail-viewer'];
  const masked = protectedOnScreen(item);
  const changed = masked !== (viewer.dataset.masked === 'true');
  viewer.dataset.masked = String(masked);
  viewer.classList.toggle('is-sensitive', hasScreenPrivacy(item));
  viewer.classList.toggle('is-revealed', hasScreenPrivacy(item) && !masked);
  const path = item.paths?.[0] || item.relativePath || '';
  elements['detail-path'].textContent = masked ? privacyPlaceholder(item) : path.split(/[\\/]/).at(-1) || '未命名';
  elements['detail-full-path'].textContent = masked ? '' : path;
  elements['detail-sha'].textContent = masked ? '' : item.sha256;
  elements['detail-privacy-shield'].querySelector('.privacy-shield-hint').textContent = privacyPlaceholder(item);
  elements['detail-privacy-reveal'].hidden = !masked;
  for (const id of ['detail-sanitized-download', 'detail-reveal-explorer', 'analysis-tools']) {
    elements[id].hidden = masked || (id === 'detail-sanitized-download' && isVideoItem(item));
  }
  document.querySelector('[aria-controls="detail-note-panel"]').disabled = masked;
  elements['detail-live-play'].hidden = masked || !item.liveVideoSha256;
  if (state.privacyBlur && document.getElementById('detail-exif').dataset.gps === 'true') {
    document.getElementById('detail-exif').open = false;
    document.getElementById('detail-exif-values').textContent = '';
  }
  if (masked) {
    for (const id of ['analysis-tools', 'detail-text-privacy']) elements[id].open = false;
    if (!document.getElementById('detail-note-panel').hidden) setDetailActionPanel('');
    elements['similar-panel'].hidden = true;
  }
  if (forceMedia || changed) guarded(() => loadDetailImage(item.sha256));
}

for (const [id, outputId, endpoint, key] of [
  ['detail-text-privacy', 'detail-ocr-snippets', 'ocr-snippets', 'lines'],
  ['detail-exif', 'detail-exif-values', 'exif', 'tags']
]) {
  const panel = document.getElementById(id);
  panel.addEventListener('toggle', () => guarded(async () => {
    const item = state.detail;
    const output = document.getElementById(outputId);
    if (!output) return;
    if (!panel.open || !item || protectedOnScreen(item)) {
      output.textContent = panel.open ? '当前内容已遮挡。' : '';
      return;
    }
    if (key === 'lines' && !analysisByKind(item, 'text_safety_ocr')?.result?.recognizedTextPersisted) {
      output.textContent = '暂无可读取的文字片段。';
      return;
    }
    output.textContent = '正在读取…';
    try {
      const includeGps = key === 'tags' && !state.privacyBlur;
      panel.dataset.gps = String(includeGps);
      const result = await api('/api/items/' + item.sha256 + '/' + endpoint + (includeGps ? '?includeGps=1' : ''));
      if (!panel.open || state.detail?.sha256 !== item.sha256 || protectedOnScreen(state.detail) || !output.isConnected) return;
      output.textContent = key === 'lines'
        ? result.lines.join('\n') || '暂无可读取的文字片段。'
        : Object.entries(result.tags).map(([tag, value]) => tag + ': ' + value).join('\n') || '暂无原始 EXIF。';
    } catch (error) {
      if (panel.open && state.detail?.sha256 === item.sha256 && !protectedOnScreen(state.detail) && output.isConnected) {
        output.textContent = '读取失败，重新展开可重试。';
      }
      if (error.name !== 'AbortError') throw error;
    }
  }));
}

async function copyDetailValue(value, label) {
  await navigator.clipboard.writeText(value); showToast(`已复制${label}`);
}

async function startDetailTask(name) {
  const item = state.detail; if (!item) return;
  const path = item.paths[0] || '';
  const parameters = { path, sha256: item.sha256, force: true, modelKey: activeWdModelKey() };
  await startTask(name, parameters, false);
}

let galleryAbortController = null;
let lastGalleryDatesKey = '';
let savedGalleryGrid = null;
const galleryObserver = typeof IntersectionObserver === 'function' ? new IntersectionObserver((entries) => {
  if (entries.some((entry) => entry.isIntersecting)) guarded(loadNextGalleryBatch);
}, { rootMargin: '600px 0px' }) : null;

function semanticGalleryActive() {
  return state.searchMode === 'semantic' && Boolean(elements['gallery-search'].value.trim());
}

function gallerySort() {
  const value = elements['gallery-sort'].value;
  return value === 'relevance' ? state.gallery.sort : value || 'taken_desc';
}

function galleryRequest(params, options) {
  const endpoint = semanticGalleryActive() ? '/api/semantic-search' : '/api/gallery';
  return api(endpoint + '?' + params, options);
}

function galleryGridParams() {
  const params = galleryParams();
  params.set('limit', String(gridBatchSize));
  params.delete('offset');
  return params;
}

function galleryGridKey() {
  return [state.space, state.searchMode, galleryGridParams().toString()].join('|');
}

function rememberGalleryGrid() {
  if (state.gallery.browse !== 'grid') return;
  const { batches, items, total, nextCursor } = state.gallery;
  savedGalleryGrid = { key: galleryGridKey(), batches: [...batches], items: [...items], total, nextCursor };
}

function restoreBrowsePosition(destination) {
  if (!destination) return;
  const url = location.href;
  requestAnimationFrame(() => {
    if (location.href !== url) return;
    const anchor = destination.gallery?.anchor;
    window.scrollTo({ top: Number(destination.scrollY) || 0, behavior: 'instant' });
    const card = anchor && state.view === 'gallery'
      ? elements['gallery-grid'].querySelector('[data-sha="' + CSS.escape(anchor) + '"]') : null;
    if (!card) return;
    card.scrollIntoView({ block: 'center', behavior: 'instant' });
    card.focus({ preventScroll: true });
    card.classList.add('gallery-return-focus');
    setTimeout(() => card.classList.remove('gallery-return-focus'), 1200);
  });
}

function addGalleryBatch(result) {
  const gallery = state.gallery;
  gallery.nextCursor = result.nextCursor ?? result.nextOffset;
  gallery.total = result.total;
  const seen = new Set(gallery.items.map((item) => item.sha256));
  const batch = result.items.filter((item) => !seen.has(item.sha256));
  gallery.batches.push(batch);
  gallery.items.push(...batch);
  return batch;
}

async function loadNextGalleryBatch() {
  const gallery = state.gallery;
  if (state.view !== 'gallery' || gallery.browse !== 'grid' || gallery.loadingMore || !gallery.nextCursor) return;
  const controller = galleryAbortController;
  gallery.loadingMore = true;
  elements['gallery-load-more'].disabled = true;
  try {
    const params = galleryGridParams();
    if (semanticGalleryActive()) params.set('offset', String(gallery.nextCursor));
    else params.set('cursor', gallery.nextCursor);
    const result = await galleryRequest(params, { signal: controller.signal });
    if (!controller.signal.aborted) renderGallery({ append: addGalleryBatch(result) });
  } catch (error) {
    if (error.name !== 'AbortError') {
      galleryObserver?.disconnect();
      throw error;
    }
  } finally {
    if (controller === galleryAbortController) {
      gallery.loadingMore = false;
      elements['gallery-load-more'].disabled = false;
    }
  }
}

async function loadGallery(reset = false, { updateHistory = true } = {}) {
  renderGalleryScopeUI();
  const gallery = state.gallery;
  const wantedBatches = reset ? 1 : gallery.restoreBatches;
  gallery.restoreBatches = 1;
  if (reset) { gallery.offset = 0; gallery.selected.clear(); }
  if (updateHistory && state.view === 'gallery') queueRouteWrite();
  galleryAbortController?.abort();
  galleryObserver?.disconnect();
  const controller = new AbortController();
  galleryAbortController = controller;
  gallery.loadingMore = false;
  gallery.nextCursor = null;
  gallery.batches = [];
  if (state.view === 'gallery') {
    renderBrowseControls();
    renderActiveFilters();
    elements['gallery-browse-count'].textContent = '正在读取…';
    elements['gallery-more'].hidden = true;
    if (reset || !gallery.items.length) {
      elements['gallery-grid'].replaceChildren();
      elements['gallery-empty'].hidden = true;
    }
  } else {
    savedGalleryGrid = null;
  }
  try {
    if (!reset && !updateHistory && gallery.browse === 'grid' && savedGalleryGrid?.key === galleryGridKey()) {
      const { batches, items, total, nextCursor } = savedGalleryGrid;
      Object.assign(gallery, { batches, items, total, nextCursor });
      savedGalleryGrid = null;
      renderGallery();
      return;
    }
    savedGalleryGrid = null;
    if (gallery.browse === 'timeline') {
      const params = galleryParams();
      params.set('source', gallery.timeBasis);
      gallery.timeline = null;
      elements['gallery-timeline'].replaceChildren();
      elements['gallery-year-links'].replaceChildren();
      elements['gallery-empty'].hidden = true;
      const report = await api('/api/dates?' + params, { signal: controller.signal });
      if (controller.signal.aborted) return;
      gallery.timeline = report;
      gallery.items = [];
      gallery.total = report.resultCount;
      renderGallery();
      return;
    }
    const grid = gallery.browse === 'grid';
    const params = grid ? galleryGridParams() : galleryParams();
    let result = await galleryRequest(params, { signal: controller.signal });
    if (controller.signal.aborted) return;
    if (grid) {
      gallery.offset = 0;
      gallery.items = [];
      addGalleryBatch(result);
      while (gallery.batches.length < wantedBatches && gallery.nextCursor) {
        if (semanticGalleryActive()) params.set('offset', String(gallery.nextCursor));
        else params.set('cursor', gallery.nextCursor);
        result = await galleryRequest(params, { signal: controller.signal });
        if (controller.signal.aborted) return;
        addGalleryBatch(result);
      }
    } else {
      const lastOffset = lastValidOffset(result.total, gallery.limit);
      if (gallery.offset > lastOffset) {
        gallery.offset = lastOffset;
        params.set('offset', String(lastOffset));
        result = await galleryRequest(params, { signal: controller.signal });
        if (controller.signal.aborted) return;
        if (state.view === 'gallery') writeRoute(true);
      }
      gallery.items = result.items;
      gallery.total = result.total;
    }
    renderGallery();
    if (result.ready === false) elements['gallery-empty'].textContent = '画面和文字搜索暂不可用';
    if (state.view === 'gallery' && !elements['gallery-advanced'].hidden && !semanticGalleryActive()) loadGalleryDates().catch(() => {});
  } catch (error) {
    if (error?.name !== 'AbortError') throw error;
  }
}

function setBrowseMode(browse, { saveOrigin = true } = {}) {
  clearTimeout(elements['gallery-search'].timer);
  if (!browseModes.includes(browse) || browse === state.gallery.browse) return;
  closeLightbox();
  clearTemporaryReveal();
  if (saveOrigin) writeRoute(true);
  state.gallery.browse = browse;
  state.gallery.offset = 0;
  state.gallery.items = [];
  localStorage.setItem(browseKey, browse);
  window.scrollTo({ top: 0, behavior: 'instant' });
  guarded(loadGallery);
}

function applyGridFit(value) {
  const fit = value === 'contain' ? 'contain' : 'cover';
  elements['gallery-grid'].dataset.fit = fit;
  document.querySelectorAll('[data-grid-fit]').forEach((button) => {
    button.setAttribute('aria-pressed', String(button.dataset.gridFit === fit));
  });
  return fit;
}

document.querySelectorAll('[data-grid-fit]').forEach((button) => {
  button.addEventListener('click', () => localStorage.setItem(gridFitKey, applyGridFit(button.dataset.gridFit)));
});

document.querySelectorAll('[data-browse]').forEach((button) => {
  button.addEventListener('click', () => setBrowseMode(button.dataset.browse));
});
elements['gallery-load-more'].addEventListener('click', () => guarded(loadNextGalleryBatch));

function encodeGalleryDate(date) {
  if (date.unknown) return 'unknown';
  if (!date.year) return '';
  return (date.source === 'file-mtime' ? 'mtime:' : 'taken:') + [date.year, date.month].filter(Boolean).join('-');
}

function galleryDateLabel(date) {
  const label = (encoded) => {
    if (encoded === 'unknown') return '拍摄日期未知';
    const [basis, period] = encoded.split(':');
    const [year, month] = period.split('-');
    return (basis === 'mtime' ? '修改于 ' : '') + year + ' 年' + (month ? ' ' + Number(month) + ' 月' : '');
  };
  return [encodeGalleryDate(date), date.within].filter(Boolean).map(label).join(' · ');
}

function openTimelinePeriod(entry) {
  const gallery = state.gallery;
  writeRoute(true);
  const previous = [encodeGalleryDate(gallery.date), gallery.date.within].filter(Boolean);
  gallery.date = {
    source: gallery.timeBasis === 'mtime' ? 'file-mtime' : 'metadata',
    year: entry.year || '', month: entry.month || '', unknown: !entry.year
  };
  const otherBasis = previous.find((value) => value === 'unknown'
    ? Boolean(entry.year) : value.startsWith('mtime:') !== (gallery.timeBasis === 'mtime'));
  if (otherBasis) gallery.date.within = otherBasis;
  restoreDateControl('gallery-date', gallery.date);
  setBrowseMode('grid', { saveOrigin: false });
}

function timelineCover(entry) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'timeline-cover';
  if (entry.coverSha256) {
    const image = document.createElement('img');
    image.src = thumbUrl(entry.coverSha256);
    image.loading = 'lazy';
    image.alt = '';
    image.addEventListener('error', () => { image.hidden = true; });
    button.append(image);
  }
  const title = document.createElement('strong');
  title.textContent = entry.year ? entry.year + ' 年 ' + Number(entry.month) + ' 月' : '查看拍摄日期未知的内容';
  const count = document.createElement('span');
  count.textContent = entry.count + ' 项';
  const caption = document.createElement('div');
  caption.className = 'timeline-caption';
  caption.append(title, count);
  button.append(caption);
  button.addEventListener('click', () => openTimelinePeriod(entry));
  return button;
}

function renderTimeline() {
  const gallery = state.gallery;
  const report = gallery.timeline;
  const wall = elements['gallery-timeline'];
  const links = elements['gallery-year-links'];
  for (const button of document.querySelectorAll('[data-time-basis]')) {
    button.setAttribute('aria-pressed', String(button.dataset.timeBasis === gallery.timeBasis));
    if (button.dataset.timeBasis === 'unknown') {
      button.textContent = report ? '拍摄日期未知（' + report.unknown + '）' : '拍摄日期未知';
    }
  }
  if (!report) return;
  elements['gallery-browse-count'].textContent = '';
  elements['gallery-count'].textContent = '共 ' + report.resultCount + ' 项';
  elements['gallery-empty'].hidden = report.resultCount > 0;
  elements['gallery-empty'].textContent = report.ready === false ? '画面和文字搜索暂不可用' : '当前筛选条件下没有内容。';
  wall.replaceChildren();
  links.replaceChildren();
  if (gallery.timeBasis === 'unknown' && report.unknown) {
    const section = document.createElement('div');
    section.className = 'timeline-months';
    section.append(timelineCover({ count: report.unknown, coverSha256: report.unknownCoverSha256 }));
    wall.append(section);
  }
  const monthsByYear = new Map();
  for (const month of report.months) {
    if (!monthsByYear.has(month.year)) monthsByYear.set(month.year, []);
    monthsByYear.get(month.year).push(month);
  }
  for (const entry of report.years) {
    const year = document.createElement('section');
    year.className = 'timeline-year';
    year.id = 'gallery-year-' + entry.year;
    const heading = document.createElement('h3');
    heading.textContent = entry.year + ' 年';
    heading.tabIndex = -1;
    const count = document.createElement('span');
    count.textContent = entry.count + ' 项';
    heading.append(count);
    const months = document.createElement('div');
    months.className = 'timeline-months';
    months.append(...(monthsByYear.get(entry.year) || []).map(timelineCover));
    year.append(heading, months);
    wall.append(year);
    const link = document.createElement('button');
    link.type = 'button';
    link.className = 'quiet';
    link.textContent = entry.year;
    link.addEventListener('click', () => {
      year.scrollIntoView({ block: 'start' });
      heading.focus({ preventScroll: true });
    });
    links.append(link);
  }
}

document.querySelectorAll('[data-time-basis]').forEach((button) => {
  button.addEventListener('click', () => {
    if (state.gallery.timeBasis === button.dataset.timeBasis) return;
    writeRoute(true);
    state.gallery.timeBasis = button.dataset.timeBasis;
    guarded(loadGallery);
  });
});

async function loadGalleryDates(force = false) {
  if (semanticGalleryActive()) return;
  const params = galleryParams();
  for (const key of ['limit', 'offset', 'dateSource', 'dateYear', 'dateMonth', 'dateUnknown']) params.delete(key);
  params.set('source', state.gallery.date.source || 'metadata');
  params.set('covers', '0');
  params.delete('withinDate');
  const key = state.space + '|' + params;
  if (!force && key === lastGalleryDatesKey) return;
  const dates = await api('/api/dates?' + params);
  if (state.gallery.date.source !== params.get('source')) return;
  lastGalleryDatesKey = key;
  const select = elements['gallery-date'];
  const current = select.value;
  select.replaceChildren(new Option('全部日期', ''));
  for (const entry of dates.months || []) {
    select.append(new Option(`${entry.year}年${entry.month}月 (${entry.count})`, `${entry.year}-${entry.month}`));
  }
  if (dates.unknown) select.append(new Option(`日期未知 (${dates.unknown})`, 'unknown'));
  if (current) restoreDateControl('gallery-date', state.gallery.date);
  state.gallery.dateCounts = {
    years: dates.years || [], months: dates.months || [],
    unknown: Number(dates.unknown || 0), scope: dates.scope || null,
  };
}

function renderDetailMemory(item) {
  const note = item && item.memoryNote;
  const hasNote = Boolean(note && note.note);
  const textarea = elements['detail-memory-note'];
  textarea.value = hasNote ? note.note : '';
  // A cleared note keeps a tombstone revision so the next save still advances.
  textarea.dataset.revision = note ? String(note.revision) : '0';
  textarea.dataset.savedValue = hasNote ? note.note : '';
  elements['detail-memory-status'].textContent = hasNote
    ? `已保存（版本 ${note.revision}）` : '尚未写备注；备注独立于复核与分类。';
  elements['similar-panel'].hidden = true;
  elements['similar-list'].replaceChildren();
  state.similarSelected = new Set();
}

function memoryNoteDirty() {
  const textarea = elements['detail-memory-note'];
  if (!textarea || !state.detail) return false;
  const saved = textarea.dataset.savedValue ?? '';
  return textarea.value.trim() !== saved.trim();
}

// Ask before leaving a detail page with an unsaved memory note.  Used by the
// back button, detail-to-detail navigation, browser history and unload so a
// half-typed note is never silently discarded.
function guardUnsavedMemory(message = '备注尚未保存，确定离开并丢弃输入吗？') {
  if (!memoryNoteDirty()) return true;
  let leave = true;
  try { leave = window.confirm(message); } catch (error) { leave = true; }
  return leave;
}

async function saveDetailMemory() {
  const item = state.detail; if (!item || protectedOnScreen(item)) return;
  const note = elements['detail-memory-note'].value;
  try {
    const saved = await api('/api/memory-notes', {
      method: 'POST',
      body: JSON.stringify({
        sha256: item.sha256, note,
        revision: Number(elements['detail-memory-note'].dataset.revision || '0')
      })
    });
    elements['detail-memory-note'].dataset.revision = String(saved.revision);
    elements['detail-memory-note'].dataset.savedValue = saved.note;
    elements['detail-memory-status'].textContent = `已保存（版本 ${saved.revision}）`;
    showToast('备注已保存');
  } catch (error) {
    elements['detail-memory-status'].textContent = `保存失败：${error.message}（输入已保留，可重试）`;
    showToast(error.message, true);
  }
}

async function clearDetailMemory() {
  const item = state.detail; if (!item) return;
  const cleared = await api('/api/memory-notes/clear', {
    method: 'POST',
    body: JSON.stringify({
      sha256: item.sha256,
      revision: Number(elements['detail-memory-note'].dataset.revision || '0')
    })
  });
  elements['detail-memory-note'].value = '';
  // Keep the tombstone revision so a later save does not rewind the version.
  elements['detail-memory-note'].dataset.revision = String(cleared.revision || 0);
  elements['detail-memory-note'].dataset.savedValue = '';
  elements['detail-memory-status'].textContent = '备注已清空';
  showToast('已清空备注');
}

function formatBytes(bytes) {
  const value = Number(bytes);
  if (!Number.isFinite(value) || value <= 0) return '尺寸未知';
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(0)} KB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

function similarDateLabel(item) {
  const taken = item && item.takenAt ? String(item.takenAt).trim() : '';
  return taken ? taken.slice(0, 10) : '日期未知';
}

function similarScopeParams() {
  const params = new URLSearchParams({ classification: elements['gallery-classification'].value || 'all' });
  const album = elements['gallery-album'].value;
  if (album) params.set('album', album);
  if (state.gallery.hideUnanalyzed) params.set('hideUnanalyzed', '1');
  return params;
}

function applySimilarPrivacy(card, item) {
  card.dataset.sha = item.sha256;
  card.classList.toggle('is-sensitive', hasScreenPrivacy(item));
  card.classList.toggle('is-revealed', state.revealedShas.has(item.sha256));
}

function renderSimilarTarget(item, candidate) {
  const card = document.createElement('div');
  card.className = 'similar-target';
  applySimilarPrivacy(card, item);
  const image = document.createElement('img');
  image.loading = 'lazy'; image.alt = ''; image.className = 'similar-thumb';
  image.src = thumbUrl(item.sha256);
  const meta = document.createElement('span');
  meta.className = 'similar-meta';
  meta.textContent = `当前图片 · ${similarDateLabel(candidate)} · ${formatBytes(candidate.sizeBytes)}`;
  card.append(image, meta);
  elements['similar-list'].append(card);
}

function renderSimilarCard(candidate) {
  const card = document.createElement('label');
  card.className = 'similar-card';
  applySimilarPrivacy(card, candidate);
  const checkbox = document.createElement('input');
  checkbox.type = 'checkbox';
  checkbox.addEventListener('change', () => {
    if (checkbox.checked) state.similarSelected.add(candidate.sha256);
    else state.similarSelected.delete(candidate.sha256);
  });
  const image = document.createElement('img');
  image.loading = 'lazy'; image.alt = ''; image.className = 'similar-thumb';
  image.src = thumbUrl(candidate.sha256);
  const meta = document.createElement('span');
  meta.className = 'similar-meta';
  const name = String((candidate.paths || [])[0] || candidate.sha256).split('/').pop();
  meta.textContent = `距离 ${candidate.distance} · ${similarDateLabel(candidate)} · ${formatBytes(candidate.sizeBytes)} · ${name}`;
  card.append(checkbox, image, meta);
  elements['similar-list'].append(card);
}

async function loadSimilar() {
  const item = state.detail; if (!item) return;
  elements['similar-panel'].hidden = false;
  elements['similar-list'].replaceChildren();
  elements['similar-select'].hidden = true;
  elements['similar-status'].textContent = '正在查找相似内容…';
  try {
    const params = similarScopeParams();
    params.set('sha256', item.sha256);
    params.set('maxDistance', '6');
    params.set('limit', '12');
    const result = await api(`/api/similar?${params}`);
    if (state.detail?.sha256 !== item.sha256) return;
    if (!result.ready) {
      elements['similar-status'].textContent = result.reason;
      if (result.target) renderSimilarTarget(item, result.target);
      return;
    }
    elements['similar-status'].textContent =
      '找到 ' + result.candidateTotal + ' 项相似内容，当前显示 ' + result.candidates.length +
      ' 项 · 完全相同的其他路径 ' + result.identical.length + ' 条';
    state.similarSelected = new Set();
    renderSimilarTarget(item, result.target || { sha256: item.sha256, takenAt: item.metadata?.taken_at, sizeBytes: item.fileSize });
    for (const candidate of result.candidates) renderSimilarCard(candidate);
    elements['similar-select'].hidden = result.candidates.length === 0;
  } catch (error) {
    elements['similar-status'].textContent = error.message;
  }
}

async function loadEvidenceFacets() {
  const result = await api('/api/evidence-facets');
  const selectedModel = elements['gallery-model'].value;
  elements['gallery-model'].replaceChildren(new Option('全部模型', ''));
  for (const model of result.models || []) {
    const option = new Option(`${model.label} (${model.count})`, model.value);
    option.title = model.modelId; elements['gallery-model'].append(option);
  }
  elements['gallery-model'].value = selectedModel;
  updateModelStatusControl();
  state.evidenceTags = result.tags || [];
  renderEvidenceTagOptions();
}

function updateModelStatusControl() {
  const hasModel = Boolean(elements['gallery-model'].value);
  elements['gallery-model-status'].disabled = !hasModel;
  if (!hasModel) elements['gallery-model-status'].value = 'all';
}

function renderEvidenceTagOptions() {
  const selectedModel = elements['gallery-model'].value;
  const visibleTags = state.evidenceTags.filter((tag) => !selectedModel || tag.analysisKind === selectedModel);
  state.evidenceTagValues = new Set(visibleTags.map((tag) => tag.value));
  elements['gallery-tag-options'].replaceChildren();
  for (const tag of visibleTags) {
    const option = document.createElement('option'); option.value = tag.value;
    option.label = `${tag.value} (${tag.count})`; elements['gallery-tag-options'].append(option);
  }
  const currentTag = elements['gallery-tag'].value.trim();
  if (currentTag && !state.evidenceTagValues.has(currentTag)) elements['gallery-tag'].value = '';
}

async function openGalleryItemInReview(item) {
  elements.queue.value = 'catalog'; state.queue = 'catalog';
  elements.search.value = item.paths[0] || ''; state.search = elements.search.value; state.offset = 0;
  await loadItems(); switchView('review');
}

function currentItem() { return state.items[state.selected] || null; }
function effectiveStandard(item) { return item.standard || item.model; }

function releaseImageObjectUrl() {
  if (!state.imageObjectUrl) return;
  URL.revokeObjectURL(state.imageObjectUrl); state.imageObjectUrl = '';
}

async function loadCurrentImage(refresh = false) {
  const item = currentItem(); if (!item) return;
  const expectedSha = item.sha256; const sequence = ++state.imageLoadSequence;
  elements['review-image'].hidden = false; elements['image-error'].hidden = true;
  try {
    const response = await fetch(thumbUrl(expectedSha, refresh), { headers: { 'X-Review-Token': state.token }, cache: 'no-store' });
    if (!response.ok) throw new Error(`缩略图请求失败：${response.status}`);
    const blob = await response.blob();
    if (!blob.size || !blob.type.startsWith('image/')) throw new Error('缩略图响应不是有效图像');
    if (sequence !== state.imageLoadSequence || currentItem()?.sha256 !== expectedSha) return;
    const objectUrl = URL.createObjectURL(blob);
    elements['review-image'].onload = () => {
      if (sequence !== state.imageLoadSequence) { URL.revokeObjectURL(objectUrl); return; }
      releaseImageObjectUrl(); state.imageObjectUrl = objectUrl;
      elements['review-image'].hidden = false; elements['image-error'].hidden = true;
    };
    elements['review-image'].onerror = () => {
      URL.revokeObjectURL(objectUrl);
      if (sequence !== state.imageLoadSequence) return;
      elements['review-image'].hidden = true; elements['image-error'].hidden = false;
    };
    elements['review-image'].src = objectUrl;
  } catch (error) {
    if (sequence !== state.imageLoadSequence) return;
    elements['review-image'].hidden = true; elements['image-error'].hidden = false; showToast(error.message, true);
  }
}

function formatDuration(milliseconds) {
  const seconds = Math.round(milliseconds / 1000);
  if (seconds < 90) return `${Math.max(1, seconds)} 秒`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 90) return `${minutes} 分钟`;
  return `${Math.floor(minutes / 60)} 小时 ${minutes % 60} 分钟`;
}

function timingUnitLabel(unit) {
  return unit === 'inference' ? '推理' : '处理';
}

function formatSpeedRate(timing) {
  if (!timing) return '';
  const ips = Number(timing.itemsPerSecond);
  const avg = Number(timing.averageSeconds);
  const rate = Number.isFinite(ips) && ips > 0
    ? ips
    : (Number.isFinite(avg) && avg > 0 ? 1 / avg : 0);
  if (rate > 1) {
    return rate >= 10 ? `${rate.toFixed(1)} 项/秒` : `${rate.toFixed(2)} 项/秒`;
  }
  if (Number.isFinite(avg) && avg > 0) {
    return `${avg} 秒/项`;
  }
  return '';
}

function timingAverageText(timing) {
  if (!timing) return '';
  const parallel = timing.parallel
    ? `（流水线深度 ${timing.pipelineDepth || 2}，并行墙钟延迟含等待，不估算剩余）`
    : '';
  if (timing.averageSeconds != null || timing.itemsPerSecond != null) {
    const ips = Number(timing.itemsPerSecond);
    const avg = Number(timing.averageSeconds);
    const rate = Number.isFinite(ips) && ips > 0
      ? ips
      : (Number.isFinite(avg) && avg > 0 ? 1 / avg : 0);
    const speed = rate > 1
      ? (rate >= 10 ? `${rate.toFixed(1)} 项/秒` : `${rate.toFixed(2)} 项/秒`)
      : (Number.isFinite(avg) && avg > 0 ? `${avg} 秒/项` : '');
    if (speed) {
      return `预估${timingUnitLabel(timing.unit)}速度 ${speed}（近 ${timing.windowSize || timing.sampleCount || 10} 项）${parallel}`;
    }
  }
  if (timing.sampleCount > 0) {
    return `有效${timingUnitLabel(timing.unit)}样本 ${timing.sampleCount}/${state.timings?.minSamples || 10}，暂无速度估算${parallel}`;
  }
  return '';
}

function renderStats(stats) {
  document.getElementById('stat-open').textContent = stats.open;
  document.getElementById('stat-deferred').textContent = stats.deferred;
  document.getElementById('stat-completed').textContent = stats.approved + stats.corrected;
  const total = stats.open + stats.deferred + stats.approved + stats.corrected;
  const done = stats.approved + stats.corrected;
  const percent = total ? Math.round((done / total) * 100) : 100;
  elements['review-progress-fill'].style.width = `${percent}%`;
  let eta = '';
  if (state.reviewTiming.length >= 3 && stats.open > 0) {
    const recent = state.reviewTiming.slice(-20);
    const span = (recent[recent.length - 1] - recent[0]) / (recent.length - 1);
    if (span > 0) eta = ` · 预计还需约 ${formatDuration(span * stats.open)}`;
  }
  elements['review-progress-text'].textContent = `已复核 ${done} / ${total}（${percent}%）${eta}`;
}

function suggestedCategoryForItem(item) {
  const valid = new Set(['photo', 'artwork', 'screenshot', 'game', 'meme', 'document', 'figure', 'other']);
  const orgCat = item?.organization?.manualCategory || item?.organization?.category || item?.suggestedCategory || '';
  if (valid.has(orgCat)) return orgCat;
  const ct = (item?.standard || item?.model)?.contentType || '';
  if (valid.has(ct)) return ct;
  if (ct === 'mixed') return 'other';
  return 'other';
}

function renderQueue() {
  elements['queue-list'].replaceChildren();
  state.items.forEach((item, index) => {
    const button = document.createElement('button');
    button.type = 'button';
    const sens = hasScreenPrivacy(item);
    const rev = state.revealedShas.has(item.sha256);
    button.className = `queue-item has-thumb${index === state.selected ? ' active' : ''}${sens ? ' is-sensitive' : ''}${rev ? ' is-revealed' : ''}`;
    button.dataset.sha = item.sha256;
    const thumb = document.createElement('span');
    thumb.className = 'queue-thumb';
    const img = document.createElement('img');
    img.loading = 'lazy'; img.alt = ''; img.src = thumbUrl(item.sha256);
    thumb.append(img);
    const body = document.createElement('span');
    body.className = 'queue-item-body';
    const head = document.createElement('span');
    head.className = 'queue-item-head';
    const sugKey = suggestedCategoryForItem(item);
    const pill = document.createElement('span');
    pill.className = 'queue-cat-pill';
    pill.textContent = categoryLabel(sugKey);
    const rawPath = protectedOnScreen(item) ? privacyPlaceholder(item) : item.paths[0] || item.sha256;
    const shortName = rawPath.split('/').pop() || rawPath;
    const name = document.createElement('strong');
    name.className = 'queue-item-name';
    name.textContent = shortName;
    name.title = rawPath;
    queuePrivacyItems.set(name, item);
    head.append(pill, name);
    const meta = document.createElement('span');
    meta.className = 'queue-item-meta';
    meta.textContent = item.reviewStatus === 'open'
      ? (item.reviewReasons?.[0] || '待确认大类')
      : (item.reviewStatus === 'deferred' ? '已暂缓' : '已完成');
    body.append(head, meta);
    button.append(thumb, body);
    button.addEventListener('click', () => { state.selected = index; renderReview(); });
    button.addEventListener('contextmenu', (event) => {
      if (event.shiftKey) return;
      event.preventDefault();
      openContextMenu(event.clientX, event.clientY, item, state.items);
    });
    elements['queue-list'].append(button);
  });
  const first = state.total ? state.offset + 1 : 0; const last = Math.min(state.offset + state.items.length, state.total);
  elements['queue-count'].textContent = `${first}–${last} / ${state.total} 项唯一内容`;
  elements['previous-page'].disabled = state.offset === 0; elements['next-page'].disabled = state.offset + state.items.length >= state.total;
}

function populateForm(standard) {
  for (const field of scalarFields) elements['standard-form'].elements[field].value = standard[field];
  for (const field of tagFields) for (const input of elements['standard-form'].querySelectorAll(`input[name="${field}"]`)) input.checked = (standard[field] || []).includes(input.value);
  elements['custom-tags'].value = (standard.customTags || []).join(', '); elements.summary.value = standard.summary || '';
}

function renderReview() {
  const sha = currentItem()?.sha256;
  if (state.reviewPreviewSha !== sha && state.view === 'review') clearTemporaryReveal();
  state.reviewPreviewSha = sha;
  renderQueue(); const item = currentItem(); const hasItem = Boolean(item);
  elements['review-panel'].hidden = !hasItem; elements['empty-state'].hidden = hasItem;
  if (!item) { releaseImageObjectUrl(); return; }
  closeExpandedPreview();
  loadCurrentImage();
  preloadReviewNeighbor();
  elements.paths.replaceChildren(...item.paths.map((value) => { const code = document.createElement('code'); code.textContent = value; return code; }));
  elements.reasons.replaceChildren(...item.reviewReasons.map((reason) => chip(reason, 'reason')));
  elements['model-tags'].replaceChildren(...standardTags(item.model).map((tag) => chip(tag, tag === 'adult' ? 'sensitive' : '')));
  elements['model-summary'].textContent = item.model.summary || '模型未提供摘要。';
  renderReviewFastTriage(item);
  syncActiveViewPrivacyClasses();
  elements.confidence.textContent = `内容判断 ${Math.round((item.contentConfidence || 0) * 100)}% · 敏感判断 ${Math.round((item.sensitivityConfidence || 0) * 100)}%`;
  const wd = item.specialized;
  elements['wd-block'].hidden = !wd;
  if (wd) {
    const tags = wd.status === 'succeeded' ? [`rating:${wd.rating}`, ...wdTagNames(wd, 12)] : ['专项分析失败'];
    elements['wd-tags'].replaceChildren(...tags.map((tag) => chip(tag, tag.startsWith('rating:') && !tag.endsWith('general') ? 'sensitive' : '')));
    elements['wd-meta'].textContent = wd.status === 'succeeded'
      ? `${wd.modelId}@${wd.modelRevision.slice(0, 12)} · ${wd.provider} · ${wd.analyzedAt}`
      : `${wd.modelId}@${wd.modelRevision.slice(0, 12)} · ${wd.error}`;
  }
  const ocr = analysisByKind(item, 'text_safety_ocr');
  elements['ocr-block'].hidden = !ocr;
  if (ocr) {
    const tags = ocr.status === 'succeeded' ? ocrTagNames(ocr, 20) : ['OCR 专项分析失败'];
    elements['ocr-tags'].replaceChildren(...tags.map((tag) => chip(
      tag.startsWith('ocr:') ? readableOcrTag(tag) : tag, tag.startsWith('ocr:privacy:') || tag.startsWith('ocr:adult:') ? 'source-ocr sensitive' : 'source-ocr', tag
    )));
    const stats = ocr.result?.ocrStats || {};
    elements['ocr-meta'].textContent = ocr.status === 'succeeded'
      ? `${ocrStatusText(ocr)} · ${ocr.modelId}@${ocr.modelRevision.slice(0, 12)} · ${ocr.provider} · 文字区域 ${stats.acceptedRegionCount || 0} · ${ocr.analyzedAt}`
      : `${ocr.modelId}@${ocr.modelRevision.slice(0, 12)} · ${ocr.error}`;
  }
  const nudenet = analysisByKind(item, 'explicit_region_detector');
  elements['nudenet-block'].hidden = !nudenet;
  if (nudenet) {
    const tags = nudenet.status === 'succeeded' ? nudenetTagNames(nudenet, 40) : ['NudeNet 分析失败'];
    if (nudenet.status === 'succeeded' && tags.length === 0) tags.push('nudenet:no_detection');
    elements['nudenet-tags'].replaceChildren(...tags.map((tag) => chip(tag, tag === 'nudenet:explicit' ? 'sensitive' : '')));
    elements['nudenet-meta'].textContent = nudenet.status === 'succeeded'
      ? `${nudenet.modelId}@${nudenet.modelRevision.slice(0, 12)} · ${nudenet.provider} · explicit ${Math.round((nudenet.result?.maxExplicitScore || 0) * 100)}% · ${nudenet.analyzedAt}`
      : `${nudenet.modelId}@${nudenet.modelRevision.slice(0, 12)} · ${nudenet.error}`;
  }
  const marqo = analysisByKind(item, 'nsfw_image_classifier');
  elements['marqo-block'].hidden = !marqo;
  if (marqo) {
    const tags = marqo.status === 'succeeded' ? marqoTagNames(marqo) : ['Marqo 分析失败'];
    elements['marqo-tags'].replaceChildren(...tags.map((tag) => chip(tag, tag === 'marqo:nsfw' ? 'sensitive' : '')));
    elements['marqo-meta'].textContent = marqo.status === 'succeeded'
      ? `${marqo.modelId}@${marqo.modelRevision.slice(0, 12)} · ${marqo.provider} · NSFW ${Math.round((marqo.result?.nsfwScore || 0) * 100)}% · SFW ${Math.round((marqo.result?.sfwScore || 0) * 100)}% · ${marqo.analyzedAt}`
      : `${marqo.modelId}@${marqo.modelRevision.slice(0, 12)} · ${marqo.error}`;
  }
  const blueEye = analysisByKind(item, 'nsfw_blue_eye_classifier');
  const vlmArbiter = analysisByKind(item, 'vlm_safety_arbiter');
  elements['vlm-arbiter-block'].hidden = !vlmArbiter;
  elements['vlm-arbiter-meta'].textContent = vlmArbiter ? vlmArbiterSummary(vlmArbiter) : '';
  elements['blue-eye-block'].hidden = !blueEye;
  if (blueEye) {
    const label = String(blueEye.result?.label || blueEye.rating || '未返回结果');
    elements['blue-eye-tags'].replaceChildren(chip(
      `复核结果：${blueEyeLabelText(label)}`,
      ['suggestive', 'explicit'].includes(label) ? 'sensitive' : '',
    ));
    elements['blue-eye-meta'].textContent = blueEye.status === 'succeeded'
      ? `敏感合计 ${Math.round((blueEye.result?.nsfwScore || 0) * 100)}% · 高敏感 ${Math.round((blueEye.result?.explicitScore || 0) * 100)}% · 偏敏感 ${Math.round((blueEye.result?.suggestiveScore || 0) * 100)}% · ${blueEye.analyzedAt}`
      : `Blue-Eye 安全复核失败：${blueEye.error}`;
  }
  const freepik = analysisByKind(item, 'nsfw_secondary_classifier');
  elements['freepik-block'].hidden = !freepik;
  if (freepik) {
    const label = String(freepik.result?.label || freepik.rating || '未返回结果');
    elements['freepik-tags'].replaceChildren(chip(
      `复核结果：${freepikLabelText(label)}`,
      ['medium', 'high'].includes(label) ? 'sensitive' : '',
    ));
    elements['freepik-meta'].textContent = freepik.status === 'succeeded'
      ? `敏感分数 ${Math.round((freepik.result?.nsfwScore || 0) * 100)}% · 低风险提示 ${Math.round((freepik.result?.suggestiveScore || 0) * 100)}% · ${freepik.analyzedAt}`
      : `Freepik 安全复核失败：${freepik.error}`;
  }
  elements['wd-current'].disabled = !activeWdModelKey();
  elements['wd-current'].textContent = wd ? '重新运行 WD 专项标签' : '运行 WD 专项标签';
  const completed = ['approved', 'corrected'].includes(item.reviewStatus);
  elements.approve.hidden = completed; elements.defer.hidden = completed; elements['completed-actions'].hidden = !completed;
  elements['decision-banner'].hidden = item.reviewStatus === 'open';
  elements['decision-banner'].textContent = item.reviewStatus === 'approved' ? '已人工确认：模型标签正确。' : item.reviewStatus === 'corrected' ? '已采用人工标准；模型原始判断仍保留。' : item.reviewStatus === 'deferred' ? '这项已暂缓。' : '';
  elements['standard-form'].hidden = true; elements.note.value = item.reviewNote || ''; populateForm(effectiveStandard(item));
}

function buildForm() {
  for (const field of scalarFields) {
    const label = document.createElement('label'); label.className = 'select-field';
    const span = document.createElement('span'); span.textContent = fieldLabels[field];
    const select = document.createElement('select'); select.name = field;
    for (const value of state.taxonomy[field]) { const option = document.createElement('option'); option.value = value; option.textContent = value; select.append(option); }
    label.append(span, select); elements['scalar-fields'].append(label);
  }
  for (const field of tagFields) {
    const details = document.createElement('details'); details.className = 'tag-group'; if (['purposeTags', 'subjectTags'].includes(field)) details.open = true;
    const heading = document.createElement('summary'); heading.textContent = fieldLabels[field]; const options = document.createElement('div'); options.className = 'tag-options';
    for (const value of state.taxonomy[field]) { const label = document.createElement('label'); label.className = 'check-option'; const input = document.createElement('input'); input.type = 'checkbox'; input.name = field; input.value = value; const span = document.createElement('span'); span.textContent = value; label.append(input, span); options.append(label); }
    details.append(heading, options); elements['tag-fields'].append(details);
  }
}

function collectStandard() {
  const standard = {};
  for (const field of scalarFields) standard[field] = elements['standard-form'].elements[field].value;
  for (const field of tagFields) standard[field] = [...elements['standard-form'].querySelectorAll(`input[name="${field}"]:checked`)].map((input) => input.value);
  standard.customTags = elements['custom-tags'].value.split(/[,，]/).map((tag) => tag.trim()).filter(Boolean); standard.summary = elements.summary.value.trim(); return standard;
}

async function loadItems(selectIndex = 0) {
  const params = new URLSearchParams({ queue: state.queue, limit: state.limit, offset: state.offset, search: state.search });
  if (state.filters.crossFilter) params.set('crossFilter', state.filters.crossFilter);
  const [result, stats] = await Promise.all([api(`/api/items?${params}`), api('/api/stats')]);
  state.items = result.items; state.total = result.total; state.selected = Math.min(selectIndex, Math.max(0, state.items.length - 1)); renderStats(stats); renderReview();
}

async function decide(action, standard = null) {
  const item = currentItem(); if (!item) return;
  const result = await api(`/api/items/${item.sha256}/decision`, { method: 'POST', body: JSON.stringify({ action, standard, note: elements.note.value.trim() }) });
  const labels = { approved: '通过模型标签', corrected: '保存人工标准', deferred: '暂缓' };
  pushUndo([{ sha256: item.sha256, historyId: result.historyId }], 'review', labels[action] || '人工决定');
  state.reviewTiming.push(Date.now());
  if (state.reviewTiming.length > 40) state.reviewTiming.shift();
  showToast(action === 'approved' ? '已通过模型标签' : action === 'corrected' ? '已保存人工标准' : '已暂缓', false, { label: '撤销' });
  const advance = elements['review-auto-advance'].checked;
  await Promise.all([loadItems(state.selected), loadOverview(), loadGallery()]);
  if (advance && state.items[state.selected]?.sha256 === item.sha256 && state.selected < state.items.length - 1) {
    state.selected += 1; renderReview();
  }
}

async function guarded(operation) {
  try { await operation(); } catch (error) {
    if (error?.name !== 'AbortError') showToast(error.message, true);
  }
}

function taskParameters(name) {
  return {
    album: elements['task-album'].value, limit: Number(elements['task-limit'].value),
    depth: Number(elements['task-depth'].value),     extension: elements['task-extension'].value.trim(),
    scope: elements['task-scope'].value,
    classification: elements['task-classification'].value,
    ocrMaxSide: Number(elements['task-ocr-max-side'].value), gpuLimit: Number(elements['task-gpu-limit'].value),
    previewLimit: Number(elements['task-preview-limit'].value),
    performanceMode: elements['task-performance'].value || 'balanced',
    ...(name === 'vlm-safety-arbiter' ? {
      disputeMode: elements['task-dispute-mode'].value, force: elements['task-vlm-force'].checked
    } : {}),
    ...(name === 'ocr-semantic-index' ? { force: elements['task-force'].checked } : {}),
    ...(name === 'clipstral-index' ? {
      mediaMode: elements['task-media-mode'].value, force: elements['task-clipstral-force'].checked
    } : {}),
    ...(name === 'blue-eye-nsfw' ? {
      videosOnly: elements['task-blue-eye-media'].value === 'videos',
      includeVideos: elements['task-blue-eye-media'].value === 'all'
    } : {}),
    modelKey: activeWdModelKey(), random: true
  };
}

function updateTaskForm() {
  const name = elements['task-name'].value; const visible = taskOptions[name] || [];
  const spec = (state.config?.tasks || []).find((task) => task.name === name);
  const baseNote = spec?.note || '选择一个任务查看用途说明。';
  const timing = state.timings?.byTask?.[name];
  const legacy = state.timings?.legacy?.[name];
  const averageText = timingAverageText(timing);
  let timingNote = '';
  if (averageText) {
    timingNote = ` ${averageText}。`;
  } else if (legacy?.averageSeconds) {
    timingNote = ` 历史估算 ${formatSpeedRate(legacy) || `${legacy.averageSeconds} 秒/项`}（旧版行间估计，仅供对照）。`;
  }
  let note = baseNote + timingNote;
  if (visible.includes('scope') && !['vlm-safety-arbiter', 'clipstral-index'].includes(name)) {
    note += ' 归档范围可选：仅未归档（默认）、仅已归档或全部；分类范围可选：未分类（默认）、已分类或全部；已归档文件会直接从归档目录读取。';
  }
  elements['task-note'].textContent = note;
  document.querySelectorAll('[data-task-option]').forEach((field) => { field.hidden = !visible.includes(field.dataset.taskOption); });
  const album = elements['task-album'].value ? ` ALBUM="${elements['task-album'].value}"` : ' ALBUM=';
  const ext = elements['task-extension'].value.trim() ? ` EXT="${elements['task-extension'].value.trim()}"` : '';
  const examples = {
    doctor: 'make doctor', scan: 'make scan', preview: `make preview PREVIEW_LIMIT=${elements['task-preview-limit'].value}`,
    'hq-cache-build': `高清解码缓存 · ${elements['task-limit'].value} 项${ext}`,
    'ocr-semantic-index': `整理截图文字 · 最多 ${elements['task-limit'].value} 张`,
    'clipstral-index': `整理${elements['task-media-mode'].selectedOptions[0].textContent.replace(/^仅/, '')} · 最多 ${elements['task-limit'].value} 项`,
    classify: `make classify${album} LIMIT=${elements['task-limit'].value} DEPTH=${elements['task-depth'].value}${ext}`,
    'classify-random': `make classify-random${album} LIMIT=${elements['task-limit'].value} DEPTH=${elements['task-depth'].value}${ext}`,
    heic: `make heic${album} LIMIT=${elements['task-limit'].value} DEPTH=${elements['task-depth'].value}`,
    retry: `make retry${album} LIMIT=${elements['task-limit'].value} DEPTH=${elements['task-depth'].value}${ext}`,
    'wd-tagger': `make wd-tagger${album} LIMIT=${elements['task-limit'].value}${ext}`,
    'joycaption-install': 'make joycaption-install',
    joycaption: `make joycaption${album} LIMIT=${elements['task-limit'].value}${ext}`,
    'ram-install': 'make ram-install',
    'ram-tagger': `make ram-tagger${album} LIMIT=${elements['task-limit'].value}${ext}`,
    'text-scan': `make text-scan${album} LIMIT=${elements['task-limit'].value}${ext} OCR_MAX_SIDE=${elements['task-ocr-max-side'].value} OCR_GPU_MIB=${elements['task-gpu-limit'].value}`,
    'text-scan-random': `make text-scan-random${album} LIMIT=${elements['task-limit'].value}${ext} OCR_MAX_SIDE=${elements['task-ocr-max-side'].value} OCR_GPU_MIB=${elements['task-gpu-limit'].value}`,
    'text-semantics': `make text-semantics${album} LIMIT=${elements['task-limit'].value}${ext}`,
    'text-semantics-random': `make text-semantics-random${album} LIMIT=${elements['task-limit'].value}${ext}`,
    'photo-safety': `make photo-safety${album} LIMIT=${elements['task-limit'].value}${ext} SAFETY_GPU_MIB=${elements['task-gpu-limit'].value}`,
    'nudenet-scan': `make nudenet-scan${album} LIMIT=${elements['task-limit'].value}${ext} SAFETY_GPU_MIB=${elements['task-gpu-limit'].value}`,
    'marqo-nsfw': `make marqo-nsfw${album} LIMIT=${elements['task-limit'].value}${ext} SAFETY_GPU_MIB=${elements['task-gpu-limit'].value}`,
    'vlm-safety-arbiter': `争议图终审 · 最多 ${elements['task-limit'].value} 张`,
    'blue-eye-nsfw': `复核${elements['task-blue-eye-media'].selectedOptions[0].textContent.replace(/^仅/, '')}，最多 ${elements['task-limit'].value} 项`,
    'freepik-nsfw': `运行 Freepik 通用安全复核${album}，处理 ${elements['task-limit'].value} 项${ext}`,
    test: 'make test', 'classify-one': '从“图库 → 待分析”卡片启动单图分析'
  };
  const scopeSuffix = visible.includes('scope') && elements['task-scope'].value !== 'active'
    ? ` SCOPE=${elements['task-scope'].value}` : '';
  const classificationSuffix = visible.includes('scope') && elements['task-classification'].value !== 'uncategorized'
    ? ` CLASSIFICATION=${elements['task-classification'].value}` : '';
  elements['task-command'].textContent = (examples[name] || '') + (['vlm-safety-arbiter', 'clipstral-index', 'blue-eye-nsfw'].includes(name) ? '' : scopeSuffix + classificationSuffix);
}

function buildQueueCardNode(card) {
  const node = document.createElement('article');
  node.className = card.core ? 'queue-card queue-card-core' : 'queue-card';
  const heading = document.createElement('div'); heading.className = 'queue-card-head';
  const title = document.createElement('strong'); title.textContent = card.title;
  const detail = document.createElement('span'); detail.textContent = card.detail;
  heading.append(title, detail);
  const actions = document.createElement('div'); actions.className = 'queue-card-actions';
  for (const action of card.actions) {
    const button = document.createElement('button');
    button.type = 'button'; button.className = action.primary ? 'primary' : 'quiet'; button.textContent = action.label;
    button.disabled = (!action.alwaysEnabled && !action.count) || !action.task;
    button.title = action.title || (action.task ? `预填任务：${action.task}` : '没有可继续的队列');
    button.addEventListener('click', () => fillTask(action.task, action.count, action));
    actions.append(button);
  }
  node.append(heading, actions);
  return node;
}

async function loadQueueOverview() {
  const [result, timings, semanticStatus] = await Promise.all([
    api('/api/queues'),
    api('/api/timings'),
    api('/api/semantic-status').catch(() => ({}))
  ]);
  state.timings = timings || {};
  const coreSpecialistKinds = ['text_safety_ocr', 'wd_tagger', 'nsfw_image_classifier', 'nsfw_blue_eye_classifier', 'vlm_safety_arbiter', 'aesthetic_quality', 'face_detection'];
  const coreSpecialistHints = {
    text_safety_ocr: '按需 · 截图/文档/表情包',
    wd_tagger: '按需 · 绘画/二次元',
    nsfw_image_classifier: '按需 · 常规/敏感内容分级',
    aesthetic_quality: '精选颜值排序 + 揪糊片',
    face_detection: '离线人物聚类相册'
  };
  const classification = result.classification || {};
  const indexedSemantic = Number(semanticStatus?.indexedCount || 0);
  const totalSemantic = Number(semanticStatus?.totalAssets || 0);
  const pendingSemantic = Math.max(0, totalSemantic - indexedSemantic);
  const hqCache = result.hqCache || {};
  const formatCacheSize = (bytes) => {
    const value = Math.max(0, Number(bytes) || 0);
    if (value >= 1024 ** 3) return `${(value / (1024 ** 3)).toFixed(1)} GB`;
    return `${(value / (1024 ** 2)).toFixed(1)} MB`;
  };
  const coreCards = [{
    core: true,
    title: '一键增量入库（SigLIP 2 核心）',
    detail: `已建检索索引 ${indexedSemantic} / ${totalSemantic} · 自动完成缩略图、拍摄信息、相似去重、主色与智能预分类`,
    actions: [
      { label: pendingSemantic > 0 ? `增量入库 (${pendingSemantic} 待索引)` : '增量入库', task: 'ingest', count: pendingSemantic || 20, primary: true, alwaysEnabled: true },
      { label: `智能预分类 ${classification.pending || 0}`, task: 'zero-shot-triage', count: classification.pending || 0 }
    ]
  }, {
    core: true,
    title: '高清解码缓存（1280px 底座）',
    detail: `已缓存 ${hqCache.covered || 0} / ${hqCache.total || 0}（占用 ${formatCacheSize(hqCache.sizeBytes)}）· 一次预解，Blue-Eye / 人脸 / 后续多模态模型永久共享提速`,
    actions: [
      { label: `预解 HEIC (${hqCache.heicPending || 0})`, task: 'hq-cache-build', count: hqCache.heicPending || 200, limit: hqCache.heicPending || 200, extension: 'heic,heif', classification: 'all', primary: Number(hqCache.heicPending || 0) > 0, alwaysEnabled: true },
      { label: `补齐全库 (${hqCache.pending || 0})`, task: 'hq-cache-build', count: hqCache.pending || 200, limit: hqCache.pending || 200, extension: '', classification: 'all', alwaysEnabled: true }
    ]
  }];
  const modelByKind = new Map((result.models || []).map((m) => [m.analysisKind, m]));
  const makeModelCard = (model, hint = '') => {
    const counts = model.counts || {};
    const timing = state.timings?.byKind?.[model.analysisKind];
    const parts = [`当前版本 ${counts.current || 0}`];
    if (hint) parts.push(hint);
    parts.push(timingAverageText(timing) || '暂无速度估算');
    return {
      title: model.label,
      detail: parts.join(' · '),
      actions: [
        { label: `待分析 ${counts.not_run || 0}`, task: queueKindTasks[model.analysisKind], count: counts.not_run || 0 },
        { label: `需重跑 ${counts.needs_rerun || 0}`, task: queueKindTasks[model.analysisKind], count: counts.needs_rerun || 0 },
        { label: `失败 ${counts.failed || 0}`, task: queueKindTasks[model.analysisKind], count: counts.failed || 0 }
      ]
    };
  };
  for (const kind of coreSpecialistKinds) {
    const model = modelByKind.get(kind);
    if (model && kind === 'vlm_safety_arbiter') {
      const pending = model.counts?.not_run || 0;
      coreCards.push({
        core: true,
        title: model.label,
        detail: `已终审 ${model.counts?.current || 0} · 待审分歧 ${pending}`,
        actions: [{
          label: '准备高价值终审', title: '填写终审范围和数量', task: 'vlm-safety-arbiter',
          limit: Math.min(pending || 50, 50000), classification: 'all', alwaysEnabled: true
        }]
      });
    } else if (model && kind === 'nsfw_blue_eye_classifier') {
      const { videoCurrent = 0, videoPending = 0 } = model.counts || {};
      const card = makeModelCard(model, `视频已复核 ${videoCurrent} 段，待复核 ${videoPending} 段`);
      card.actions.push({
        label: `复核视频 (${videoPending})`, title: '填写待复核视频的数量',
        task: 'blue-eye-nsfw', count: videoPending, limit: Math.min(videoPending, 50000),
        videosOnly: true, extension: '', classification: 'all'
      });
      coreCards.push(card);
    } else if (model) {
      coreCards.push(makeModelCard(model, coreSpecialistHints[kind]));
    }
    if (kind === 'text_safety_ocr' && result.ocrIndex) {
      const { indexedCount, candidateCount } = result.ocrIndex;
      const pending = Math.max(0, candidateCount - indexedCount);
      coreCards.push({
        title: '文字语义索引（截图跨语言搜）',
        detail: `已建索引 ${indexedCount} / ${candidateCount} · 支持换说法与跨语言搜截图`,
        actions: [{
          label: '整理截图文字', title: '预填文字搜索任务', task: 'ocr-semantic-index',
          count: pending || candidateCount, alwaysEnabled: true
        }]
      });
    }
  }

  if (result.clipstralStatus) {
    const { videoIndexed, videoTotal, imageIndexed, imageTotal } = result.clipstralStatus;
    const pending = Math.max(0, videoTotal - videoIndexed);
    coreCards.push({
      title: 'CLIPstral 视频与原生比例检索',
      detail: `已索引视频 ${videoIndexed} / ${videoTotal} · 图像 ${imageIndexed} 张 · 支持自然语言搜视频与长图`,
      actions: [
        {
          label: `索引视频 (${pending})`, title: '填写待整理的视频数量', task: 'clipstral-index',
          mediaMode: 'videos', count: pending, limit: Math.min(pending, 50000)
        },
        {
          label: '补齐长图', title: '填写长图整理任务', task: 'clipstral-index',
          mediaMode: 'long_images', count: imageTotal - imageIndexed, limit: Math.min(imageTotal - imageIndexed, 50000)
        },
        {
          label: `补齐全库 (${Math.max(0, (videoTotal - videoIndexed) + (imageTotal - imageIndexed))})`,
          title: '填写全部视频与图片整理任务', task: 'clipstral-index',
          mediaMode: 'all',
          count: Math.max(0, (videoTotal - videoIndexed) + (imageTotal - imageIndexed)),
          limit: Math.min(Math.max(0, (videoTotal - videoIndexed) + (imageTotal - imageIndexed)), 50000),
          alwaysEnabled: true
        }
      ]
    });
  }

  const legacyCards = [];
  const classificationTiming = state.timings?.byKind?.general_vision_classifier;
  legacyCards.push({
    title: '通用分类（Ollama 旧管线）',
    detail: `已分析 ${classification.classified || 0} · 不支持 ${classification.unsupported || 0} · ${timingAverageText(classificationTiming) || '暂无速度估算'}`,
    actions: [
      { label: `待分析 ${classification.pending || 0}`, task: 'classify', count: classification.pending || 0 },
      { label: `错误 ${classification.error || 0}`, task: 'retry', count: classification.error || 0 }
    ]
  });
  for (const model of result.models || []) {
    if (coreSpecialistKinds.includes(model.analysisKind)) continue;
    legacyCards.push(makeModelCard(model));
  }

  elements['queue-cards'].replaceChildren(...coreCards.map(buildQueueCardNode));
  if (elements['legacy-queue-cards']) {
    elements['legacy-queue-cards'].replaceChildren(...legacyCards.map(buildQueueCardNode));
  }
  if (elements['legacy-queue-summary']) {
    elements['legacy-queue-summary'].textContent = `其他备用模型（${legacyCards.length} 项 · 历史结果保留，日常无需全库运行）`;
  }
}

async function openFailureDetail(sha256) {
  if (!/^[0-9a-f]{64}$/.test(sha256 || '')) { showToast('失败项缺少有效标识，无法打开详情', true); return; }
  const item = await api(`/api/items/${sha256}`);
  await openDetail(item, { origin: 'tasks' });
}

function failureKindLabel(kind) {
  return analysisKindLabels[kind] || kind || '未知模型';
}

function renderFailures(report) {
  state.failures = report || null;
  const summary = report?.current || {};
  const historical = report?.historical || {};
  const labels = report?.categoryLabels || failureCategoryLabels;
  const categories = report?.categories || {};
  const currentFailures = Number(summary.failures || 0);
  const historicalFailures = Number(historical.failures || 0);

  elements['failures-summary'].replaceChildren();
  if (!report?.found) {
    const note = document.createElement('p');
    note.className = 'muted';
    note.textContent = report?.recommendations?.[0] || '数据库中没有该图片源；先运行增量扫描。';
    elements['failures-summary'].append(note);
  } else {
    const line = document.createElement('p');
    line.className = 'failure-summary-line';
    line.textContent = `当前失败 ${currentFailures} 项 · 已完成 ${Number(summary.succeeded || 0)} 项 · 历史旧版失败 ${historicalFailures} 项`;
    elements['failures-summary'].append(line);
    const chips = document.createElement('div');
    chips.className = 'failure-categories';
    for (const [key, count] of Object.entries(labels)) {
      const value = Number(categories[key] || 0);
      if (!value) continue;
      const chip = document.createElement('span');
      chip.className = 'failure-category';
      chip.textContent = `${count} ${value}`;
      chip.dataset.category = key;
      chips.append(chip);
    }
    if (chips.childElementCount) elements['failures-summary'].append(chips);
    for (const tip of report.recommendations || []) {
      const note = document.createElement('p');
      note.className = 'muted failure-recommendation';
      note.textContent = tip;
      elements['failures-summary'].append(note);
    }
  }

  elements['failures-groups'].replaceChildren();
  const advanced = [];
  for (const profile of summary.profiles || []) {
    if (!Number(profile.failures || 0)) continue;
    const group = document.createElement('article');
    group.className = 'failure-group';
    const heading = document.createElement('div');
    heading.className = 'failure-group-head';
    const title = document.createElement('strong');
    title.textContent = failureKindLabel(profile.analysisKind);
    const meta = document.createElement('span');
    meta.className = 'muted';
    meta.textContent = `失败 ${profile.failures} · 成功 ${profile.succeeded}${profile.modelId ? ` · ${profile.modelId.slice(0, 40)}` : ''}`;
    heading.append(title, meta);
    group.append(heading);
    for (const item of profile.sample || []) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'failure-item';
      const reason = labels[item.category] || failureCategoryLabels[item.category] || '未知失败';
      button.textContent = `${item.shaPrefix} · ${reason}${item.errorCode ? ` · ${item.errorCode}` : ''}`;
      button.title = '打开现有详情只查看，不会重试或修改原图';
      if (item.sha256) button.addEventListener('click', () => guarded(() => openFailureDetail(item.sha256)));
      group.append(button);
      if (item.errorCode) advanced.push(`${failureKindLabel(profile.analysisKind)} · ${item.errorCode}（${reason}）`);
    }
    if (Number(profile.failures) > (profile.sample || []).length) {
      const more = document.createElement('p');
      more.className = 'muted';
      more.textContent = `……以及另外 ${Number(profile.failures) - profile.sample.length} 项，可到图库按“当前版本失败”筛选。`;
      group.append(more);
    }
    elements['failures-groups'].append(group);
  }
  for (const profile of historical.profiles || []) {
    const group = document.createElement('article');
    group.className = 'failure-group failure-group-historical';
    const heading = document.createElement('div');
    heading.className = 'failure-group-head';
    const title = document.createElement('strong');
    title.textContent = `历史版本 · ${profile.profileKey}`;
    const meta = document.createElement('span');
    meta.className = 'muted';
    meta.textContent = `失败 ${profile.failures}（不代表当前模型需要更新）`;
    heading.append(title, meta);
    group.append(heading);
    const detail = document.createElement('div');
    detail.className = 'muted';
    detail.textContent = Object.entries(profile.categories || {})
      .map(([key, value]) => `${labels[key] || key} ${value}`).join(' · ');
    if (detail.textContent) group.append(detail);
    elements['failures-groups'].append(group);
  }

  elements['failures-advanced'].replaceChildren();
  if (advanced.length) {
    for (const entry of advanced) {
      const line = document.createElement('div');
      line.textContent = entry;
      elements['failures-advanced'].append(line);
    }
  } else {
    const line = document.createElement('div');
    line.className = 'muted';
    line.textContent = '当前没有可展示的技术错误码。';
    elements['failures-advanced'].append(line);
  }
  elements['failures-empty'].hidden = !report?.found || (currentFailures + historicalFailures) > 0;
}

async function loadFailures() {
  const report = await api('/api/failures');
  renderFailures(report);
}

function historyScopeLabel(entry) {
  const classificationLabels = { uncategorized: '未分类', categorized: '已分类', all: '全部内容' };
  const scopeLabels = { active: '仅未归档', archived: '仅已归档', all: '含已归档' };
  const parts = [classificationLabels[entry.classification] || '分类范围未知'];
  if (entry.scope) parts.push(scopeLabels[entry.scope] || entry.scope);
  if (entry.album) parts.push(`相册 ${entry.album}`);
  if (entry.extension) parts.push(`扩展名 ${entry.extension}`);
  return parts.join(' · ');
}

function historyCountsLabel(entry) {
  if (!entry.countsKnown) return '逐项明细未知';
  const parts = [`成功 ${entry.successCount || 0}`];
  if (entry.failureCount) parts.push(`失败 ${entry.failureCount}`);
  if (entry.skippedCount) parts.push(`跳过 ${entry.skippedCount}`);
  return parts.join(' · ');
}

function historyTimingLabel(entry) {
  const parts = [];
  if (entry.totalSeconds != null) parts.push(`总耗时 ${formatDuration(entry.totalSeconds * 1000)}`);
  if (entry.loadSeconds != null) parts.push(`加载 ${formatDuration(entry.loadSeconds * 1000)}`);
  if (entry.processingSeconds != null) {
    const parallel = Number(entry.pipelineDepth) > 1;
    parts.push(`累计处理 ${formatDuration(entry.processingSeconds * 1000)}${parallel ? '（并行逐项累计，非墙钟，不计入总耗时）' : ''}`);
  }
  return parts.join(' · ');
}

function albumPathForName(name) {
  const album = (state.config?.albums || []).find((item) => item.name === name);
  return album ? album.path : '';
}

function applyHistoryScope(entry) {
  const classification = ['uncategorized', 'categorized', 'all'].includes(entry.classification)
    ? entry.classification : '';
  if (classification) {
    state.gallery.classification = classification;
    elements['gallery-classification'].value = classification;
  }
  const albumPath = entry.album ? albumPathForName(entry.album) : '';
  if (albumPath) elements['gallery-album'].value = albumPath;
  renderGalleryScopeUI();
  switchView('gallery');
  guarded(() => loadGallery(true));
}

function renderJobHistory(history) {
  state.jobHistory = history?.entries || [];
  elements['job-history-list'].replaceChildren();
  elements['job-history-empty'].hidden = state.jobHistory.length > 0;
  for (const entry of state.jobHistory) {
    const node = document.createElement('article');
    node.className = 'job-history-item';
    const heading = document.createElement('div');
    heading.className = 'job-history-head';
    const title = document.createElement('strong');
    title.textContent = entry.label || entry.name || '本地任务';
    const status = document.createElement('span');
    status.className = `job-history-status status-${entry.status || 'unknown'}`;
    status.textContent = taskStatusLabels[entry.status] || entry.status || '未知';
    heading.append(title, status);
    const summary = document.createElement('p');
    summary.className = 'job-history-summary';
    summary.textContent = entry.summary || '（无摘要）';
    const meta = document.createElement('p');
    meta.className = 'muted';
    const timing = historyTimingLabel(entry);
    meta.textContent = [
      `${entry.startedAt || '-'}${entry.finishedAt ? ` → ${entry.finishedAt}` : ''}`,
      historyCountsLabel(entry), historyScopeLabel(entry), timing,
      entry.modelKey || entry.profileKey || ''
    ].filter(Boolean).join(' · ');
    node.append(heading, summary, meta);
    if (['uncategorized', 'categorized', 'all'].includes(entry.classification) || entry.album) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'quiet job-history-scope';
      button.textContent = '回到结果范围';
      button.title = '只恢复图库筛选条件，不重新运行任务';
      button.addEventListener('click', () => applyHistoryScope(entry));
      node.append(button);
    }
    elements['job-history-list'].append(node);
  }
}

async function loadJobHistory() {
  const history = await api('/api/jobs/history');
  renderJobHistory(history);
}

function retryParameters() {
  return {
    classification: elements['retry-classification'].value,
    album: elements['retry-album'].value,
    scope: 'active'
  };
}

function renderRetryPreview(preview) {
  const classificationLabels = { uncategorized: '未分类', categorized: '已分类', all: '全部内容' };
  elements['retry-result'].hidden = false;
  elements['retry-result'].replaceChildren();
  const summary = document.createElement('p');
  summary.className = 'retry-summary';
  summary.textContent = `可重试 ${preview.retryable} 项 · 不建议直接重试 ${preview.notRecommended} 项 · 范围：${classificationLabels[preview.classification] || preview.classification}${preview.album ? ` · 相册 ${preview.album}` : ''}`;
  elements['retry-result'].append(summary);
  for (const item of preview.byKind || []) {
    if (!item.retryable && !item.notRecommended) continue;
    const line = document.createElement('p');
    line.className = 'muted';
    line.textContent = `${item.label}：可重试 ${item.retryable} · 不建议 ${item.notRecommended}${item.profileAvailable === false ? '（当前未启用该模型）' : ''}`;
    elements['retry-result'].append(line);
  }
  for (const note of preview.notes || []) {
    const line = document.createElement('p');
    line.className = 'muted';
    line.textContent = note;
    elements['retry-result'].append(line);
  }
  if (preview.executionNote) {
    const line = document.createElement('p');
    line.className = 'muted retry-execution-note';
    line.textContent = preview.executionNote;
    elements['retry-result'].append(line);
  }
  const executable = preview.executable !== false && !preview.truncated;
  elements['retry-start'].hidden = preview.total <= 0;
  elements['retry-start'].disabled = !executable;
  elements['retry-start'].title = executable
    ? '只对预览列出的当前失败 SHA 续跑；成功与未分析内容不会重跑'
    : (preview.executionNote || '无法精确执行，请缩小范围或改用其他入口');
  elements['retry-risky-wrap'].hidden = !preview.notRecommended;
  if (preview.total <= 0) showToast('当前范围没有可重试的失败', true);
}

async function previewRetry() {
  const task = elements['retry-task'].value;
  const preview = await api('/api/jobs/retry/preview', {
    method: 'POST', body: JSON.stringify({ task, parameters: retryParameters() })
  });
  state.retry.preview = { task, preview };
  renderRetryPreview(preview);
}

async function startRetry() {
  if (!state.retry.preview) await previewRetry();
  const stored = state.retry.preview;
  if (!stored) return;
  if (stored.preview.executable === false || stored.preview.truncated) {
    showToast(stored.preview.executionNote || '无法精确执行，请缩小范围后重新预览', true);
    return;
  }
  const includeRisky = elements['retry-include-risky'].checked;
  await api('/api/jobs/retry', {
    method: 'POST',
    body: JSON.stringify({
      task: stored.task, parameters: retryParameters(),
      fingerprint: stored.preview.fingerprint, includeRisky
    })
  });
  showToast('已按预览的失败 SHA 精确续跑；成功项不会重复分析');
  await Promise.all([pollJob(), loadJobHistory()]);
}

function renderPreflight(report) {
  const box = elements['task-preflight'];
  box.hidden = false;
  box.replaceChildren();
  const head = document.createElement('p');
  head.className = `preflight-status preflight-${report.status}`;
  head.textContent = `启动预检：${preflightStatusLabels[report.status] || report.status}`;
  box.append(head);
  for (const item of report.checks || []) {
    if (item.state === 'ok') continue;
    const line = document.createElement('p');
    line.className = 'preflight-item';
    line.textContent = `${item.label}：${preflightStateLabels[item.state] || item.state} · ${item.detail}${item.fix ? `（${item.fix}）` : ''}`;
    box.append(line);
  }
  if (report.job?.running) {
    const line = document.createElement('p');
    line.className = 'preflight-item';
    line.textContent = `当前已有任务正在运行：${report.job.label || '本地任务'}；请等待或先停止。`;
    box.append(line);
  }
  if (report.gpu) {
    const line = document.createElement('p');
    line.className = 'preflight-item';
    line.textContent = `GPU：${report.gpu.detail}`;
    box.append(line);
  }
  const details = document.createElement('details');
  const summary = document.createElement('summary');
  summary.textContent = '查看全部检查与依赖版本';
  const body = document.createElement('div');
  body.className = 'preflight-detail';
  for (const item of report.checks || []) {
    const line = document.createElement('div');
    line.textContent = `${item.label} · ${preflightStateLabels[item.state] || item.state} · ${item.detail}`;
    body.append(line);
  }
  details.append(summary, body);
  box.append(details);
  elements['task-run'].disabled = Boolean(report.blocking) || state.jobStatus === 'running';
  elements['task-run'].title = report.blocking ? '预检未通过：请先处理缺失的模型或运行环境' : '';
}

async function loadPreflight() {
  clearTimeout(state.preflightTimer);
  const task = elements['task-name'].value;
  if (!task) { elements['task-preflight'].hidden = true; state.preflight = null; return; }
  const params = new URLSearchParams({ task, modelKey: activeWdModelKey() });
  try {
    const report = await api(`/api/preflight?${params}`);
    state.preflight = report;
    renderPreflight(report);
  } catch (error) {
    elements['task-preflight'].hidden = false;
    elements['task-preflight'].replaceChildren();
    const line = document.createElement('p');
    line.className = 'preflight-item';
    line.textContent = `预检接口暂不可用：${error.message}`;
    elements['task-preflight'].append(line);
  }
}

function fillTask(name, count, options = {}) {
  elements['task-name'].value = name;
  if (name === 'ocr-semantic-index') elements['task-force'].checked = false;
  if (name === 'clipstral-index') {
    elements['task-scope'].value = 'active';
    elements['task-clipstral-force'].checked = false;
  }
  if (name === 'vlm-safety-arbiter') {
    elements['task-dispute-mode'].value = 'high_value';
    elements['task-vlm-force'].checked = false;
    elements['task-scope'].value = 'active';
  }
  elements['task-name'].dispatchEvent(new Event('change'));
  if (name === 'blue-eye-nsfw' && options.videosOnly) {
    elements['task-blue-eye-media'].value = 'videos';
    elements['task-album'].value = '';
    elements['task-scope'].value = 'active';
  }
  if (options.mediaMode) elements['task-media-mode'].value = options.mediaMode;
  if (options.limit != null) elements['task-limit'].value = String(Number(options.limit));
  else if (count) elements['task-limit'].value = String(Math.min(Number(count), 200));
  if (options.extension != null) elements['task-extension'].value = String(options.extension);
  if (options.classification != null) elements['task-classification'].value = String(options.classification);
  updateTaskForm();
  elements['task-run'].scrollIntoView({ behavior: 'smooth', block: 'center' });
  elements['task-run'].focus();
  showToast(`已预填任务：${elements['task-name'].selectedOptions[0]?.textContent || name}`);
}

async function startTask(name, parameters, switchToTasks = false) {
  const job = await api('/api/jobs', { method: 'POST', body: JSON.stringify({ name, parameters }) });
  if (switchToTasks) switchView('tasks');
  showToast(job.cacheCleanup?.cleared ? '已清理通用模型缓存，专项任务已启动' : '本地任务已启动');
  await pollJob();
}

function renderJob(job) {
  const running = job.status === 'running'; state.jobStatus = job.status;
  const progress = job.progress?.total
    ? ` · 进度 ${job.progress.current}/${job.progress.total}（${Math.round((job.progress.current / job.progress.total) * 100)}%）`
    : '';
  const stage = job.stage;
  let loadText = '';
  if (stage?.name === 'load' && stage.state === 'running') loadText = ' · 正在加载模型…';
  else if (stage?.name === 'load' && stage.seconds != null) loadText = ` · 模型加载 ${formatDuration(stage.seconds * 1000)}`;
  const totalText = job.totalSeconds ? ` · 总耗时 ${formatDuration(job.totalSeconds * 1000)}` : '';
  const timing = job.timing?.averageSeconds != null
    ? ` · ${timingAverageText(job.timing)}${running && job.timing.etaSeconds ? ` · 预计还需约 ${formatDuration(job.timing.etaSeconds * 1000)}` : ''}`
    : '';
  elements['job-title'].textContent = job.label || '没有正在运行的任务';
  elements['job-meta'].textContent = job.status === 'idle' ? '任务完成后，图库和统计会自动刷新。' : `状态：${job.status}${progress}${loadText}${timing}${totalText} · 开始：${job.startedAt || '-'}${job.exitCode === null || job.exitCode === undefined ? '' : ` · 退出码：${job.exitCode}`}`;
  elements['job-log'].textContent = (job.log || []).join('\n') || '等待任务输出…'; elements['job-log'].scrollTop = elements['job-log'].scrollHeight;
  elements['task-cancel'].disabled = !running; elements['task-run'].disabled = running || Boolean(state.preflight?.blocking);
  document.querySelectorAll('.detail-task').forEach((button) => {
    button.disabled = running || (button.id === 'detail-wd' && !activeWdModelKey());
    button.title = running ? `已有任务正在运行：${job.label || '本地任务'}` : '';
  });
  elements['detail-job-actions'].hidden = !running;
  elements['detail-cancel-task'].disabled = !running;
  elements['detail-job-status'].textContent = job.status === 'idle'
    ? '没有正在运行的单图任务。'
    : running
      ? `${job.label || '本地任务'}正在运行；为避免模型争抢显存，新的重扫按钮暂时停用。`
      : `${job.label || '本地任务'} · ${job.status}${job.exitCode === null || job.exitCode === undefined ? '' : ` · 退出码 ${job.exitCode}`}`;
}

async function cancelCurrentTask() {
  await api('/api/jobs/current/cancel', { method: 'POST' });
  showToast('已请求停止；已写入的检查点会保留');
  await pollJob();
}

async function pollJob() {
  clearTimeout(state.jobTimer);
  try {
    const previous = state.jobStatus; const job = await api('/api/jobs/current'); renderJob(job);
    if (job.status === 'running') state.jobTimer = setTimeout(pollJob, 1200);
    else if (previous === 'running') {
      await Promise.all([loadOverview(), loadEvidenceFacets(), loadGallery(), loadItems(), loadQueueOverview(), loadFailures(), loadJobHistory(), refreshArchive(), state.detail ? refreshDetailData() : Promise.resolve()]);
      showToast(job.status === 'succeeded' ? '单图任务已完成，详情证据已刷新' : '任务已结束，请检查任务日志', job.status === 'failed');
    }
  } catch (error) { showToast(error.message, true); }
}

function populateAlbums(albums) {
  const list = albums || [];
  const albumField = elements['gallery-album']?.closest('label');
  if (albumField) albumField.hidden = list.length === 0;
  for (const select of [elements['gallery-album'], elements['task-album'], elements['retry-album']]) {
    const previous = select.value;
    select.querySelectorAll('option[data-album-option]').forEach((option) => option.remove());
    for (const album of list) {
      const option = document.createElement('option'); option.dataset.albumOption = 'true';
      option.value = select === elements['gallery-album'] ? album.path : album.name;
      option.textContent = album.name; select.append(option);
    }
    if (Array.from(select.options).some((option) => option.value === previous)) select.value = previous;
  }
}

async function refreshAlbums() {
  clearTimeout(state.albumTimer);
  try {
    const config = await api('/api/config');
    const before = JSON.stringify(state.config?.albums || []);
    const after = JSON.stringify(config.albums || []);
    state.config.albums = config.albums || [];
    if (before !== after) populateAlbums(state.config.albums);
  } catch (_) {
    // The normal connection banner handles service shutdowns; retry quietly while the page remains open.
  } finally {
    state.albumTimer = setTimeout(refreshAlbums, 5000);
  }
}

function populateConfig() {
  elements['library-name'].textContent = state.config.library || '默认图片库';
  populateAlbums(state.config.albums || []);
  const allTasks = state.config.tasks || [];
  const coreOrder = ['ingest', 'semantic-index', 'clipstral-index', 'zero-shot-triage', 'text-scan', 'wd-tagger', 'marqo-nsfw', 'blue-eye-nsfw', 'vlm-safety-arbiter', 'aesthetic-scan', 'face-scan', 'scan', 'doctor'];
  const taskByName = new Map(allTasks.map((t) => [t.name, t]));
  const coreGroup = document.createElement('optgroup');
  coreGroup.label = '核心日常任务';
  const legacyGroup = document.createElement('optgroup');
  legacyGroup.label = '遗留 / 重型模型（可选）';
  const used = new Set();
  for (const name of coreOrder) {
    const task = taskByName.get(name);
    if (!task) continue;
    const option = document.createElement('option');
    option.value = task.name;
    option.textContent = task.label;
    coreGroup.append(option);
    used.add(name);
  }
  for (const task of allTasks) {
    if (used.has(task.name)) continue;
    const option = document.createElement('option');
    option.value = task.name;
    option.textContent = task.label;
    legacyGroup.append(option);
  }
  elements['task-name'].replaceChildren();
  if (coreGroup.children.length) elements['task-name'].append(coreGroup);
  if (legacyGroup.children.length) elements['task-name'].append(legacyGroup);
  if (taskByName.has('ingest')) elements['task-name'].value = 'ingest';
  for (const [name, label] of Object.entries(retryTaskOptions)) { const option = document.createElement('option'); option.value = name; option.textContent = label; elements['retry-task'].append(option); }
  for (const model of state.config.specializedModels || []) {
    const option = document.createElement('option'); option.value = model.key;
    option.textContent = `${model.label} · ${model.revision.slice(0, 12)}${model.installed ? '' : '（未安装）'}`;
    option.disabled = !model.installed; elements['task-model'].append(option);
  }
  populateOrganizationControls();
  populateOutputControls();
  updateTaskForm();
  guarded(loadPreflight);
}

document.querySelectorAll('.nav-button').forEach((button) => button.addEventListener('click', () => {
  const view = button.dataset.view;
  if (state.view === view) return;
  if (state.view === 'detail') {
    if (view === 'gallery') { returnFromDetail(); return; }
    if (!guardUnsavedMemory()) return;
  }
  const toggle = elements['sidebar-menu-toggle'];
  if (toggle.getAttribute('aria-expanded') === 'true') toggle.click();
  switchView(view);
  guarded(() => loadNavigationView(view));
}));
document.querySelectorAll('[data-gallery-status]').forEach((button) => button.addEventListener('click', () => { elements['gallery-status'].value = button.dataset.galleryStatus; switchView('gallery'); loadGallery(true).catch((error) => showToast(error.message, true)); }));
document.querySelectorAll('[data-gallery-classification]').forEach((button) => button.addEventListener('click', () => {
  switchView('gallery');
  setGalleryClassification(button.dataset.galleryClassification);
}));
document.querySelectorAll('[data-gallery-scope]').forEach((button) => button.addEventListener('click', () => {
  setGalleryClassification(button.dataset.galleryScope);
}));
document.querySelectorAll('[data-thumb-density]').forEach((button) => button.addEventListener('click', () => {
  localStorage.setItem(thumbDensityKey, applyThumbDensity(button.dataset.thumbDensity));
}));
document.querySelectorAll('[data-info-density]').forEach((button) => button.addEventListener('click', () => {
  localStorage.setItem(infoDensityKey, applyInfoDensity(button.dataset.infoDensity));
  rerenderLoadedCards();
}));
for (const id of ['gallery-hide-unanalyzed', 'album-hide-unanalyzed']) {
  elements[id].addEventListener('click', () => guarded(() => setHideUnanalyzed(!state.gallery.hideUnanalyzed)));
}
for (const id of ['gallery-hide-restore', 'album-hide-restore']) {
  elements[id].addEventListener('click', () => guarded(() => setHideUnanalyzed(false)));
}
elements['gallery-hide-clear-selection'].addEventListener('click', () => { state.gallery.selected.clear(); renderGallery(); });
elements['sidebar-menu-toggle'].addEventListener('click', () => {
  const sidebar = document.querySelector('.sidebar');
  const open = !sidebar.classList.contains('nav-open');
  sidebar.classList.toggle('nav-open', open);
  elements['sidebar-menu-toggle'].setAttribute('aria-expanded', String(open));
});
elements['album-category-select'].addEventListener('change', () => {
  state.albums.category = elements['album-category-select'].value;
  guarded(() => loadAlbums(true));
});
elements['album-date'].addEventListener('change', () => {
  const value = elements['album-date'].value;
  if (value === 'unknown') {
    state.albums.date = { source: 'metadata', year: '', month: '', unknown: true };
  } else if (value) {
    const [year, month] = value.split('-');
    state.albums.date = { source: 'metadata', year, month, unknown: false };
  } else {
    state.albums.date = { source: 'metadata', year: '', month: '', unknown: false };
  }
  guarded(() => loadAlbums(true));
});
document.querySelector('[data-open-review]').addEventListener('click', () => switchView('review'));
for (const id of ['gallery-album', 'gallery-status', 'gallery-type', 'gallery-artwork-presence', 'gallery-manual-artwork', 'gallery-sort']) elements[id].addEventListener('change', () => loadGallery(true).catch((error) => showToast(error.message, true)));
elements['gallery-classification'].addEventListener('change', () => {
  state.gallery.classification = elements['gallery-classification'].value;
  renderGalleryScopeUI();
  guarded(() => loadGallery(true));
});
elements['gallery-model'].addEventListener('change', () => {
  updateModelStatusControl();
  renderEvidenceTagOptions();
  loadGallery(true).catch((error) => showToast(error.message, true));
});
elements['gallery-model-status'].addEventListener('change', () => loadGallery(true).catch((error) => showToast(error.message, true)));
elements['gallery-conflict'].addEventListener('change', () => guarded(() => loadGallery(true)));
elements['gallery-tag'].addEventListener('input', () => {
  clearTimeout(elements['gallery-tag'].timer);
  elements['gallery-tag'].timer = setTimeout(() => {
    const value = elements['gallery-tag'].value.trim();
    if (!value || state.evidenceTagValues.has(value)) loadGallery(true).catch((error) => showToast(error.message, true));
  }, 180);
});
elements['gallery-search'].addEventListener('input', () => {
  clearTimeout(elements['gallery-search'].timer);
  elements['gallery-search'].timer = setTimeout(() => guarded(() => loadGallery(true)), 280);
});
elements['gallery-page-size'].addEventListener('change', () => {
  const value = Number(elements['gallery-page-size'].value);
  if (!pageSizes.includes(value)) return;
  state.gallery.limit = value;
  localStorage.setItem(pageSizeKey, String(value));
  state.gallery.offset = 0;
  guarded(loadGallery);
});
elements['gallery-refresh'].addEventListener('click', () => guarded(() => Promise.all([loadOverview(), loadEvidenceFacets(), loadGallery()])));
elements['gallery-date'].addEventListener('change', () => {
  const value = elements['gallery-date'].value;
  if (value === 'unknown') {
    state.gallery.date = { source: 'metadata', year: '', month: '', unknown: true };
  } else if (value) {
    const [year, month = ''] = value.split('-');
    state.gallery.date = { source: state.gallery.date.source, year, month, unknown: false };
  } else {
    state.gallery.date = { source: 'metadata', year: '', month: '', unknown: false };
  }
  guarded(() => loadGallery(true));
});
elements['gallery-has-note'].addEventListener('click', () => {
  state.gallery.hasNote = !state.gallery.hasNote;
  elements['gallery-has-note'].setAttribute('aria-pressed', String(state.gallery.hasNote));
  guarded(() => loadGallery(true));
});
elements['detail-memory-save'].addEventListener('click', () => guarded(saveDetailMemory));
elements['detail-memory-clear'].addEventListener('click', () => guarded(clearDetailMemory));
elements['detail-memory-note'].addEventListener('input', () => {
  if (memoryNoteDirty()) elements['detail-memory-status'].textContent = '有未保存的修改（离开前会提示）';
});
elements['detail-similar'].addEventListener('click', () => guarded(loadSimilar));
elements['similar-close'].addEventListener('click', () => { elements['similar-panel'].hidden = true; });
elements['similar-select'].addEventListener('click', () => {
  const group = [...(state.similarSelected || [])];
  if (!group.length) return;
  // Replace the gallery selection with exactly this candidate group: an old
  // gallery selection must never leak into the group action or its undo.
  state.gallery.selected = new Set(group);
  state.gallery.similarGroup = new Set(group);
  elements['similar-panel'].hidden = true;
  switchView('gallery');
  renderGallery();
  showToast(`已用 ${group.length} 张相似候选替换图库选择（旧选择已清除）`);
});
elements['gallery-more-toggle'].addEventListener('click', toggleAdvancedPanel);
elements['gallery-select-toggle'].addEventListener('click', () => {
  state.gallery.selectMode = !state.gallery.selectMode;
  renderGallery();
});
elements['gallery-select-clear'].addEventListener('click', () => {
  state.gallery.selected.clear();
  renderGallery();
});
elements['detail-sidebar-toggle'].addEventListener('click', () => {
  const collapsed = elements['detail-sidebar'].classList.toggle('collapsed');
  elements['detail-layout'].classList.toggle('sidebar-collapsed', collapsed);
  elements['detail-sidebar-toggle'].setAttribute('aria-expanded', String(!collapsed));
});
elements['help-open'].addEventListener('click', () => toggleShortcutHelp());
elements['gallery-saved-view'].addEventListener('change', () => {
  updateSavedViewControls();
  const value = elements['gallery-saved-view'].value;
  if (value.startsWith('builtin:')) applyGalleryView(builtinViews[Number(value.split(':')[1])]?.controls);
  else if (value.startsWith('saved:')) applyGalleryView(state.savedViews[Number(value.split(':')[1])]?.controls);
});
elements['gallery-org-category'].addEventListener('change', () => renderGallerySelection());
elements['gallery-view-save'].addEventListener('click', () => guarded(saveCurrentView));
elements['gallery-view-delete'].addEventListener('click', () => guarded(deleteCurrentView));
elements['gallery-clear-filters'].addEventListener('click', clearAllGalleryFilters);
elements['gallery-select-all-filter'].addEventListener('click', () => guarded(selectAllFiltered));
elements['gallery-output-selected'].addEventListener('click', () => guarded(async () => {
  elements['output-mode'].value = 'manual'; state.output.mode = 'manual';
  switchView('output'); await loadOutputView();
}));
elements['gallery-org-categorize'].addEventListener('click', () => guarded(async () => {
  const category = elements['gallery-org-category'].value;
  if (!category) { showToast('请先选择大类', true); return; }
  await applyGalleryBatches([...state.gallery.selected],
    (batch) => saveOrganizationDecisions(batch, 'categorize_complete', category));
}));
elements['gallery-org-reopen'].addEventListener('click', () => guarded(async () => {
  await applyGalleryBatches([...state.gallery.selected], (batch) => saveOrganizationDecisions(batch, 'reopen'));
}));
elements['output-plan'].addEventListener('click', () => guarded(planOutput));
elements['output-execute'].addEventListener('click', () => guarded(executeOutput));
elements['output-mode'].addEventListener('change', () => { state.output.mode = elements['output-mode'].value; renderOutputSelection(); resetOutputPlan(); });
elements['output-category'].addEventListener('change', () => { state.output.category = elements['output-category'].value; resetOutputPlan(); });
elements['output-classification'].addEventListener('change', () => { state.output.classification = elements['output-classification'].value; resetOutputPlan(); });
elements['output-nsfw'].addEventListener('change', resetOutputPlan);
elements['output-scope'].addEventListener('change', () => { state.output.scope = elements['output-scope'].value; resetOutputPlan(); });
elements['output-target'].addEventListener('input', resetOutputPlan);
for (const id of ['output-exclude-gray-false-positives', 'output-include-wd-missed-nsfw', 'output-prefer-vlm-arbiter']) {
  elements[id].addEventListener('change', () => guarded(async () => {
    resetOutputPlan();
    if (elements['output-mode'].value === 'album' && elements['output-target'].value.trim()) await planOutput();
  }));
}
elements['archive-refresh'].addEventListener('click', () => guarded(refreshArchive));
elements['archive-items-search'].addEventListener('input', () => {
  clearTimeout(elements['archive-items-search'].timer);
  elements['archive-items-search'].timer = setTimeout(() => {
    state.archive.itemFilters.search = elements['archive-items-search'].value.trim();
    guarded(() => loadArchiveItems(true));
  }, 280);
});
elements['archive-items-tag'].addEventListener('input', () => {
  clearTimeout(elements['archive-items-tag'].timer);
  elements['archive-items-tag'].timer = setTimeout(() => {
    state.archive.itemFilters.tag = elements['archive-items-tag'].value.trim();
    guarded(() => loadArchiveItems(true));
  }, 220);
});
elements['archive-items-sensitivity'].addEventListener('change', () => {
  state.archive.itemFilters.sensitivity = elements['archive-items-sensitivity'].value;
  guarded(() => loadArchiveItems(true));
});
elements['archive-items-privacy'].addEventListener('change', () => {
  state.archive.itemFilters.manualPrivacy = elements['archive-items-privacy'].value;
  guarded(() => loadArchiveItems(true));
});
elements['archive-items-conflict'].addEventListener('change', () => {
  state.archive.itemFilters.conflict = elements['archive-items-conflict'].checked;
  guarded(() => loadArchiveItems(true));
});
elements['archive-items-clear'].addEventListener('click', () => guarded(async () => {
  state.archive.itemFilters = { search: '', tag: '', sensitivity: '', conflict: false, manualPrivacy: '' };
  elements['archive-items-search'].value = '';
  elements['archive-items-tag'].value = '';
  elements['archive-items-sensitivity'].value = '';
  elements['archive-items-privacy'].value = '';
  elements['archive-items-conflict'].checked = false;
  await loadArchiveItems(true);
}));
elements['archive-previous'].addEventListener('click', () => {
  state.archive.itemOffset = Math.max(0, state.archive.itemOffset - state.archive.itemLimit);
  guarded(() => loadArchiveItems());
});
elements['archive-next'].addEventListener('click', () => {
  state.archive.itemOffset += state.archive.itemLimit;
  guarded(() => loadArchiveItems());
});
elements['archive-dialog-cancel'].addEventListener('click', closeArchiveDialog);
elements['archive-dialog'].addEventListener('click', (event) => {
  if (event.target === elements['archive-dialog']) closeArchiveDialog();
});
elements['archive-dialog-category'].addEventListener('change', () => {
  const current = elements['archive-dialog-root'].value.trim();
  if (!current || current === state.archive.lastDialogRoot) {
    const defaultRoot = archiveDefaultRoot(elements['archive-dialog-category'].value);
    state.archive.lastDialogRoot = defaultRoot;
    elements['archive-dialog-root'].value = defaultRoot;
  }
});
elements['archive-dialog-form'].addEventListener('submit', (event) => guarded(() => submitArchiveDialog(event)));
elements['archive-exclude'].addEventListener('click', () => guarded(excludeArchiveSelection));
elements['archive-execute'].addEventListener('click', () => guarded(executeArchiveBatch));
elements['archive-delete'].addEventListener('click', () => guarded(deleteArchiveBatch));
elements['archive-restore-selected'].addEventListener('click', () => guarded(() => restoreArchiveSelection(false)));
elements['archive-restore-all'].addEventListener('click', () => guarded(() => restoreArchiveSelection(true)));
document.querySelectorAll('[data-org-status]').forEach((button) => button.addEventListener('click', () => {
  document.querySelectorAll('[data-org-status]').forEach((item) => item.classList.toggle('active', item === button));
  state.organize.status = button.dataset.orgStatus;
  guarded(() => loadOrganize(true));
}));
elements['organize-category'].addEventListener('change', () => { state.organize.category = elements['organize-category'].value; guarded(() => loadOrganize(true)); });
elements['organize-search'].addEventListener('input', () => {
  clearTimeout(elements['organize-search'].timer);
  elements['organize-search'].timer = setTimeout(() => { state.organize.search = elements['organize-search'].value.trim(); guarded(() => loadOrganize(true)); }, 280);
});
elements['organize-refresh'].addEventListener('click', () => guarded(refreshOrganizationViews));
elements['organize-select-page'].addEventListener('change', () => {
  for (const item of state.organize.items) {
    if (elements['organize-select-page'].checked) state.organize.selected.add(item.sha256);
    else state.organize.selected.delete(item.sha256);
  }
  renderOrganize();
});
elements['organize-categorize'].addEventListener('click', () => guarded(() => applyOrganizeAction('categorize_complete', elements['organize-category-select'].value)));
elements['organize-complete'].addEventListener('click', () => guarded(() => applyOrganizeAction('complete')));
elements['organize-defer'].addEventListener('click', () => guarded(() => applyOrganizeAction('defer')));
elements['organize-reopen'].addEventListener('click', () => guarded(() => applyOrganizeAction('reopen')));
elements['organize-previous'].addEventListener('click', () => { state.organize.offset = Math.max(0, state.organize.offset - state.organize.limit); guarded(loadOrganize); });
elements['organize-next'].addEventListener('click', () => { state.organize.offset += state.organize.limit; guarded(loadOrganize); });
elements['album-refresh'].addEventListener('click', () => guarded(() => loadAlbumRoute(false)));
elements['album-search'].addEventListener('input', () => {
  clearTimeout(elements['album-search'].timer);
  elements['album-search'].timer = setTimeout(() => { state.albums.search = elements['album-search'].value.trim(); guarded(() => loadAlbums(true)); }, 280);
});
elements['album-previous'].addEventListener('click', () => { state.albums.offset = Math.max(0, state.albums.offset - state.albums.limit); guarded(loadAlbums); });
elements['album-next'].addEventListener('click', () => { state.albums.offset += state.albums.limit; guarded(loadAlbums); });
elements['detail-organization-categorize'].addEventListener('click', () => guarded(async () => {
  if (!state.detail) return;
  const category = elements['detail-organization-category'].value;
  if (!category) { showToast('请先选择大类', true); return; }
  await saveOrganizationDecisions([state.detail.sha256], 'categorize_complete', category);
  await Promise.all([refreshDetailData(), loadGallery(), refreshOrganizationViews()]);
}));
elements['detail-organization-reopen'].addEventListener('click', () => guarded(async () => {
  if (!state.detail) return;
  await saveOrganizationDecisions([state.detail.sha256], 'reopen');
  await Promise.all([refreshDetailData(), loadGallery(), refreshOrganizationViews()]);
}));
function goToGalleryBatch(page) {
  const gallery = state.gallery;
  if (!Number.isFinite(page)) return;
  const offset = Math.min(lastValidOffset(gallery.total, gallery.limit), Math.max(0, Math.trunc(page) - 1) * gallery.limit);
  if (offset === gallery.offset) return;
  writeRoute(true);
  gallery.offset = offset;
  window.scrollTo({ top: 0, behavior: 'instant' });
  guarded(loadGallery);
}

const galleryPageNumber = elements['gallery-page-number'];
galleryPageNumber.addEventListener('change', () => goToGalleryBatch(galleryPageNumber.valueAsNumber));
galleryPageNumber.addEventListener('keydown', (event) => {
  if (event.key === 'Enter') goToGalleryBatch(galleryPageNumber.valueAsNumber);
});
elements['gallery-previous'].addEventListener('click', () => goToGalleryBatch(Number(galleryPageNumber.value) - 1));
elements['gallery-next'].addEventListener('click', () => goToGalleryBatch(Number(galleryPageNumber.value) + 1));
elements['gallery-grid'].addEventListener('pointerdown', beginPaintSelection);
elements['gallery-grid'].addEventListener('pointermove', movePaintSelection);
elements['gallery-grid'].addEventListener('pointerup', endPaintSelection);
elements['gallery-grid'].addEventListener('pointercancel', endPaintSelection);
window.addEventListener('blur', () => endPaintSelection());
elements['gallery-select-page'].addEventListener('change', () => {
  for (const item of state.gallery.items) {
    if (elements['gallery-select-page'].checked) state.gallery.selected.add(item.sha256);
    else state.gallery.selected.delete(item.sha256);
  }
  renderGallery();
});
elements['gallery-accept-artwork-model'].addEventListener('click', () => guarded(() => applySelectedArtworkAction('accept_model')));
elements['gallery-set-artwork'].addEventListener('click', () => guarded(() => applySelectedArtworkAction('artwork')));
elements['gallery-set-not-artwork'].addEventListener('click', () => guarded(() => applySelectedArtworkAction('not_artwork')));
elements['gallery-clear-artwork'].addEventListener('click', () => guarded(() => applySelectedArtworkAction('clear')));
elements['gallery-bulk-privacy'].addEventListener('click', (event) => {
  const action = event.target.closest('[data-privacy-action]')?.dataset.privacyAction;
  if (action) guarded(() => applySelectedPrivacyAction(action));
});
elements['detail-back'].addEventListener('click', returnFromDetail);
elements['detail-review'].addEventListener('click', () => { if (state.detail) guarded(() => openGalleryItemInReview(state.detail)); });
elements['detail-copy-path'].addEventListener('click', () => { if (state.detail) guarded(() => copyDetailValue(state.detail.paths[0] || '', '相对路径')); });
elements['detail-copy-sha'].addEventListener('click', () => { if (state.detail) guarded(() => copyDetailValue(state.detail.sha256, ' SHA-256')); });
elements['detail-artwork-check'].addEventListener('change', () => guarded(async () => {
  if (!state.detail) return;
  try {
    await saveArtworkDecisions([state.detail.sha256], elements['detail-artwork-check'].checked ? 'artwork' : 'not_artwork');
  } finally {
    await Promise.all([refreshDetailData(), loadGallery()]);
  }
}));
elements['detail-artwork-clear'].addEventListener('click', () => guarded(async () => {
  if (!state.detail) return;
  await saveArtworkDecisions([state.detail.sha256], 'clear');
  await Promise.all([refreshDetailData(), loadGallery()]);
}));
elements['detail-privacy-actions'].addEventListener('click', (event) => {
  toggleItemPrivacy(event, state.detail);
});
elements['detail-classify'].addEventListener('click', () => guarded(() => startDetailTask('classify-one')));
elements['detail-ram'].addEventListener('click', () => guarded(() => startDetailTask('ram-tagger-one')));
elements['detail-wd'].addEventListener('click', () => guarded(() => startDetailTask('wd-tagger-one')));
elements['detail-joycaption'].addEventListener('click', () => guarded(() => startDetailTask('joycaption-one')));
elements['detail-ocr'].addEventListener('click', () => guarded(() => startDetailTask('text-pipeline-one')));
elements['detail-nudenet'].addEventListener('click', () => guarded(() => startDetailTask('nudenet-one')));
elements['detail-marqo'].addEventListener('click', () => guarded(() => startDetailTask('marqo-one')));
elements['detail-refresh'].addEventListener('click', () => guarded(refreshDetailData));
elements['detail-view-task'].addEventListener('click', () => switchView('tasks'));
elements['detail-cancel-task'].addEventListener('click', () => guarded(cancelCurrentTask));
elements['detail-retry-image'].addEventListener('click', () => { if (state.detail) guarded(() => loadDetailImage(state.detail.sha256, true)); });
elements['detail-fit'].addEventListener('click', () => applyDetailZoom('fit'));
elements['detail-actual'].addEventListener('click', () => applyDetailZoom(1));
elements['detail-zoom-out'].addEventListener('click', () => applyDetailZoom(state.detailZoom === 'fit' ? .75 : Number(state.detailZoom) / 1.25));
elements['detail-zoom-in'].addEventListener('click', () => applyDetailZoom(state.detailZoom === 'fit' ? 1.25 : Number(state.detailZoom) * 1.25));
elements['detail-viewer'].addEventListener('wheel', (event) => {
  if (!event.ctrlKey) return; event.preventDefault();
  const current = state.detailZoom === 'fit' ? 1 : Number(state.detailZoom);
  applyDetailZoom(event.deltaY < 0 ? current * 1.15 : current / 1.15);
}, { passive: false });
elements['detail-viewer'].addEventListener('pointerdown', (event) => {
  if (state.detailZoom === 'fit' || event.button !== 0) return;
  const viewer = elements['detail-viewer']; state.detailDrag = {
    x: event.clientX, y: event.clientY, left: viewer.scrollLeft, top: viewer.scrollTop, pointerId: event.pointerId
  };
  viewer.classList.add('dragging'); viewer.setPointerCapture(event.pointerId);
});
elements['detail-viewer'].addEventListener('pointermove', (event) => {
  const drag = state.detailDrag; if (!drag || drag.pointerId !== event.pointerId) return;
  const viewer = elements['detail-viewer']; viewer.scrollLeft = drag.left - (event.clientX - drag.x); viewer.scrollTop = drag.top - (event.clientY - drag.y);
});
function stopDetailDrag(event) {
  if (!state.detailDrag || state.detailDrag.pointerId !== event.pointerId) return;
  elements['detail-viewer'].classList.remove('dragging'); state.detailDrag = null;
}
elements['detail-viewer'].addEventListener('pointerup', stopDetailDrag);
elements['detail-viewer'].addEventListener('pointercancel', stopDetailDrag);
elements.approve.addEventListener('click', () => guarded(() => decide('approved'))); elements.defer.addEventListener('click', () => guarded(() => decide('deferred')));
elements['edit-standard'].addEventListener('click', () => { populateForm(effectiveStandard(currentItem())); elements['standard-form'].hidden = false; elements['standard-form'].scrollIntoView({ behavior: 'smooth', block: 'start' }); });
elements['cancel-edit'].addEventListener('click', () => { elements['standard-form'].hidden = true; }); elements['reset-model'].addEventListener('click', () => populateForm(currentItem().model));
elements['standard-form'].addEventListener('submit', (event) => { event.preventDefault(); guarded(() => decide('corrected', collectStandard())); });
elements.reopen.addEventListener('click', () => guarded(async () => { const item = currentItem(); await api(`/api/items/${item.sha256}/decision`, { method: 'DELETE' }); showToast('已撤销人工决定'); await Promise.all([loadItems(state.selected), loadOverview(), loadGallery()]); }));
elements.queue.addEventListener('change', () => { state.queue = elements.queue.value; state.offset = 0; guarded(loadItems); });
document.querySelectorAll('.stat').forEach((button) => button.addEventListener('click', () => { document.querySelectorAll('.stat').forEach((item) => item.classList.toggle('active', item === button)); elements.queue.value = button.dataset.queue; elements.queue.dispatchEvent(new Event('change')); }));
elements.search.addEventListener('input', () => { clearTimeout(elements.search.timer); elements.search.timer = setTimeout(() => { state.search = elements.search.value.trim(); state.offset = 0; guarded(loadItems); }, 280); });
elements['previous-page'].addEventListener('click', () => { state.offset = Math.max(0, state.offset - state.limit); guarded(loadItems); }); elements['next-page'].addEventListener('click', () => { state.offset += state.limit; guarded(loadItems); });
elements['retry-image'].addEventListener('click', () => loadCurrentImage(true));
elements['wd-current'].addEventListener('click', () => guarded(() => { const item = currentItem(); return startTask('wd-tagger-one', { sha256: item.sha256, modelKey: activeWdModelKey(), force: Boolean(item.specialized) }, true); }));
elements['task-name'].addEventListener('change', () => {
  const name = elements['task-name'].value;
  if (name === 'joycaption') elements['task-limit'].value = String(Math.min(50, Number(elements['task-limit'].value) || 5));
  if (['text-scan', 'text-scan-random'].includes(name)) elements['task-gpu-limit'].value = '8192';
  if (['photo-safety', 'nudenet-scan', 'marqo-nsfw', 'freepik-nsfw'].includes(name)) elements['task-gpu-limit'].value = '4096';
  if (name === 'blue-eye-nsfw') {
    elements['task-gpu-limit'].value = '12288';
    elements['task-blue-eye-media'].value = 'images';
  }
  if (name === 'clipstral-index') {
    elements['task-classification'].value = 'all';
    elements['task-media-mode'].value = 'videos';
  }
  if (name === 'vlm-safety-arbiter') {
    elements['task-classification'].value = 'all';
    elements['task-limit'].value = '50';
  }
  updateTaskForm();
  guarded(loadPreflight);
});
for (const id of ['task-model', 'task-album', 'task-scope', 'task-classification', 'task-limit', 'task-media-mode', 'task-blue-eye-media', 'task-dispute-mode', 'task-depth', 'task-extension', 'task-ocr-max-side', 'task-gpu-limit', 'task-preview-limit', 'task-performance']) elements[id].addEventListener('input', updateTaskForm);
elements['task-model'].addEventListener('change', () => guarded(loadPreflight));
elements['task-form'].addEventListener('submit', (event) => {
  event.preventDefault();
  guarded(async () => {
    await loadPreflight();
    if (state.preflight?.blocking) { showToast('预检未通过：请先处理缺失的模型或运行环境', true); return; }
    await startTask(elements['task-name'].value, taskParameters(elements['task-name'].value));
  });
});
elements['task-cancel'].addEventListener('click', () => guarded(cancelCurrentTask));
elements['queue-refresh'].addEventListener('click', () => guarded(loadQueueOverview));
elements['failures-refresh'].addEventListener('click', () => guarded(loadFailures));
elements['job-history-refresh'].addEventListener('click', () => guarded(loadJobHistory));
elements['retry-preview'].addEventListener('click', () => guarded(previewRetry));
elements['retry-start'].addEventListener('click', () => guarded(startRetry));
elements.shutdown.addEventListener('click', () => guarded(async () => { await api('/api/shutdown', { method: 'POST' }); document.body.innerHTML = '<main class="empty-state"><div class="empty-mark">✓</div><h2>本地图库服务已关闭</h2><p>需要时重新运行 make review。</p></main>'; }));
elements['toast-undo'].addEventListener('click', () => guarded(undoLastAction));
elements['shortcut-close'].addEventListener('click', () => toggleShortcutHelp(false));
elements['shortcut-help'].addEventListener('click', (event) => { if (event.target === elements['shortcut-help']) toggleShortcutHelp(false); });
elements['review-auto-advance'].addEventListener('change', () => localStorage.setItem(
  autoAdvanceKey, elements['review-auto-advance'].checked ? '1' : '0'
));
const imageStage = document.querySelector('.image-stage');
if (imageStage) imageStage.addEventListener('click', () => { if (imageStage.classList.contains('expanded')) closeExpandedPreview(); });
document.addEventListener('click', (event) => {
  if (!cardMenu.hidden && !event.target.closest('.card-menu, .card-menu-button')) closeCardMenu();
  for (const details of document.querySelectorAll('details.bulk-more[open], details.service-menu[open]')) {
    if (!event.target.closest('details')) details.open = false;
  }
});
document.addEventListener('keydown', (event) => {
  if (event.isComposing || event.keyCode === 229) return;
  const editing = event.target.closest('input, select, textarea, [contenteditable]:not([contenteditable="false"])');
  if (!state.lightbox.open && !editing && (event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault();
    if (state.commandPalette.open) closeCommandPalette();
    else openCommandPalette();
    return;
  }
  if (state.commandPalette.open) {
    if (event.key === 'Escape') { event.preventDefault(); closeCommandPalette(); return; }
    if (event.key === 'ArrowDown') { event.preventDefault(); moveCommandSelection(1); return; }
    if (event.key === 'ArrowUp') { event.preventDefault(); moveCommandSelection(-1); return; }
    if (event.key === 'Enter') { event.preventDefault(); executeActiveCommand(); return; }
    return;
  }
  if (state.lightbox.open) {
    if (event.key === 'Tab') { trapLightboxFocus(event); return; }
    if (event.key === 'Escape') {
      event.preventDefault();
      closeLightbox();
      return;
    }
    if (editing || event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.key.toLowerCase() === 'u') {
      event.preventDefault();
      if (!event.repeat) guarded(undoLastAction);
      return;
    }
    if (event.key.toLowerCase() === 'n') { event.preventDefault(); toggleLightboxNoteBar(); return; }
    if (event.key === 'ArrowRight' || event.key.toLowerCase() === 'j') { event.preventDefault(); navigateLightbox(1); return; }
    if (event.key === 'ArrowLeft' || event.key.toLowerCase() === 'k') { event.preventDefault(); navigateLightbox(-1); return; }
    if (event.key === '+' || event.key === '=') { event.preventDefault(); applyLightboxZoom((state.lightbox.fit ? 1 : state.lightbox.zoom) * 1.25); return; }
    if (event.key === '-') { event.preventDefault(); applyLightboxZoom((state.lightbox.fit ? 1 : state.lightbox.zoom) / 1.25); return; }
    if (event.key === '0') { event.preventDefault(); applyLightboxZoom('fit'); return; }
    if (!event.repeat && event.key.toLowerCase() === 'p') { event.preventDefault(); applyPrivacyBlur(!state.privacyBlur); return; }
    if (/^[1-8]$/.test(event.key)) {
      const cats = (state.config?.organization?.categories || []).slice(0, 8);
      const picked = cats[Number(event.key) - 1];
      if (picked && !event.repeat) { event.preventDefault(); guarded(() => quickCategorizeInLightbox(picked.key)); }
      return;
    }
    return;
  }
  if (event.key === 'Escape') {
    if (!cardMenu.hidden) { closeCardMenu({ focus: true }); return; }
    const openMenu = document.querySelector('details.bulk-more[open], details.service-menu[open]');
    if (openMenu) { openMenu.open = false; openMenu.querySelector('summary')?.focus(); return; }
  }
  if (editing || event.ctrlKey || event.metaKey || event.altKey) return;
  if (!event.repeat && event.key.toLowerCase() === 'p') { event.preventDefault(); applyPrivacyBlur(!state.privacyBlur); return; }
  if (event.key === '?') { toggleShortcutHelp(); return; }
  if (event.key === 'Escape') {
    if (!elements['archive-dialog'].hidden) { closeArchiveDialog(); return; }
    toggleShortcutHelp(false); closeExpandedPreview(); return;
  }
  if (event.key.toLowerCase() === 'u') { if (!event.repeat) guarded(undoLastAction); return; }
  if (state.view !== 'review' || state.reviewMode !== 'single') return;
  if (event.key.toLowerCase() === 'a' && !elements['review-fast-confirm'].disabled) {
    event.preventDefault(); elements['review-fast-confirm'].click(); return;
  }
  if (/^[1-8]$/.test(event.key)) {
    const cats = (state.config?.organization?.categories || []).slice(0, 8);
    const picked = cats[Number(event.key) - 1];
    if (picked) { event.preventDefault(); guarded(() => fastConfirmCurrentReview(picked.key)); }
    return;
  }
  if (event.key.toLowerCase() === 'e') { elements['review-expert-drawer'].open = true; elements['edit-standard'].click(); }
  if (event.key.toLowerCase() === 'd' && !elements.defer.hidden) elements.defer.click();
  if (event.key === ' ') { event.preventDefault(); toggleExpandedPreview(); return; }
  if ((event.key === 'ArrowDown' || event.key.toLowerCase() === 'j') && state.selected < state.items.length - 1) {
    event.preventDefault(); state.selected++; renderReview();
  }
  if ((event.key === 'ArrowUp' || event.key.toLowerCase() === 'k') && state.selected > 0) {
    event.preventDefault(); state.selected--; renderReview();
  }
});

window.addEventListener('popstate', (event) => guarded(async () => {
  if (!routeReady) return;
  routeWritePending = false;
  const targetURL = window.location.href;
  const query = new URLSearchParams(window.location.search);
  const detail = query.get('detail');
  const destination = event.state?.app === appHistoryKey ? event.state : null;
  if (state.view === 'detail' && (detail !== state.detail?.sha256 || routeSpace(query) !== state.space) && !guardUnsavedMemory()) {
    const sha = state.detail.sha256;
    const url = new URL(targetURL);
    url.searchParams.set('detail', sha);
    url.searchParams.set('space', state.space);
    history.pushState({ app: appHistoryKey, view: 'detail', sha256: sha, returnToEntry: true }, '', url);
    return;
  }
  closeLightbox();
  clearTemporaryReveal();
  for (const id of ['gallery-search', 'album-search']) clearTimeout(elements[id].timer);
  galleryAbortController?.abort();
  const changedSpace = applySpace(routeSpace(query));
  if (changedSpace && state.view === 'detail') showView(destination?.origin?.view || 'gallery');
  if (detail && /^[0-9a-f]{64}$/.test(detail)) {
    if (await loadRoutedDetail(detail, targetURL)) {
      if (changedSpace) await loadSpaceSidebar('detail');
      return;
    }
  }
  const view = restoreRoute(query, destination?.view === 'detail' ? destination.origin : destination);
  if (detail) writeRoute(true);
  const sidebar = changedSpace ? loadSpaceSidebar(view) : null;
  if (view === 'organize' && destination?.organize) {
    await Promise.all([restoreOrganizeSnapshot(destination.organize), sidebar]);
    return;
  }
  if (view === 'gallery') {
    state.gallery.items = [];
    state.gallery.total = 0;
  }
  await Promise.all([loadNavigationView(view, false), sidebar]);
  if (window.location.href === targetURL) restoreBrowsePosition(destination);
}));

async function loadRoutedDetail(sha, url) {
  try {
    const item = await api(`/api/items/${sha}`);
    if (window.location.href === url) await openDetail(item, { pushHistory: false, fresh: true });
    return true;
  } catch (error) {
    if (error.status !== 404) throw error;
    if (window.location.href !== url) return true;
    showToast('当前空间中找不到这张图片');
    return false;
  }
}

window.addEventListener('beforeunload', (event) => {
  if (!memoryNoteDirty()) return;
  event.preventDefault();
  event.returnValue = '';
});


function isSensitiveItem(item) {
  if (!item || typeof item !== 'object') return false;
  const nonNormal = (val) => Boolean(val && val !== 'normal' && val !== 'unknown' && val !== 'none');
  const manual = item.manualPrivacy?.tag ?? item.manualPrivacy;
  if (manual === 'normal') return false;
  if (manual === 'private_self' || manual === 'nsfw') return true;
  if (item.isSensitive === true) return true;
  const summaryText = String(item.summary || item.model?.summary || item.standard?.summary || '');
  if (/(sexually explicit|adult content|suggestive pose|explicit scene|nudity|\bnude\b|\bnsfw\b|hentai|露骨|成人内容)/i.test(summaryText)) return true;
  if (nonNormal(item.sensitivity)) return true;
  if (item.projection) {
    if (nonNormal(item.projection.projectedSensitivity)) return true;
    if (nonNormal(item.projection.sensitivity)) return true;
    if (Array.isArray(item.projection.conflicts) && item.projection.conflicts.length > 0) return true;
    if (Array.isArray(item.projection.sources?.ocrPrivacy) && item.projection.sources.ocrPrivacy.length > 0) return true;
  }
  if (item.fusion) {
    if (nonNormal(item.fusion.sensitivity)) return true;
    if (item.fusion.conflict === true) return true;
  }
  const eff = item.standard || item.model;
  if (eff) {
    if (nonNormal(eff.sensitivity)) return true;
    if (Array.isArray(eff.privacySignals) && eff.privacySignals.some((sig) => nonNormal(sig))) return true;
  }
  const wdRating = item.specialized?.rating || item.analyses?.wd_tagger?.result?.rating || '';
  if (['explicit', 'questionable', 'sensitive'].includes(wdRating)) return true;
  const marqoRes = item.analyses?.nsfw_image_classifier?.result;
  if (marqoRes && (marqoRes.label === 'nsfw' || Number(marqoRes.nsfwScore ?? marqoRes.nsfw_score ?? 0) >= 0.5)) return true;
  const freepikRes = item.analyses?.nsfw_secondary_classifier?.result;
  if (freepikRes && ['medium', 'high'].includes(String(freepikRes.label || '').toLowerCase())) return true;
  const blueEye = item.analyses?.nsfw_blue_eye_classifier;
  if (blueEye && ['suggestive', 'explicit'].includes(String(blueEye.result?.label || blueEye.rating || '').toLowerCase())) return true;
  const vlm = item.analyses?.vlm_safety_arbiter;
  if (vlm?.status === 'succeeded' && ['suggestive', 'explicit'].includes(vlm.result?.verdict || vlm.rating)) return true;
  const analysisLists = [
    ...(Array.isArray(item.specializedAnalyses) ? item.specializedAnalyses : []),
    ...(Array.isArray(item.analyses) ? item.analyses : [])
  ];
  if (analysisLists.length) {
    for (const entry of analysisLists) {
      if (!entry || entry.status !== 'succeeded') continue;
      if (entry.analysisKind === 'wd_tagger' && ['explicit', 'questionable', 'sensitive'].includes(entry.result?.rating)) return true;
      if (entry.analysisKind === 'nsfw_image_classifier' && (entry.result?.label === 'nsfw' || Number(entry.result?.nsfwScore ?? entry.result?.nsfw_score ?? 0) >= 0.5)) return true;
      if (entry.analysisKind === 'nsfw_secondary_classifier' && ['medium', 'high'].includes(String(entry.result?.label || entry.rating || '').toLowerCase())) return true;
      if (entry.analysisKind === 'nsfw_blue_eye_classifier' && ['suggestive', 'explicit'].includes(String(entry.result?.label || entry.rating || '').toLowerCase())) return true;
      if (entry.analysisKind === 'vlm_safety_arbiter' && ['suggestive', 'explicit'].includes(entry.result?.verdict || entry.rating)) return true;
      if (entry.analysisKind === 'explicit_region_detector' && (entry.result?.detections?.length || 0) > 0) return true;
      if (entry.analysisKind === 'text_safety_ocr' && Array.isArray(entry.tags) && entry.tags.some((tag) =>
        String(tag).startsWith('ocr:adult:') || (!item.projection && String(tag).startsWith('ocr:privacy:')))) return true;
    }
  }
  return false;
}

function hasTextPrivacy(item) {
  const sources = item.projection?.sources;
  const signals = [item.model?.privacySignals, item.standard?.privacySignals, sources?.ocrPrivacy, sources?.ocrPrivacyClues];
  return signals.some((values) => Array.isArray(values) && values.some((value) =>
    value && !['normal', 'none', 'unknown', 'face'].includes(value)));
}

function hasScreenPrivacy(item) {
  return Boolean(item && (isSensitiveItem(item) || hasTextPrivacy(item)));
}

function protectedOnScreen(item) {
  return state.privacyBlur && hasScreenPrivacy(item) && !state.revealedShas.has(item.sha256);
}

function privacyPlaceholder(item) {
  return hasTextPrivacy(item) ? '文字隐私线索' : '隐私遮挡';
}

const cardPrivacyItems = new WeakMap();
const queuePrivacyItems = new WeakMap();

function syncCardPrivacyLabel(card, item) {
  const label = (item.paths && item.paths[0]) || item.relativePath || item.sha256;
  const masked = protectedOnScreen(item);
  card.setAttribute('aria-label', masked ? privacyPlaceholder(item) : '查看 ' + label + ' 的大图与详情');
  card.title = masked ? '' : label;
  const name = card.querySelector('.gallery-list-name');
  if (name) name.title = masked ? '' : label;
}

function clearTemporaryReveal({ sync = true } = {}) {
  if (!state.revealedShas.size) return;
  state.revealedShas.clear();
  document.querySelectorAll('.is-revealed').forEach((node) => node.classList.remove('is-revealed'));
  if (sync) syncActiveViewPrivacyClasses();
}

function applyTheme(value) {
  const next = themeChoices.includes(value) ? value : 'graphite';
  state.theme = next;
  document.body.dataset.theme = next;
  localStorage.setItem(themeKey, next);
  document.querySelectorAll('[data-theme-choice]').forEach((button) => {
    const active = button.dataset.themeChoice === next;
    button.classList.toggle('active', active);
    button.setAttribute('aria-pressed', active ? 'true' : 'false');
  });
}

function syncActiveViewPrivacyClasses() {
  for (const card of document.querySelectorAll('.gallery-card.is-sensitive')) {
    const item = cardPrivacyItems.get(card);
    if (item) syncCardPrivacyLabel(card, item);
  }
  for (const name of document.querySelectorAll('.queue-item.is-sensitive .queue-item-name')) {
    const item = queuePrivacyItems.get(name);
    if (!item) continue;
    const path = protectedOnScreen(item) ? '' : item.paths?.[0] || '';
    name.title = path;
    name.textContent = path ? path.split('/').at(-1) : privacyPlaceholder(item);
  }
  if (state.detail) syncDetailPrivacy();
  const rev = currentItem();
  if (rev) {
    const sens = hasScreenPrivacy(rev);
    elements['review-image-stage'].classList.toggle('is-sensitive', sens);
    elements['review-image-stage'].classList.toggle('is-revealed', sens && !protectedOnScreen(rev));
    elements['review-panel'].classList.toggle('privacy-concealed', protectedOnScreen(rev));
  }
  if (state.lightbox.open) {
    if (updateLightboxPrivacyShield()) {
      renderLightboxFilmstrip();
      guarded(loadLightboxMedia);
    }
  }
}

function applyPrivacyBlur(enabled, { silent = false } = {}) {
  state.privacyBlur = Boolean(enabled);
  clearTemporaryReveal({ sync: false });
  document.body.classList.toggle('privacy-blur-on', state.privacyBlur);
  localStorage.setItem(privacyBlurKey, state.privacyBlur ? '1' : '0');
  elements['privacy-blur-toggle'].setAttribute('aria-pressed', String(state.privacyBlur));
  elements['privacy-blur-badge'].textContent = state.privacyBlur ? '开' : '关';
  syncActiveViewPrivacyClasses();
  if (!silent) {
    if (state.privacyBlur) {
      const activeView = document.querySelector('.view:not([hidden])');
      const maskedCount = activeView ? activeView.querySelectorAll('.is-sensitive:not(.is-revealed)').length : 0;
      showToast(maskedCount > 0
        ? `已开启隐私遮挡：当前视图已遮挡 ${maskedCount} 项敏感/隐私内容`
        : '已开启隐私遮挡（当前页暂无敏感/隐私项，遇到时将自动模糊）');
    } else {
      showToast('已关闭隐私遮挡');
    }
  }
}

function revealSensitiveItem(sha256) {
  if (!sha256 || state.revealedShas.has(sha256)) return;
  clearTemporaryReveal({ sync: false });
  state.revealedShas.add(sha256);
  document.querySelectorAll(`[data-sha="${sha256}"]`).forEach((node) => node.classList.add('is-revealed'));
  syncActiveViewPrivacyClasses();
}

function releaseLightboxObjectUrl() {
  if (!state.lightbox.objectUrl) return;
  URL.revokeObjectURL(state.lightbox.objectUrl);
  state.lightbox.objectUrl = '';
}

function applyLightboxTransform() {
  const img = elements['lightbox-image'];
  const canvas = elements['lightbox-canvas'];
  if (state.lightbox.fit) {
    img.style.transform = 'translate3d(0px, 0px, 0px) scale(1)';
    canvas.classList.remove('zoomed');
    elements['lightbox-zoom-label'].textContent = '适应';
  } else {
    img.style.transform = `translate3d(${state.lightbox.panX}px, ${state.lightbox.panY}px, 0px) scale(${state.lightbox.zoom})`;
    canvas.classList.toggle('zoomed', state.lightbox.zoom > 1.01);
    elements['lightbox-zoom-label'].textContent = `${Math.round(state.lightbox.zoom * 100)}%`;
  }
}

function applyLightboxZoom(value) {
  if (value === 'fit' || Number(value) <= 1.01) {
    state.lightbox.fit = true;
    state.lightbox.zoom = 1;
    state.lightbox.panX = 0;
    state.lightbox.panY = 0;
  } else {
    state.lightbox.fit = false;
    state.lightbox.zoom = Math.min(5, Math.max(0.5, Number(value) || 1));
  }
  applyLightboxTransform();
}

function currentLightboxItem() {
  return state.lightbox.items[state.lightbox.index] || null;
}

function updateLightboxPrivacyShield() {
  const item = currentLightboxItem();
  if (!item) return false;
  const canvas = elements['lightbox-canvas'];
  const masked = protectedOnScreen(item);
  const changed = masked !== canvas.classList.contains('blurred');
  canvas.classList.toggle('blurred', masked);
  const shield = elements['lightbox-shield'];
  if (!shield.hidden && !masked && shield.contains(document.activeElement)) elements['lightbox-close'].focus();
  shield.hidden = !masked;
  shield.querySelector('p').textContent = privacyPlaceholder(item);
  const label = item.paths?.[0] || item.relativePath || item.sha256;
  const title = elements['lightbox-title'];
  title.textContent = masked ? privacyPlaceholder(item) : label;
  title.title = masked ? '' : label;
  elements['lightbox-summary'].textContent = masked ? '' : cardSummaryText(item) || cardDateText(item) || '';
  elements['lightbox-badges'].hidden = masked;
  const noteButton = elements['lightbox-note-btn'];
  if (masked && (noteButton === document.activeElement || elements['lightbox-note-bar'].contains(document.activeElement))) {
    elements['lightbox-close'].focus();
  }
  noteButton.hidden = masked;
  if (masked) {
    toggleLightboxNoteBar(false);
    elements['lightbox-note-input'].value = '';
  }
  return changed;
}

function renderLightboxCurrent() {
  const item = currentLightboxItem();
  if (!item) { closeLightbox(); return; }
  const total = state.lightbox.items.length;
  const prev = elements['lightbox-prev'];
  const next = elements['lightbox-next'];
  prev.disabled = state.lightbox.index <= 0;
  next.disabled = state.lightbox.index >= total - 1;
  if (document.activeElement === prev && prev.disabled) next.focus();
  if (document.activeElement === next && next.disabled) prev.focus();
  elements['lightbox-counter'].textContent = (state.lightbox.index + 1) + ' / ' + total;
  applyLightboxZoom('fit');
  renderLightboxBadges(item);
  renderLightboxQuickActions(item);
  updateLightboxPrivacyShield();
  renderLightboxFilmstrip();
  return loadLightboxMedia();
}

function clearLightboxMedia() {
  state.lightbox.loadSeq++;
  releaseLightboxObjectUrl();
  const img = elements['lightbox-image'];
  img.hidden = true;
  img.removeAttribute('src');
  const video = elements['lightbox-video'];
  video.hidden = true;
  video.pause();
  video.removeAttribute('src');
  video.removeAttribute('poster');
  video.load();
  elements['lightbox-loading'].hidden = true;
}

async function loadLightboxMedia() {
  clearLightboxMedia();
  const item = currentLightboxItem();
  if (!item || protectedOnScreen(item)) return;
  const img = elements['lightbox-image'];
  const lbVid = elements['lightbox-video'];
  const loading = elements['lightbox-loading'];
  img.src = thumbUrl(item.sha256);
  img.hidden = false;
  const seq = ++state.lightbox.loadSeq;
  if (isVideoItem(item)) {
    img.hidden = true;
    if (lbVid) {
      lbVid.poster = thumbUrl(item.sha256);
      lbVid.src = `/original/${item.sha256}?token=${encodeURIComponent(state.token)}`;
      lbVid.hidden = false;
    }
    loading.hidden = true;
    return;
  }
  loading.hidden = false;
  try {
    const response = await fetch(`/original/${item.sha256}`, { headers: { 'X-Review-Token': state.token }, cache: 'no-store' });
    if (!response.ok || seq !== state.lightbox.loadSeq || !state.lightbox.open) return;
    const blob = await response.blob();
    if (seq !== state.lightbox.loadSeq || !state.lightbox.open) return;
    const url = URL.createObjectURL(blob);
    state.lightbox.objectUrl = url;
    img.src = url;
  } catch {
    // Keep thumbnail visible if original decode fails.
  } finally {
    if (seq === state.lightbox.loadSeq) loading.hidden = true;
  }
}

function openLightbox(item, list = [], trigger = document.activeElement) {
  if (!item || state.lightbox.open) return;
  closeContextMenu();
  closeCardMenu();
  clearTemporaryReveal();
  const base = Array.isArray(list) && list.length ? [...list] : [item];
  const foundIdx = base.findIndex((entry) => entry.sha256 === item.sha256);
  if (foundIdx >= 0) base[foundIdx] = item;
  else base.unshift(item);
  Object.assign(state.lightbox, { items: base, index: Math.max(0, foundIdx), open: true, trigger, originSha: item.sha256 });
  elements.lightbox.hidden = false;
  document.querySelector('.app-shell').inert = true;
  document.body.style.overflow = 'hidden';
  elements['lightbox-close'].focus();
  guarded(renderLightboxCurrent);
}

function closeLightbox() {
  if (!state.lightbox.open) return;
  state.lightbox.open = false;
  state.lightbox.drag = null;
  elements['lightbox-canvas'].classList.remove('dragging');
  clearLightboxMedia();
  toggleLightboxNoteBar(false);
  elements['lightbox-note-input'].value = '';
  elements['lightbox-title'].textContent = elements['lightbox-title'].title = '';
  elements['lightbox-summary'].textContent = '';
  elements['lightbox-filmstrip'].replaceChildren();
  elements.lightbox.hidden = true;
  document.body.style.overflow = '';
  document.querySelector('.app-shell').inert = false;
  clearTemporaryReveal();
  const { trigger, originSha } = state.lightbox;
  const activeView = document.querySelector('.view:not([hidden])');
  const fallback = activeView?.querySelector('.gallery-card[data-sha="' + CSS.escape(originSha) + '"]');
  (trigger?.isConnected && !trigger.closest('[hidden]') ? trigger : fallback)?.focus({ preventScroll: true });
  state.lightbox.trigger = null;
  state.lightbox.items = [];
}

function selectLightboxIndex(index) {
  if (!state.lightbox.open || index < 0 || index >= state.lightbox.items.length || index === state.lightbox.index) return;
  clearTemporaryReveal({ sync: false });
  toggleLightboxNoteBar(false);
  state.lightbox.index = index;
  guarded(renderLightboxCurrent);
  syncActiveViewPrivacyClasses();
}

function navigateLightbox(delta) {
  selectLightboxIndex(state.lightbox.index + delta);
}

function trapLightboxFocus(event) {
  const controls = [...elements.lightbox.querySelectorAll('button:not(:disabled), input:not(:disabled), video[controls]')]
    .filter((node) => node.getClientRects().length > 0 && getComputedStyle(node).visibility !== 'hidden');
  const active = document.activeElement;
  const index = controls.indexOf(active);
  if (index < 0 || (event.shiftKey ? index === 0 : index === controls.length - 1)) {
    event.preventDefault();
    controls[event.shiftKey ? controls.length - 1 : 0]?.focus();
  }
}

function filterCommands(commands, query) {
  const q = String(query || '').trim().toLowerCase();
  if (!q) return commands;
  const tokens = q.split(/\s+/).filter(Boolean);
  return commands.filter((cmd) => {
    const hay = `${cmd.title || ''} ${cmd.subtitle || ''} ${cmd.group || ''} ${cmd.keywords || ''}`.toLowerCase();
    return tokens.every((token) => hay.includes(token));
  });
}

function buildCommandItems() {
  const list = [
    { title: '切换隐私遮挡模式', subtitle: state.privacyBlur ? '当前已开启 (快捷键 P)' : '当前已关闭，开启后自动模糊敏感缩略图 (快捷键 P)', group: '隐私', keywords: 'privacy blur safe nsfw 遮挡 模糊', run: () => applyPrivacyBlur(!state.privacyBlur) },
    { title: '外观主题：石墨暗黑', subtitle: '经典低对比石墨深色主题', group: '主题', keywords: 'theme graphite dark 暗黑 石墨', run: () => applyTheme('graphite') },
    { title: '外观主题：午夜深蓝', subtitle: '深邃午夜蓝玻璃质感主题', group: '主题', keywords: 'theme midnight blue 午夜 深蓝', run: () => applyTheme('midnight') },
    { title: '外观主题：暖纸浅色', subtitle: '明亮清爽的浅色相册主题', group: '主题', keywords: 'theme paper light 浅色 亮色 白色', run: () => applyTheme('paper') },
    { title: '前往：图库', subtitle: '浏览、筛选与批量整理图片', group: '视图', keywords: 'gallery 图库 浏览', run: () => { switchView('gallery'); guarded(() => loadGallery()); } },
    { title: '前往：分类相册', subtitle: '按大类查看全库照片与作品', group: '视图', keywords: 'albums 分类 相册', run: () => { switchView('albums'); guarded(() => loadNavigationView('albums')); } },
    { title: '前往：人物', subtitle: '查看重要人物和其他人物', group: '视图', keywords: '人物 相册', run: () => { switchView('people'); guarded(loadPeople); } },
    { title: '前往：概览与去重', subtitle: '查看年份时间线、图库统计与相似图并排对比', group: '视图', keywords: 'insights stats duplicates timeline 概览 统计 去重 相似 时间线', run: () => { switchView('insights'); guarded(() => Promise.all([loadInsights(), loadDuplicates()])); } },
    { title: '前往：人工复核', subtitle: '使用键盘快捷处理待复核队列', group: '视图', keywords: 'review 复核 审核', run: () => switchView('review') },
    { title: '前往：输出', subtitle: '将已分类内容安全复制到目标目录', group: '视图', keywords: 'output export 输出 导出', run: () => { switchView('output'); guarded(loadOutputView); } },
    { title: '前往：任务与诊断', subtitle: '查看模型队列、失败诊断与运行历史', group: '视图', keywords: 'tasks jobs 任务 模型', run: () => switchView('tasks') },
    { title: '缩略图大小：小 / 紧凑', subtitle: '单屏显示更多图片', group: '显示', keywords: 'density small 小 紧凑', run: () => applyThumbDensity('small') },
    { title: '缩略图大小：中 / 均衡', subtitle: '默认平衡视图', group: '显示', keywords: 'density medium 中 默认', run: () => applyThumbDensity('medium') },
    { title: '缩略图大小：大 / 沉浸', subtitle: '更大更清晰的缩略图卡片', group: '显示', keywords: 'density large 大 沉浸', run: () => applyThumbDensity('large') },
    { title: '信息密度：简洁', subtitle: '仅保留图片与主分类，减少文字干扰', group: '显示', keywords: 'info concise 简洁 纯净', run: () => applyInfoDensity('concise') },
    { title: '信息密度：标准', subtitle: '显示分类、摘要与关键标签', group: '显示', keywords: 'info standard 标准', run: () => applyInfoDensity('standard') },
    { title: '信息密度：详细', subtitle: '显示完整日期、文件名与分析状态', group: '显示', keywords: 'info detailed 详细', run: () => applyInfoDensity('detailed') },
    { title: '筛选：仅看有备注的内容', subtitle: '快速找回写过记忆备注的图片', group: '筛选', keywords: 'note memory 备注 记忆', run: () => { switchView('gallery'); elements['gallery-has-note'].click(); } },
    { title: '筛选：仅看敏感冲突', subtitle: '抽查模型之间敏感判断不一致的内容', group: '筛选', keywords: 'conflict 敏感 冲突', run: () => { switchView('gallery'); elements['gallery-conflict'].checked = true; guarded(() => loadGallery(true)); } },
    { title: '清除全部图库筛选', subtitle: '恢复默认未分类图库视图', group: '筛选', keywords: 'clear reset 清除 重置', run: () => { switchView('gallery'); clearAllGalleryFilters(); } }
  ];
  for (const card of (state.albums.cards || [])) {
    const key = card?.key || card?.category;
    if (!key) continue;
    const label = card.label || categoryLabel(key);
    list.push({
      title: `打开分类相册：${label}`,
      subtitle: `${card.count ?? card.total ?? 0} 项`,
      group: '分类',
      keywords: `album category ${key} ${label}`,
      run: () => {
        state.albums.category = key;
        elements['album-category-select'].value = key;
        switchView('albums');
        guarded(() => loadAlbums(true));
      }
    });
  }
  return list;
}

function renderCommandList() {
  const query = elements['command-input'].value.trim();
  const base = buildCommandItems();
  const matched = filterCommands(base, query);
  const items = [...matched];
  if (query) {
    items.push({
      title: `在图库中搜索 “${query}”`,
      subtitle: '跳转到图库并按路径、摘要、标签或备注搜索',
      group: '搜索',
      run: () => {
        switchView('gallery');
        elements['gallery-search'].value = query;
        guarded(() => loadGallery(true));
      }
    });
  }
  state.commandPalette.items = items;
  state.commandPalette.activeIndex = Math.min(state.commandPalette.activeIndex, Math.max(0, items.length - 1));
  elements['command-list'].replaceChildren(...items.map((item, idx) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = `command-item${idx === state.commandPalette.activeIndex ? ' active' : ''}`;
    btn.setAttribute('role', 'option');
    btn.setAttribute('aria-selected', idx === state.commandPalette.activeIndex ? 'true' : 'false');
    const main = document.createElement('span'); main.className = 'command-item-main';
    const title = document.createElement('span'); title.className = 'command-item-title'; title.textContent = item.title;
    const sub = document.createElement('span'); sub.className = 'command-item-sub'; sub.textContent = item.subtitle || '';
    main.append(title, sub);
    const group = document.createElement('span'); group.className = 'command-item-group'; group.textContent = item.group || '';
    btn.append(main, group);
    btn.addEventListener('mouseenter', () => {
      state.commandPalette.activeIndex = idx;
      elements['command-list'].querySelectorAll('.command-item').forEach((node, i) => node.classList.toggle('active', i === idx));
    });
    btn.addEventListener('click', () => { closeCommandPalette(); item.run(); });
    return btn;
  }));
}

function openCommandPalette() {
  state.commandPalette.open = true;
  state.commandPalette.activeIndex = 0;
  elements['command-palette'].hidden = false;
  elements['command-input'].value = '';
  renderCommandList();
  elements['command-input'].focus();
}

function closeCommandPalette() {
  if (!state.commandPalette.open) return;
  state.commandPalette.open = false;
  elements['command-palette'].hidden = true;
}

function moveCommandSelection(delta) {
  const len = state.commandPalette.items.length;
  if (!len) return;
  state.commandPalette.activeIndex = (state.commandPalette.activeIndex + delta + len) % len;
  renderCommandList();
  const active = elements['command-list'].querySelector('.command-item.active');
  active?.scrollIntoView({ block: 'nearest' });
}

function executeActiveCommand() {
  const item = state.commandPalette.items[state.commandPalette.activeIndex];
  if (!item) return;
  closeCommandPalette();
  item.run();
}

// Wire theme switcher, privacy blur, lightbox, and command palette events
document.querySelectorAll('[data-theme-choice]').forEach((button) => {
  button.addEventListener('click', () => applyTheme(button.dataset.themeChoice));
});
elements['privacy-blur-toggle'].addEventListener('click', () => applyPrivacyBlur(!state.privacyBlur));
elements['command-open'].addEventListener('click', () => openCommandPalette());
elements['command-input'].addEventListener('input', () => { state.commandPalette.activeIndex = 0; renderCommandList(); });
elements['command-palette'].addEventListener('click', (event) => { if (event.target === elements['command-palette']) closeCommandPalette(); });
elements['detail-lightbox-open'].addEventListener('click', () => {
  if (!state.detail) return;
  const list = state.gallery.items.length ? state.gallery.items : [state.detail];
  openLightbox(state.detail, list);
});
elements['lightbox-close'].addEventListener('click', () => closeLightbox());
elements['lightbox-prev'].addEventListener('click', () => navigateLightbox(-1));
elements['lightbox-next'].addEventListener('click', () => navigateLightbox(1));
elements['lightbox-zoom-in'].addEventListener('click', () => applyLightboxZoom((state.lightbox.fit ? 1 : state.lightbox.zoom) * 1.25));
elements['lightbox-zoom-out'].addEventListener('click', () => applyLightboxZoom((state.lightbox.fit ? 1 : state.lightbox.zoom) / 1.25));
elements['lightbox-zoom-fit'].addEventListener('click', () => applyLightboxZoom('fit'));
elements['lightbox-reveal'].addEventListener('click', () => { const item = currentLightboxItem(); if (item) revealSensitiveItem(item.sha256); });
elements['lightbox-detail'].addEventListener('click', () => {
  const item = currentLightboxItem();
  closeLightbox();
  if (item) guarded(() => openDetail(item));
});
elements['lightbox-canvas'].addEventListener('dblclick', () => {
  if (state.lightbox.fit) applyLightboxZoom(2);
  else applyLightboxZoom('fit');
});
elements['lightbox-canvas'].addEventListener('wheel', (event) => {
  if (!state.lightbox.open) return;
  event.preventDefault();
  const base = state.lightbox.fit ? 1 : state.lightbox.zoom;
  const factor = event.deltaY < 0 ? 1.15 : 0.87;
  applyLightboxZoom(base * factor);
}, { passive: false });
elements['lightbox-canvas'].addEventListener('pointerdown', (event) => {
  if (state.lightbox.fit || event.target.closest('button')) return;
  state.lightbox.drag = { pointerId: event.pointerId, startX: event.clientX, startY: event.clientY, origX: state.lightbox.panX, origY: state.lightbox.panY };
  elements['lightbox-canvas'].classList.add('dragging');
  elements['lightbox-canvas'].setPointerCapture?.(event.pointerId);
});
elements['lightbox-canvas'].addEventListener('pointermove', (event) => {
  if (!state.lightbox.drag || state.lightbox.drag.pointerId !== event.pointerId) return;
  state.lightbox.panX = state.lightbox.drag.origX + (event.clientX - state.lightbox.drag.startX);
  state.lightbox.panY = state.lightbox.drag.origY + (event.clientY - state.lightbox.drag.startY);
  applyLightboxTransform();
});
const stopLightboxDrag = (event) => {
  if (!state.lightbox.drag || state.lightbox.drag.pointerId !== event.pointerId) return;
  state.lightbox.drag = null;
  elements['lightbox-canvas'].classList.remove('dragging');
};
elements['lightbox-canvas'].addEventListener('pointerup', stopLightboxDrag);
elements['lightbox-canvas'].addEventListener('pointercancel', stopLightboxDrag);
elements.lightbox.addEventListener('click', (event) => { if (event.target === elements.lightbox || event.target === elements['lightbox-stage']) closeLightbox(); });


function renderLightboxBadges(item) {
  const badges = [];
  const primary = cardPrimaryInfo(item, 'gallery');
  if (primary && primary.tone !== 'none') badges.push(chip(primary.text, `tone-${primary.tone}`));
  for (const warn of cardWarningBadges(item)) badges.push(chip(warn.text, `tone-${warn.tone}`));
  elements['lightbox-badges'].replaceChildren(...badges);
}

function renderLightboxQuickActions(item) {
  const categories = (state.config?.organization?.categories || []).slice(0, 8);
  const currentCat = item.organization?.manualCategory || item.organization?.category || item.category || '';
  elements['lightbox-categories'].replaceChildren(...categories.map((cat, idx) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = `lightbox-cat-pill${currentCat === cat.key ? ' active' : ''}`;
    btn.title = `设为 ${cat.label} (快捷键 ${idx + 1})`;
    const kbd = document.createElement('kbd');
    kbd.textContent = String(idx + 1);
    const label = document.createElement('span');
    label.textContent = cat.label;
    btn.append(kbd, label);
    btn.addEventListener('click', () => guarded(() => quickCategorizeInLightbox(cat.key)));
    return btn;
  }));
  renderPrivacyActions(elements['lightbox-privacy-actions'], item);
  const noteText = item.memoryNote?.note || '';
  elements['lightbox-note-btn'].textContent = noteText ? '编辑备注' : '备注';
  elements['lightbox-note-input'].value = noteText;
  elements['lightbox-note-input'].dataset.revision = String(item.memoryNote?.revision || 0);
}

async function quickCategorizeInLightbox(categoryKey) {
  const item = currentLightboxItem();
  if (!item || !categoryKey) return;
  await saveOrganizationDecisions([item.sha256], 'categorize_complete', categoryKey);
  item.organization = { ...(item.organization || {}), manualCategory: categoryKey, category: categoryKey, status: 'done' };
  renderLightboxQuickActions(item);
  guarded(() => Promise.all([loadOverview(), loadGallery(), refreshOrganizationViews()]));
}

function toggleItemPrivacy(event, item) {
  const action = event.target.closest('[data-privacy-action]')?.dataset.privacyAction;
  if (action && item) {
    guarded(() => applyItemPrivacyAction(item, manualPrivacyTag(item) === action ? 'clear' : action));
  }
}

async function refreshLightboxPrivacy(shas, tag = '') {
  if (!state.lightbox.open) return;
  const items = state.lightbox.items;
  const changed = items.filter((item) => shas.has(item.sha256));
  if (!changed.length) return;
  if (tag) {
    const destination = tag === 'normal' ? 'sfw' : 'nsfw';
    if (state.space !== 'all' && state.space !== destination) {
      closeLightbox();
      return;
    }
  } else {
    try {
      const fresh = await Promise.all(changed.map((item) => api(`/api/items/${item.sha256}`)));
      if (!state.lightbox.open || state.lightbox.items !== items) return;
      fresh.forEach((item, index) => Object.assign(changed[index], item));
    } catch (error) {
      if (error.status !== 404) throw error;
      if (state.lightbox.items === items) closeLightbox();
      return;
    }
  }
  const item = currentLightboxItem();
  renderPrivacyActions(elements['lightbox-privacy-actions'], item);
  renderLightboxBadges(item);
  renderLightboxFilmstrip();
  if (updateLightboxPrivacyShield()) guarded(loadLightboxMedia);
}

function renderLightboxFilmstrip() {
  const strip = elements['lightbox-filmstrip'];
  const items = state.lightbox.items || [];
  if (items.length <= 1) {
    strip.hidden = true;
    strip.replaceChildren();
    return;
  }
  strip.hidden = false;
  const current = state.lightbox.index;
  const start = Math.max(0, current - 5);
  const hadFocus = strip.contains(document.activeElement);
  strip.replaceChildren(...items.slice(start, current + 6).map((entry, offset) => {
    const idx = start + offset;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'lightbox-film-item';
    btn.classList.toggle('active', idx === current);
    btn.setAttribute('aria-current', String(idx === current));
    btn.setAttribute('aria-label', (idx + 1) + ' / ' + items.length);
    if (state.privacyBlur && hasScreenPrivacy(entry)) {
      btn.textContent = '遮挡';
    } else {
      const img = document.createElement('img');
      img.loading = 'lazy';
      img.alt = '';
      img.src = thumbUrl(entry.sha256);
      btn.append(img);
    }
    btn.addEventListener('click', () => selectLightboxIndex(idx));
    return btn;
  }));
  const active = strip.querySelector('.lightbox-film-item.active');
  if (hadFocus) active.focus({ preventScroll: true });
  strip.scrollLeft = active.offsetLeft - (strip.clientWidth - active.offsetWidth) / 2;
}

function computeCoveragePercent(part, total) {
  if (!total || total <= 0) return 0;
  return Math.min(100, Math.max(0, Math.round((part / total) * 100)));
}

async function loadInsights() {
  try {
    const [data, sem] = await Promise.all([
      api('/api/insights'),
      api('/api/semantic-status').catch(() => null)
    ]);
    state.insights = data;
    state.semanticStatus = sem;
    renderInsights(data);
  } catch (error) {
    if (error?.name === 'AbortError') return;
    elements['insights-subtitle'].textContent = `统计接口暂不可用：${error.message}`;
  }
}

function openCrossFilter(key) {
  state.filters.crossFilter = key;
  setGalleryClassification('all', { reload: false });
  switchView('gallery');
  renderActiveFilters();
  guarded(() => loadGallery(true));
}

function renderMultimodelInsights(data) {
  const root = elements['insights-multimodel-grid'];
  if (!data) {
    elements['insights-multimodel-summary'].textContent = '暂无可交叉核对的分析结果。';
    root.replaceChildren();
    return;
  }
  elements['insights-multimodel-summary'].textContent =
    `按活动内容去重统计 ${data.activeAssetCount || 0} 项；点击带箭头的数字即可在图库中复核。`;
  const audit = data.sensitiveAudit || {};
  const secondarySafety = data.secondarySafety || {};
  const blueEyeSafety = data.blueEyeSafety || {};
  const vlmArbiter = data.vlmArbiter || {};
  const quality = data.quality || {};
  const portraits = data.portraits || {};
  const textImages = data.textImages || {};
  const content = textImages.byContentType || {};
  const cards = [
    {
      title: 'Qwen3.6 争议图终审',
      description: `已终审 ${vlmArbiter.covered || 0} 张 · 分级有分歧 ${vlmArbiter.disputedTotal || 0} 张`,
      allowEmptyFilters: true,
      metrics: [
        ['待审分歧', vlmArbiter.disputedPending, 'vlm_arbiter_pending'],
        ['终审正常', vlmArbiter.safe, 'vlm_arbiter_safe'],
        ['终审偏敏', vlmArbiter.suggestive, 'vlm_arbiter_suggestive'],
        ['终审高敏', vlmArbiter.explicit, 'vlm_arbiter_explicit']
      ]
    },
    {
      title: '双模型高清安全复核（Marqo × Blue-Eye）',
      description: blueEyeSafety.covered > 0
        ? `已复核 ${blueEyeSafety.covered} / ${data.activeAssetCount || 0} 项（${computeCoveragePercent(blueEyeSafety.covered, data.activeAssetCount)}%）。`
        : '尚未运行 Blue-Eye 高清安全复核，可前往任务页按需开始。',
      progress: computeCoveragePercent(blueEyeSafety.covered, data.activeAssetCount),
      footer: blueEyeSafety.covered > 0
        ? `共发现 ${blueEyeSafety.marqoSfwBlueEyeNsfw || 0} 项 Marqo 漏检候选。`
        : '运行后会用高清输入补查真实照片中的漏判。',
      metrics: [
        ['Marqo 漏检候选（高敏）', blueEyeSafety.marqoSfwBlueEyeExplicit, 'marqo_sfw_blue_eye_explicit'],
        ['Marqo 漏检候选（偏敏）', blueEyeSafety.marqoSfwBlueEyeSuggestive, 'marqo_sfw_blue_eye_suggestive'],
        ['双模型一致敏感', blueEyeSafety.bothNsfw, 'both_marqo_blue_eye_nsfw'],
        ['仅 Marqo 报警', blueEyeSafety.marqoOnlyBlueEyeSafe, 'marqo_only_blue_eye_safe']
      ]
    },
    {
      title: '双模型安全复核（Marqo × Freepik）',
      show: secondarySafety.covered > 0,
      description: secondarySafety.covered > 0
        ? `已复核 ${secondarySafety.covered} / ${data.activeAssetCount || 0} 项（${computeCoveragePercent(secondarySafety.covered, data.activeAssetCount)}%）。`
        : '尚未运行 Freepik 安全复核，可前往任务页按需开始。',
      progress: computeCoveragePercent(secondarySafety.covered, data.activeAssetCount),
      footer: secondarySafety.covered > 0
        ? `低风险提示 ${secondarySafety.freepikLow || 0} 项，可结合原图继续核对。`
        : '运行后会自动找出 Marqo 可能漏掉的真实照片。',
      metrics: [
        ['Marqo 漏检候选', secondarySafety.marqoSfwFreepikNsfw, 'marqo_sfw_freepik_nsfw'],
        ['双模型一致敏感', secondarySafety.bothNsfw, 'both_nsfw'],
        ['仅 Marqo 报警', secondarySafety.marqoOnlyFreepikNeutral, 'marqo_only_freepik_neutral'],
        ['复核覆盖', secondarySafety.covered]
      ]
    },
    {
      title: '敏感内容误报排查',
      description: '把整图敏感判断的临界结果与动漫内容分级互相核对。',
      footer: '临界范围：50% 至 75%（不含 75%）',
      metrics: [
        ['可能误报', audit.graySuspectedFalsePositive, 'marqo_gray_wd_general'],
        ['确认敏感', audit.grayConfirmedSensitive, 'marqo_gray_wd_sensitive'],
        ['缺少动漫分级', audit.grayNoWd],
        ['整图可能漏判', audit.sfwButWdExplicit, 'marqo_sfw_wd_nsfw'],
        ['高把握敏感', audit.highConfidenceNsfw]
      ]
    },
    {
      title: '画面观感与清晰度',
      description: `已覆盖 ${quality.covered || 0} 项，按观感和清晰度组合分层。`,
      footer: '观感较好不低于 5.5；观感偏低低于 4.5；清晰不低于 60，模糊低于 40。',
      metrics: [
        ['观感好且清晰', quality.bestSharp, 'aesthetic_best_sharp'],
        ['普通', quality.normal],
        ['观感偏低或模糊', quality.lowOrBlurry, 'aesthetic_low_blurry']
      ]
    },
    {
      title: '人像质量',
      description: '将人脸检测结果与画面观感、清晰度合并查看。',
      footer: '一张图片无论检测到几张脸，都只计一次。',
      metrics: [
        ['检测到人脸', portraits.withFaces, 'has_face'],
        ['优质人像', portraits.best, 'portrait_best'],
        ['模糊人像', portraits.blurry, 'portrait_blurry']
      ]
    },
    {
      title: '含文字图片',
      description: '仅统计已保存非空识别正文的图片，并按内容类型归类。',
      footer: `截图 ${content.screenshot || 0} · 文档 ${content.document || 0} · 表情图 ${content.meme || 0} · 照片 ${content.photo || 0} · 其他 ${content.other || 0}`,
      metrics: [
        ['含有文字', textImages.total, 'has_ocr_text'],
        ['同时有敏感信号', textImages.withSensitiveSignal, 'ocr_with_nsfw']
      ]
    }
  ];
  root.replaceChildren(...cards.filter((spec) => spec.show !== false).map((spec) => {
    const card = document.createElement('article'); card.className = 'multimodel-card';
    const title = document.createElement('h4'); title.textContent = spec.title;
    const description = document.createElement('p'); description.className = 'muted'; description.textContent = spec.description;
    const progress = document.createElement('div'); progress.className = 'multimodel-progress';
    progress.hidden = typeof spec.progress !== 'number';
    const progressFill = document.createElement('span');
    progressFill.style.width = `${spec.progress || 0}%`;
    progress.append(progressFill);
    const metrics = document.createElement('div'); metrics.className = 'multimodel-metrics';
    metrics.append(...spec.metrics.map(([label, count, key]) => {
      const actionKey = key && (spec.allowEmptyFilters || Number(count || 0) > 0) ? key : '';
      const item = document.createElement(actionKey ? 'button' : 'div');
      if (actionKey) item.type = 'button';
      item.className = `multimodel-metric${actionKey ? ' actionable' : ''}`;
      const value = document.createElement('strong'); value.textContent = String(count || 0);
      const name = document.createElement('span'); name.textContent = actionKey ? `${label} →` : label;
      item.append(value, name);
      if (actionKey) {
        item.title = `在图库中查看：${label}`;
        item.addEventListener('click', () => openCrossFilter(actionKey));
      }
      return item;
    }));
    card.append(title, description);
    if (!progress.hidden) card.append(progress);
    card.append(metrics);
    if (spec.footer) {
      const footer = document.createElement('p'); footer.className = 'multimodel-note'; footer.textContent = spec.footer;
      card.append(footer);
    }
    return card;
  }));
}

function renderInsights(data) {
  if (!data) return;
  const total = Number(data.totalAssets || 0);
  const analyzedPct = computeCoveragePercent(data.analyzedAssets || 0, total);
  const categorizedPct = computeCoveragePercent(data.categorizedAssets || 0, total);
  elements['insights-subtitle'].textContent =
    `活动 ${data.activeAssets || 0} 项 · 已归档 ${data.archivedAssets || 0} 项 · 总占用 ${formatBytes(data.totalSizeBytes || 0)}`;

  const kpis = [
    { label: '图库总内容', value: String(total), sub: `含视频 ${data.videoAssets || 0} · 已写备注 ${data.notedAssets || 0}`, pct: null },
    { label: '模型分析覆盖', value: `${analyzedPct}%`, sub: `已分析 ${data.analyzedAssets || 0} / ${total}`, pct: analyzedPct },
    { label: '人工分类进度', value: `${categorizedPct}%`, sub: `已分类 ${data.categorizedAssets || 0} · 未分类 ${data.uncategorizedAssets || 0}`, pct: categorizedPct },
    { label: '相似图哈希索引', value: String(data.hashedAssets || 0), sub: `总占用 ${formatBytes(data.totalSizeBytes || 0)}`, pct: computeCoveragePercent(data.hashedAssets || 0, total) },
    { label: '离线 GPS 定位', value: String(data.gpsCount || 0), sub: `已解析 ${(data.topPlaces || []).length} 个地点 · 零外网请求`, pct: computeCoveragePercent(data.gpsCount || 0, total) },
    ...(data.nsfwStats?.scoredCount ? [{
      label: 'NSFW 内容占比',
      value: `${data.nsfwStats.nsfwRatioPct}%`,
      sub: `NSFW ${data.nsfwStats.nsfwCount} · SFW ${data.nsfwStats.sfwCount}（已检测 ${data.nsfwStats.scoredCount}）`,
      pct: Math.round(data.nsfwStats.nsfwRatioPct)
    }] : []),
    ...(data.personalValue?.total ? [{
      label: '不可替代个人原拍',
      value: String(data.personalValue.irreplaceableCount || 0),
      sub: `精选高颜值 ${data.personalValue.aestheticHighlightsCount || 0} · 网图/截图 ${data.personalValue.webAndScreenshotsCount || 0}`,
      pct: computeCoveragePercent(data.personalValue.irreplaceableCount || 0, data.personalValue.total)
    }] : []),
    ...(state.semanticStatus ? [{
      label: '画面语义向量 (SigLIP 2)',
      value: String(state.semanticStatus.indexedCount || 0),
      sub: state.semanticStatus.ready ? '自然语言搜图与智能主题已就绪' : '可在任务页一键增量建索引',
      pct: computeCoveragePercent(state.semanticStatus.indexedCount || 0, state.semanticStatus.totalAssets || total)
    }] : [])
  ];
  elements['insights-kpi-grid'].replaceChildren(...kpis.map((kpi) => {
    const card = document.createElement('div');
    card.className = 'kpi-card';
    const text = document.createElement('div');
    const lbl = document.createElement('p'); lbl.className = 'kpi-label'; lbl.textContent = kpi.label;
    const val = document.createElement('p'); val.className = 'kpi-value'; val.textContent = kpi.value;
    const sub = document.createElement('p'); sub.className = 'kpi-sub'; sub.textContent = kpi.sub;
    text.append(lbl, val, sub);
    card.append(text);
    if (kpi.pct !== null) {
      const ring = document.createElement('div');
      ring.className = 'kpi-ring';
      ring.style.setProperty('--pct', String(kpi.pct));
      const inner = document.createElement('span');
      inner.className = 'kpi-ring-inner';
      inner.textContent = `${kpi.pct}%`;
      ring.append(inner);
      card.append(ring);
    }
    return card;
  }));
  renderMultimodelInsights(data.multimodel);

  // NSFW safety breakdown
  const nsfw = data.nsfwStats || {};
  if (!nsfw.scoredCount) {
    elements['insights-nsfw-summary'].textContent = '尚未运行 Marqo NSFW 全图扫描（可在任务页一键启动）。';
    elements['insights-nsfw-ratio'].replaceChildren();
    elements['insights-nsfw-tiers'].replaceChildren();
    elements['insights-nsfw-categories'].replaceChildren();
  } else {
    elements['insights-nsfw-summary'].textContent =
      `已检测 ${nsfw.scoredCount} 项（另有 ${nsfw.unscoredCount || 0} 项未检测/视频）· SFW ${nsfw.sfwCount} 项 (${nsfw.sfwRatioPct}%) · NSFW ${nsfw.nsfwCount} 项 (${nsfw.nsfwRatioPct}%)`;
    const ratioBar = document.createElement('div'); ratioBar.className = 'nsfw-ratio-bar';
    const sfwSeg = document.createElement('div'); sfwSeg.className = 'nsfw-ratio-sfw'; sfwSeg.style.width = `${nsfw.sfwRatioPct}%`;
    const nsfwSeg = document.createElement('div'); nsfwSeg.className = 'nsfw-ratio-nsfw'; nsfwSeg.style.width = `${nsfw.nsfwRatioPct}%`;
    ratioBar.append(sfwSeg, nsfwSeg);
    const legend = document.createElement('div'); legend.className = 'nsfw-ratio-legend';
    const leftLeg = document.createElement('span'); leftLeg.textContent = `✅ SFW 安全堆：${nsfw.sfwCount} 项 (${nsfw.sfwRatioPct}%)`;
    const rightLeg = document.createElement('span'); rightLeg.textContent = `🔞 NSFW 堆：${nsfw.nsfwCount} 项 (${nsfw.nsfwRatioPct}%)`;
    legend.append(leftLeg, rightLeg);
    elements['insights-nsfw-ratio'].replaceChildren(ratioBar, legend);

    const tiers = nsfw.tiers || [];
    const maxTier = Math.max(1, ...tiers.map((t) => t.count || 0));
    elements['insights-nsfw-tiers'].replaceChildren(...tiers.map((tier) => {
      const row = document.createElement('button');
      row.type = 'button';
      row.className = 'breakdown-row';
      row.title = `点击在图库查看「${tier.label} (${tier.range})」`;
      const name = document.createElement('span'); name.className = 'breakdown-name'; name.textContent = `${tier.label} (${tier.range})`;
      const track = document.createElement('div'); track.className = 'breakdown-track';
      const fill = document.createElement('div'); fill.className = `breakdown-fill nsfw-tier-fill-${tier.key}`;
      fill.style.width = `${Math.max(3, Math.round((tier.count / maxTier) * 100))}%`;
      track.append(fill);
      const meta = document.createElement('span'); meta.className = 'breakdown-meta'; meta.textContent = `${tier.count} · ${tier.percent}%`;
      row.append(name, track, meta);
      row.addEventListener('click', () => {
        switchView('gallery');
        setGalleryClassification('all', { reload: false });
        elements['gallery-nsfw'].value = tier.key;
        syncQuickFilterRibbon();
        guarded(() => loadGallery(true));
      });
      return row;
    }));

    const nsfwCats = nsfw.byCategory || [];
    const maxNsfwCat = Math.max(1, ...nsfwCats.map((c) => c.count || 0));
    elements['insights-nsfw-categories'].replaceChildren(...nsfwCats.map((entry) => {
      const row = document.createElement('button');
      row.type = 'button';
      row.className = 'breakdown-row';
      const name = document.createElement('span'); name.className = 'breakdown-name'; name.textContent = entry.label;
      const track = document.createElement('div'); track.className = 'breakdown-track';
      const fill = document.createElement('div'); fill.className = 'breakdown-fill nsfw-tier-fill-moderate';
      fill.style.width = `${Math.max(3, Math.round((entry.count / maxNsfwCat) * 100))}%`;
      track.append(fill);
      const meta = document.createElement('span'); meta.className = 'breakdown-meta';
      const pct = nsfw.nsfwCount ? Math.round((entry.count / nsfw.nsfwCount) * 1000) / 10 : 0;
      meta.textContent = `${entry.count} · ${pct}%`;
      row.append(name, track, meta);
      row.addEventListener('click', () => {
        switchView('gallery');
        setGalleryClassification('all', { reload: false });
        elements['gallery-type'].value = entry.category === 'other' ? '' : entry.category;
        elements['gallery-nsfw'].value = 'nsfw';
        syncQuickFilterRibbon();
        guarded(() => loadGallery(true));
      });
      return row;
    }));
  }

  // Year timeline bar chart
  elements['insights-unknown-date'].textContent = data.unknownDateCount
    ? `另有 ${data.unknownDateCount} 项日期未知`
    : '';
  const years = data.byYear || [];
  const maxYear = Math.max(1, ...years.map((entry) => entry.count || 0));
  if (!years.length) {
    const empty = document.createElement('p');
    empty.className = 'muted';
    empty.textContent = '暂无拍摄年份数据（可先在任务页运行拍摄元信息扫描）。';
    elements['insights-year-chart'].replaceChildren(empty);
  } else {
    elements['insights-year-chart'].replaceChildren(...years.map((entry) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'year-bar-col';
      btn.title = `点击在图库中浏览 ${entry.year} 年（${entry.count} 项）`;
      const count = document.createElement('span'); count.className = 'year-bar-count'; count.textContent = String(entry.count);
      const track = document.createElement('div'); track.className = 'year-bar-track';
      const fill = document.createElement('div'); fill.className = 'year-bar-fill';
      fill.style.height = `${Math.max(8, Math.round((entry.count / maxYear) * 100))}%`;
      track.append(fill);
      const label = document.createElement('span'); label.className = 'year-bar-label'; label.textContent = entry.year;
      btn.append(count, track, label);
      btn.addEventListener('click', () => {
        switchView('gallery');
        setGalleryClassification('all', { reload: false });
        state.gallery.date = { source: 'metadata', year: String(entry.year), month: '', unknown: false };
        elements['gallery-date'].value = `year:${entry.year}`;
        guarded(() => loadGallery(true));
      });
      return btn;
    }));
  }

  // Category breakdown
  const cats = data.byCategory || [];
  const maxCat = Math.max(1, ...cats.map((entry) => entry.count || 0));
  elements['insights-category-bars'].replaceChildren(...cats.map((entry) => {
    const row = document.createElement('button');
    row.type = 'button';
    row.className = 'breakdown-row';
    const name = document.createElement('span'); name.className = 'breakdown-name'; name.textContent = entry.label || categoryLabel(entry.category);
    const track = document.createElement('div'); track.className = 'breakdown-track';
    const fill = document.createElement('div'); fill.className = 'breakdown-fill';
    fill.style.width = `${Math.max(3, Math.round((entry.count / maxCat) * 100))}%`;
    track.append(fill);
    const meta = document.createElement('span'); meta.className = 'breakdown-meta'; meta.textContent = `${entry.count} 项`;
    row.append(name, track, meta);
    row.addEventListener('click', () => {
      state.albums.category = entry.category;
      elements['album-category-select'].value = entry.category;
      switchView('albums');
      guarded(() => loadAlbums(true));
    });
    return row;
  }));

  // Format breakdown
  const formats = data.byFormat || [];
  const maxFmt = Math.max(1, ...formats.map((entry) => entry.count || 0));
  elements['insights-format-bars'].replaceChildren(...formats.map((entry) => {
    const row = document.createElement('div');
    row.className = 'breakdown-row';
    const name = document.createElement('span'); name.className = 'breakdown-name'; name.textContent = (entry.extension || '未知').toUpperCase();
    const track = document.createElement('div'); track.className = 'breakdown-track';
    const fill = document.createElement('div'); fill.className = 'breakdown-fill format-fill';
    fill.style.width = `${Math.max(3, Math.round((entry.count / maxFmt) * 100))}%`;
    track.append(fill);
    const meta = document.createElement('span'); meta.className = 'breakdown-meta';
    meta.textContent = `${entry.count} · ${formatBytes(entry.sizeBytes || 0)}`;
    row.append(name, track, meta);
    return row;
  }));

  // Top Places breakdown
  const places = data.topPlaces || [];
  const maxPlace = Math.max(1, ...places.map((entry) => entry.count || 0));
  if (!places.length) {
    const empty = document.createElement('p');
    empty.className = 'muted';
    empty.textContent = '暂无 GPS 定位数据（可在任务页运行一键增量入库以离线提取）。';
    elements['insights-places-bars'].replaceChildren(empty);
  } else {
    elements['insights-places-bars'].replaceChildren(...places.map((entry) => {
      const row = document.createElement('button');
      row.type = 'button';
      row.className = 'breakdown-row breakdown-row-clickable';
      const name = document.createElement('span');
      name.className = 'breakdown-name place-privacy-masked';
      name.textContent = entry.locationLabel;
      const track = document.createElement('div'); track.className = 'breakdown-track';
      const fill = document.createElement('div'); fill.className = 'breakdown-fill';
      fill.style.width = `${Math.max(3, Math.round((entry.count / maxPlace) * 100))}%`;
      track.append(fill);
      const meta = document.createElement('span'); meta.className = 'breakdown-meta';
      meta.textContent = `${entry.count} 张`;
      row.append(name, track, meta);
      row.addEventListener('click', () => openLocationInGallery(entry.locationLabel));
      return row;
    }));
  }

  // Top Cameras breakdown
  const cameras = data.topCameras || [];
  const maxCam = Math.max(1, ...cameras.map((entry) => entry.count || 0));
  if (!cameras.length) {
    const empty = document.createElement('p');
    empty.className = 'muted';
    empty.textContent = '暂无相机设备信息。';
    elements['insights-cameras-bars'].replaceChildren(empty);
  } else {
    elements['insights-cameras-bars'].replaceChildren(...cameras.map((entry) => {
      const row = document.createElement('button');
      row.type = 'button';
      row.className = 'breakdown-row breakdown-row-clickable';
      const name = document.createElement('span'); name.className = 'breakdown-name';
      name.textContent = entry.cameraModel;
      const track = document.createElement('div'); track.className = 'breakdown-track';
      const fill = document.createElement('div'); fill.className = 'breakdown-fill format-fill';
      fill.style.width = `${Math.max(3, Math.round((entry.count / maxCam) * 100))}%`;
      track.append(fill);
      const meta = document.createElement('span'); meta.className = 'breakdown-meta';
      meta.textContent = `${entry.count} 张`;
      row.append(name, track, meta);
      row.addEventListener('click', () => openCameraInGallery(entry.cameraModel));
      return row;
    }));
  }
}

let duplicatesRequestId = 0;

async function loadDuplicates() {
  const requestId = ++duplicatesRequestId;
  const mode = elements['duplicates-mode'].value;
  const semantic = mode === 'semantic';
  elements['duplicates-distance'].hidden = semantic;
  elements['duplicates-similarity'].hidden = !semantic;
  elements['duplicates-empty'].hidden = true;
  elements['duplicates-groups'].replaceChildren();
  elements['duplicates-summary'].textContent = '正在比对…';
  state.duplicates = null;
  const query = new URLSearchParams({ mode, limit: semantic ? '80' : '50' });
  if (semantic) query.set('minSimilarity', elements['duplicates-similarity'].value);
  else query.set('maxDistance', elements['duplicates-distance'].value);
  try {
    const data = await api(`/api/duplicates?${query}`);
    if (requestId !== duplicatesRequestId) return;
    state.duplicates = data;
    renderDuplicates(data);
  } catch (error) {
    if (requestId !== duplicatesRequestId || error?.name === 'AbortError') return;
    elements['duplicates-summary'].textContent = '暂时无法完成比对，请重试。';
  }
}

function renderDuplicates(data) {
  if (!data) return;
  const groups = data.groups || [];
  const semantic = data.mode === 'semantic';
  elements['duplicates-summary'].textContent = `找到 ${data.totalGroups || 0} 组相似内容，共 ${data.totalItems || 0} 项。`;
  if (!groups.length) {
    elements['duplicates-groups'].replaceChildren();
    elements['duplicates-empty'].hidden = false;
    const noHashes = !semantic && !data.hashedAssets;
    elements['duplicates-empty-text'].textContent = semantic
      ? data.indexedAssets ? '没有找到相似内容，可以试试较低的相似度。' : '当前空间还没有可用于比对的照片或视频。'
      : noHashes ? '当前空间还没有扫描过的图片。' : '没有找到相似图片，可以试试更宽松的比对方式。';
    elements['duplicates-run-hash'].hidden = !noHashes;
    return;
  }
  elements['duplicates-empty'].hidden = true;
  elements['duplicates-groups'].replaceChildren(...groups.map((group, idx) => {
    const section = document.createElement('article');
    section.className = 'dup-group';
    const head = document.createElement('div');
    head.className = 'dup-group-head';
    const title = document.createElement('div');
    title.className = 'dup-group-title';
    title.textContent = `第 ${idx + 1} 组 · ${group.count} 项`;
    if (semantic) {
      const badge = document.createElement('span');
      badge.className = 'dup-similarity-badge';
      badge.textContent = `相似度 ${Math.round(group.maxSimilarity * 100)}%`;
      badge.title = '组内最相似的两项';
      title.append(badge);
    } else {
      title.append(` · 最大差异 ${group.maxDistance}`);
    }
    const actions = document.createElement('div');
    actions.className = 'dup-group-actions';
    const compareBtn = document.createElement('button');
    compareBtn.type = 'button';
    compareBtn.className = 'quiet';
    compareBtn.textContent = '打开对比';
    compareBtn.addEventListener('click', () => {
      const normalized = (group.items || []).map((it) => ({
        ...it,
        paths: it.paths || [it.relativePath || it.sha256]
      }));
      if (normalized.length) openLightbox(normalized[0], normalized);
    });
    const selectBtn = document.createElement('button');
    selectBtn.type = 'button';
    selectBtn.className = 'quiet';
    selectBtn.textContent = '选中本组去分类';
    selectBtn.addEventListener('click', () => {
      state.gallery.selected.clear();
      for (const it of (group.items || [])) state.gallery.selected.add(it.sha256);
      state.gallery.selectMode = true;
      switchView('gallery');
      syncGallerySelectUI();
      renderGallerySelection();
      showToast(`已选中 ${state.gallery.selected.size} 项，可在底部栏批量处理`);
    });
    actions.append(compareBtn, selectBtn);
    head.append(title, actions);

    const grid = document.createElement('div');
    grid.className = 'dup-items-grid';
    for (const it of (group.items || [])) {
      const card = document.createElement('div');
      const dupSens = hasScreenPrivacy(it);
      const dupRev = state.revealedShas.has(it.sha256);
      card.className = `dup-card${it.isRecommended ? ' recommended' : ''}${dupSens ? ' is-sensitive' : ''}${dupRev ? ' is-revealed' : ''}`;
      card.dataset.sha = it.sha256;
      const media = document.createElement('div');
      media.className = 'dup-card-media';
      if (it.isRecommended) {
        const badge = document.createElement('span');
        badge.className = 'dup-rec-badge';
        badge.textContent = '建议保留';
        media.append(badge);
      }
      const img = document.createElement('img');
      img.loading = 'lazy';
      img.alt = '';
      img.src = thumbUrl(it.sha256);
      media.append(img);
      if (dupSens) {
        const shield = document.createElement('div');
        shield.className = 'privacy-shield';
        const revBtn = document.createElement('button');
        revBtn.type = 'button'; revBtn.className = 'privacy-shield-btn'; revBtn.textContent = '临时查看';
        revBtn.addEventListener('click', (e) => { e.stopPropagation(); revealSensitiveItem(it.sha256); });
        shield.addEventListener('click', (e) => { e.stopPropagation(); revealSensitiveItem(it.sha256); });
        shield.append(revBtn);
        media.append(shield);
      }
      media.addEventListener('click', () => {
        const normalized = (group.items || []).map((entry) => ({
          ...entry,
          paths: entry.paths || [entry.relativePath || entry.sha256]
        }));
        const target = normalized.find((entry) => entry.sha256 === it.sha256) || normalized[0];
        openLightbox(target, normalized);
      });

      const body = document.createElement('div');
      body.className = 'dup-card-body';
      const specs = document.createElement('div');
      specs.className = 'dup-card-specs';
      const res = (it.width && it.height) ? `${it.width}×${it.height}` : '分辨率未知';
      const mediaInfo = semantic
        ? [isVideoItem(it) ? '视频' : '照片']
        : [itemExtension(it).slice(1) || '未知格式', `差异 ${it.distanceFromFirst ?? 0}`];
      for (const text of [res, formatBytes(it.sizeBytes || 0), ...mediaInfo]) {
        const span = document.createElement('span');
        span.textContent = text;
        specs.append(span);
      }
      const pathEl = document.createElement('div');
      pathEl.className = 'dup-card-path';
      pathEl.textContent = it.relativePath || it.sha256;
      pathEl.title = it.relativePath || it.sha256;

      const foot = document.createElement('div');
      foot.className = 'dup-card-foot';
      const cat = document.createElement('span');
      cat.className = 'muted';
      cat.textContent = it.categoryLabel || (it.category ? categoryLabel(it.category) : '未分类');
      const detailBtn = document.createElement('button');
      detailBtn.type = 'button';
      detailBtn.className = 'quiet';
      detailBtn.textContent = '详情';
      detailBtn.addEventListener('click', () => guarded(async () => openDetail(await api(`/api/items/${it.sha256}`))));
      foot.append(cat, detailBtn);
      body.append(specs, pathEl, foot);
      card.addEventListener('contextmenu', (event) => {
        if (event.shiftKey) return;
        event.preventDefault();
        const normalized = (group.items || []).map((entry) => ({ ...entry, paths: entry.paths || [entry.relativePath || entry.sha256] }));
        const target = normalized.find((entry) => entry.sha256 === it.sha256) || it;
        openContextMenu(event.clientX, event.clientY, target, normalized);
      });
      card.append(media, body);
      grid.append(card);
    }

    section.append(head, grid);
    return section;
  }));
}

elements['lightbox-privacy-actions'].addEventListener('click', (event) => {
  toggleItemPrivacy(event, currentLightboxItem());
});
async function toggleLightboxNoteBar(force) {
  const bar = elements['lightbox-note-bar'];
  const item = currentLightboxItem();
  const nextOpen = (typeof force === 'boolean' ? force : bar.hidden) && !protectedOnScreen(item);
  bar.hidden = !nextOpen;
  elements['lightbox-note-btn'].setAttribute('aria-expanded', String(nextOpen));
  if (!nextOpen) return;
  const input = elements['lightbox-note-input'];
  input.focus();
  if (item && !item.memoryNote) {
    const previous = input.value;
    try {
      const fresh = await api('/api/items/' + item.sha256);
      if (!state.lightbox.open || bar.hidden || currentLightboxItem() !== item || protectedOnScreen(item)) return;
      if (fresh?.memoryNote) {
        item.memoryNote = fresh.memoryNote;
        if (input.value === previous) input.value = fresh.memoryNote.note || '';
        input.dataset.revision = String(fresh.memoryNote.revision || 0);
      }
    } catch { /* fallback to revision 0 */ }
  }
}

async function saveLightboxNote() {
  const item = currentLightboxItem();
  if (!item || protectedOnScreen(item)) return;
  const note = elements['lightbox-note-input'].value;
  const revision = Number(elements['lightbox-note-input'].dataset.revision || '0');
  const saved = await api('/api/memory-notes', {
    method: 'POST',
    body: JSON.stringify({ sha256: item.sha256, note, revision })
  });
  item.memoryNote = { note: saved.note, revision: saved.revision };
  if (!state.lightbox.open || currentLightboxItem() !== item || protectedOnScreen(item)) return;
  elements['lightbox-note-input'].dataset.revision = String(saved.revision);
  elements['lightbox-note-btn'].textContent = saved.note ? '编辑备注' : '备注';
  toggleLightboxNoteBar(false);
  showToast('记忆备注已保存');
}

elements['lightbox-note-btn'].addEventListener('click', () => guarded(() => toggleLightboxNoteBar()));
elements['lightbox-note-bar'].addEventListener('submit', (event) => {
  event.preventDefault();
  guarded(saveLightboxNote);
});

elements['insights-refresh'].addEventListener('click', () => guarded(() => Promise.all([loadInsights(), loadDuplicates()])));
elements['duplicates-refresh'].addEventListener('click', () => guarded(loadDuplicates));
elements['duplicates-mode'].addEventListener('change', () => guarded(loadDuplicates));
elements['duplicates-distance'].addEventListener('change', () => guarded(loadDuplicates));
elements['duplicates-similarity'].addEventListener('change', () => guarded(loadDuplicates));
elements['duplicates-run-hash'].addEventListener('click', () => {
  switchView('tasks');
  if (elements['task-name'].querySelector('option[value="hash-scan"]')) {
    elements['task-name'].value = 'hash-scan';
    updateTaskForm();
    guarded(loadPreflight);
  }
});

window.addEventListener('scroll', () => {
  elements['scroll-top-btn'].hidden = window.scrollY < 480;
}, { passive: true });
elements['scroll-top-btn'].addEventListener('click', () => {
  window.scrollTo({ top: 0, behavior: 'smooth' });
});


function renderReviewFastTriage(item) {
  const sugKey = suggestedCategoryForItem(item);
  const sugLabel = categoryLabel(sugKey);
  elements['review-triage-question'].textContent = `AI 建议归入「${sugLabel}」— 这张是${sugLabel}吗？`;
  elements['review-triage-sub'].textContent = item.model?.summary || (item.paths?.[0] || '');
  elements['review-fast-confirm-label'].textContent = `✓ 是的，归入「${sugLabel}」`;
  elements['review-fast-confirm'].dataset.category = sugKey;
  elements['review-fast-confirm'].disabled = false;

  const categories = (state.config?.organization?.categories || [
    { key: 'photo', label: '照片' }, { key: 'artwork', label: '绘画' },
    { key: 'screenshot', label: '截图' }, { key: 'game', label: '游戏' },
    { key: 'meme', label: '表情包/Meme' }, { key: 'document', label: '文档' },
    { key: 'figure', label: '人体参考' }, { key: 'other', label: '其他' }
  ]).slice(0, 8);
  elements['review-category-grid'].replaceChildren(...categories.map((cat, idx) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = `fast-cat-btn${cat.key === sugKey ? ' suggested' : ''}`;
    btn.title = `一键归入「${cat.label}」(数字键 ${idx + 1})`;
    const kbd = document.createElement('kbd'); kbd.textContent = String(idx + 1);
    const txt = document.createElement('span'); txt.textContent = cat.label;
    btn.append(kbd, txt);
    btn.addEventListener('click', () => guarded(() => fastConfirmCurrentReview(cat.key)));
    return btn;
  }));

  const isPriv = manualPrivacyTag(item) === 'private_self';
  elements['review-toggle-private'].setAttribute('aria-pressed', isPriv ? 'true' : 'false');
  elements['review-toggle-private'].textContent = isPriv ? '本人隐私' : '标为本人隐私';
}

async function fastConfirmCurrentReview(categoryKey) {
  const item = currentItem();
  if (!item || !categoryKey) return;
  const result = await api('/api/review/fast-confirm', {
    method: 'POST',
    body: JSON.stringify({ sha256s: [item.sha256], category: categoryKey, resolveReview: true })
  });
  if ((result.organizationUndo?.length || 0) + (result.reviewUndo?.length || 0) > 0) {
    pushUndo({ organizationUndo: result.organizationUndo || [], reviewUndo: result.reviewUndo || [] }, 'fast-confirm', `归入「${categoryLabel(categoryKey)}」`);
  }
  state.reviewTiming.push(Date.now());
  showToast(`已归入「${categoryLabel(categoryKey)}」`, false, { label: '撤销' });
  const autoAdvance = elements['review-auto-advance'].checked;
  const confirmedSha = item.sha256;
  await Promise.all([loadItems(state.selected), loadOverview(), loadGallery(), refreshOrganizationViews()]);
  if (autoAdvance && currentItem()?.sha256 === confirmedSha && state.selected < state.items.length - 1) {
    state.selected++;
    renderReview();
  }
}

function setReviewMode(mode) {
  state.reviewMode = mode === 'batch' ? 'batch' : 'single';
  const isBatch = state.reviewMode === 'batch';
  elements['review-mode-single'].classList.toggle('active', !isBatch);
  elements['review-mode-single'].setAttribute('aria-pressed', String(!isBatch));
  elements['review-mode-batch'].classList.toggle('active', isBatch);
  elements['review-mode-batch'].setAttribute('aria-pressed', String(isBatch));
  elements['review-single-workspace'].hidden = isBatch;
  elements['review-batch-panel'].hidden = !isBatch;
  if (isBatch) guarded(loadBatchSuggestions);
}

async function loadBatchSuggestions() {
  const seq = (state.batchTriage.loadSeq = (state.batchTriage.loadSeq || 0) + 1);
  elements['batch-confirm-btn'].disabled = true;
  const params = new URLSearchParams({
    queue: state.batchTriage.queue || 'open',
    limit: '80'
  });
  if (state.batchTriage.category) params.set('category', state.batchTriage.category);
  const data = await api(`/api/review/batch-suggestions?${params}`);
  if (seq !== state.batchTriage.loadSeq) return;
  state.batchTriage.data = data;
  state.batchTriage.category = data.selectedCategory || '';
  state.batchTriage.excluded = new Set();
  renderBatchSuggestions();
}

function updateBatchSelectionBar() {
  const data = state.batchTriage.data;
  const items = data?.items || [];
  const includedCount = items.filter((it) => !state.batchTriage.excluded.has(it.sha256)).length;
  const catLabel = categoryLabel(data?.selectedCategory || 'other');
  elements['batch-selection-info'].textContent = `当前大类「${catLabel}」：已勾选 ${includedCount} / ${items.length} 张（点击不像的图片可排除）`;
  elements['batch-confirm-btn'].disabled = includedCount === 0;
  elements['batch-confirm-btn'].textContent = includedCount > 0
    ? `✓ 一键确认 ${includedCount} 张归入「${catLabel}」`
    : '请至少勾选 1 张';
  const excludedCount = items.length - includedCount;
  if (elements['batch-move-group']) {
    elements['batch-move-group'].hidden = excludedCount === 0;
    if (excludedCount > 0) {
      const cats = (state.config?.organization?.categories || []).filter((c) => c.key !== data?.selectedCategory);
      const prev = elements['batch-move-target'].value;
      elements['batch-move-target'].replaceChildren(...cats.map((c) => new Option(c.label, c.key)));
      if (cats.some((c) => c.key === prev)) elements['batch-move-target'].value = prev;
      elements['batch-move-btn'].textContent = `将已排除 ${excludedCount} 张转归该类`;
    }
  }
}

function renderBatchSuggestions() {
  const data = state.batchTriage.data;
  if (!data) return;
  elements['batch-summary'].textContent =
    `共 ${data.total || 0} 项待确认；默认全选当前建议大类，点一下把不像的排除，其余一键入库。`;
  const buckets = data.buckets || [];
  elements['batch-buckets'].replaceChildren(...buckets.map((b) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = `batch-bucket-pill${b.category === data.selectedCategory ? ' active' : ''}`;
    btn.setAttribute('role', 'tab');
    btn.setAttribute('aria-selected', b.category === data.selectedCategory ? 'true' : 'false');
    const lbl = document.createElement('span'); lbl.textContent = b.label || categoryLabel(b.category);
    const cnt = document.createElement('span'); cnt.className = 'batch-bucket-count'; cnt.textContent = String(b.count || 0);
    btn.append(lbl, cnt);
    btn.addEventListener('click', () => {
      state.batchTriage.category = b.category;
      guarded(loadBatchSuggestions);
    });
    return btn;
  }));

  const items = data.items || [];
  elements['batch-empty'].hidden = items.length > 0;
  elements['batch-action-bar'].hidden = items.length === 0;
  elements['batch-grid'].replaceChildren(...items.map((it) => {
    const excluded = state.batchTriage.excluded.has(it.sha256);
    const sens = hasScreenPrivacy(it);
    const rev = state.revealedShas.has(it.sha256);
    const card = document.createElement('article');
    card.className = `batch-card${excluded ? ' excluded' : ''}${sens ? ' is-sensitive' : ''}${rev ? ' is-revealed' : ''}`;
    card.dataset.sha = it.sha256;

    const media = document.createElement('div');
    media.className = 'batch-card-media';
    const badge = document.createElement('span');
    badge.className = 'batch-check-badge';
    badge.textContent = excluded ? '✕ 已排除' : '✓ 确认';
    const img = document.createElement('img');
    img.loading = 'lazy'; img.alt = ''; img.src = thumbUrl(it.sha256);
    media.append(badge, img);

    if (sens) {
      const shield = document.createElement('div');
      shield.className = 'privacy-shield';
      const revBtn = document.createElement('button');
      revBtn.type = 'button'; revBtn.className = 'privacy-shield-btn'; revBtn.textContent = '临时查看';
      revBtn.addEventListener('click', (e) => { e.stopPropagation(); revealSensitiveItem(it.sha256); });
      shield.addEventListener('click', (e) => { e.stopPropagation(); revealSensitiveItem(it.sha256); });
      shield.append(revBtn);
      media.append(shield);
    }

    const lbBtn = document.createElement('button');
    lbBtn.type = 'button'; lbBtn.className = 'card-lightbox-button'; lbBtn.title = '大图查看';
    lbBtn.innerHTML = '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 3h6v6"/><path d="M9 21H3v-6"/><path d="M21 3l-7 7"/><path d="M3 21l7-7"/></svg>';
    lbBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      const normalized = items.map((x) => ({ ...x, paths: x.paths || [x.relativePath || x.sha256] }));
      const target = normalized.find((x) => x.sha256 === it.sha256) || normalized[0];
      openLightbox(target, normalized);
    });
    media.append(lbBtn);

    const foot = document.createElement('div');
    foot.className = 'batch-card-foot';
    const rawPath = it.relativePath || it.paths?.[0] || it.sha256;
    const name = document.createElement('span');
    name.className = 'batch-card-name';
    name.textContent = rawPath.split('/').pop() || rawPath;
    name.title = rawPath;
    foot.append(name);

    card.append(media, foot);
    card.addEventListener('click', () => {
      if (state.batchTriage.excluded.has(it.sha256)) {
        state.batchTriage.excluded.delete(it.sha256);
        card.classList.remove('excluded');
        badge.textContent = '✓ 确认';
      } else {
        state.batchTriage.excluded.add(it.sha256);
        card.classList.add('excluded');
        badge.textContent = '✕ 已排除';
      }
      updateBatchSelectionBar();
    });
    card.addEventListener('contextmenu', (event) => {
      if (event.shiftKey) return;
      event.preventDefault();
      const normalized = items.map((x) => ({ ...x, paths: x.paths || [x.relativePath || x.sha256] }));
      const target = normalized.find((x) => x.sha256 === it.sha256) || it;
      openContextMenu(event.clientX, event.clientY, target, normalized);
    });
    return card;
  }));

  // NSFW safety breakdown
  const nsfw = data.nsfwStats || {};
  if (!nsfw.scoredCount) {
    elements['insights-nsfw-summary'].textContent = '尚未运行 Marqo NSFW 全图扫描（可在任务页一键启动）。';
    elements['insights-nsfw-ratio'].replaceChildren();
    elements['insights-nsfw-tiers'].replaceChildren();
    elements['insights-nsfw-categories'].replaceChildren();
  } else {
    elements['insights-nsfw-summary'].textContent =
      `已检测 ${nsfw.scoredCount} 项（另有 ${nsfw.unscoredCount || 0} 项未检测/视频）· SFW ${nsfw.sfwCount} 项 (${nsfw.sfwRatioPct}%) · NSFW ${nsfw.nsfwCount} 项 (${nsfw.nsfwRatioPct}%)`;
    const ratioBar = document.createElement('div'); ratioBar.className = 'nsfw-ratio-bar';
    const sfwSeg = document.createElement('div'); sfwSeg.className = 'nsfw-ratio-sfw'; sfwSeg.style.width = `${nsfw.sfwRatioPct}%`;
    const nsfwSeg = document.createElement('div'); nsfwSeg.className = 'nsfw-ratio-nsfw'; nsfwSeg.style.width = `${nsfw.nsfwRatioPct}%`;
    ratioBar.append(sfwSeg, nsfwSeg);
    const legend = document.createElement('div'); legend.className = 'nsfw-ratio-legend';
    const leftLeg = document.createElement('span'); leftLeg.textContent = `✅ SFW 安全堆：${nsfw.sfwCount} 项 (${nsfw.sfwRatioPct}%)`;
    const rightLeg = document.createElement('span'); rightLeg.textContent = `🔞 NSFW 堆：${nsfw.nsfwCount} 项 (${nsfw.nsfwRatioPct}%)`;
    legend.append(leftLeg, rightLeg);
    elements['insights-nsfw-ratio'].replaceChildren(ratioBar, legend);

    const tiers = nsfw.tiers || [];
    const maxTier = Math.max(1, ...tiers.map((t) => t.count || 0));
    elements['insights-nsfw-tiers'].replaceChildren(...tiers.map((tier) => {
      const row = document.createElement('button');
      row.type = 'button';
      row.className = 'breakdown-row';
      row.title = `点击在图库查看「${tier.label} (${tier.range})」`;
      const name = document.createElement('span'); name.className = 'breakdown-name'; name.textContent = `${tier.label} (${tier.range})`;
      const track = document.createElement('div'); track.className = 'breakdown-track';
      const fill = document.createElement('div'); fill.className = `breakdown-fill nsfw-tier-fill-${tier.key}`;
      fill.style.width = `${Math.max(3, Math.round((tier.count / maxTier) * 100))}%`;
      track.append(fill);
      const meta = document.createElement('span'); meta.className = 'breakdown-meta'; meta.textContent = `${tier.count} · ${tier.percent}%`;
      row.append(name, track, meta);
      row.addEventListener('click', () => {
        switchView('gallery');
        setGalleryClassification('all', { reload: false });
        elements['gallery-nsfw'].value = tier.key;
        syncQuickFilterRibbon();
        guarded(() => loadGallery(true));
      });
      return row;
    }));

    const nsfwCats = nsfw.byCategory || [];
    const maxNsfwCat = Math.max(1, ...nsfwCats.map((c) => c.count || 0));
    elements['insights-nsfw-categories'].replaceChildren(...nsfwCats.map((entry) => {
      const row = document.createElement('button');
      row.type = 'button';
      row.className = 'breakdown-row';
      const name = document.createElement('span'); name.className = 'breakdown-name'; name.textContent = entry.label;
      const track = document.createElement('div'); track.className = 'breakdown-track';
      const fill = document.createElement('div'); fill.className = 'breakdown-fill nsfw-tier-fill-moderate';
      fill.style.width = `${Math.max(3, Math.round((entry.count / maxNsfwCat) * 100))}%`;
      track.append(fill);
      const meta = document.createElement('span'); meta.className = 'breakdown-meta';
      const pct = nsfw.nsfwCount ? Math.round((entry.count / nsfw.nsfwCount) * 1000) / 10 : 0;
      meta.textContent = `${entry.count} · ${pct}%`;
      row.append(name, track, meta);
      row.addEventListener('click', () => {
        switchView('gallery');
        setGalleryClassification('all', { reload: false });
        elements['gallery-type'].value = entry.category === 'other' ? '' : entry.category;
        elements['gallery-nsfw'].value = 'nsfw';
        syncQuickFilterRibbon();
        guarded(() => loadGallery(true));
      });
      return row;
    }));
  }
  updateBatchSelectionBar();
}

async function confirmBatchSelected() {
  const data = state.batchTriage.data;
  if (!data?.selectedCategory) return;
  const selectedShas = (data.items || [])
    .filter((it) => !state.batchTriage.excluded.has(it.sha256))
    .map((it) => it.sha256);
  if (!selectedShas.length) return;
  const catKey = data.selectedCategory;
  const result = await api('/api/review/fast-confirm', {
    method: 'POST',
    body: JSON.stringify({ sha256s: selectedShas, category: catKey, resolveReview: true })
  });
  if ((result.organizationUndo?.length || 0) + (result.reviewUndo?.length || 0) > 0) {
    pushUndo({ organizationUndo: result.organizationUndo || [], reviewUndo: result.reviewUndo || [] }, 'fast-confirm', `批量归入「${categoryLabel(catKey)}」(${selectedShas.length}张)`);
  }
  showToast(`已批量确认 ${result.updated} 张归入「${categoryLabel(catKey)}」`, false, { label: '撤销' });
  await Promise.all([loadBatchSuggestions(), loadItems(0), loadOverview(), loadGallery(), refreshOrganizationViews()]);
}

function renderDetailQuickCategories(item) {
  if (!elements['detail-quick-categories']) return;
  const categories = (state.config?.organization?.categories || []).slice(0, 8);
  const currentCat = item?.organization?.manualCategory || item?.organization?.category || '';
  elements['detail-quick-categories'].replaceChildren(...categories.map((cat) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = `detail-quick-cat-pill${currentCat === cat.key ? ' active' : ''}`;
    btn.textContent = cat.label;
    btn.addEventListener('click', () => guarded(async () => {
      if (!state.detail) return;
      await api('/api/review/fast-confirm', {
        method: 'POST',
        body: JSON.stringify({ sha256s: [state.detail.sha256], category: cat.key, resolveReview: true })
      });
      showToast(`已归入「${cat.label}」`);
      await Promise.all([refreshDetailData(), loadOverview(), loadGallery(), refreshOrganizationViews()]);
    }));
    return btn;
  }));
}

async function confirmGallerySuggestedSelected() {
  const shas = [...state.gallery.selected];
  if (!shas.length) return;
  let updated = 0;
  await applyGalleryBatches(shas, async (batch) => {
    const result = await api('/api/review/fast-confirm', {
      method: 'POST',
      body: JSON.stringify({ sha256s: batch, useSuggestions: true, resolveReview: true })
    });
    pushUndo({ organizationUndo: result.organizationUndo || [], reviewUndo: result.reviewUndo || [] },
      'fast-confirm', '按建议批量归类');
    updated += result.updated;
  });
  showToast('已按建议确认 ' + updated + ' 项', false, { label: '撤销' });
  await Promise.all([loadOverview(), refreshOrganizationViews()]);
}

elements['review-fast-confirm'].addEventListener('click', () => guarded(() => fastConfirmCurrentReview(elements['review-fast-confirm'].dataset.category)));
elements['review-mode-single'].addEventListener('click', () => setReviewMode('single'));
elements['review-mode-batch'].addEventListener('click', () => setReviewMode('batch'));
elements['batch-queue-scope'].addEventListener('change', () => {
  state.batchTriage.queue = elements['batch-queue-scope'].value;
  state.batchTriage.category = '';
  guarded(loadBatchSuggestions);
});
elements['batch-refresh'].addEventListener('click', () => guarded(loadBatchSuggestions));
elements['batch-select-all'].addEventListener('click', () => { state.batchTriage.excluded.clear(); renderBatchSuggestions(); });
elements['batch-clear-all'].addEventListener('click', () => {
  for (const it of (state.batchTriage.data?.items || [])) state.batchTriage.excluded.add(it.sha256);
  renderBatchSuggestions();
});
elements['batch-confirm-btn'].addEventListener('click', () => guarded(confirmBatchSelected));
elements['review-toggle-private'].addEventListener('click', () => guarded(async () => {
  const item = currentItem(); if (!item) return;
  const next = manualPrivacyTag(item) === 'private_self' ? 'clear' : 'private_self';
  await savePrivacyDecisions([item.sha256], next);
  await loadItems(state.selected);
}));
elements['review-open-lightbox'].addEventListener('click', () => {
  const item = currentItem();
  if (item) openLightbox(item, state.items);
});
elements['review-privacy-reveal'].addEventListener('click', (e) => { e.stopPropagation(); const item = currentItem(); if (item) revealSensitiveItem(item.sha256); });
elements['review-privacy-shield'].addEventListener('click', (e) => { e.stopPropagation(); const item = currentItem(); if (item) revealSensitiveItem(item.sha256); });
elements['detail-privacy-reveal'].addEventListener('click', (e) => { e.stopPropagation(); if (state.detail) revealSensitiveItem(state.detail.sha256); });
elements['detail-privacy-shield'].addEventListener('click', (e) => { e.stopPropagation(); if (state.detail) revealSensitiveItem(state.detail.sha256); });
elements['gallery-confirm-suggested'].addEventListener('click', () => guarded(confirmGallerySuggestedSelected));


function syncQuickFilterRibbon() {
  const currentType = elements['gallery-type'].value || '';
  document.querySelectorAll('[data-qf-type]').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.qfType === currentType);
  });
  const conflictOn = Boolean(elements['gallery-conflict'].checked);
  elements['gallery-qf-conflict'].setAttribute('aria-pressed', String(conflictOn));
  const cameraOn = elements['gallery-source-app'].value === '相机';
  elements['gallery-qf-camera'].classList.toggle('active', cameraOn);
  elements['gallery-qf-camera'].setAttribute('aria-pressed', String(cameraOn));
  const nsfwVal = elements['gallery-nsfw'].value || '';
  const sfwOn = nsfwVal === 'sfw' || nsfwVal === 'safe';
  const nsfwOn = ['nsfw', 'suggestive', 'moderate', 'explicit', 'nsfw_high'].includes(nsfwVal);
  elements['gallery-qf-sfw'].classList.toggle('active', sfwOn);
  elements['gallery-qf-sfw'].setAttribute('aria-pressed', String(sfwOn));
  elements['gallery-qf-nsfw'].classList.toggle('active', nsfwOn);
  elements['gallery-qf-nsfw'].setAttribute('aria-pressed', String(nsfwOn));
  document.querySelectorAll('[data-qf-color]').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.qfColor === (state.gallery.color || ''));
  });
}

document.querySelectorAll('[data-qf-type]').forEach((btn) => {
  btn.addEventListener('click', () => {
    elements['gallery-type'].value = btn.dataset.qfType || '';
    syncQuickFilterRibbon();
    guarded(() => loadGallery(true));
  });
});
elements['gallery-qf-conflict'].addEventListener('click', () => {
  elements['gallery-conflict'].checked = !elements['gallery-conflict'].checked;
  syncQuickFilterRibbon();
  guarded(() => loadGallery(true));
});


elements['gallery-qf-camera'].addEventListener('click', () => {
  const sourceApp = elements['gallery-source-app'];
  sourceApp.value = sourceApp.value === '相机' ? '' : '相机';
  syncQuickFilterRibbon();
  guarded(() => loadGallery(true));
});
elements['gallery-qf-sfw'].addEventListener('click', () => {
  const sel = elements['gallery-nsfw'];
  sel.value = sel.value === 'sfw' ? '' : 'sfw';
  syncQuickFilterRibbon();
  guarded(() => loadGallery(true));
});
elements['gallery-qf-nsfw'].addEventListener('click', () => {
  const sel = elements['gallery-nsfw'];
  sel.value = sel.value === 'nsfw' ? '' : 'nsfw';
  syncQuickFilterRibbon();
  guarded(() => loadGallery(true));
});
elements['gallery-nsfw'].addEventListener('change', () => {
  syncQuickFilterRibbon();
  guarded(() => loadGallery(true));
});
elements['insights-export-sfw'].addEventListener('click', () => {
  state.output.mode = 'album';
  state.output.classification = 'all';
  state.output.nsfwLevel = 'sfw';
  elements['output-mode'].value = 'album';
  elements['output-category'].value = '';
  elements['output-classification'].value = 'all';
  elements['output-nsfw'].value = 'sfw';
  switchView('output');
  showToast('已预填：导出全部 SFW 安全堆（填入目标目录后点「生成计划」）', false);
});
elements['insights-export-nsfw'].addEventListener('click', () => {
  state.output.mode = 'album';
  state.output.classification = 'all';
  state.output.nsfwLevel = 'nsfw';
  elements['output-mode'].value = 'album';
  elements['output-category'].value = '';
  elements['output-classification'].value = 'all';
  elements['output-nsfw'].value = 'nsfw';
  switchView('output');
  showToast('已预填：导出全部 NSFW 堆（填入目标目录后点「生成计划」）', false);
});

function setGallerySearchMode(mode, { reload = true } = {}) {
  state.searchMode = mode === 'semantic' ? 'semantic' : 'keyword';
  const isSem = state.searchMode === 'semantic';
  elements['search-mode-keyword'].classList.toggle('active', !isSem);
  elements['search-mode-keyword'].setAttribute('aria-pressed', String(!isSem));
  elements['search-mode-semantic'].classList.toggle('active', isSem);
  elements['search-mode-semantic'].setAttribute('aria-pressed', String(isSem));
  elements['gallery-search'].placeholder = isSem
    ? '描述图片或视频的画面，也可以输入截图里的文字'
    : '搜索路径、摘要、标签、备注或年份（支持空格多词，如：截图 2025）';
  if (elements['gallery-save-smart']) elements['gallery-save-smart'].hidden = !(isSem && elements['gallery-search'].value.trim());
  renderBrowseControls();
  if (reload) {
    queueRouteWrite();
    if (elements['gallery-search'].value.trim()) guarded(() => loadGallery(true));
  }
}

elements['search-mode-keyword'].addEventListener('click', () => setGallerySearchMode('keyword'));
elements['search-mode-semantic'].addEventListener('click', () => setGallerySearchMode('semantic'));


const smartCollectionPresets = [
  { name: '美食与饮品', queryText: '美味食物、餐厅料理、甜点饮品' },
  { name: '旅行风景', queryText: '户外风景、自然风光、城市建筑与旅行照片' },
  { name: '可爱宠物', queryText: '猫、狗或可爱的小动物宠物' },
  { name: '订单与票据', queryText: '快递取件截图、购物订单、发票或收据' },
  { name: '动漫角色', queryText: '二次元动漫插画、卡通角色立绘' }
];

async function loadSmartCollections() {
  try {
    const data = await api('/api/smart-collections');
    state.smartCollections.list = data.collections || [];
    renderSmartCollections();
  } catch {
    state.smartCollections.list = [];
    renderSmartCollections();
  }
}

function renderSmartCollections() {
  const box = elements['smart-collections-list'];
  if (!box) return;
  const nodes = [];
  for (const col of state.smartCollections.list || []) {
    const wrap = document.createElement('span');
    const active = state.smartCollections.activeId === String(col.id);
    wrap.className = `smart-pill-wrap${active ? ' active' : ''}`;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'smart-pill-btn';
    btn.textContent = col.name;
    btn.title = col.queryText;
    btn.addEventListener('click', () => guarded(() => openSmartCollection(col)));
    const del = document.createElement('button');
    del.type = 'button';
    del.className = 'smart-pill-del';
    del.title = `删除智能主题「${col.name}」`;
    del.textContent = '×';
    del.addEventListener('click', (e) => {
      e.stopPropagation();
      guarded(() => deleteSmartCollection(col));
    });
    wrap.append(btn, del);
    nodes.push(wrap);
  }
  const existingNames = new Set((state.smartCollections.list || []).map((c) => c.name));
  for (const preset of smartCollectionPresets) {
    if (existingNames.has(preset.name)) continue;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'smart-preset-btn';
    btn.textContent = `+ ${preset.name}`;
    btn.title = `一键添加预设智能主题（${preset.queryText}）`;
    btn.addEventListener('click', () => guarded(async () => {
      const created = await api('/api/smart-collections', {
        method: 'POST',
        body: JSON.stringify({ name: preset.name, queryText: preset.queryText, minScore: 0.06 })
      });
      await loadSmartCollections();
      if (created?.collection) await openSmartCollection(created.collection);
    }));
    nodes.push(btn);
  }
  box.replaceChildren(...nodes);
}

async function openSmartCollection(col, { updateHistory = true } = {}) {
  const request = ++albumRequest;
  state.smartCollections.activeId = String(col.id);
  if (updateHistory) queueRouteWrite();
  renderSmartCollections();
  state.albums.items = [];
  state.albums.total = 0;
  state.albums.offset = 0;
  renderAlbumGrid();
  const setStatus = (message) => {
    elements['album-view-title'].textContent = message;
    elements['smart-collection-status'].textContent = message;
  };
  const grid = elements['album-grid'];
  elements['album-empty'].hidden = true;
  setStatus(col.name ? `正在检索主题「${col.name}」…` : '正在检索主题…');
  grid.setAttribute('aria-busy', 'true');
  try {
    const data = await api(`/api/smart-collections/${col.id}/items?limit=80`);
    if (request !== albumRequest) return;
    const name = data.collection?.name || col.name;
    state.albums.items = data.items || [];
    state.albums.total = state.albums.items.length;
    renderAlbumGrid();
    elements['album-empty'].hidden = true;
    setStatus(!data.ready
      ? `主题「${name}」暂时无法检索，可在任务页整理图片后重试`
      : state.albums.total
        ? `主题「${name}」找到 ${state.albums.total} 项`
        : `主题「${name}」暂时没有找到相符的图片`);
  } catch {
    if (request === albumRequest) setStatus(col.name ? `暂时无法检索主题「${col.name}」` : '暂时无法检索这个主题');
  } finally {
    if (request === albumRequest) grid.removeAttribute('aria-busy');
  }
}

async function deleteSmartCollection(col) {
  await api(`/api/smart-collections/${col.id}`, { method: 'DELETE' });
  if (state.smartCollections.activeId === String(col.id)) {
    state.smartCollections.activeId = null;
    await loadAlbums(true);
  }
  showToast(`已删除智能主题「${col.name}」`);
  await loadSmartCollections();
}

elements['smart-collection-toggle-form'].addEventListener('click', () => {
  const form = elements['smart-collection-form'];
  form.hidden = !form.hidden;
  if (!form.hidden) elements['smart-collection-name'].focus();
});
elements['smart-collection-cancel'].addEventListener('click', () => {
  elements['smart-collection-form'].hidden = true;
});
elements['smart-collection-form'].addEventListener('submit', (event) => {
  event.preventDefault();
  guarded(async () => {
    const name = elements['smart-collection-name'].value.trim();
    const queryText = elements['smart-collection-query'].value.trim();
    if (!name || !queryText) return;
    const saved = await api('/api/smart-collections', {
      method: 'POST',
      body: JSON.stringify({ name, queryText, minScore: 0.06 })
    });
    elements['smart-collection-name'].value = '';
    elements['smart-collection-query'].value = '';
    elements['smart-collection-form'].hidden = true;
    showToast(`已保存智能主题「${name}」`);
    await loadSmartCollections();
    if (saved?.collection) await openSmartCollection(saved.collection);
  });
});


async function revealInExplorer(sha256) {
  if (!sha256) return;
  const result = await api(`/api/items/${sha256}/reveal-in-explorer`, { method: 'POST' });
  showToast(`已在文件资源管理器中定位：${(result.windowsPath || '').split('\\').pop() || '文件'}`);
}

function closeContextMenu() {
  if (!elements['context-menu'] || elements['context-menu'].hidden) return;
  elements['context-menu'].hidden = true;
  elements['context-menu'].replaceChildren();
}

function openContextMenu(clientX, clientY, item, list = []) {
  const menu = elements['context-menu'];
  if (!menu || !item) return;
  closeCardMenu();
  const nodes = [];
  const addAction = (label, handler) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'context-menu-item';
    btn.textContent = label;
    btn.addEventListener('click', () => { closeContextMenu(); guarded(handler); });
    nodes.push(btn);
  };
  const contextTrigger = document.elementFromPoint(clientX, clientY)?.closest('[data-sha]') || document.activeElement;
  if (!protectedOnScreen(item)) addAction('📂 在资源管理器中打开文件位置', () => revealInExplorer(item.sha256));
  if (!protectedOnScreen(item) && !isVideoItem(item)) {
    addAction('🖼️ 复制高清原图', () => copyOriginalImageToClipboard(item));
    addAction('🛡️ 复制去隐私图（已除 GPS/EXIF）', () => copySanitizedImageToClipboard(item));
    addAction('⬇️ 下载去隐私副本', () => downloadSanitizedImage(item));
  }
  addAction('🔍 沉浸大图预览', () => openLightbox(item, list.length ? list : [item], contextTrigger));
  addAction('🎨 找画面/画风相似的图', () => openVisualSimilarInGallery(item));
  if (state.view !== 'detail') {
    addAction('📄 打开完整详情页', () => openDetail(item));
  }
  const pathText = (item.paths && item.paths[0]) || item.relativePath || '';
  if (!protectedOnScreen(item) && pathText && navigator.clipboard) {
    addAction('📋 复制相对路径', async () => {
      await navigator.clipboard.writeText(pathText);
      showToast('已复制文件路径');
    });
  }
  for (const [action, label] of Object.entries(privacyMenuLabels)) {
    addAction(label, () => applyItemPrivacyAction(item, action));
  }
  if (manualPrivacyTag(item)) addAction('恢复自动', () => applyItemPrivacyAction(item, 'clear'));

  const sep = document.createElement('div'); sep.className = 'context-menu-sep';
  const lbl = document.createElement('div'); lbl.className = 'context-menu-label'; lbl.textContent = '一键改归大类';
  const catsBox = document.createElement('div'); catsBox.className = 'context-menu-cats';
  const cats = (state.config?.organization?.categories || []).slice(0, 8);
  for (const cat of cats) {
    const pill = document.createElement('button');
    pill.type = 'button';
    pill.className = 'context-menu-cat-pill';
    pill.textContent = cat.label;
    pill.addEventListener('click', () => {
      closeContextMenu();
      guarded(async () => {
        const result = await api('/api/review/fast-confirm', {
          method: 'POST',
          body: JSON.stringify({ sha256s: [item.sha256], category: cat.key, resolveReview: true })
        });
        if ((result.organizationUndo?.length || 0) + (result.reviewUndo?.length || 0) > 0) {
          pushUndo({ organizationUndo: result.organizationUndo || [], reviewUndo: result.reviewUndo || [] }, 'fast-confirm', `归入「${cat.label}」`);
        }
        showToast(`已归入「${cat.label}」`, false, { label: '撤销' });
        await Promise.all([
          loadOverview(), loadGallery(), refreshOrganizationViews(),
          state.detail?.sha256 === item.sha256 ? refreshDetailData() : Promise.resolve()
        ]);
      });
    });
    catsBox.append(pill);
  }
  nodes.push(sep, lbl, catsBox);
  menu.replaceChildren(...nodes);
  menu.hidden = false;
  const rect = menu.getBoundingClientRect();
  const left = Math.min(clientX, Math.max(8, window.innerWidth - rect.width - 10));
  const top = Math.min(clientY, Math.max(8, window.innerHeight - rect.height - 10));
  menu.style.left = `${left}px`;
  menu.style.top = `${top}px`;
}

elements['detail-reveal-explorer'].addEventListener('click', () => {
  if (state.detail) guarded(() => revealInExplorer(state.detail.sha256));
});
elements['detail-sanitized-download'].addEventListener('click', () => {
  if (state.detail) guarded(() => downloadSanitizedImage(state.detail));
});
elements['detail-live-play']?.addEventListener('click', () => {
  const item = state.detail;
  if (!item?.liveVideoSha256 || protectedOnScreen(item)) return;
  const btn = elements['detail-live-play'];
  const video = elements['detail-video'];
  const img = elements['detail-image'];
  const playing = btn.dataset.playing === '1';
  if (playing) {
    video.pause();
    video.removeAttribute('src');
    video.load();
    video.hidden = true;
    img.hidden = false;
    btn.dataset.playing = '0';
    btn.textContent = '▶ 实况 LIVE';
  } else {
    img.hidden = true;
    video.hidden = false;
    video.loop = true;
    video.src = `/original/${item.liveVideoSha256}?token=${encodeURIComponent(state.token)}`;
    video.play().catch(() => {});
    btn.dataset.playing = '1';
    btn.textContent = '⏹ 停止实况';
  }
});
elements['detail-viewer'].addEventListener('contextmenu', (event) => {
  if (event.shiftKey || !state.detail) return;
  event.preventDefault();
  const list = state.gallery.items.length ? state.gallery.items : [state.detail];
  openContextMenu(event.clientX, event.clientY, state.detail, list);
});
document.addEventListener('click', (event) => {
  if (!elements['context-menu'].hidden && !event.target.closest('#context-menu')) closeContextMenu();
});
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && !elements['context-menu'].hidden) closeContextMenu();
});


const colorBucketLabels = {
  red: '红', orange: '橙', yellow: '黄', green: '绿',
  cyan: '青', blue: '蓝', purple: '紫', pink: '粉', bw: '黑白灰'
};

async function openVisualSimilarInGallery(item) {
  if (!item?.sha256) return;
  const data = await api(`/api/items/${item.sha256}/visual-similar?limit=36`);
  if (!data.ready || !data.items?.length) {
    showToast('当前图片尚无画面向量或未找到相似项', true);
    return;
  }
  switchView('gallery');
  state.gallery.items = data.items;
  state.gallery.total = data.items.length;
  state.gallery.offset = 0;
  renderGallery();
  const label = (item.paths?.[0] || item.relativePath || item.sha256).split('/').pop();
  elements['gallery-title'].textContent = `画面相似：${label}`;
  elements['gallery-count'].textContent = `基于 SigLIP 2 画面向量找到 ${data.items.length} 张相似图片（点击刷新可返回正常图库）`;
}

async function moveExcludedBatchToCategory() {
  const data = state.batchTriage.data;
  const targetCat = elements['batch-move-target']?.value;
  if (!data || !targetCat) return;
  const excludedShas = (data.items || [])
    .filter((it) => state.batchTriage.excluded.has(it.sha256))
    .map((it) => it.sha256);
  if (!excludedShas.length) return;
  const result = await api('/api/review/fast-confirm', {
    method: 'POST',
    body: JSON.stringify({ sha256s: excludedShas, category: targetCat, resolveReview: true })
  });
  if ((result.organizationUndo?.length || 0) + (result.reviewUndo?.length || 0) > 0) {
    pushUndo({ organizationUndo: result.organizationUndo || [], reviewUndo: result.reviewUndo || [] }, 'fast-confirm', `转归「${categoryLabel(targetCat)}」(${excludedShas.length}张)`);
  }
  showToast(`已将 ${result.updated} 张排除项转归「${categoryLabel(targetCat)}」`, false, { label: '撤销' });
  await Promise.all([loadBatchSuggestions(), loadItems(0), loadOverview(), loadGallery(), refreshOrganizationViews()]);
}

document.querySelectorAll('[data-qf-color]').forEach((btn) => {
  btn.addEventListener('click', () => {
    const picked = btn.dataset.qfColor || '';
    state.gallery.color = state.gallery.color === picked ? '' : picked;
    syncQuickFilterRibbon();
    guarded(() => loadGallery(true));
  });
});
elements['gallery-save-smart'].addEventListener('click', () => guarded(async () => {
  const query = elements['gallery-search'].value.trim();
  if (!query) return;
  const name = query.slice(0, 24);
  await api('/api/smart-collections', {
    method: 'POST',
    body: JSON.stringify({ name, queryText: query, minScore: 0.06 })
  });
  showToast(`已存为智能主题「${name}」（可在分类相册顶部一键打开）`);
  await loadSmartCollections();
}));
elements['detail-visual-similar'].addEventListener('click', () => {
  if (state.detail) guarded(() => openVisualSimilarInGallery(state.detail));
});
elements['batch-move-btn'].addEventListener('click', () => guarded(moveExcludedBatchToCategory));


function draggedShasFromEvent(event) {
  if (Array.isArray(state.dragShas) && state.dragShas.length) return state.dragShas;
  const raw = event.dataTransfer?.getData('text/plain') || '';
  return raw.split(',').map((s) => s.trim()).filter((s) => /^[0-9a-f]{64}$/.test(s));
}

function bindCategoryDropTarget(node, categoryKey, label) {
  node.addEventListener('dragover', (event) => {
    if (!state.dragShas?.length) return;
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = 'move';
    node.classList.add('drop-target-active');
  });
  node.addEventListener('dragleave', () => node.classList.remove('drop-target-active'));
  node.addEventListener('drop', (event) => {
    event.preventDefault();
    node.classList.remove('drop-target-active');
    const shas = draggedShasFromEvent(event);
    state.dragShas = null;
    if (!shas.length) return;
    guarded(async () => {
      const result = await api('/api/review/fast-confirm', {
        method: 'POST',
        body: JSON.stringify({ sha256s: shas, category: categoryKey, resolveReview: true })
      });
      if ((result.organizationUndo?.length || 0) + (result.reviewUndo?.length || 0) > 0) {
        pushUndo(
          { organizationUndo: result.organizationUndo || [], reviewUndo: result.reviewUndo || [] },
          'fast-confirm',
          `拖放归入「${label}」(${shas.length}张)`
        );
      }
      for (const sha of shas) state.gallery.selected.delete(sha);
      showToast(`已拖放归入「${label}」：${result.updated} 张`, false, { label: '撤销' });
      await Promise.all([loadOverview(), loadGallery(), refreshOrganizationViews()]);
    });
  });
}

// Drop onto Privacy Blur sidebar button to mark dragged photos as private_self
elements['privacy-blur-toggle'].addEventListener('dragover', (event) => {
  if (!state.dragShas?.length) return;
  event.preventDefault();
  elements['privacy-blur-toggle'].classList.add('drop-target-active');
});
elements['privacy-blur-toggle'].addEventListener('dragleave', () => {
  elements['privacy-blur-toggle'].classList.remove('drop-target-active');
});
elements['privacy-blur-toggle'].addEventListener('drop', (event) => {
  event.preventDefault();
  elements['privacy-blur-toggle'].classList.remove('drop-target-active');
  const shas = draggedShasFromEvent(event);
  state.dragShas = null;
  if (!shas.length) return;
  guarded(async () => {
    await savePrivacyDecisions(shas, 'private_self');
    await Promise.all([loadGallery(), refreshOrganizationViews()]);
  });
});

// Right-click context menu on Immersive Lightbox & Review main image stage
elements['lightbox-canvas'].addEventListener('contextmenu', (event) => {
  if (event.shiftKey) return;
  const item = currentLightboxItem();
  if (!item) return;
  event.preventDefault();
  openContextMenu(event.clientX, event.clientY, item, state.lightbox.items);
});
elements['review-image-stage'].addEventListener('contextmenu', (event) => {
  if (event.shiftKey) return;
  const item = currentItem();
  if (!item) return;
  event.preventDefault();
  openContextMenu(event.clientX, event.clientY, item, state.items);
});


async function copyOriginalImageToClipboard(item) {
  if (!item?.sha256) return;
  if (!navigator.clipboard || typeof ClipboardItem === 'undefined') {
    showToast('当前浏览器不支持图片剪贴板写入', true);
    return;
  }
  showToast('正在准备高清原图…');
  const response = await fetch(`/original/${item.sha256}`, {
    headers: { 'X-Review-Token': state.token },
    cache: 'no-store'
  });
  if (!response.ok) throw new Error(`读取原图失败（${response.status}）`);
  const rawBlob = await response.blob();
  let pngBlob = rawBlob;
  if (rawBlob.type !== 'image/png') {
    const bitmap = await createImageBitmap(rawBlob);
    const canvas = document.createElement('canvas');
    canvas.width = bitmap.width;
    canvas.height = bitmap.height;
    const ctx = canvas.getContext('2d');
    ctx.drawImage(bitmap, 0, 0);
    bitmap.close?.();
    pngBlob = await new Promise((resolve, reject) => {
      canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error('PNG 转换失败'))), 'image/png');
    });
  }
  await navigator.clipboard.write([new ClipboardItem({ 'image/png': pngBlob })]);
  showToast('已复制高清原图到剪贴板');
}

async function copySanitizedImageToClipboard(item) {
  if (!item?.sha256) return;
  if (!navigator.clipboard || typeof ClipboardItem === 'undefined') {
    showToast('当前浏览器不支持图片剪贴板写入', true);
    return;
  }
  showToast('正在生成去隐私副本（剥离 GPS/EXIF）…');
  const response = await fetch(`/sanitized/${item.sha256}?format=png`, {
    headers: { 'X-Review-Token': state.token },
    cache: 'no-store'
  });
  if (!response.ok) throw new Error(`生成去隐私图失败（${response.status}）`);
  const pngBlob = await response.blob();
  await navigator.clipboard.write([new ClipboardItem({ 'image/png': pngBlob })]);
  showToast('已复制去隐私图到剪贴板（已剥离 GPS/EXIF）');
}

async function downloadSanitizedImage(item) {
  if (!item?.sha256) return;
  showToast('正在生成去隐私副本…');
  const response = await fetch(`/sanitized/${item.sha256}?format=jpg&download=1`, {
    headers: { 'X-Review-Token': state.token },
    cache: 'no-store'
  });
  if (!response.ok) throw new Error(`下载去隐私图失败（${response.status}）`);
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${item.sha256.slice(0, 12)}_clean.jpg`;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
  showToast('已下载去隐私副本（原图未改动）');
}

function openLocationInGallery(locationLabel) {
  switchView('gallery');
  setGalleryClassification('all', { reload: false });
  if (elements['gallery-location']) {
    const exists = Array.from(elements['gallery-location'].options).some((o) => o.value === locationLabel);
    if (!exists && locationLabel) {
      const opt = document.createElement('option');
      opt.value = locationLabel;
      opt.textContent = locationLabel;
      elements['gallery-location'].append(opt);
    }
    elements['gallery-location'].value = locationLabel || '';
  }
  guarded(() => loadGallery(true));
}

function openCameraInGallery(cameraModel) {
  switchView('gallery');
  setGalleryClassification('all', { reload: false });
  if (elements['gallery-camera']) {
    const exists = Array.from(elements['gallery-camera'].options).some((o) => o.value === cameraModel);
    if (!exists && cameraModel) {
      const opt = document.createElement('option');
      opt.value = cameraModel;
      opt.textContent = cameraModel;
      elements['gallery-camera'].append(opt);
    }
    elements['gallery-camera'].value = cameraModel || '';
  }
  guarded(() => loadGallery(true));
}

const placesNavState = { tree: [], gpsCount: 0, country: '', region: '' };

function mergeDateRange(target, minDate, maxDate) {
  if (minDate && (!target.minDate || minDate < target.minDate)) target.minDate = minDate;
  if (maxDate && (!target.maxDate || maxDate > target.maxDate)) target.maxDate = maxDate;
}

function buildPlacesHierarchy(places) {
  const countryMap = new Map();
  for (const p of places || []) {
    const countryName = (p.countryName || p.locationLabel || '未知地区').trim();
    const admin1 = (p.admin1 || '').trim();
    const city = (p.city || '').trim();
    let country = countryMap.get(countryName);
    if (!country) {
      country = {
        name: countryName,
        value: countryName,
        count: 0,
        ...p.countryCover,
        minDate: p.minDate || '',
        maxDate: p.maxDate || '',
        regionsMap: new Map()
      };
      countryMap.set(countryName, country);
    }
    country.count += Number(p.count || 0);
    mergeDateRange(country, p.minDate, p.maxDate);

    const regionKey = admin1 && admin1 !== countryName ? admin1 : (city || countryName);
    const regionValue = regionKey === countryName ? countryName : `${countryName} · ${regionKey}`;
    let region = country.regionsMap.get(regionKey);
    if (!region) {
      region = {
        name: regionKey,
        value: regionValue,
        count: 0,
        ...p.regionCover,
        minDate: p.minDate || '',
        maxDate: p.maxDate || '',
        cities: []
      };
      country.regionsMap.set(regionKey, region);
    }
    region.count += Number(p.count || 0);
    mergeDateRange(region, p.minDate, p.maxDate);
    if (p.locationLabel && p.locationLabel !== regionValue) {
      region.cities.push({
        name: city || p.locationLabel.split(' · ').slice(-1)[0],
        value: p.locationLabel,
        count: Number(p.count || 0),
        coverSha256: p.coverSha256 || '',
        coverSensitive: p.coverSensitive,
        minDate: p.minDate || '',
        maxDate: p.maxDate || ''
      });
    }
  }
  const countries = Array.from(countryMap.values()).map(({ regionsMap, ...country }) => {
    const regions = Array.from(regionsMap.values())
      .map((r) => ({ ...r, cities: r.cities.sort((a, b) => b.count - a.count) }))
      .sort((a, b) => b.count - a.count);
    return { ...country, regions };
  });
  return countries.sort((a, b) => b.count - a.count);
}

function populateLocationDropdown(tree) {
  const select = elements['gallery-location'];
  if (!select) return;
  const prev = select.value;
  const nodes = [new Option('全部地点', '')];
  for (const country of tree) {
    const group = document.createElement('optgroup');
    group.label = `${country.name} (${country.count})`;
    group.append(new Option(`${country.name}（全部 · ${country.count}）`, country.value));
    for (const region of country.regions) {
      if (region.value !== country.value) {
        const regLabel = region.cities.length
          ? `├─ ${region.name}（全部 · ${region.count}）`
          : `├─ ${region.name} (${region.count})`;
        group.append(new Option(regLabel, region.value));
      }
      for (const city of region.cities) {
        group.append(new Option(`│　· ${city.name} (${city.count})`, city.value));
      }
    }
    nodes.push(group);
  }
  select.replaceChildren(...nodes);
  selectRouteValue('gallery-location', prev);
}

function appendPlaceCover(card, entry) {
  if (!entry.coverSha256) return;
  const cover = document.createElement('span');
  cover.className = 'place-card-cover';
  cover.classList.toggle('is-sensitive', entry.coverSensitive !== false);
  const img = document.createElement('img');
  img.loading = 'lazy';
  img.alt = '';
  img.src = thumbUrl(entry.coverSha256);
  cover.append(img);
  card.append(cover);
}

function renderPlacesDrilldown() {
  const section = elements['places-section'];
  const grid = elements['places-grid'];
  const crumbBar = elements['places-breadcrumb'];
  if (!section || !grid || !crumbBar) return;
  const tree = placesNavState.tree || [];
  section.hidden = tree.length === 0;
  if (!tree.length) return;

  const activeCountry = tree.find((c) => c.name === placesNavState.country) || null;
  const activeRegion = activeCountry
    ? (activeCountry.regions.find((r) => r.name === placesNavState.region) || null)
    : null;

  if (elements['places-summary']) {
    const totalRegions = tree.reduce((sum, c) => sum + c.regions.length, 0);
    elements['places-summary'].textContent = `${tree.length} 个国家/地区 · ${totalRegions} 个省市 · 共 ${placesNavState.gpsCount} 张含定位照片`;
  }

  // Breadcrumb bar
  const crumbs = [];
  const rootBtn = document.createElement('button');
  rootBtn.type = 'button';
  rootBtn.className = `places-crumb-btn${!activeCountry ? ' active' : ''}`;
  rootBtn.textContent = '全部大地点';
  rootBtn.addEventListener('click', () => {
    placesNavState.country = '';
    placesNavState.region = '';
    renderPlacesDrilldown();
  });
  crumbs.push(rootBtn);

  if (activeCountry) {
    const sep1 = document.createElement('span'); sep1.className = 'places-crumb-sep'; sep1.textContent = '›';
    const cBtn = document.createElement('button');
    cBtn.type = 'button';
    cBtn.className = `places-crumb-btn place-privacy-masked${!activeRegion ? ' active' : ''}`;
    cBtn.textContent = `${activeCountry.name} (${activeCountry.count})`;
    cBtn.addEventListener('click', () => {
      placesNavState.region = '';
      renderPlacesDrilldown();
    });
    crumbs.push(sep1, cBtn);
  }
  if (activeRegion) {
    const sep2 = document.createElement('span'); sep2.className = 'places-crumb-sep'; sep2.textContent = '›';
    const rBtn = document.createElement('button');
    rBtn.type = 'button';
    rBtn.className = 'places-crumb-btn place-privacy-masked active';
    rBtn.textContent = `${activeRegion.name} (${activeRegion.count})`;
    crumbs.push(sep2, rBtn);
  }

  const currentScope = activeRegion || activeCountry;
  if (currentScope) {
    const openAll = document.createElement('button');
    openAll.type = 'button';
    openAll.className = 'quiet places-open-all-btn';
    openAll.textContent = `在图库查看「${currentScope.name}」全部 ${currentScope.count} 张 →`;
    openAll.addEventListener('click', () => openLocationInGallery(currentScope.value));
    crumbs.push(openAll);
  }
  crumbBar.replaceChildren(...crumbs);

  // Cards for current level
  let items = [];
  if (!activeCountry) {
    items = tree.map((c) => ({
      title: c.name,
      sub: `${c.regions.length} 个子地区`,
      count: c.count,
      coverSha256: c.coverSha256,
      coverSensitive: c.coverSensitive,
      minDate: c.minDate,
      maxDate: c.maxDate,
      onClick: () => {
        if (c.regions.length <= 1 && (!c.regions[0] || !c.regions[0].cities.length)) {
          openLocationInGallery(c.value);
        } else {
          placesNavState.country = c.name;
          placesNavState.region = '';
          renderPlacesDrilldown();
        }
      }
    }));
  } else if (!activeRegion) {
    items = activeCountry.regions.map((r) => ({
      title: r.name,
      sub: r.cities.length ? `${r.cities.length} 个小地点 ›` : '点击查看照片',
      count: r.count,
      coverSha256: r.coverSha256,
      coverSensitive: r.coverSensitive,
      minDate: r.minDate,
      maxDate: r.maxDate,
      onClick: () => {
        if (r.cities.length > 0) {
          placesNavState.region = r.name;
          renderPlacesDrilldown();
        } else {
          openLocationInGallery(r.value);
        }
      }
    }));
  } else {
    items = activeRegion.cities.map((city) => ({
      title: city.name,
      sub: '点击查看照片',
      count: city.count,
      coverSha256: city.coverSha256,
      coverSensitive: city.coverSensitive,
      minDate: city.minDate,
      maxDate: city.maxDate,
      onClick: () => openLocationInGallery(city.value)
    }));
  }

  grid.replaceChildren(...items.map((entry) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'place-card';
    appendPlaceCover(btn, entry);
    const body = document.createElement('div'); body.className = 'place-card-body';
    const title = document.createElement('span');
    title.className = 'place-card-title place-privacy-masked';
    title.textContent = entry.title;
    const meta = document.createElement('span');
    meta.className = 'place-card-meta';
    const span = entry.minDate && entry.maxDate && entry.minDate !== entry.maxDate
      ? ` · ${entry.minDate.slice(0, 7)}~${entry.maxDate.slice(0, 7)}`
      : (entry.maxDate ? ` · ${entry.maxDate.slice(0, 7)}` : '');
    meta.textContent = `${entry.count} 张${span}${entry.sub ? ` · ${entry.sub}` : ''}`;
    body.append(title, meta);
    btn.append(body);
    btn.addEventListener('click', entry.onClick);
    return btn;
  }));
}

async function loadEvents() {
  if (!elements['events-section']) return;
  try {
    const data = await api('/api/events');
    const events = data.events || [];
    if (!events.length) {
      elements['events-section'].hidden = true;
      return;
    }
    elements['events-section'].hidden = false;
    elements['events-summary'].textContent = `找到 ${events.length} 段旅行与生活回忆`;
    elements['events-grid'].replaceChildren(...events.map((ev) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'place-card event-card';
      appendPlaceCover(btn, ev);
      const body = document.createElement('div'); body.className = 'place-card-body';
      const title = document.createElement('span');
      title.className = 'place-card-title place-privacy-masked';
      title.textContent = ev.title;
      const meta = document.createElement('span');
      meta.className = 'place-card-meta';
      meta.textContent = `${ev.count} 张 · ${ev.startDate} ~ ${ev.endDate}（${ev.days} 天）`;
      body.append(title, meta);
      btn.append(body);
      btn.addEventListener('click', () => {
        switchView('gallery');
        setGalleryClassification('all', { reload: false });
        state.gallery.date = { source: 'metadata', year: ev.year, month: ev.month, unknown: false };
        elements['gallery-date'].value = `${ev.year}-${ev.month}`;
        if (ev.country) elements['gallery-location'].value = ev.country;
        guarded(() => loadGallery(true));
      });
      return btn;
    }));
  } catch (error) {
    if (error?.name !== 'AbortError') elements['events-section'].hidden = true;
  }
}

let people = [];

async function loadPeople() {
  try {
    const data = await api('/api/people');
    people = data.clusters || [];
    renderPeople();
  } catch (error) {
    if (error?.name === 'AbortError') return;
    elements['people-summary'].textContent = '暂时无法读取人物，请稍后再试';
    throw error;
  }
}

function renderPeople() {
  people.sort((a, b) => Number(b.isPinned) - Number(a.isPinned)
    || (b.photoCount ?? b.faceCount) - (a.photoCount ?? a.faceCount) || a.id - b.id);
  const visible = people.filter((person) => !person.isHidden);
  const pinned = visible.filter((person) => person.isPinned);
  elements['people-summary'].textContent = visible.length ? `共 ${visible.length} 位人物` : '暂无显示的人物';
  elements['people-pinned-empty'].hidden = pinned.length > 0;
  elements['people-grid'].replaceChildren(...pinned.map(personCard));
  renderPeopleGroup('other');
  renderPeopleGroup('hidden');
}

function renderPeopleGroup(group) {
  const hidden = group === 'hidden';
  const list = people.filter((person) => hidden ? person.isHidden : !person.isHidden && !person.isPinned);
  const details = elements[`people-${group}`];
  details.hidden = hidden && list.length === 0;
  const label = hidden ? '已隐藏人物' : '其他未标记人物';
  elements[`people-${group}-summary`].textContent = `${label}（${list.length} 位）`;
  elements[`people-${group}-grid`].replaceChildren(...(details.open ? list.map(personCard) : []));
}

function personCard(person) {
  const card = document.createElement('article');
  card.className = 'person-card';
  const open = document.createElement(person.isHidden ? 'div' : 'button');
  open.className = 'person-open';
  const avatar = document.createElement(person.coverUrl && !person.isHidden ? 'img' : 'span');
  avatar.className = 'person-avatar';
  if (avatar.tagName === 'IMG') {
    avatar.loading = 'lazy';
    avatar.decoding = 'async';
    avatar.alt = '';
    avatar.src = `${person.coverUrl}?token=${encodeURIComponent(state.token)}`;
  } else {
    avatar.textContent = '人';
    avatar.setAttribute('aria-hidden', 'true');
  }
  const name = document.createElement('span');
  name.className = 'person-name';
  name.textContent = person.name;
  const count = document.createElement('span');
  count.className = 'person-count';
  count.textContent = `${person.photoCount ?? person.faceCount} 张照片`;
  open.append(avatar, name, count);
  if (!person.isHidden) {
    open.type = 'button';
    open.addEventListener('click', () => openPersonAlbum(person));
  }

  const actions = document.createElement('div');
  actions.className = 'person-actions';
  const addAction = (label, handler) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'quiet';
    button.textContent = label;
    button.addEventListener('click', () => guarded(async () => {
      for (const action of actions.children) action.disabled = true;
      try { await handler(); } finally {
        for (const action of actions.children) action.disabled = false;
      }
    }));
    actions.append(button);
  };
  const update = async (action, body) => {
    const result = await api(`/api/people/${person.id}/${action}`, {
      method: 'POST', body: JSON.stringify(body)
    });
    Object.assign(person, result);
    renderPeople();
  };
  if (person.isHidden) {
    addAction('恢复显示', () => update('hide', { hidden: false }));
  } else {
    addAction(person.isPinned ? '★ 取消重要' : '☆ 设为重要', () => update('pin', { pinned: !person.isPinned }));
    addAction('改名', () => {
      const next = prompt('请输入人物名称', person.name)?.trim();
      if (next && next !== person.name) return update('rename', { name: next });
    });
    addAction('隐藏', () => update('hide', { hidden: true }));
  }
  card.append(open, actions);
  return card;
}

function openPersonAlbum(person) {
  clearTimeout(elements['gallery-search'].timer);
  resetGalleryFilters();
  state.gallery.personId = String(person.id);
  state.gallery.personName = person.name;
  setGallerySearchMode('keyword', { reload: false });
  state.gallery.items = [];
  state.gallery.total = 0;
  switchView('gallery');
  window.scrollTo(0, 0);
  guarded(() => loadGallery(true));
}

for (const group of ['other', 'hidden']) {
  elements[`people-${group}`].addEventListener('toggle', () => {
    if (state.view === 'people') renderPeopleGroup(group);
  });
}

async function loadPlaces() {
  try {
    const data = await api('/api/places');
    const places = data.places || [];
    const cameras = data.cameras || [];
    const sourceApps = data.sourceApps || [];
    const tree = buildPlacesHierarchy(places);
    placesNavState.tree = tree;
    placesNavState.gpsCount = Number(data.gpsCount || 0);
    populateLocationDropdown(tree);
    if (elements['gallery-camera']) {
      const prev = elements['gallery-camera'].value;
      const opts = [new Option('全部设备', '')];
      for (const c of cameras) opts.push(new Option(`${c.cameraModel} (${c.count})`, c.cameraModel));
      elements['gallery-camera'].replaceChildren(...opts);
      selectRouteValue('gallery-camera', prev);
    }
    if (elements['gallery-source-app']) {
      const prev = elements['gallery-source-app'].value;
      const opts = [new Option('全部来源', '')];
      for (const a of sourceApps) opts.push(new Option(`${a.sourceApp} (${a.count})`, a.sourceApp));
      if (!opts.some((option) => option.value === '相机')) opts.push(new Option('相机', '相机'));
      elements['gallery-source-app'].replaceChildren(...opts);
      selectRouteValue('gallery-source-app', prev);
      syncQuickFilterRibbon();
    }
    renderPlacesDrilldown();
  } catch (_) {
    // Graceful fallback if places endpoint not yet available
  }
}

for (const filterId of ['gallery-location', 'gallery-camera', 'gallery-source-app', 'gallery-gps']) {
  elements[filterId]?.addEventListener('change', () => {
    syncQuickFilterRibbon();
    guarded(() => loadGallery(true));
  });
}

function findItemBySha(sha) {
  if (!sha) return { item: null, list: [] };
  if (state.lightbox.open) {
    const cur = currentLightboxItem();
    if (cur?.sha256 === sha) return { item: cur, list: state.lightbox.items };
  }
  if (state.detail?.sha256 === sha) {
    return { item: state.detail, list: state.gallery.items.length ? state.gallery.items : [state.detail] };
  }
  const pools = [
    state.gallery.items,
    state.albums.items,
    state.organize.items,
    state.items,
    state.batchTriage?.data?.items,
    state.archive?.items
  ];
  for (const pool of pools) {
    if (!Array.isArray(pool)) continue;
    const hit = pool.find((x) => x?.sha256 === sha);
    if (hit) return { item: hit, list: pool };
  }
  for (const group of (state.duplicates?.groups || [])) {
    const hit = (group.items || []).find((x) => x?.sha256 === sha);
    if (hit) {
      const normalized = group.items.map((x) => ({ ...x, paths: x.paths || [x.relativePath || x.sha256] }));
      return { item: normalized.find((x) => x.sha256 === sha) || hit, list: normalized };
    }
  }
  return { item: { sha256: sha, paths: [sha] }, list: [] };
}

document.addEventListener('contextmenu', (event) => {
  if (event.shiftKey || event.defaultPrevented) return;
  if (event.target.closest('input, textarea, select, #context-menu')) return;
  let sha = '';
  const shaHost = event.target.closest('[data-sha]');
  if (shaHost) {
    sha = shaHost.dataset.sha || '';
  } else if (event.target.closest('#detail-viewer') && state.detail?.sha256) {
    sha = state.detail.sha256;
  } else if (event.target.closest('#lightbox-canvas') && currentLightboxItem()?.sha256) {
    sha = currentLightboxItem().sha256;
  } else if (event.target.closest('#review-image-stage') && currentItem()?.sha256) {
    sha = currentItem().sha256;
  } else if (event.target.tagName === 'IMG' && event.target.src) {
    const m = event.target.src.match(/\/(?:thumb|original)\/([0-9a-f]{64})/);
    if (m) sha = m[1];
  }
  if (!/^[0-9a-f]{64}$/.test(sha)) return;
  event.preventDefault();
  const { item, list } = findItemBySha(sha);
  if (item) openContextMenu(event.clientX, event.clientY, item, list);
});

async function initialize() {
  if (location.protocol === 'file:') throw new Error('请运行 make review，并使用 http://127.0.0.1:8910；不能直接打开 index.html。');
  const query = new URLSearchParams(location.search); const requestedDetail = query.get('detail') || '';
  const metaToken = document.querySelector('meta[name="review-token"]')?.content || '';
  state.token = query.get('token') || metaToken || sessionStorage.getItem('image-library-review-token') || '';
  if (!state.token) throw new Error('缺少本地令牌，请重新运行 make review。');
  sessionStorage.setItem('image-library-review-token', state.token);
  state.config = await api('/api/config'); state.taxonomy = state.config.taxonomy; populateConfig(); buildForm();
  loadSavedViews(); renderSavedViews();
  applyAdvancedPanel(localStorage.getItem(advancedPanelKey) === '1');
  elements['review-auto-advance'].checked = localStorage.getItem(autoAdvanceKey) !== '0';
  const savedPageSize = Number(localStorage.getItem(pageSizeKey));
  if (pageSizes.includes(savedPageSize)) {
    state.gallery.limit = savedPageSize;
  }
  elements['gallery-page-size'].value = String(state.gallery.limit);
  applyTheme(localStorage.getItem(themeKey) || 'graphite');
  applyPrivacyBlur(localStorage.getItem(privacyBlurKey) !== '0', { silent: true });
  applyGridFit(localStorage.getItem(gridFitKey));
  applyThumbDensity(localStorage.getItem(thumbDensityKey) || 'medium');
  applyInfoDensity(localStorage.getItem(infoDensityKey) || 'standard');
  state.gallery.hideUnanalyzed = readHideUnanalyzedPreference();
  renderHideUnanalyzedUI();
  renderGalleryScopeUI();
  renderActiveFilters();
  state.albumTimer = setTimeout(refreshAlbums, 5000);
  await loadEvidenceFacets().catch(() => {});
  // Optional views must not prevent the main gallery from opening.
  const supportsOrganization = Boolean(state.config.organization);
  document.querySelectorAll('[data-view="organize"], [data-view="albums"], [data-view="output"]').forEach((button) => {
    button.hidden = !supportsOrganization;
  });
  const snapshot = history.state?.app === appHistoryKey ? history.state : null;
  applySpace(routeSpace(query));
  const view = restoreRoute(query, snapshot?.view === 'detail' ? snapshot.origin : snapshot);
  routeReady = true;
  if (requestedDetail && /^[0-9a-f]{64}$/.test(requestedDetail)) {
    const url = routeURL();
    url.searchParams.set('detail', requestedDetail);
    history.replaceState({
      app: appHistoryKey, view: 'detail', sha256: requestedDetail,
      origin: snapshot?.origin || viewHistorySnapshot(), returnToEntry: Boolean(snapshot?.returnToEntry)
    }, '', url);
    if (!await loadRoutedDetail(requestedDetail, window.location.href)) {
      writeRoute(true);
      guarded(() => loadNavigationView(view, false));
    }
  } else {
    writeRoute(true);
    guarded(async () => {
      await loadNavigationView(view, false);
      restoreBrowsePosition(snapshot);
    });
  }
  const secondaryLoads = [loadSpaceSidebar(view), loadQueueOverview(), loadArchiveBatches(), pollJob()];
  if (view !== 'review') secondaryLoads.push(loadItems());
  if (view !== 'tasks') secondaryLoads.push(loadFailures(), loadJobHistory());
  await Promise.allSettled(secondaryLoads);

}

initialize().catch((error) => { console.error('image-library console initialize failed', error && error.stack ? error.stack : String(error)); document.querySelectorAll('.view').forEach((view) => { view.hidden = true; }); const failure = document.createElement('main'); failure.className = 'fatal-error'; const title = document.createElement('h2'); title.textContent = '无法连接本地图库服务'; const message = document.createElement('p'); message.textContent = error.message; failure.append(title, message); document.body.append(failure); });

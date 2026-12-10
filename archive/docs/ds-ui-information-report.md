# DeepSeek UI 第三轮报告：隐藏未分析与信息密度

日期：2026-09-27。执行模型：`deepseek/deepseek-flash`（单线顺序完成，未派子 agent）。工单见 `archive/docs/ds-ui-information-workorder.md`；前两轮成果见 `archive/docs/ds-ui-refinement-report.md` 与 `archive/docs/ds-ui-redesign-report.md`。本轮沿前两轮未提交改动继续，**未 reset/checkout 覆盖**。

本轮**未提交、未推送、未改全局/仓库 Git 身份、未运行真实模型、未访问真实库/私人图片/数据库、未调用真实写接口、未重启现有服务、未操作原图**。所有验证使用合成数据；浏览器验证用 Playwright + 合成 mock API，绝不连接真实图库。

## 一、真实分析完成判定（先查 schema，再统一实现）

检查了真实 schema（`wsl/catalog.py`）：

- 基础分类成功写在 `assets.classification_status = 'classified'`（同时决定聚合出的 `content_status`）。
- 专项内容分析写在 `specialized_analysis`，每行有 `analysis_kind`（`wd_tagger`、`text_safety_ocr`、`text_safety_semantics`、`text_privacy_semantics`、`general_dense_tagger`、`important_tag_summary`、`adult_semantic_captioner`、`explicit_region_detector`、`nsfw_image_classifier`、`general_vision_classifier`）和 `status ∈ ('succeeded','error')`。
- 仅元数据在 `asset_metadata`，感知 hash 在 `perceptual_hashes`，缩略图在预览目录 —— 都不是内容分析。
- 现有 `/api/gallery` 与 `/api/organization` 查询都不涉及上述“是否已分析”判定。

统一判定（`catalog.analyzed_or_unsupported_condition`，只读 SQL 谓词）：

```
content_status IN ('classified', 'unsupported')
OR EXISTS (SELECT 1 FROM specialized_analysis sk
           WHERE sk.source_id = <asset>.source_id AND sk.sha256 = <asset>.sha256
             AND sk.status = 'succeeded')
```

解释与工单一致：

- 有任一**有效基础分类**（`classified`）→ 保留。
- 有任一**成功专项分析**（`status='succeeded'`）→ 保留；**包括成功 OCR 但没有识别到文字**的 `text_safety_ocr` 成功记录。
- `unsupported`（视频或现有明确不支持类型）**始终保留**，不会因“不支持分析”被永久隐去；未知失败不会被当作视频。
- **失败 / 排队**记录不算（`error`、无成功记录）；**仅 metadata / 感知 hash / 缩略图**不算。
- **未用“是否有建议 / 是否有标签”替代分析完成**；人工未分类/已分类与分析完成是独立轴（判定只看分析记录，不看组织状态）。

落地位置（均为只读查询，无写入、无 N+1）：

- `wsl/catalog.py`：新增 `analyzed_or_unsupported_condition(content_alias, asset_alias)`；`query_organization(..., hide_unanalyzed=False)` 追加该条件。
- `wsl/review_server.py`：`ReviewStore.list_gallery(..., hide_unanalyzed=False)` 与 `list_organization(..., hide_unanalyzed=False)` 透传；路由 `/api/gallery`、`/api/organization` 解析 `hideUnanalyzed=1`。
- 判定在数据库端完成，`total`、`LIMIT/OFFSET`、`shaOnly`（选择当前筛选全部）共用同一 `WHERE`，因此全结果集过滤、分页与跨页选取天然一致。

## 二、三项完成情况

### 1 隐藏未分析 — 完成

- 顶栏新增可直接切换的 `#gallery-hide-unanalyzed`，默认关闭；分类相册顶栏也提供 `#album-hide-unanalyzed`，二者同源。
- 偏好按库隔离：`localStorage` 键 `image-library-console-hide-unanalyzed:<config.library>`；刷新、详情返回、视图切换均保留。
- 启用后显示轻量提示 `#gallery-hide-hint` / `#album-hide-hint`：“已隐藏未分析内容” + 一键“显示全部”；有批量选择时提示“已选 N 张仍参与批量操作”，并出现“清除所选”按钮。
- 仅浏览过滤：不改组织状态、数据库、任务默认范围、原图与输出语义。
- 全结果集过滤：`galleryParams()` / `loadAlbums()` 发送 `hideUnanalyzed=1`，`total`、分页、筛选交集、`selectAllFiltered`（`shaOnly`）一致；不在当前页数组里 `filter`。
- 切换隐藏时重置 `offset`（图库与相册都置 0）；**不清空已选择项**，批量动作仍只针对用户明确选中的对象，不偷偷增加。
- 选中未分析项后开启隐藏：选择保留，提示可清除；`选择当前筛选全部` 只加入过滤后的集合。
- 0 结果可恢复：隐藏 + 仅命中未分析项的搜索会显示空态，关闭隐藏即恢复。

### 2 信息：简洁 / 标准 / 详细 — 完成

- 顶栏新增独立控件 `data-info-density="concise|standard|detailed"`（名称“简洁/标准/详细”，**不复用缩略图“小/中/大”**），默认标准，`localStorage` 记住偏好。
- 与缩略图三档完全独立：逻辑只切换 `body.info-*` 类与卡片文字，`--thumb-width` / 每页数量 / 筛选 / 选择不受影响；图库、待整理、分类相册复用同一 `renderItemCard`。
- 简洁：图片 + 有意义的类别；无有效建议的占位类别省去；视频/私密/冲突/需复核等徽标保留。
- 标准：类别、一条可读摘要（CSS 两行截断）或最多 3 个关键标签、部分分析状态（“已有部分结果”/“分析完成”）。
- 详细：标准信息 + 日期与文件名（`textContent`，缺失不编造）+ 各内容分析项目完成状态（如“RAM++ · 已完成 · WD · 失败 · OCR · 需重跑”）；模型分数/SHA 不上首屏，卡片省略菜单仍可达。
- 字段不存在不留厚空白、不填一排未知（`.card-line:empty` 收敛空行；分析列表跳过 `not_run`）。
- 数据全部来自现有列表 projection（`analysisStates`/`summary`/`classifiedAt`/`paths`），**不批量读取原图、不新增分析任务、无每卡 N+1 请求**。正文 13–14px、辅助 12–13px。

### 3 文案与重复状态 — 完成

- 未分类视图不再逐卡重复黄色“未分类”；无有效建议改为中性“暂无分类建议”（`.chip.tone-none`），简洁档直接省略。
- 有建议显示“建议 · 截图”等；人工结果显示“绘画 · 已确认”；归档显示“归档 · X”。
- fallback“其他/未知”不再伪装成模型建议（`meaningfulCategoryLabel` 过滤）。
- 部分分析用“已有部分结果”，详细档才展开具体完成项目（`cardAnalysisSummary` / `cardAnalysisDetailRows`）。
- 人工结果与模型建议区分保留；私密/视频/冲突/需复核徽标与可访问名称（`aria-label`、`title`）均保留。

## 三、改动文件

| 文件 | 内容 |
| --- | --- |
| `wsl/catalog.py` | 新增只读判定谓词与 `query_organization(hide_unanalyzed=...)` |
| `wsl/review_server.py` | `list_gallery` / `list_organization` 透传 `hide_unanalyzed`；路由解析 `hideUnanalyzed` |
| `archive/review-ui-v1/index.html` | 信息密度三档、图库与相册隐藏未分析切换、轻量提示条；静态版本号 `styles.css?v=15`、`app.js?v=28` |
| `archive/review-ui-v1/styles.css` | `.info-density`、`.filter-hint`、卡片信息块/摘要/标签/元信息/状态、`.chip.tone-none`、窄屏适配 |
| `archive/review-ui-v1/app.js` | 信息密度状态与渲染、隐藏未分析状态/偏好/请求参数/提示、卡片文案与信息分层、历史快照 |
| `tests/test_catalog.py` | 新增两条合成 DB 测试：图库与相册的隐藏过滤、分页 total 与筛选交集 |
| `tests/test_ui_structure.cjs` | 更新卡片文案断言；新增信息密度/分析状态/关键标签纯函数与结构契约 |
| `tests/browser_smoke.py` | 扩展合成 fixture（未分析/部分/全部/空 OCR/失败/unsupported/人工已分类未分析）与 97 项浏览器验收 |
| `tests/run.ps1` | 新增 8 条静态契约断言（信息密度、隐藏未分析、按库偏好、只读参数） |
| `archive/docs/ds-ui-information-report.md` | 本报告 |

未修改：数据库 schema、后端业务语义、分类/输出语义、其他文档、Windows 旧副本。工作区既有的无关未提交改动原样保留。

## 四、验证命令与结果（实际执行）

环境：Windows PowerShell 7.6.5 / Node v24.18.0 / Python 3.13.5 / Playwright（全局解释器）。

- `node --check archive/review-ui-v1/app.js` — 通过。
- `node tests/test_ui_structure.cjs` — `UI structure and selection behavior checks passed`。
- `node tests/test_bootstrap.cjs` — `Bootstrap regression checks passed`。
- `python tests/browser_smoke.py`（Playwright headless Chromium + 合成 mock API）— **97 checks, 0 failed**。覆盖 1440×900、1280×800、760×900、按库偏好上下文：
  - 命名空间过滤下 12→10 项、未分析项消失、unsupported 视频与成功空 OCR/基础分类保留、失败项隐藏、提示条与“显示全部”；
  - 选择跨隐藏切换保留、`选择当前筛选全部` 只在过滤集合内（10 张）、隐藏下可清空隐藏选择；
  - 0 结果空态可恢复；
  - 信息三档：简洁省去占位类别且无信息块、详细显示项目级状态与日期/文件名、标准显示摘要与“已有部分结果”，全程 `--thumb-width` 不变；
  - 相册隐藏 12→10 项与恢复；
  - 按库偏好键 `…hide-unanalyzed:<库名>`、切换库默认关闭、恢复原库仍开启、信息密度跨刷新保留；
  - 既有回归（范围/分页/200 上限/菜单焦点/详情/窄屏不溢出）全部通过。
- `pwsh -NoProfile -ExecutionPolicy Bypass -File tests/run.ps1` — **577 passed, 0 failed**（含 Python `unittest discover` 136 项，14 skipped）。
- `git diff --check` — 退出码 0；仅既有文档/文件的 CRLF 提示，与本次改动无关。

## 五、限制与未验收项

- **未做真实库视觉验收**：本轮浏览器验收全部使用合成 mock 数据，未连接 `127.0.0.1:8910` 的真实图库，未查看真实照片/HEIC/视频封面。
- **分类相册的详细档不含逐模型完成状态**：`/api/organization` 的 projection 不携带 `analysisStates`。为避免每卡 N+1，详细档在相册只显示类别、摘要、日期与文件名；图库卡片完整显示项目级状态。若需要相册也显示，建议后续给 organization projection 增加一次批量只读投影（非本轮范围）。
- **全库计数不随隐藏变化**：侧栏“全库分类”与 `/api/organization/counts` 仍是全库口径（第二轮已明确标注“全库分类”）；隐藏只作用于列表的 `total`/分页/筛选/选取。
- **按库隔离用库名**：键基于 `config.library`。若两个图片库配置了相同库名，会共享该偏好。
- **信息密度偏好为全局**：工单只要求隐藏未分析按库隔离、信息密度“记住偏好”，故信息密度用单一全局键。
- 浏览器脚本仍依赖本机全局 Python Playwright，未加入 `tests/run.ps1`，避免把可选浏览器环境变成硬依赖。
- 760px 仅验证结构与横向不溢出、控件可达，未做视觉截图对比；未在真实触屏设备点按验证。
- 未运行模型、未重启后台服务、未访问原图；原始三档缩略图尺寸与既有交互回归由前两轮报告继续有效。

本轮保持可审阅的未提交 diff，未提交、未推送，也未声称用户已满意或经其他模型审查。

# DS 后端完善五任务报告

> 说明：本报告仅记录原后端五项的后台细项，对应新队列的第 1/2 项，**不代表新五项已完成**；
> 监督 2026-09-27 21:26/21:31/21:36 指出的诊断、续跑、线程/时长、预检缺口已在本轮另行修复，
> 详见新报告 `archive/docs/ds-album-five-report.md`。

2026-09-27，DeepSeek Flash 执行。队列见 `archive/docs/ds-backend-five-queue.md`，计时工单/报告见
`archive/docs/ds-backend-timing-workorder.md`、`archive/docs/ds-backend-timing-report.md`。
本报告为 1→5 线性完成的独立交付记录，全部验证使用合成库、占位图、fake 子进程与 mock 工具；
**未提交/推送 Git，未改 Git 身份，未访问真实库/原图/私人图片，未运行模型，未下载/更新依赖，
未重启真实服务，未操作原图，未派子 agent**。临时文件只在工作区。

## 1 当前分类故障与计时收尾（整合验证）

上一轮计时/导出修复经独立复核，未复现新缺口，故不做重复开发：

- 生产调用链：PowerShell 真实函数 → 结构化事件（`@@image-library-timing@@`）→
  `TaskManager._collect` → `TaskTimings` → `/api/timings`；导出缺 `artworkPresence` 回退在
  `catalog.command_export` 根因处修复。
- 复核结果：`tests/run.ps1` **646 passed / 0 failed**；Windows Python
  `Ran 187 tests OK (skipped=14)`；`test_timings` + `test_diagnose_failures` 定向通过；
  `node tests/test_ui_structure.cjs`、`tests/test_bootstrap.cjs` 通过。
- 结论：本项标记**已验证**。真实库在途分析、重启新版服务后的只读核对仍由监督执行。

## 2 失败诊断面板

**后端**（`wsl/diagnose_failures.py`、`wsl/review_server.py`）

- 诊断输出新增中文类别标签 `CATEGORY_LABELS`、失败样本的**完整 SHA**（保留 `shaPrefix`）、
  以及 `_general_classification_failures`：把基础分类器错误（与队列 `classification.error`
  同源，读 `assets.classification_status='error'`，并用 `PRAGMA table_info` 兼容旧库）并入
  当前失败。历史 profile 错误仍单独折叠，旧错新成功不重复计数。
- `ReviewStore.failure_report()` 以 `mode=ro` + `PRAGMA query_only=ON` 只读复用现有模块；
  只读接口 `GET /api/failures`（沿用 localhost + 本地令牌 + 来源范围；`checkFiles=1` 可选）。

**前端**（`archive/review-ui-v1/`）

- 任务页新增失败诊断面板 `#failures-*`：当前/历史分组、数量、中文原因、下一步建议、
  折叠的高级脱敏错误码、无失败空态与接口不可用降级；失败项点击只打开现有详情
  （`openFailureDetail`），不重试、不改原图、不每卡 N+1。

**合成验证**

- `tests/test_diagnose_failures.py`：6 tests OK（当前/历史分离、旧错新成功、跨库、只读哈希/
  schema 不变、通用分类失败、完整 SHA、无私人路径/内容泄露）。
- `tests/test_catalog.py`：新增 `failure_report` 只读且来源范围、缺来源安全两条。
- 前端：`test_ui_structure.cjs` 类别/分组/详情接线；`browser_smoke.py` 实际渲染分组、中文原因、
  失败项列表。

## 3 有界任务历史与结果摘要

**后端**（`wsl/review_server.py`）

- 新增 `TaskHistory`（`runtimeRoot/task-history.json`，`version:1`）：上限 50、临时文件 +
  `os.replace` 原子落盘、锁安全、损坏/非法文件降级空历史。只存元数据，不存日志/图片/OCR/
  令牌（只读字段白名单，`_serializable` 强制 JSON 原语，异常不崩溃采集线程）。
- `TaskManager` 在启动/逐项事件/阶段/收尾写入：开始结束、终态（succeeded/failed/stopped/
  **interrupted**）、成功/失败/跳过数量（未采集即 `countsKnown=false`→显示未知）、分类范围、
  归档范围、模型 profile/model/revision、总耗时、加载耗时、逐项处理合计、失败阶段。
- 重启后把遗留 `running` 标为“中断：服务曾重启，状态待核实；已完成项不重复分析”，不假成功。
  摘要区分“已完成/部分完成/收尾失败/已停止”，只用“成功 N 项”表述，不称“已保存/已写回”。
- 只读接口 `GET /api/jobs/history`。

**前端**：任务页新增 `#job-history-*` 面板，显示摘要、时间、数量、范围、耗时与状态；
“回到结果范围”只恢复图库分类/相册筛选，不重跑任务。

**合成验证**：新增 `tests/test_task_history.py`（12 tests OK）：成功、部分失败、停止、无候选、
启动失败、上限、重启标记、损坏降级、并发写入、加载/处理时长、不存私密内容。

## 4 按失败范围续跑（先预览，再明确启动）

**后端**（`wsl/review_server.py`）

- `RETRY_TASK_KINDS` 把白名单任务映射到分析角色；`ReviewStore.retry_counts` 只读统计：
  仅当前启用 profile 的**当前失败**，`NOT EXISTS` 成功记录排除旧错新成功；用
  `diagnose_failures.categorize_error` 分类，文件缺失/解码失败计为 `notRecommended`，
  其余为 `retryable`；支持相册/人工分类/扩展名轴，成功项永不重跑（worker 的
  `NOT EXISTS success` 语义）。
- `ReviewApplication.retry_preview` 复用 `TaskManager._scope`/相册注册表做同源校验并返回
  指纹；`_retry_safe_parameters` 只放行范围字段，**丢弃 SHA/路径/批次/任意跨库参数**。
  `start_retry` 执行前重新预览并比对指纹、按 `TaskManager.start` 复检进程锁；过期预览或
  无可重试项直接拒绝。
- 接口：`POST /api/jobs/retry/preview`、`POST /api/jobs/retry`（均受本地令牌保护）。

**前端**：任务页新增“失败范围续跑”面板，先“预览可重试失败”，显示模型/数量/相册/分类轴；
风险失败需显式勾选“同时重试文件缺失/解码失败”；仅显式点击“按预览范围启动续跑”才启动。

**合成验证**：新增 `tests/test_retry_scope.py`（7 tests OK）：旧错/成功排除、范围变化指纹变化、
过期预览拒绝、SHA/路径丢弃、并发锁上报、通用分类错误、非法任务/相册拒绝。

## 5 启动前环境与能力检查

**后端**（`wsl/review_server.py`）

- 新增 `PreflightChecker`：`TASK_CAPABILITIES` 按任务登记所需能力，复用
  `joycaption_model_spec`/`ram_model_spec`/`specialized_model_specs` 及安装脚本同源固定版本
  路径（`TEXT_SCAN_*`、语义、Marqo/NudeNet）。只 stat 文件、`shutil.which` 查工具、以
  3s 超时查询 `nvidia-smi` 空闲显存；**不 import 模型、不推理、不联网、不读原图、不清缓存、
  不停止其他任务**。GPU 无法取得/超时/解析失败→未知，命令失败→无 GPU。
- 20s 短缓存；只读接口 `GET /api/preflight`。`/api/jobs` 启动前若判断
  **明显缺模型/运行环境（blocking）** 则拒绝并给出既有安装/修复指引（不自动安装），
  可恢复/不确定只提示、不阻断正常流程。
- 状态：`runnable` / `needs_attention` / `unknown`，可运行性 `canStart` 另计当前任务锁。

**前端**：任务表单选择任务/模型时展示“可运行/需处理/信息不全”、少量有用项与折叠依赖细节；
blocking 时禁用启动；提交前再次预检。

**合成验证**：新增 `tests/test_preflight.py`（9 tests OK）：完整可跑、缺模型阻断并给修复指引、
工具缺失显存未知、超时/无 GPU、任务锁、未知任务、通用任务仅提示、spec 复用、无写入无加载
副作用（只执行 `nvidia-smi`，不调用模型 spec）。

## 改动文件

| 文件 | 内容 |
| --- | --- |
| `wsl/diagnose_failures.py` | 中文标签、完整 SHA、当前通用分类失败、只读兼容 |
| `wsl/review_server.py` | `failure_report`、`TaskHistory`、续跑预览/启动、`PreflightChecker` 与路由、启动预检阻断 |
| `archive/review-ui-v1/index.html` | 失败诊断、任务历史、失败续跑、预检面板；`styles.css?v=16`、`app.js?v=29` |
| `archive/review-ui-v1/styles.css` | 四个新面板样式 |
| `archive/review-ui-v1/app.js` | 四个面板加载/渲染/交互与结果范围恢复 |
| `tests/test_diagnose_failures.py` | 通用分类失败/完整 SHA/只读标签 |
| `tests/test_catalog.py` | `failure_report` 只读来源范围 |
| `tests/test_task_history.py` | 新增，12 tests |
| `tests/test_retry_scope.py` | 新增，7 tests |
| `tests/test_preflight.py` | 新增，9 tests |
| `tests/test_ui_structure.cjs`、`tests/test_bootstrap.cjs` | 新面板接线与初始化 mock |
| `tests/browser_smoke.py` | 合成 mock 三接口 + 任务页 7 项浏览器验收 |
| `tests/run.ps1` | 新增静态契约断言（诊断/历史/续跑/预检） |
| `archive/docs/ds-backend-five-queue.md`、本报告 | 状态与交付记录 |

## 验证命令与结果（实际执行）

- `pwsh -NoProfile -ExecutionPolicy Bypass -File tests/run.ps1` → **646 passed, 0 failed**；
  Windows Python `Ran 187 tests OK (skipped=14)`（14 项为 Linux 专属条件跳过）。
- `python tests/browser_smoke.py`（Playwright headless Chromium + 合成 mock API）→
  **104 checks, 0 failed**（含任务页失败分组、历史摘要、预检状态、续跑预览入口）。
- `node --check archive/review-ui-v1/app.js`、`node tests/test_ui_structure.cjs`、
  `node tests/test_bootstrap.cjs` → 全部通过。
- `git diff --check` → 退出码 0（仅既有 LF/CRLF 提示，无空白错误）。

## 限制与真实适用范围

- 全部结论来自合成库/占位图/fake 子进程/mock 工具；**未**连接真实库、**未**运行模型、
  **未**重启服务。真实只读核查与部署由监督确认无在途分析后进行。
- 失败诊断的“当前成功数”按当前启用 profile 物化行统计；`analysis_run_history` 不存在的
  旧库历史段为空，属预期降级。通用分类错误来自 `assets`，与队列 `classification.error` 同源。
- 任务历史为本地单文件、上限 50、按顺序保留；不替代完整审计日志，原始日志保留策略未扩大。
- 续跑预览是“当前失败”的只读计数；实际执行仍走既有白名单 worker，worker 的
  `NOT EXISTS success` 保证成功项不重跑，但**无法在 DB 层精确只挑失败项**，因此预览与执行
  以“范围指纹 + 显式点击”约束，不声称只执行列出的失败项。
- 预检对通用分类（Ollama）无法在不联网的前提下验证可达性，故其状态为“信息不全”，
  不阻断启动；GPU 显存取不到即标未知。预检不 import 模型、不下载、不读原图。
- 未做真实视觉验收（除合成 browser_smoke）；未在触屏真机验证。

## 交接

改动全部留在工作区，**未提交、未重启**。监督确认当前无在途用户分析后，重启新版服务即可
只读核查：`GET /api/failures`、`GET /api/jobs/history`、`GET /api/preflight?task=classify`，
以及任务页四个面板；“失败范围续跑”需用户显式预览并点击才会启动既有白名单任务。

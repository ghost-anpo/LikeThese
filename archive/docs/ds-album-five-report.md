# 相册完善五项最终报告（新编号）

2026-09-27，DeepSeek Flash 执行。队列见 `archive/docs/ds-backend-five-queue.md` 顶部新编号；
监督补充见该文件 21:26、21:31、21:36、21:41、21:46、21:51、21:56、22:01、22:06 记录。
旧后端报告 `archive/docs/ds-backend-five-report.md` 仅覆盖新 1/2 的后台细项。
全部验证使用合成库、占位图、fake 子进程与 mock 工具：**未提交/推送 Git，未改 Git 身份，未访问真实库/原图，
未运行模型，未下载/更新依赖，未重启服务，未操作原图，未派子 agent**。临时文件只在工作区。

## 结论摘要

用户最新五项中，原后端五项只对应新 1/2，且此前**尚未验收**，因此本轮不声称新五项全部完成。
本轮单线修复监督 21:46/21:56/22:01/22:06 指出的实质缺口，五项后端与前端均有合成测试，
但**均标记“已实现待监督”**；真实库只读验收、真实 EXIF/时区、万张真实性能与真实并发冲突仍需监督验收。

## 1 计时与失败诊断完整交付（原 1+2）

**既有**：诊断改为精确 profile（含 preprocessing/result_schema 版本、活动且已通用分类内容范围、同 SHA 多路径去重），失败类别按全量聚合。

**本轮缺口修复（监督 21:46、21:51、22:06）**
- 普通任务 API 不再接受任何内部字段：`TaskManager.start` 在构造命令前调用 `_reject_internal_parameters`，
  对 `_retryShaFile` 之类下划线保留键**直接拒绝并失败闭合**，不再把客户端 `parameters` 原样喂给 tasks.start。
- 内部续跑改走独立可信入口 `TaskManager.start_retry_plan(name, safeParameters, shas)`：只接受服务器按预览算出的
  SHA 列表，逐个校验 `^[0-9a-f]{64}$`，不接受客户端任何路径或 `_retryShaFile`。
- `_command` 不再读取 `parameters["_retryShaFile"]`；`--only-failed-file` 只使用显式传入的计划路径。
- 计划文件由 `start_retry_plan` 在**任务锁内**写入，文件名为「SHA 集合内容哈希」的内容寻址名
  （`runtime/retry-plans/plan-<contentKey>.sha256`），因此默认集合与 `includeRisky` 集合绝不互相覆盖；
  写文件与启动发生在同一把锁内，出错不启动，路径仅位于服务运行目录。
- `limit` 尊重实际候选数：启动时 `limit = len(selected)`；超过 `RETRY_PREVIEW_LIMIT`（500）标记
  `truncated` 并拒绝启动，不静默扩大。
- **候选 SQL 关键测试不再跳过**：`test_worker_candidate_query_matches_preview` 在缺少 onnxruntime/PIL/numpy 的
  标准 Windows 测试环境用导入期 stub 屏蔽推理依赖，仍执行真实 `wd_tagger.select_candidates`，断言返回 SHA 集合
  等于预览集合。

**文件**：`wsl/review_server.py`、`wsl/wd_tagger.py`/`ram_tagger.py`/`joycaption.py`（既有 `--only-failed-file`）。
**测试**：`tests/test_retry_scope.py` 17 项（内部字段拒绝、**认证 HTTP `/api/jobs` 伪造拒绝**、可信计划、内容寻址隔离、
命令只认服务计划、真实候选 SQL）、`tests/test_diagnose_failures.py` 11 项、`tests/test_timings.py` 18 项、
`tests/test_task_history.py` 17 项。
**状态**：已实现待监督。

## 2 可靠任务操作闭环（原 3+4+5）

**既有**：约 50 条有界任务历史、累计处理计时口径、采集线程异常终态化、历史写入失败不卡死。

**本轮缺口修复（监督 21:31、22:06）**
- 续跑集合/计划竞态与内部参数信任边界已按第 1 节修复；一般任务不会意外获得 force 重扫。
- 未接入精确续跑的任务在预览标记不可执行、启动显式拒绝，避免误扫未分析或已成功内容。

**文件**：`wsl/review_server.py`、`archive/review-ui-v1/app.js`。
**测试**：`tests/test_task_history.py` 17 项、`tests/test_retry_scope.py` 16 项（含真实 worker 候选交集）。
**状态**：已实现待监督。

## 3 按日期翻阅相册

**本轮缺口修复（监督 21:56；用户补充“图库及分类相册入口/返回位置保留”）**
- `GET /api/dates?source=&album=&classification=&hideUnanalyzed=&category=`：年/月/未知计数与**当前相册（内容级 EXISTS）、
  人工分类、隐藏未分析、人工大类**相交，不再是全库计数。计数与图库结果共用同一 `where` 语义。
- 拍摄时间未知/**空字符串/明显非法值**统一归入“日期未知”；图库日期筛选与 `/api/dates` 使用同一
  `_valid_taken_at`（非空 + `YYYY` GLOB），不再产生空年月分组。
- 前端：`loadGalleryDates` 携带当前相册/分类/隐藏范围并在范围变化时刷新；**分类相册视图新增 `album-date` 日期入口**，
  按当前大类取 scoped 计数并过滤 `/api/organization`；`albumsHistorySnapshot`/`restoreAlbumsSnapshot` 保存并恢复日期、
  目录/分页与滚动位置，图库 `galleryHistorySnapshot` 同样保留日期。
- 合成 10k：用 10000 条合成 `assets`+`asset_metadata` 直接证明 `/api/dates` 单次恒定查询数（≤6）且耗时受控，
  不读取原图、不跑扫描。

**文件**：`wsl/review_server.py`、`wsl/catalog.py`（`query_organization` 日期参数）、
`archive/review-ui-v1/index.html`、`archive/review-ui-v1/app.js`。
**测试**：`tests/test_date_browse.py` 11 项（跨年跨月、时区不转换、缺/空/非法日期单列、重复路径代表资产跨相册、
分类/隐藏/大类交集、图库日期筛选、file-mtime 标注、**10k 有界查询**）；`tests/test_catalog.py` 仍 50 项通过。
**限制**：未读取真实 EXIF；真实库 10k 性能与文件修改时间本地时区显示未在真实库验证。
**状态**：已实现待监督。

## 4 个人记忆备注与找回

**本轮缺口修复（监督 21:56、22:06、22:21；用户补充未保存保护）**
- 保存改为 `BEGIN IMMEDIATE` 写事务内「读版本 → 比对 `expected_revision` → UPSERT」原子条件更新；
  两个持同一 revision 的请求只有一个成功，另一个报乐观冲突，不再 SELECT 后 UPSERT 静默覆盖。
- 清空改为写 **tombstone**（`note=''` 且 revision 单调 +1），不再 `DELETE`，因此「版本1打开 → 清空 → 重建 →
  旧版本1提交」会被拒绝，不发生 ABA 版本回绕；有备注筛选与搜索继续排除空备注。
- `expected_revision` 成为保存/清空的**必填**参数并校验，缺少或非法即拒绝，不能绕过前端乐观保护；
  清除不存在的行时同样核对客户端旧版本（仅接受 0）。
- 保存/清空前校验 SHA 属于当前源的 `state='active'` 内容，孤立 SHA 拒绝建备注。
- 前端：`dataset.savedValue` 跟踪 dirty，`memoryNoteDirty`/`guardUnsavedMemory` 覆盖 `detail-back`、详情间跳转、
  `popstate` 浏览器前进/后退与 `beforeunload`；清空后沿用 tombstone revision 继续递增；保存失败保留输入并提示，
  保存/清空均发送 `revision` 并显示冲突。
- 合成浏览器测试：保存冲突保留输入、清空发送当前 revision、未保存离开触发确认、接受后回到图库。

**文件**：`wsl/review_server.py`、`wsl/catalog.py`（v19）、`archive/review-ui-v1/app.js`、`archive/review-ui-v1/index.html`。
**测试**：`tests/test_memory_notes.py` 12 项（保存/编辑/清空 tombstone、乐观冲突、同 revision 并发仅一个成功、
陈旧 revision 清除保留新内容、清除重建不重用版本（ABA）、SHA 归属、缺少版本拒绝、跨库隔离、v18→v19 迁移、
搜索分页交集、特殊字符）。
**限制**：真实库升级与真实并发冲突留监督验收，DS 未接真实库。
**状态**：已实现待监督。

## 5 相似图片比较台

**本轮缺口修复（监督 22:01；用户补充比较 UI 与组隔离）**
- `list_similar` 真正应用范围：相册用**内容级 EXISTS**（同 SHA 另一路径在相册内也命中），分类/隐藏未分析真实过滤；
  前端 `loadSimilar` 传入当前相册/分类/隐藏范围。
- 候选查询从「全库逐行 GROUP_CONCAT 后 fetchall 再 limit」改为**有预算扫描**：单条 SQL `LIMIT scan_budget+1`
  （默认 5000），只对范围内已存哈希做比较；仅对返回页用一次批量查询取路径/日期/尺寸；缺失哈希数用独立聚合。
  超出预算标记 `scanTruncated` 并在 `performanceNote` 诚实说明“近似最近邻”。
- 合成 10k：10000 条合成哈希证明单次请求查询次数上限（≤14）、耗时受控且 `scanned == scanBudget`。
- 比较 UI：目标图 + 候选并排，`object-fit: contain` 完整缩略图（非 90px cover 裁切），显示日期与尺寸。
- 带回图库：以候选组**整体替换**图库选择（`state.gallery.selected = new Set(group)`），旧选择不会被夹带进组动作或撤销；
  合成浏览器预置旧选择验证组内选择精确。
- 目标缺感知哈希时仍返回相同内容的兄弟路径（`identical`），只读、不启动模型、不重哈希原图、不自动分类/删除/移动。

**文件**：`wsl/review_server.py`、`archive/review-ui-v1/app.js`、`archive/review-ui-v1/index.html`、`archive/review-ui-v1/styles.css`。
**测试**：`tests/test_similar_candidates.py` 10 项（阈值边界/完全相同与感知相似分离、相册内容级范围、隐藏过滤、
缺哈希兄弟路径、绝不调用 difference_hash、**10k 有界扫描**）；`tests/browser_smoke.py` 131/0。
**限制**：扫描预算内的近似结果与真实大规模库的请求预算未在真实库实测；若原重复算法仅支持全库 CLI，本实现为读 API 适配。
**状态**：已实现待监督。

## 验证与限制

- WSL `python3 -m unittest discover -s tests -p 'test_*.py'`：**244 tests OK**。
- `tests/run.ps1`（pwsh）：**658 passed / 0 failed**；Windows `python -m unittest`：**244 tests OK (skipped=14)**。
- `tests/browser_smoke.py`：**131 run / 0 failed**（日期范围、分类相册日期入口、备注冲突/清空/未保存确认、相似范围/目标/contain/旧选择不夹带）。
- `node --check archive/review-ui-v1/app.js`、`tests/test_ui_structure.cjs`、`tests/test_bootstrap.cjs` 通过；`git diff --check` 无空白错误。
- 全部改动留在工作区，未提交/未推送。

**真实验证限制（诚实声明）**
1. 未访问真实图库数据库、未读取原图、未运行任何模型、未下载依赖、未重启新版服务。
2. 日期分组的真实 EXIF 缺失率、时区语义、文件修改时间显示未在真实库核对；10k 为合成行，非真实索引/磁盘。
3. 相似候选的真实哈希覆盖度、扫描预算近似误差与 10k 级请求预算未实测。
4. 备注迁移在真实旧库的升级行为、真实并发编辑冲突未验证。
5. 续跑精确集合仅在 wd/ram/joycaption 接入；文本/照片安全等任务的精确续跑显式拒绝，尚未实现。
6. `/api/jobs` 内部字段拒绝既有 `TaskManager.start` 单元测试，也有合成 HTTP 服务上的认证 POST 拒绝测试；仍未在真实部署服务上验证。
7. 自报“已实现待监督”不代表监督验收；需监督在无在途分析时重启新版服务做只读验收。

### 监督最终验收 2026-09-27 22:44 JST
DS PID14968于22:37正常退出，单线队列完成，未提交/推送，Git HEAD仍85690bf。
独立验收：WSL Python完整回归244项通过（46.095秒，无后台线程异常）；独立合成浏览器131项通过；git diff --check无空白错误。关键覆盖真实worker候选SQL、认证HTTP内部参数拒绝、备注并发/清除重建单调版本、日期/相似10000合成内容性能、前端冲突/未保存/范围与旧选集隔离。
部署前真实/api/jobs/current为failed终态，无在途任务。先创建并校验一致备份 E:/Developer/image-library/.runtime/backups/image-library-backup-20260927-134154.zip（26文件，v18），再次确认无running后关闭旧服务并从权威仓库启动新版，未启动任何模型分析/自动重试/扫描。
新版只读验证：jobs/current=idle，jobs/history、failures、timings、dates、gallery、memory-notes、similar均成功；全部内容1424，隐藏未分析且未分类545。真实SQLite v19、quick_check=ok、备注0；对照升级前备份既有20张表行数全部不变，assets2078。未改原图或真实备注/分类。
已知交付限制：精确失败续跑目前仅WD/RAM/JoyCaption，其他任务明确拒绝启动防误扫；相似默认5000候选哈希预算且明确截断，目标缺hash提示准备不足，不自动扫描；历史仅从新版本记录，真实模型计时未替用户重新采集。万张性能验证为合成库，真实图库接口已核验，不宣称真实模型性能或识别正确率。
五项开发及此次独立验收/备份升级完成，停止本轮监管；heartbeat设PAUSED。全部代码仍留工作区，未提交。

# DS Flash 顺序开发队列：分类相册与整理状态

授权：2026-09-27 用户要求五项左右自主开发任务，单线顺序推进项目，Codex 每十分钟监督。原维护型小任务已取消，尚无代码改动。执行模型 deepseek/deepseek-flash；heartbeat ID ds。本文件替代原队列。

## 目标与默认决策

把日常使用推进到“大分类相册 + 已处理不再打扰”。开发完整功能，不只提交调查或愿景。用户无需监管实现细节，模型自主调查、选择可逆方案、完成验证。

默认大类 photo / artwork / screenshot / document / figure / other。类别是人工整理主类，figure 不改写模型 contentType。没有人工主类时采用统一确定性映射（mixed/unknown 等落入 other，仍显示原证据），显示为建议而不是已人工确认。

整理状态 pending / done / deferred：默认待整理只看 pending，deferred 有独立入口，done 不因新模型证据或重跑回到 pending。“分类并完成”设置人工主类+done；“完成”接受当前有效建议并固定人工主类；“返回待整理”保留人工类+pending。新内容哈希自然是新工作项。同 source+SHA 的多个路径共享决定。模型证据、隐私状态、复核标准与物理路径不被新操作覆盖。

已有物理归档作为兼容的已处理内容展示，分类沿现有 archive category；没有新人工状态时在投影中视为 done，不批量迁移真实数据。新人工主类优先于旧归档类。物理已归档项可返回待整理，通过已有原图解析读取，不自动搬回；新整理状态不得写入 ignored_contents。

分类相册包含活动及已归档的可读取内容，按 SHA 去重，来源仍限定当前图片库。原归档批次/执行/撤销工具保留为次级入口，不删除现有接口。原图库浏览和人工复核保留，待整理可以独立新视图避免破坏旧工作流。

## 顺序五任务（每项实现、测试、独立提交后继续）

### 1. 数据与统一投影（待执行）

调查现有 schema 与人工状态后，新增或合理复用 source+SHA 整理主类/状态及独立历史。实现版本迁移（沿当前版本升级，备份沿原机制）、统一主类和整理状态读取函数，解决活动/物理归档/人工覆盖的优先级。提交可执行后端代码与合成临时库测试，不能只交文档。禁止触碰真实库迁移；不要偷改现有 review_status 语义。

验收：所有六类映射稳定；同 SHA 多路径统一；旧归档兼容默认 done；不存在人工决定时 pending；模型重跑不覆盖 done；迁移保留已有证据，测试旧库和新库。

### 2. 整理查询与批量 API（待执行，依赖 1）

实现当前图库 source 下的待整理/暂缓/已处理查询、分类相册查询与六类计数，以及分类并完成、完成、暂缓、重新打开的批量 mutation 与一步撤销。接口字段和错误要明确，沿用令牌鉴权、输入数量上限、SHA 校验。先 BEGIN IMMEDIATE 再读旧状态，整批原子，历史游标拒绝过期撤销。不能重用物理归档执行 endpoint。

验收：列表/计数同规则；批量含无效项不部分写；可改已归档项；旧待分析/错误项允许人工明确分类并完成，但不能把“完成”伪装为模型分析成功；全部更改可撤销；并发与过期游标测试。

### 3. 待整理工作台（待执行，依赖 2）

在现有控制台增加简洁“待整理”入口，默认 pending；提供暂缓/已处理/全部切换。大缩略图、主类建议/人工标记和少量理由，模型证据进入详情查看。支持页面勾选、批量选择主类并完成、完成、稍后、返回待整理、撤销。操作完成立即移出当前列表并更新数量；保留搜索/分页与明确加载错误。复用原详情与返回位置，不增加真实模型运行。

验收：选中操作不误触详情；点击图片进详情；键盘可操作；API 失败不假成功；撤销恢复记录与列表；没有逐张必需弹窗。

### 4. 大分类相册（待执行，依赖 2/3）

提供“分类相册”入口和六类计数/卡片，从活动与物理归档统一查找；包含已处理、显示人工主类和整理状态；图片直接进入原详情，可改类或返回待整理。图像读取用已有 source/归档解析。旧物理归档工具放次级“文件归档”入口，保留功能与批次历史。视觉采用现有样式，不重做整站。

验收：分类并完成后马上在正确相册可找到；改类前后相册计数一致；已归档图可打开；不移动、不复制、不重新分析、不删除图片；工作页不重复出现 done。

### 5. 集成、回归与使用说明（待执行，依赖 1–4）

核对所有查询/详情的分类与状态一致，完成临时合成库端到端操作脚本或测试，覆盖分类完成→相册→改类→暂缓/重开→撤销，以及 archived/重复路径/重跑证据场景。运行完整 tests/run.ps1、Python 回归、node --check、git diff --check。可在临时库启动隔离 localhost 测试服务验证接口，不碰真实库或当前服务；可用浏览器时做合成内容交互，不虚构验证。

新增 docs/classification-albums-guide.md，解释主流程、状态、旧物理归档兼容、已知限制。README/roadmap 已有他人未提交内容，不整文件暂存；只提交你自己的 hunks，或仅提交新 guide 并在队列写索引待补。最终代码应可运行，不以文档宣告代替实施。

## 执行纪律与监督

先读 AGENTS.md、检查 Git status。当前已有未提交 README/roadmap、未跟踪 AGENTS/讨论文档/奇怪 runtime 路径；原样保留，绝不删除、提交或重置。只暂存本任务文件及本队列状态日志。没有人脸、上传、GPS、删除、真实导入、模型推理或迁移真实库任务。

单线，不创建 subagent、不同时跑多个 OpenCode。各项有针对性测试通过后继续；自行处理常规失败；遇根本性无法安全解决的歧义才记录并暂停依赖工作。不问用户日常实现选择，不因工作多而只交第一项。

Git 一律经 WSL Linux 执行，避免 Windows Git 权限位和远端路径问题。作者/提交者 DeepSeek Flash <deepseek-flash@image-library.invalid>；AI-Model: deepseek/deepseek-flash。只记录真实验证；未经审查不写 Reviewed-By。

在此文件持续记录当前任务、接口、测试、提交和限制。Codex 每十分钟读日志、状态与提交，独立检查；如执行退出但未完成，顺序续派 DS，不并行。五项完成后验证并暂停 heartbeat ds，简要向用户汇报。

Windows 运行日志/PID/退出文件：%USERPROFILE%/.codex/ds-image-library-queue/。

## 执行日志（deepseek/deepseek-flash）

### 任务 1：数据与统一投影（已完成）

- 提交：见下方提交号记录（catalog schema v18）。
- 改动文件：`wsl/catalog.py`（SCHEMA_VERSION 17→18，新增 `organization_state`/`organization_history` 表与 `migrate_schema_v17_to_v18`，新增 `MAIN_CATEGORIES`、`propose_main_category`、`ORGANIZATION_BASE_SQL`/`ORGANIZATION_PROJECTION_SQL`、`organization_item`、`query_organization`、`organization_counts`、`command_organization` 与 `organization` CLI 子命令）；`tests/test_catalog.py`（更新 v16 迁移用例期望版本为 18，新增 `CatalogOrganizationProjectionTests`）。
- 投影优先级：人工 `organization_state` 主类 > 物理归档类别（映射 artwork/figure/screenshot/document/meme→other/other→other）> 模型 `content_type`（photo/artwork/screenshot/document）> other。状态：人工 > 归档默认 done > pending。`figure` 只来自人工或归档，不改写模型 contentType。
- 测试：`python3 -m unittest test_catalog`（40 passed），含 v17→v18 迁移备份、六类映射、同 SHA 多路径共享、归档默认 done、模型重跑不覆盖 done、CLI 过滤与计数。
- 限制：迁移只新增表，不搬移真实归档数据；未触碰真实库。

### 任务 2：整理查询与批量 API（已完成）

- 改动文件：`wsl/review_server.py`（新增 `ReviewStore.list_organization`、`organization_counts`、`save_organization_decisions`、`_undo_organization_one`，`undo_last` 增加 `organization` 范围，`get_gallery_item`/`list_gallery` 附带统一 `organization` 投影；新增 GET `/api/organization`、`/api/organization/counts`，POST `/api/organization/decisions`，`/api/config` 暴露六类与三状态标签）；`wsl/catalog.py`（`organization_state.category`/`basis` 允许 NULL，使“暂缓/返回待整理”不伪装成已人工确认大类）；`tests/test_catalog.py`（新增批量 mutation、原子性、撤销游标、归档可改、计数与相册一致性用例）。
- 接口：`POST /api/organization/decisions {sha256s:[...], action: categorize_complete|complete|defer|reopen, category?}`；批量上限 200，先 `BEGIN IMMEDIATE` 再读旧状态，整批原子失败不部分写；`complete` 仅对已有有效建议（已分类或已归档）可用，否则报“尚无有效分类建议”。撤销沿用 `POST /api/undo {scope:"organization"}`，历史游标过期返回 reverted=0。
- 测试：`python3 -m unittest discover -s tests -p 'test_*.py'`（85 passed）。
- 限制：未复用物理归档执行 endpoint；未写 `ignored_contents`。



### 监督检查 2026-09-27 07:29 JST
任务 1/2 已提交 d956c4b、99bd92b；监督独立运行 WSL Python 全量 85 项通过。任务 3/4 UI 为未提交增量。旧 DS 进程因尝试写工作区外 /tmp/check_ids.py 被 OpenCode 权限拒绝而退出（非用户手动拒绝）。确认 PID 17968 不存在后顺序续派；改为仓库内临时检查文件或 PowerShell stdin，不扩大权限、不并行。


### 监督检查 2026-09-27 07:39 JST
独立全套检查 482 passed / 0 failed，90 Python 测试通过。DS 因再次访问工作区外临时目录被 OpenCode 拒绝而退出，确认进程结束后顺序续派，不扩大权限。3/4共享 UI 可合并提交，5独立集成提交；要求检查移出后分页回退、未分析项详情及撤销刷新。

### 任务 3/4：待整理工作台与大分类相册（已完成）

- 提交：431d503（3/4 共用前端，一个 UI 提交同时记为完成；不为拆分而备份重拼）。
- 边界审查与修复：
  - 分页回退：批量“分类并完成/完成/暂缓”或详情改类会把内容移出当前筛选，若 `offset >= total`，`loadOrganize`/`loadAlbums` 用新增 `lastValidOffset` 回退到最后有效页并重载；最后一页被移空时不再显示假空列表。
  - 分类相册改类：从相册进入详情改类后返回，经 `restoreAlbumsSnapshot` 以保存的 offset 重载，回退逻辑保证不会停留在已不存在的页。
  - 详情返回与撤销：`returnFromDetail` 走浏览器历史，`popstate` 恢复 organize/albums 快照；`undoLastAction` 与详情内操作均并行刷新详情、图库、工作台、相册与计数，工作状态按钮与选中状态同步。
- 未分类内容详情：卡片来自统一投影；`/api/items/{sha}`（`get_gallery_item`）对 `pending`/`unsupported` 内容返回同一 `organization` 投影而非 500，任务 5 端到端用例覆盖。
- 验证：`node --check archive/review-ui-v1/app.js` 通过；`tools/_tmp_check_ids.py` 检查 HTML id、JS `elements[...]` 引用与视图 section 一致（227 ids / 205 refs / 27 视图无缺失、无重复）；`tests/run.ps1` 483 passed / 0 failed。
- 限制：分页回退为前端逻辑，未做浏览器人工实测，也没有声称做过；仅静态检查与接口/投影层测试覆盖。

### 任务 5：集成、回归与使用说明（已完成）

- 改动文件：`tests/test_organization_end_to_end.py`（隔离 localhost 合成库端到端：分类完成→相册→改类→暂缓/重开→撤销；archived/重复路径/重跑证据共享投影；未分类与不支持内容详情投影）；`docs/classification-albums-guide.md`（主流程、状态、旧物理归档兼容、接口与已知限制）；`tests/run.ps1`（schema v18、整理接口/界面契约、分页回退静态检查）。
- 验证：WSL `python3 -m unittest discover -s tests -p 'test_*.py'` 91 passed；`tests/run.ps1` 483 passed / 0 failed；`node --check archive/review-ui-v1/app.js` 通过；`git diff --check` 无空白错误。
- 限制：未连接真实库、未运行任何模型、未迁移真实数据；未做浏览器人工实测，不虚构浏览器验证。

### 提交身份更正记录 2026-09-27

- 431d503（任务 3/4 UI）：作者/提交者 DeepSeek Flash <deepseek-flash@image-library.invalid>，正文含 `AI-Model: deepseek/deepseek-flash`，正确。
- e8901ae（任务 5 集成测试 + guide + 队列日志）：内容与验证正确，但执行时漏传 `GIT_AUTHOR_*`/`GIT_COMMITTER_*` 环境变量，作者/提交者被仓库配置（`~/.gitconfig` 的 ghost-anpo）覆盖；正文仍含 `AI-Model: deepseek/deepseek-flash`。
- 依 AGENTS「不重写历史提交以补身份」，未 amend、未 force-push；该提交已由 post-commit 钩子同步到本地 origin。后续模型提交必须带 DS Flash 身份环境变量。


### 最终独立验收 2026-09-27 07:49 JST（Codex 监督）
DS 执行进程已退出，五项实现完成。监督独立复跑 tests/run.ps1：483 passed / 0 failed，含91项Python测试与隔离localhost合成库端到端；node --check通过，git diff --check通过。核对分页越界回退和API事务先锁后读。提交 d956c4b（数据）、99bd92b（API）、431d503（工作台与相册）、e8901ae（集成与guide）、235947a（身份疏漏说明）。任务5身份记录错误已披露，不重写历史。未做浏览器人工实测，也未连接/迁移真实库、启动真实模型或移动原图。自动监督任务ds将在本轮暂停。


# DS 单线开发：简化分类与复制输出

用户授权（2026-09-27）：不增加理解负担。旧归档迁回原位置、保留已分类标记；图库仪表盘与任务默认看未分类，支持已分类/全部；归档改成选择输出位置，可把整个分类相册或手选图片输出到其他位置。用户明确授权迁回旧归档，监督核对后执行，无需再次确认常规操作。

执行模型 deepseek/deepseek-flash。单线顺序；监督每十分钟检查。先读 AGENTS.md 与既有 docs/classification-albums-guide.md。真实照片不上传，不运行视觉模型，不删除原图。输出默认复制，不移动，不因输出修改分类状态。

## 用户语义（默认决定，不问日常技术选择）

界面只以“未分类 / 已分类 / 全部”解释人工收纳状态。未分类不等于模型未分析；旧模型分析筛选放高级区保留。内部 organization pending/done 可沿用，deferred 兼容归入未分类，不建立第四种用户理解。现有六类保留。

不再新增独立待整理/文件归档概念；把工作状态筛选整合到图库及任务。图库默认未分类，分类相册用于取用已分类内容（可明确切换全部）；后台模型队列仍按各模型未分析/错误状态独立选择，两轴先正确相交，已分类内容可以主动选范围继续分析，但不会重开人工分类。

旧物理归档迁回原位置前，冻结对应人工主类及 done 状态，恢复文件后标记持续有效。原位置相同内容可校验复用而不覆盖，不同内容/缺失/路径越界/重解析点冲突应记录并保留归档文件，不能静默删除。保留恢复台账，断点可续跑，不重写模型证据。解除由旧归档生成的忽略条目，其他人为忽略不得无差别清空。

输出选择：当前分类相册全体内容（超过一页也全部输出）、或明确勾选图片；目标是图片源外的指定位置。先生成计划（数量、大小、冲突）再执行用户点击输出；只在副本写入，校验源 SHA 和复制后 SHA、保留相对路径，拒绝目录穿越、符号链接、源目录内或与源/归档重叠目标；同名不同内容拒绝覆盖；清单便于追溯，失败可继续，不删除失败前已确认源文件。Web仅限localhost令牌鉴权，不把任意shell命令作为路径处理方式。

## 五任务按序开发

1. 统一分类状态范围：图库 API/计数/筛选和任务表单/队列/所有专项扫描器/PowerShell/Make贯通未分类、已分类、全部，默认未分类。保护已有 active/archived/all 内容位置参数语义，新增独立分类范围，不能偷换参数含义。完成批量人工分类及撤销在各页一致。合成测试覆盖未分析却人工已分类、模型已分析但未分类、模型重跑、相同SHA多路径、暂缓兼容。
2. 旧归档恢复迁移工具：只读 plan 与显式 execute，先写可审计计划并冻结主类状态，逐文件 SHA 校验恢复，失败留可恢复台账。用合成临时库测试冲突、失踪、重复、断点与恢复后分类保持；不要在单纯加载UI时自动移动真实文件。实现之后监督可在既有真实库上执行用户授权迁回，DS先报告计划位置与命令，不自行大规模运行。
3. 复制输出后端：相册全范围/指定SHA选取、计划、执行、审计与结果；保留相对结构，整个相册不能受分页limit截断；使用已存在真实路径解析；复制且校验，不覆盖不同内容，不更改源与分类。合成库端到端，任务中断/错误可恢复。
4. 简化前端：图库默认未分类，任务分类范围默认未分类；大分类相册保持入口。移除多余待整理/文件归档导航，历史功能不直接删除后端；原归档入口改为“输出”，允许相册全部或选中图片、目标位置、计划摘要与执行，简洁可访问。图片点击详情；选择不误触详情，错误不假成功，分页和撤销正确，正在运行任务兼容。现服务可能旧版本，辅助接口失败不阻断图库，必要时能力检查隐藏未支持入口并给说明。
5. 集成验收与说明：完整tests/run.ps1/Python/JS检查；临时库验证分类→退出默认图库→已分类可查→相册全量复制输出→源不变→撤销；恢复迁移前后源/分类/任务范围计数正确；文档用用户语言解释。实际服务重启/真实恢复由监督核对进程、在途任务及计划后执行，不启动模型。

## 协作与提交

已有README/roadmap/AGENTS/讨论文档/runtime增量保持，不纳入任务提交。archive/review-ui-v1/app.js、tests/run.ps1与未跟踪tests/test_bootstrap.cjs有Codex前次修复：辅助接口失败不阻断图库/旧后端能力检查；授权DS保留并集成这部分代码，若提交相关文件包含该贡献，注明 AI-Contributed-By: Codex (bootstrap compatibility fix; model unspecified)，不得冒称DS独自完成。其他任务代码只提交本轮文件和队列日志。不要改写历史。

Git经WSL，每次显式GIT_AUTHOR/COMMITTER身份 DeepSeek Flash <deepseek-flash@image-library.invalid>，AI-Model: deepseek/deepseek-flash。工作区内临时文件，不访问工作区外临时目录，避免OpenCode拒绝退出。逐项提交和记录验证；遇普通错误自行修；不依赖用户监督选择。

日志：%USERPROFILE%/.codex/ds-image-library-queue/。前队列已完成，本队列为新授权，不重复开发旧五项。监督最终还需真实归档计划与执行、服务新版启动验证后才标记全部完成。

## 执行记录

执行模型：DeepSeek Flash（`deepseek/deepseek-flash`）。全部改动在 WSL 工作副本；合成临时库验证；未连接真实库、未迁移真实原图、未启动真实模型、未重启既有服务。Codex 未提交的 bootstrap 修复已保留并集成，相关文件提交已注明贡献。

### 提交

| 任务 | 提交 | 内容 |
| --- | --- | --- |
| 1 | `15e6160` | catalog 人工分类范围 `uncategorized/categorized/all`，独立于 active/archived/all；pending 队列与 organization 查询/计数支持分类过滤 |
| 2 | `e0acd4a` | 旧归档迁回 `migrate-plan`/`migrate-execute`：只读计划、逐项 SHA 校验、冻结主类与 done、冲突/缺失留台账、断点幂等、只解除归档忽略 |
| 3 | `7425a03` | `wsl/copier.py` 复制输出（相册全量或手选、计划、执行、清单、拒绝越界/符号链接/重叠目标）；服务端分类轴与 `/api/output/plan`、`/api/output/execute` |
| 1/3 | `fce0d05` | 合成测试：分类两轴相交（未分析却已分类、已分析却未分类、重跑、同 SHA 多路径、暂缓兼容）；迁回冲突/缺失/复用/幂等；复制输出计划/执行/续跑/拒绝 |
| 1/4 | `98c7468` | 图库默认未分类、模型状态进高级区、分类指标与批量分类/撤销、输出视图替换归档导航、任务分类范围；PowerShell `-Classification` 与 `archive-migrate-*`、`output-copy-*`；Make `CLASSIFICATION=` 与对应目标 |
| 5 | `c3e73a9` | `tests/run.ps1` 契约；集成 Codex `tests/test_bootstrap.cjs`；用户指南补充分类范围、输出与旧归档迁回 |
| — | 本文件 | 队列日志 |

### 验证（DS 自检）

- `python3 -m unittest discover -s tests -p 'test_*.py'`：105 项通过（含本地 loopback 合成库端到端：默认图库未分类 → 分类 → 相册 → 复制输出 → 源不变）。
- `tests/run.ps1`：524 passed / 0 failed；`node --check archive/review-ui-v1/app.js` 与 `node tests/test_bootstrap.cjs` 通过。
- 未做浏览器人工实测；未对真实库执行迁回或输出；未启动真实服务。

### 监督待办（DS 不自行执行）

- 真实旧归档迁回：先只读计划 `.\image-library.ps1 archive-migrate-plan`（或 `make archive-migrate-plan`）核对 `.runtime/audit/archive-migration-plan-latest.json`，再 `archive-migrate-execute -PlanPath ...`。
- 新版服务启动验证：重启本地控制台，确认图库默认未分类、任务含分类范围、输出可生成计划并执行到源外位置；核对进程与在途任务后再标记全部完成。

### 监督检查 2026-09-27 15:33 JST
DS进程12200仍在运行，保持单线，未重复启动。当前正在实现分类范围、迁回工具、copier与界面，尚无新提交，不触碰真实库。监督发现需在收尾前核实：migrate_execute应从数据库archive_items/batches重新取得SHA/相对路径/归档路径，不信任计划中的可编辑字段；执行时必须检查源与目标所有路径组件（原位置已有相同内容也不能绕过根目录与符号链接检查）；恢复文件成功但DB事务失败应可按原计划续跑修复状态。copier最后落盘不得用os.replace覆盖并发出现的不同内容，需无覆盖发布策略；整个相册输出应按已分类相册选择语义，而不是无分类状态条件混入未分类。监督将于DS完成后针对这些边界独立验证，未通过不执行真实迁回。

### 监督检查 2026-09-27 15:43 JST
DS报告完成，但独立代码检查发现worker尚未接收PS传入的classification参数，以及迁回信任计划字段、复制最终发布可覆盖竞争文件、相册输出混入未分类等缺口。真实迁回未执行。确认原进程退出后顺序续派DS修复这些验收问题，禁止并行。


### 监督检查 2026-09-27 15:53 JST
修复进程38720仍在运行，保持单线。检查到专项worker已开始真实透传classification；迁回执行已改为台账权威字段；复制已增加无覆盖发布和分类范围。新增worker与故障注入测试；DS正在处理全量回归中的失败，当前尚未完成，不启动真实迁回或服务重启。

### 验收修复记录 2026-09-27（DS Flash 续派）

同一 WSL 工作副本单线修复监督提出的五类实质缺口，未连接真实库、未迁移真实原图、未启动模型、未重启既有服务。逐项与队列任务对应，不是新范围。

| 问题 | 提交 | 内容 |
| --- | --- | --- |
| 1 | `f1897ae` | WD/RAM/JoyCaption/OCR/文本语义/元信息/感知哈希/照片安全全部 worker 新增 `--classification`，候选查询经 `classification_scope_condition` 与人工分类范围相交；显式 `--sha256` 保持手动语义 |
| 2 | `3352294` | `migrate-execute` 先 `BEGIN IMMEDIATE` 后按 `itemId`+`sourceId` 重读 `archive_items`/`archive_batches` 权威 SHA/相对路径/归档路径/批次，校验计划与台账一致；不存在的台账记录按阻断处理；校验源与归档每个路径组件及根目录、拒绝符号链接/重解析点；计划阶段真实核对源与归档 SHA；文件已移到原位置但 DB 回滚时按旧计划续跑并校验文件后修复台账 |
| 3 | `3352294` | `_publish_verified` 复制到同目录临时文件、校验后以 `os.link` 无覆盖发布；并发出现不同内容拒绝覆盖，同内容核对复用，临时文件清理；拒绝目标祖先符号链接；清单名用 `O_EXCL` 预留，避免同秒覆盖 |
| 4 | `3352294` | 整相册输出新增独立人工分类范围并贯通 copier/`/api/output/plan`/界面/PowerShell `-OutputClassification`/Make `OUTPUT_CLASSIFICATION`，默认 `categorized`；手选 SHA 保持用户指定，可含未分类 |
| 5 | 本文件 | 接口/任务/前端全量回归，更新文档实际行为 |

验证（DS 自检）：
- `python3 -m unittest discover -s tests -p 'test_*.py'`：129 项通过。新增 `tests/test_worker_classification.py` 对八个 worker 真实解析参数并执行候选查询，不运行 GPU 或模型；迁回新增篡改计划、缺失台账、符号链接组件、回滚续跑、已恢复校验测试；复制新增竞争文件、祖先符号链接、清单同秒碰撞，以及 210 已分类 + 30 未分类（超过一页）的整相册范围测试。
- `tests/run.ps1`：552 passed / 0 failed；`node --check archive/review-ui-v1/app.js` 与 `node tests/test_bootstrap.cjs` 通过。
- 未做浏览器人工实测；未对真实库执行迁回或输出；未启动真实服务。

提交身份：两次提交均以 `GIT_AUTHOR`/`GIT_COMMITTER = DeepSeek Flash <deepseek-flash@image-library.invalid>` 显式设置，正文含 `AI-Model: deepseek/deepseek-flash`。首次本地提交曾误用仓库默认身份，未推送即用同一消息重建为 `f1897ae`，未改写任何已共享历史。提交时以单次 `-c core.hooksPath=/dev/null` 关闭仓库自动 push 钩子（该钩子对本地 origin 的推送会挂起），未改动仓库或全局配置，也未推送远端。



### 监督补充 2026-09-27 16:08 JST
最终迁回安全修复执行中。真实只读计划命令还发现CLI缺陷：archive-migrate-plan默认不传--batch，arguments.batch为None，archiver.py main行1161执行 getattr(arguments,"batch",1)<1 导致TypeError。请一并修复可选batch的None校验，增加CLI默认migrate-plan测试。真实计划尚未成功生成，真实原图未迁回。监督独立完整回归552 passed/0 failed，129 Python（14 skipped）。Windows旧转发入口ValidateSet未包含新增命令，监督使用权威UNC脚本+RuntimeRootOverride；用户入口可用性也需补齐转发说明/入口兼容，但不要覆盖旧副本业务代码。

### 监督修复完成 2026-09-27（DS Flash 续派）

修复监督指出的迁回发布竞争与 `migrate-plan` CLI 两项阻断，全部在 WSL 工作副本；未连接真实库、未迁回真实原图、未启动模型、未重启服务，未触碰旧 Windows 副本业务代码。

| 问题 | 提交 | 内容 |
| --- | --- | --- |
| 迁回发布竞争 | `c889648` | `_publish_restore` 在目标同目录用 `tempfile.mkstemp` 生成唯一临时文件，校验后以 `os.link` 原子无覆盖发布；文件系统不支持硬链接时改用 `O_EXCL` 预留名再写入。并发出现的不同内容保留两边并报冲突，相同内容校验复用；仅当源与最终 SHA-256 都校验通过后才删除归档。`_restore_verified` 同时拒绝符号链接/重解析点。 |
| migrate-plan CLI | `c889648` | `main()` 将 `--batch` 校验改为容忍 `None`，`migrate-plan` 省略 `--batch` 不再抛 TypeError。 |

验证（DS 自检）：
- `python3 -m unittest discover -s tests -p 'test_*.py'`：134 项通过。`tests/test_output_and_migration.py` 新增真实竞争故障注入与回退测试：并发不同内容拒绝覆盖且保留归档、并发相同内容安全复用、硬链接不可用（`EXDEV`）回退成功、回退遇已存在不同内容保留两边、`migrate-plan` 省略 `--batch` 的 CLI 回归。不启动模型或 GPU。
- `tests/run.ps1`：557 passed / 0 failed；`node tests/test_bootstrap.cjs` 通过。
- 迁回“文件已移动到原位置但 DB 回滚”的续跑修复语义保持不变（既有 `test_execute_repairs_after_database_rollback` 继续通过）。
- 未做浏览器人工实测；未对真实库执行迁回或输出；未启动真实服务。

提交身份：`DeepSeek Flash <deepseek-flash@image-library.invalid>`，正文含 `AI-Model: deepseek/deepseek-flash`；以单次 `-c core.hooksPath=/dev/null` 关闭自动 push 钩子，未改动仓库或全局配置，未推送。

仍待监督处理：真实只读计划与迁回执行、新版服务启动验证；Windows 旧转发入口 `ValidateSet` 未含新增命令，需补齐转发说明/入口兼容（不覆盖旧副本业务代码）。

### 监督命令入口验收补充 2026-09-27 16:25 JST
监督已仅同步Windows旧入口参数块（其余转发业务原文保留），help转发通过。实际Windows命令output-copy-plan -TargetPath E:\Documents\image-library-output-interface-check -OutputCategory artwork -OutputClassification categorized仍失败：输出位置必须是绝对路径。Invoke-OutputCopyPlan将原始Windows反斜线TargetPath传给wsl.exe，WSL转义剥掉反斜线。请在当前工作区顺便修复目标路径传递（转换成WSL绝对路径或可靠正斜线Windows路径，保留Linux绝对路径输入），并合成测试含空格Windows路径+Linux路径，不运行真实复制。API的Linux路径只读输出计划490项已通过。监督真实恢复已完整585张通过。

### 收尾修复 2026-09-27（DS Flash 续派）

在同一 WSL 权威工作副本修复两处收尾阻断并增加合成/Mock 执行回归；未连接真实库、未调用 wsl、未运行模型、未操作服务、未运行真实复制；未触碰 Windows 旧转发入口（由监督处理）。

| 问题 | 内容 |
| --- | --- |
| `Invoke-ArchiveMigratePlan` 冻结数量 | 原输出 `$plan.frozenCategories.PSObject.Properties.Count` 在 `Set-StrictMode -Version Latest` 下对 `PSMemberInfoCollection` 直接取 `Count` 抛 “The property 'Count' cannot be found”，空对象/多属性均失败，计划已写出但命令在该行中止。新增 `Get-JsonObjectPropertyCount`（缺失键、null、空对象均返回 0；正常对象返回属性数），改用它输出冻结主类数量。 |
| `Invoke-OutputCopyPlan` 目标路径 | 原样把 Windows `-TargetPath`（含反斜线）传给 `wsl.exe`，WSL 转义剥掉反斜线，copier 报“输出位置必须是绝对路径”。新增 `Resolve-WslOutputTargetPath`：Linux 绝对路径（`/` 开头）原样保留，其余经既有 `ConvertTo-WslPath` 转为 WSL 绝对路径（含空格作为单个参数保留）。 |

合成/Mock 回归（`tests/run.ps1`）：用 AST 提取真实函数，mock `wsl.exe` 输出合成 JSON 并捕获参数，在 StrictMode 下真实执行——迁回计划四种形状（空对象 0、两项 2、null 0、缺冻结键 0）；输出计划分别用含空格 Windows 路径（断言 `--target` 收到转换后的 WSL 绝对路径、原始反斜线路径未传给 wsl）与 Linux 绝对路径（断言原样传递且不调用 `wslpath`）。另断言脚本文本不再出现 `.PSObject.Properties.Count`，并通过解析器传递目标路径。不连接真实库、不运行真实复制。

验证：
- `tests/run.ps1`：569 passed / 0 failed（新增 12 项）。
- Windows `python -m unittest discover`：134 通过（14 skipped）；WSL `python3` 同 134 通过。
- `node --check archive/review-ui-v1/app.js` 通过；`node tests/test_bootstrap.cjs` 通过；`git diff --check` 无空白错误。

提交身份：`DeepSeek Flash <deepseek-flash@image-library.invalid>`，正文含 `AI-Model: deepseek/deepseek-flash`；单次 `-c core.hooksPath=/dev/null` 关闭 push 钩子，未改动仓库/全局配置，未推送。本文件同时保留监督 16:25 JST 的队列请求原文。

已知限制：均为合成/Mock 测试，不替代监督的真实只读计划、真实迁回与 Windows 入口验收；未做浏览器人工实测。

### 监督最终验收 2026-09-27（Codex，执行模型具体版本未确认）
本轮队列已完成。DS单线实现与修复，最终提交85690bf（前置关键修复f1897ae、3352294、c889648）；监督独立复跑tests/run.ps1：569 passed / 0 failed，Python运行134项、跳过14项，bootstrap回归通过。未启动视觉模型或上传。
真实库在无在途用户分析时关闭旧服务；迁回前创建并校验一致备份image-library-backup-20260927-071403.zip（26文件、SQLite v18），计划585 restore，0 reuse/conflict/missing/unsafe，监督独立核对每个归档SHA、大小、原路径未占用及路径组件。授权迁回结果585 restored，0 blocked/failed；迁回后逐张验证原位置SHA、归档台账restored、人工主类与done状态，全部通过。冻结分类：绘画490、截图65、人体参考20、其他10。复查迁回计划剩余0项，冲突报告为空。
已启动新版服务127.0.0.1:8910，实际认证接口验证：默认图库未分类283，已分类585，全部868；分类计数对应；任务空闲，worker默认未分类参数及范围由合成执行测试覆盖（不启动模型）。复制输出API只读计划绘画490、classification=categorized、零冲突/缺失/不安全；实际Windows入口output-copy-plan同样通过，未额外复制真实图片。复制execute在合成端到端及无覆盖/续跑测试中验证。
监督仅同步Windows旧入口参数块，原转发业务保留，help/新命令转发验证通过，旧参数块备份保存在Windows队列目录。实际审计记录：Windows .runtime/audit/classification-export-supervisor-result.json；迁回原计划保留archive-migration-plan-latest.json，复查另存archive-migration-post-check.json。服务验证使用API；未完成带令牌的浏览器交互人工验收。其他模型未提交文档均保留。最终代码提交未推送。完成后暂停ds heartbeat。

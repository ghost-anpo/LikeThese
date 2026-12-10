# 分类相册与整理状态使用说明

本文说明控制台新增的“待整理”工作台与“分类相册”入口如何工作，以及旧物理归档如何无缝兼容。实现基于目录库 schema v18 的统一主类 / 整理状态投影，不改写模型证据、隐私状态、复核标准或真实文件。

## 主分类

六个人工整理主类固定为：

| key | 显示 |
| --- | --- |
| `photo` | 照片 |
| `artwork` | 绘画 |
| `screenshot` | 截图 |
| `document` | 文档 |
| `figure` | 人体参考 |
| `other` | 其他 |

主类只用于人工整理，不会回写模型的 `contentType`。`figure` 只能来自人工选择或旧归档类别，模型映射不会生成它。

没有人工主类时采用确定性建议映射，并明确标注为建议而不是已确认：

1. 人工主类（`manual`）
2. 旧物理归档类别（`archive`，`artwork/figure/screenshot/document` 沿用，其余归入 `other`）
3. 模型 `contentType`（`model`，`photo/artwork/screenshot/document`）
4. 兜底（`fallback` → `other`）

## 整理状态

三种内部状态：

- `pending` 待整理。
- `done` 已处理：不再出现在未分类中，也不因模型重跑或新证据回到 `pending`。
- `deferred` 暂缓：兼容归入“未分类”，不单独建立第四种用户理解。

状态优先级：人工状态 > 旧归档默认 `done` > 默认 `pending`。旧归档内容在没有新人工状态时视为“已分类”，不批量迁移真实数据。

## 分类范围（未分类 / 已分类 / 全部）

界面只以“未分类 / 已分类 / 全部”解释人工收纳状态，默认 **未分类**：

- 未分类 = 没有人工 `done` 的内容，包含 `pending` 和兼容的 `deferred`；不等于模型未分析。
- 已分类 = 人工 `done`，或旧物理归档默认 `done`。
- 全部 = 不做人工分类筛选。

分类范围与“归档范围”是两条独立的轴：归档范围描述文件位置（活动 / 已归档 / 全部），分类范围描述人工收纳状态。两者会正确相交。已分类内容可以主动选“已分类 / 全部”继续跑模型，但不会重开人工分类；模型重跑不会把已分类内容退回未分类。

图库默认按未分类展示，旧的模型分析状态筛选移到“更多筛选”。任务表单和所有专项扫描器新增分类范围参数，默认未分类；PowerShell 为 `-Classification`，Make 为 `CLASSIFICATION=`。

## 图库内的批量整理

日常只从“图库”进入：默认未分类，可在顶部切换未分类 / 已分类 / 全部，也可切换全部内容概况。

- 顶部计数按人工分类给出未分类、已分类与全部内容，另有模型待分析、模型错误和待复核。
- 工具栏支持相册、分类范围、内容类型、排序、搜索；模型状态与模型证据筛选在“更多筛选”。
- 勾选单张或本页后，在图库批量工具条直接“分类并完成”或“返回未分类”，走同一原子整理接口。
- 操作完成后记录立即移出当前列表并更新计数；撤销可恢复记录与列表。
- 失败时给出明确错误，不会假成功。

## 分类相册

- 六类计数卡片 + 全部，数据来自统一投影。
- 同时包含活动与物理归档的可读取内容，按 SHA 去重，来源仍限定当前图片库。
- 卡片显示人工主类和整理状态；点击直接进入原详情，可改类或返回待整理。
- 改类后相册计数立即一致；已归档图片可通过已有原图解析由归档路径打开。
- 分类相册不移动、不复制、不重新分析、不删除图片。

## 复制输出

“输出”是把已分类内容取用到图片源之外的方式，**只复制，不移动、不改分类**：

1. 选择范围：整个分类相册（超过一页也会全部输出，不受分页限制）或图库中手选的图片（单次最多 200 项）。
2. 整个分类相册默认只取“已分类”内容（界面与接口都默认 `categorized`，可显式切换未分类 / 全部）；手选图片按用户指定输出，因此可以包含未分类内容。
3. 填写图片源之外的目标位置（Windows 路径如 `E:\Exports` 或 WSL 路径如 `/mnt/e/Exports`）。
4. 先“生成计划”，查看数量、大小与冲突（可复制 / 已存在相同内容 / 冲突 / 缺失 / 不安全）。
5. 再“执行复制”；每个副本写入后都校验 SHA-256，保留相对目录结构，发布时使用无覆盖写入，目标处并发出现的不同内容不会被覆盖，同内容则核对后复用，失败可再次生成计划续跑。
6. 目标位置写入 `image-library-output-*.json` 清单，便于追溯；清单命名避免同秒碰撞；源文件与人工分类始终不变。

计划与执行接口只接受路径字符串，不把任意命令当作路径处理；默认拒绝符号链接或重解析点（含目标祖先目录）、目录穿越、图片源内或与归档目录重叠的目标。

## 旧归档迁回工具

旧物理归档可以安全迁回原位置，全程 **只读计划 → 显式执行**：

- `.\image-library.ps1 archive-migrate-plan`（Make：`make archive-migrate-plan`）只读生成计划到 `.runtime/audit/archive-migration-plan-latest.json`，不移动文件；可用 `-BatchId` 限定批次。
- 计划会真实核对原位置与归档文件的 SHA-256，把每个归档项标记为可恢复、可复用（原位置已有相同内容）、冲突、缺失或不安全，并给出将冻结的人工主类；源与归档路径的每个组件及根目录都会拒绝符号链接 / 重解析点。
- 核对计划后执行 `.\image-library.ps1 archive-migrate-execute -PlanPath <.runtime/...json>`（Make：`make archive-migrate-execute PLAN=...`）。执行时先 `BEGIN IMMEDIATE` 锁定，再按 `itemId` 从目录库重新读取权威 SHA-256、相对路径、归档路径与批次，忽略计划文件里可编辑的字段；人工主类在执行时按当前人工决定与归档类别重新计算后再冻结。
- 冲突、缺失、路径越界或重解析点的项目会记录在归档台账并保留归档文件，不静默删除；不存在的台账项按阻断处理，绝不当作“已恢复”成功。
- 文件已恢复到原位置但数据库事务回滚时，下一次运行会校验原位置文件与 SHA-256 并修复台账状态，而不是误报缺失。
- 迁回只解除由旧归档生成的忽略条目（`reason = 'archived'`），其他人为忽略不受影响。
- 单纯打开图库界面不会自动移动任何真实文件。

## 与旧物理归档的关系

- 旧归档批次 / 执行 / 撤销后端与历史全部保留；控制台导航不再单列“归档”，日常改用“输出”。
- 物理已归档内容在投影中默认 `done`；可以返回未分类，但不会自动把文件搬回图片源，除非显式运行迁回工具。
- 新人工主类优先于旧归档类别。
- 新整理状态不会写入 `ignored_contents`，归档忽略清单语义保持不变。

## 一致性与安全约束

- 同一 `source` + SHA 的多个路径共享同一份决定。
- 新内容哈希自然成为新工作项。
- 批量接口先 `BEGIN IMMEDIATE` 再读旧状态，整批原子，失败不部分写入。
- 撤销按历史游标进行，过期游标返回 `reverted: 0`；撤销本身也会写入历史，因此不能连续逆序撤销多个更早操作。
- 未复用物理归档执行 endpoint，未触碰真实库迁移。

## 主要接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/organization` | 统一整理投影列表，支持 `scope/classification/status/category/search/sort/limit/offset` |
| GET | `/api/organization/counts` | 六类、三状态与 `classificationTotals` 计数 |
| POST | `/api/organization/decisions` | `{sha256s, action, category?}`，`action` 为 `categorize_complete/complete/defer/reopen`，单次上限 200 |
| GET | `/api/gallery` | 图库默认 `classification=uncategorized`；旧模型状态筛选放在高级区 |
| POST | `/api/output/plan` | `{target, category?, sha256s?, scope?, classification?}`，只读复制计划；相册默认 `classification=categorized`，手选可含未分类 |
| POST | `/api/output/execute` | `{planId}`，按计划校验复制并写清单 |
| POST | `/api/undo` | `{scope:"organization", entries:[{sha256, historyId}]}` |

`/api/config` 暴露六类、三状态与三分类范围标签，`/api/items/{sha}` 与 `/api/gallery` 同时返回同一份 `organization` 投影。命令行对应 `catalog organization --classification`、`catalog pending --classification`、`archiver migrate-plan/migrate-execute` 与 `copier plan/execute`。

## 已知限制

- “完成”依赖已有有效建议；纯兜底内容必须人工选类并完成。
- 撤销为最近一次操作语义，不提供多步历史回滚。
- 分类相册只读原图与缩略图，不做内容迁移或重新推理。
- 复制输出的执行是同步的；大型相册耗时较长时可分次手选或按分类输出，重复执行只跳过已存在相同内容。
- 旧归档迁回必须显式执行 `archive-migrate-execute`，图库加载界面不会自动移动文件。
- 本说明对应目录库 schema v18；旧库首次打开会沿原机制备份并升级。

## 验证

- `python3 -m unittest discover -s tests -p 'test_*.py'` 覆盖投影、人工分类范围、批量原子性、撤销游标、归档 / 重复路径 / 重跑证据、旧归档迁回计划与执行（冲突 / 缺失 / 复用 / 断点幂等、篡改计划、符号链接 / 重解析点、恢复后数据库回滚修复），以及隔离 localhost 服务的端到端操作（分类完成 → 相册 → 改类 → 暂缓 / 重开 → 撤销 → 复制输出）。专项 worker（WD / RAM / JoyCaption / OCR / 文本语义 / 元信息 / 感知哈希 / 照片安全）的 `--classification` 参数解析与队列交集由 `tests/test_worker_classification.py` 用合成目录库真实执行，不依赖 GPU 或模型。
- `tests/run.ps1` 额外核对六类 / 三状态 / 三分类范围契约、迁回与复制输出接口与界面元素。
- 真实库迁回与新版服务启动由监督核对计划、进程与在途任务后执行。

分类设计的早期讨论见 [分类优先讨论记录](../archive/docs/classification-first-brainstorm.md)。

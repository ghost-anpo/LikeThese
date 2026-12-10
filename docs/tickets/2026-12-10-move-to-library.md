# 工单：移到其他图库（一次派发，三道闸门）

仓库：WSL `~/Developer/image-library`。开工前读根目录 `AGENTS.md`，提交身份和 `AI-Model` 记录按它的规则来。

## 目标

用户的整理流程是一条反复跑的流水线：手机导入 Main → 用模板（如「音游 / Arcaea」）找出一批截图 → 移到另一个图库（如 Rhythm/Arcaea）→ Main 变干净 → 下次导入再来一轮。

本工单要做的就是「移到其他图库」：文件真的从 Main 移走，分析结果和人工设置跟着带过去，可以撤回，移走的图以后再导入 Main 时自动跳过；模板不能因为例图离开 Main 而失效。

## 0. 总规则（先读）

1. **开工前先运行 `git status`。** 除了 `debug.log` 和 `scratch/` 之外，如果还有别的未提交改动，就停下来问用户，不要在别人的改动上接着写。
2. **分三段做：A 模板 → B 移动引擎 → C 预览与界面。** 每段结束必须过闸门：闸门里列的测试和检查全部通过后，单独提交一次，再进入下一段。任何一条不通过，就停下来报告，不要放宽断言硬过，也不要先跳到下一段。
3. **不要对真实图库执行移动。** 不在 `/mnt/e/Album` 下创建、移动或删除任何文件，也不调用真实 `catalog.sqlite3` 的写接口。需要真实数据时，先把 `~/.local/share/image-library/catalog.sqlite3` 复制到临时目录（用 SQLite backup API 复制，保证包含 WAL 里的内容），只在副本上操作。第一次真实移动由用户在界面里自己做。
4. **本期不做：** 跨图库共用模板（模板仍属于某一个图库）、父模板「按子模板分发」、「自动归类到待移动列表」、模型换代后用新模型重算例图、人物聚类迁移。
5. **不加多余防御代码**，具体见第 5 节。
6. **用户能看到的文字一律用大白话**，具体见第 6 节。

## 1. 已确认的事实（不用再查）

**图库**

- 已注册的图库：`Main`（source 2，`/mnt/e/Album/Main`）和一个旧链接 `iPad`（source 3，`/mnt/e/Album/Main/iPad`）。旧链接通过 `library_scope_aliases` 指向 Main 的 `iPad` 子目录，还保留着旧索引。
- **Rhythm 还没注册。**
- `/mnt/e/Album/Rhythm/Arcaea` 已有 193 个文件，是之前一次展平导出产生的，来源全部在 Main 的 `iPad/` 下，清单在 `/mnt/e/Album/Rhythm-metadata/`。所以用户第一次真实移动时，这 193 项应该全部是「目标已有相同文件，直接沿用」。

**模板**

- 模板现在按 `(source_id, sub_scope)` 分开保存，进入子目录视图时只列出该子目录自己的模板。
- 现有 9 个模板都在 source 2 下：
  - 1 号「音游」、2 号「Phigros」：`sub_scope='iPad'`，是早期草稿，Phigros 只有 7 张正例、1 张负例。
  - 3–9 号：`sub_scope=''`（根目录），是正式的一套：音游 → Phigros / Cytus II / Malody / Arcaea / OSU，另有「黑板」。
  - 例图共 301 张正例、49 张负例，合计 350 条 (template_id, sha)。
- 子目录视图下，服务端用 `library_scope.restrict` 把查询限制在该目录内。`pattern_templates._corpus` 取活动图片用的是不带 `main.` 前缀的 `assets`，所以匹配语料本来就只包含当前目录。

**清除与扫描**

- `asset_purge._delete_rows` 会删除**所有同时含 `source_id` 和 `sha256` 两列的表**中的行（跳过名单只有 `assets`、`trash_items`、`asset_purge_ocr_pending`）。**本工单新建的表一律不能同时有这两个列名**，否则「清除数据库记录」会把它们一起删掉。来源图库用 `from_source_id`，目标图库用 `to_source_id`，模板例图用 `origin_source_id`。
- `ignored_contents` 只有 `sha256` 一列，不区分图库，扫描时对所有图库生效。「已移走」不能复用这张表，否则 Rhythm 扫描时也会跳过这些图。
- 分类结果有一部分直接存在 `assets` 行上（`content_type`、`sensitivity`、`summary`、各类 `*_tags_json`、`classification_status` 等），不全在独立表里。
- `ProjectTrash.move(source_id, shas, reason)` 会把 Main 中该 SHA 的**所有**活动副本（可能不止一个路径）一起移进回收站，并把 `assets.state` 改成 `trashed`。扫描时会跳过 `trashed` 的路径。

**可复用的现有逻辑**

- `apple_metadata_importer.reuse_analysis(db, source_id, shas)` 已经实现了按 SHA 跨图库复制模型结果，覆盖 `REUSABLE` 里的表：`specialized_analysis`（OCR 那类除外）、`asset_embeddings`、`asset_color_spectrum`、`perceptual_hashes`、`asset_colors`。它的注释写明：人工状态、OCR sidecar、人物不跨图库复用。这个原则对「复制」成立；对「移动」，人工状态要跟着走，见 3.2。
- OCR 索引（`ocr-semantic-index.sqlite3`）有按图库增量建索引的逻辑（`ocr_semantic_index.index_work_plan`），数据来自 sidecar 文件。

**当前代码状态**

- `pattern_templates.py` 已经有一版临时方案：`_detached_vectors`，以及 `save()` 里的 `retained` 放行逻辑。A 段会取代它们。

## 2. A 段：模板独立保存 + 同一图库共用一棵模板树

### 2.1 例图独立保存

**目的：** 例图原件从 Main 移走，或者记录被清除以后，模板照样能用。

1. 新表 `pattern_template_samples`：
   - 主键 `(template_id, sha256)`，`template_id` 外键关联 `pattern_templates(id)`，设 `ON DELETE CASCADE`。
   - 其他列：`label`（positive/negative）、`model_id`、`dim`、`vector_f16`、`ocr_terms_json`（`ocr_terms()` 的结果，不存 OCR 原文）、`width`、`height`、`origin_source_id`、`origin_relative_path`、`pinned_at`。
2. `save()` 里只要例图有变化，就在**同一个事务**里同步这张表：新增的写入，移除的删除。只有新加入的 SHA 才需要满足「来自当前目录、已有 CLIPstral 索引」，已经存在这张表里的直接放行。
3. `match()` 只从这张表读例图的向量、文字线索和画幅。被比较的语料仍然是当前目录的活动图片，这部分不变。**删除 `_detached_vectors` 和 `retained` 临时逻辑，不要留作兜底。**
4. 给现有模板补数据：一次性运行，重复运行结果不变。执行前要有备份，沿用现有 schema 迁移的备份方式。缺向量的例图不要静默跳过，要逐条列出，并以 `missingSamples` 返回给模板接口。
5. 例图的 `model_id` 和当前 `clipstral_index.MODEL_ID` 不一致时，不参与匹配。模板接口返回 `staleSamples` 数量，模板页显示「N 张例图是用旧模型学习的，暂不参与匹配」。本期不做重算。
6. 缩略图保护：`asset_purge._cache_paths` 删除 `thumbs/{sha}.jpg` 前，先查 `pattern_template_samples`，被引用就保留。
7. 「已选样例」网格改为按这张表列出。

### 2.2 同一图库共用一棵模板树

**目的：** 不管在 Main 根目录还是在 `Main / iPad` 这样的子目录打开「模板归集」，看到的都是 Main 的同一棵模板树；匹配结果只显示当前目录里的图。

1. 模板只属于图库，不再按子目录区分。删除 `sub_scope` 列和 `pattern_scope` 索引，改建 `(source_id, parent_id)` 索引。
2. 列表、保存、删除这几个接口（`review_server.py` 里调用 `patterns.list / save` 和 `DELETE FROM pattern_templates` 的地方）都不再按子目录过滤。
3. 匹配继续用子目录限制后的连接，所以子目录里只显示该目录的匹配，这一点不用改。
4. 在子目录里编辑模板：新加的例图只能从当前目录里选，这一点沿用现有校验；目录外的已有例图保留不动。
5. 迁移时把现有子目录模板挪到根目录。顶层重名的，在名称后面加「（iPad 旧）」这样的后缀，例如 1 号改为「音游（iPad 旧）」，它的子模板不用改名。**不要自动删除任何模板**，草稿由用户自己在界面里删。
6. 前端不需要知道模板来自哪个目录，去掉相关的参数和状态。

**闸门 A：**

- [ ] 在真实库**副本**上跑迁移：
  - 例图表应有 350 条；如有缺失，逐条列出。
  - 9 个模板都在根目录，1 号改名为「音游（iPad 旧）」。
- [ ] 仍在副本上，分别在根目录和 `iPad` 子目录匹配 Arcaea（7 号，0.65 阈值）：子目录的匹配结果是根目录结果的子集，并且路径全部在 `iPad/` 下。
- [ ] 仍在副本上，记下根目录 Arcaea 的匹配名单，然后用 `asset_purge.purge` 清除它 47 张正例在 source 2 的记录，再匹配一次。从前一份名单里去掉这 47 个 SHA 后，两份名单应该一致。如果因为 OCR 词频变化出现差异，列出差异项和原因。清除后这 47 张的缩略图文件仍然在。
- [ ] 新增测试：
  - 设样例、取消样例、删除模板时例图级联删除；模型 ID 不一致时计入 `staleSamples`。
  - 子目录里能看到根目录建的模板；子目录里新增目录外的例图会被拒绝；目录外的已有例图在子目录里编辑后仍然保留。
- [ ] 全部现有 Python 测试通过（包括 `tests/test_review_subscopes.py` 中原有的模板隔离用例，按新规则修改）。
- [ ] 提交 A 段。

## 3. B 段：移动引擎（只做后端，不碰界面）

### 3.1 新表

- `library_transfers`：批次。列包括 `from_source_id`、`to_source_id`、目标子目录、放置方式（keep/flat）、冲突处理方式（skip/suffix）、`template_id`（可空）、阈值、创建时间、状态（`planned / running / stopped / done / reverted`）。
- `library_transfer_items`：逐项。列包括 `transfer_id`、`sha256`、源相对路径、目标相对路径、目标动作（`reuse / copy / conflict`）、状态（`pending → placed → registered → carried → removed → done`，另有 `failed`、`reverted`）、`trash_batch_id`、`error`。
- `transferred_contents(from_source_id, sha256, transfer_id)`：记录已移走的内容。

`library_transfer_items` 和 `transferred_contents` 都不能被「清除数据库记录」删掉，这一点要写测试。

### 3.2 每一项的步骤

每一步执行前先检查当前状态，执行完立刻写入新状态。进程在任何两步之间中断，重新执行都能从中断处接着做完，结果和没中断时一样。

1. **放置**：目标已有相同 SHA 的文件，就沿用它；否则用 `copier._publish_verified` 复制并校验。目标路径已被不同内容占用时，标为 `failed`，不要覆盖。
2. **登记**：在目标图库建 `assets` 行。把 `catalog.command_scan` 里插入新资产的 SQL 抽成一个函数，扫描和这里共用。
   - 目标行不存在，或者目标行的 `classification_status` 还是 `pending`：把 Main 行上的分析列复制过去。用 `PRAGMA table_info(assets)` 取列，排除身份和路径相关的列（`id`、`source_id`、`relative_path`、`size_bytes`、`mtime_ns`、`state`、`first_seen_at`、`last_seen_at`、`last_seen_run_id`）。
   - 目标行已有分析结果：保留目标的。
3. **带走成果**：
   - **模型结果**：直接调用 `reuse_analysis(db, to_source_id, shas)`，不要另写一套。
   - **`REUSABLE` 之外、移动时也要带走的**：人工类表（`review_state`、`manual_privacy_state`、`manual_artwork_state`、`organization_state`、`memory_notes`），以及 `asset_ocr_text`、`asset_metadata`、`apple_asset_metadata`、`ai_input_provenance`。复制规则：目标没有这一行就复制（`source_id` 换成目标图库）；目标已有就保留目标的。人工类表里目标已有且内容不同的，记为「人工设置冲突」，计入批次统计。
   - **OCR sidecar**：文件复制到 `<目标图库>.ocr/<新相对路径>`。Main 里 `analysis_kind='text_safety_ocr'` 的那行 `specialized_analysis` 复制到目标图库，同时改写 `result_json.ocrSidecar.relativePath`。**不复制 OCR 索引库**，Rhythm 的 OCR 索引交给现有的增量索引任务去建。
   - **名单要显式写出**：在模块顶部写 `CARRY_TABLES` 和 `SKIP_TABLES`，`REUSABLE` 里的表算作带走。`SKIP_TABLES` 至少包括：`face_detections`、`face_clusters`、`face_cluster_pending`、`live_photo_pairs`、`archive_*`、`trash_items`、所有 `*_history`、`manual_privacy_undo_entries`、`zero_shot_prompt_cache`。
   - **名单完整性测试**：数据库里每张同时含 `source_id` 和 `sha256` 的表，必须**恰好出现在一个名单里**。以后有人加新表时，这条测试会失败，提醒他决定这张表要不要带走。
4. **移出 Main**：调用 `ProjectTrash.move`，原因写「已移到 Rhythm / Arcaea」（换成实际的图库名和子目录），并把返回的批次号记进 `trash_batch_id`。如果中断发生在移进回收站之后、写状态之前，重跑时要能根据回收站里的记录认出这一项已经完成。
5. **防止重现**：写入 `transferred_contents`。Main 扫描时，遇到 `from_source_id` 是本图库、SHA 在这张表里的文件，就跳过并计数。扫描结果里显示「N 张已移到其他图库，已跳过」。

### 3.3 运行方式

- 放进现有的顺序任务队列运行，不另开线程。这样不会和扫描、分析同时写库。
- 每处理完一项检查一次「停止」请求。停止后批次状态为 `stopped`，可以继续执行。
- 只处理预览时冻结的名单。执行期间新进来的图片，留到下一批。
- 不动旧链接 source 3（`iPad`）的任何行。

### 3.4 撤回

- 支持整批撤回和单项撤回。
- 从项目回收站把原件恢复到原路径（复用回收站的恢复逻辑）。回收站已经清空的，从目标副本复制回原路径，并校验 SHA。
- 删除 `transferred_contents` 中对应的行，条目状态改为 `reverted`。
- 目标侧：本次新复制过去的文件，连同它的 `assets` 行一起删除；沿用的文件和带过去的成果行都保留。

**闸门 B：** 全部用临时目录和临时数据库，注册两个图库后测试：

- [ ] 三种目标动作都覆盖：沿用、复制、同名不同内容。
- [ ] 展平后批内重名：跳过模式与加短 SHA 后缀模式各测一次。
- [ ] Main 中同一 SHA 有两个路径时，两个都进回收站。
- [ ] 中断注入：分别在每个状态之后抛异常，再续跑，最终数据库和文件状态与一次不中断的完整运行一致。
- [ ] 撤回：整批撤回、单项撤回、回收站已清空时的撤回。
- [ ] 把已移走的文件放回 Main 的另一个路径，重新扫描：被跳过并计数。在 Rhythm 扫描同一内容：不跳过。
- [ ] 对 Main 执行「清除数据库记录」后，`transferred_contents`、`library_transfer_items`、`pattern_template_samples` 都不受影响。
- [ ] `CARRY_TABLES` / `SKIP_TABLES` 名单完整性测试。
- [ ] 带走后，目标的 `assets` 分析列、人工状态、sidecar 路径都正确。
- [ ] 全部现有测试通过。
- [ ] 提交 B 段。

## 4. C 段：预览与界面

### 4.1 入口

- 底部批量栏：放在「导出」后面，文字「移到其他图库…」，跟随选择状态启用。
- 模板归集页操作行：放在「导出」后面。模板已经记住去向时，按钮文字改为「移到 Rhythm / Arcaea」。去向保存在 `pattern_templates` 的新列里。

### 4.2 预览对话框

点击预览时，冻结名单并写入 `planned` 批次。对话框内容：

- **范围**：已选的 N 项 / 此模板全部匹配（只算当前目录）。
- **目标**：只能选已注册的图库，并且排除当前图库和它的旧链接。子文件夹从 `LibraryRegistry.children` 里选，也可以新建一个。新建时只允许单层名称，名称要通过 `visible_directory` 检查。不提供任意路径输入框。
- **放置**：保留来源目录 / 展平。
- **记住为该模板的去向**：勾选框，只在从模板发起时出现。
- **结果数字**：直接沿用、需要复制、冲突、人工设置冲突；Main 里另有 N 份相同副本，会一起移走。
- **会带过去 / 不会带过去**：分别列出各类数量，人物聚类单独说明。
- **匹配分最低的 12 张**：只在从模板发起时出现，显示缩略图和分数。
- **冲突明细**：可展开。另有开关「冲突项加短 SHA 后缀」，默认关闭，即跳过冲突项。

参考样式：

```
移到其他图库
────────────────────────────────────────
范围   ● 已选的 193 项   ○ 此模板全部匹配（65%，193 项）
目标   [Rhythm ▾] / [Arcaea ▾]          ☑ 记住为 Arcaea 模板的去向
放置   ○ 保留来源目录   ● 展平
────────────────────────────────────────
将 193 项移到 Rhythm / Arcaea
  · 193 项目标里已有相同文件，直接沿用
  · 0 项需要复制
  · 0 项冲突
将带过去：拍摄信息 193 · 人工分类 12 · 隐私标记 0 · 备注 3 · 模型分析 193
不会带过去：人物聚类（3 张含人脸，需要在 Rhythm 重新聚类）
完成后，这批内容从 Main 的日常浏览中移出；以后再导入相同图片时自动跳过

▸ 匹配分最低的 12 张（建议扫一眼）  [缩略图条]
▸ 冲突明细
                               [取消]  [移动 193 项]
```

### 4.3 执行中和完成后

- 进度显示「已完成 120 / 193」，带「停止」按钮。
- 有未完成的批次时，再打开对话框显示「上次移动还剩 73 项，继续」。
- 完成后弹提示「已移动 193 项到 Rhythm / Arcaea」，提示里带「撤回」。
- 「操作历史」里记一条，可以整批撤回，也可以展开后单项撤回。

**闸门 C：**

- [ ] 现有前端测试（`tests/*.cjs`、`browser_smoke.py`、`browser_phase1.py`）通过；新增入口按钮启用状态的测试。
- [ ] 在临时图库上用浏览器完整走一遍：预览 → 执行 → 中途停止 → 继续 → 完成 → 撤回。截图附在报告里。
- [ ] 按第 6 节逐条自查界面文字。
- [ ] 提交 C 段。

## 5. 不要写的防御代码

- 不要写吞异常的 `try/except`。每项失败时，把一句中文原因写进 `error`，状态标为 `failed`，然后继续下一项；批次结束时汇总失败数。
- 不要在代码里检查本工单自己建的表是否存在。
- 不要保留旧逻辑作为兜底，包括 `_detached_vectors`、`retained`、「例图表里没有就回去读 Main」、「按 sub_scope 查不到就再按根目录查」。
- 接口入口已经校验过的参数，内部函数不再重复校验。前端只做显示层面的禁用，不再复写后端规则。
- 不要为「理论上可能」的情况加分支，比如「目标图库在执行中被删除」。真遇到了就让它报错，标为 `failed`。

## 6. 界面文字规则

- 不出现内部词：`reuse`、`copy`、`skip_identical`、`carried`、`pending`、`source_id`、`sha256`、`sub_scope`、`CLIPstral`、`sidecar`、`snapshot`。只有文件名后缀里的短 SHA 可以出现。
- 数字只说结果：说「直接沿用 193」，不说「skip_identical: 193」。
- 错误提示要说清楚发生了什么、用户该怎么办。例如说「目标里已有同名文件，但内容不同，已跳过。可以打开冲突明细查看」，不说「ValueError: 目标同名但内容不同，拒绝覆盖」。
- 按钮写动作和对象，例如「移动 193 项」，不写「确定」。

## 7. 完成报告

按 A、B、C 三段分别写：提交号、闸门清单逐项结果、闸门 A 的真实库副本数据、已知限制。最后写一段「用户第一次真实移动前要做的事」：

1. 在界面里删掉「音游（iPad 旧）」草稿模板，可选。
2. 在界面注册 `/mnt/e/Album/Rhythm`，只扫描，不跑分析。
3. 在 Main 的 Arcaea 模板上点「移到其他图库」，目标选 Rhythm / Arcaea，放置方式选「展平」。
4. 预期看到：193 项全部「直接沿用」，0 项复制。

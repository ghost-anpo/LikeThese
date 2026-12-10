# 后端计时与失败诊断修复报告

2026-09-27，DeepSeek Flash 执行。工单见 `archive/docs/ds-backend-timing-workorder.md`。
本轮在原未提交成果上单线续接，完成“监督追加：真实使用暴露的阻断”，并补齐报告。
全程只读观察真实库由监督完成；本报告结论来自合成库、Mock 与真实函数调用链，未运行
模型、未下载依赖、未访问真实数据库、未重启服务、未提交 Git。

## 0. 本轮追加阻断与结论

| 阻断 | 根因 | 修复 | 验证 |
| --- | --- | --- | --- |
| 通用分类 20 项全部 succeeded、队列 classified 增加 20，进程仍 exit1，日志末尾 `catalog error: 'artworkPresence'` | `wsl/catalog.py` 的 `command_export` 对旧人工标准 `standard_json` 直接用 `human_standard[standard_key]`；旧标准没有 `artworkPresence` 键即 `KeyError`。缺失发生在收尾导出/预览阶段，推理与写回已经成功 | `command_export` 改为缺键回退到已存模型证据，不写回、不覆盖成功结果 | `test_catalog.py::test_export_tolerates_legacy_human_standard_without_artwork_presence` |
| 所有 PowerShell 通用分类 item 事件缺 `seconds` | `Complete-AndCheckpointVisionWorkItem` 从 `Entry.PSObject.Properties['clientElapsedMilliseconds']` 取值，但真实形状是 `Entry.performance.clientElapsedMilliseconds` | 改从嵌套 `performance` 读取；失败项仍不伪造时长 | `test_timings.py::VisionChainTests`（真实 PowerShell 函数链） |
| 流水线深度 2 并行墙钟延迟被当成每项串行吞吐 | 事件未带深度，后端对重叠墙钟求和/乘剩余量算 ETA | 事件带 `pipelineDepth`；后端按深度隔离样本并标记 `parallel`，并行样本不发布 `etaSeconds` | `test_timings.py` 3 个深度/ETA 用例 |
| 现役旧后端不解析新事件，只用普通日志 `[n/N]`，导致 progress=null、机器 JSON 直接入日志 | 通用分类只发结构化事件，没有可读进度行 | 每项同时输出 `[n/N] <sha12> done|ERROR`；新版解析隐藏事件行，旧版解析继续读 `[n/N]` | `VisionChainTests` 断言日志隐藏事件且解析出 `[n/N]` |

未采用“吞异常/强制 exit0”伪装成功：导出兼容在根因处修复；推理失败、解码失败、
写回失败仍以非零退出码和错误状态如实上报。

## 1. 可靠计时采集（工单 §1）

- `wsl/timing_events.py`：单行压缩 JSON、专用前缀 `@@image-library-timing@@`、写后
  `flush`；`ItemTimer`/`StageTimer` 用 `time.monotonic` 显式计时。`processing` 与
  `inference` 两种单位分开，只有围绕模型调用的文本语义标为 `inference`。
- 覆盖：通用分类（PowerShell）、RAM++、WD、JoyCaption、OCR、文本安全/隐私语义、
  NudeNet/Marqo 均逐项发出事件或 `ItemTimer`；单张/随机/批量入口通过 `task` 别名
  归一到同一分析 kind。
- 子进程无缓冲：后端 `PYTHONUNBUFFERED=1`，PowerShell 转发链各 `wsl.exe ... env
  PYTHONUNBUFFERED=1`；PowerShell 直接执行时用 `[Console]::Out.Flush()`。
- 失败/跳过/停止/空任务/启动失败都安全结束；单项平均只用成功有效样本，失败与跳过
  单列计数。

## 2. 统计与 ETA（工单 §2）

- `TaskTimings` 以 `analysisKind|modelId|modelRevision|profileKey|provider|unit|pipelineDepth`
  为键，revision/profile/provider/unit/深度变化即隔离样本；入口别名共享。
- 最近 10 个有效成功项平均；不足 10 显示样本数/暂无稳定估计。旧
  `analysis-timings.json` 仅以“历史估算”兼容读取，不并入新样本、不用于 ETA。
- 原子落盘（临时文件 + `os.replace`）并加锁；`version: 2` 新结构带 `legacy` 段。
- 暂停在模型加载阶段时不发布 ETA，明确“正在加载模型”；`run` 事件记录真实任务总耗时。
- 前端（`archive/review-ui-v1/app.js`）关键口径：
  - `平均处理/推理 N 秒/项（近 M 项）`，单位由 `unit` 决定；
  - 并行流水线追加 `（流水线深度 D，并行墙钟延迟含等待，不估算剩余）`；
  - 现有 ETA 只在后端确实给出 `etaSeconds` 时显示。

## 3. 失败核查与诊断（工单 §3）

- `wsl/diagnose_failures.py`：`mode=ro` 只读连接 + `PRAGMA query_only=ON`；绝不升级
  schema、不改名文件、不生成预览。
- 以“当前启用 profile”的 `specialized_analysis` 物化行为当前失败，`analysis_run_history`
  中非启用 profile 归为历史失败，避免一条旧失败与新成功重复计数。
- 分类为文件缺失/解码/环境配置/推理/未知，输出短错误码与建议（核查路径、转码兼容、
  限定范围重试），不泄露 OCR/摘要内容、令牌或完整私人路径。
- 明确标注旧版 dtype/CuBLAS 属历史环境错误，不代表现用模型需要更新；缺失数据或
  损坏容器重跑未必解决。

## 4. 本轮改动文件

- `wsl/catalog.py`：`command_export` 缺键兼容。
- `image-library.ps1`：`Complete-AndCheckpointVisionWorkItem` 嵌套 `performance`
  取值、`pipelineDepth` 标注、`[n/N]` 可读进度行。
- `wsl/review_server.py`：`TaskTimings.pipeline_depth`、键与快照带深度、
  `_live_timing_locked` 对并行样本不发布 ETA。
- `archive/review-ui-v1/app.js`：并行流水线计时口径标注。
- 测试：`tests/test_catalog.py`、`tests/test_timings.py`、
  `tests/vision_timing_chain_probe.ps1`（新增）、`tests/run.ps1` 断言。

## 5. 验收与回归结果

本轮实际执行的命令与结果（合成库/Mock，全程工作区内）：

- 真实 PowerShell 调用链（AST 提取生产函数，仅 mock HTTP 边界与目录写回，再经真实
  解析器）：
  - `python3 -m unittest test_timings` → **18 tests OK**；
    `VisionChainTests` 断言事件 `seconds == 2.5`、`pipelineDepth == 2`、
    `analysisKind == general_vision_classifier`；日志隐藏事件行、保留 `[1/1]`；
    记录样本 `totalSeconds == 2.5` 且 `parallel == true`。
- 目录导出兼容：`test_export_tolerates_legacy_human_standard_without_artwork_presence`
  通过；导出前后资产行哈希一致（只读）。
- WSL 全量 Python：`python3 -m unittest discover -s tests -p 'test_*.py'` →
  **155 tests OK**（约 28s）。
- UI/引导：`node tests/test_ui_structure.cjs`、`node tests/test_bootstrap.cjs` → 均通过。
- 综合入口：`pwsh -NoProfile -ExecutionPolicy Bypass -File tests/run.ps1` →
  **606 passed, 0 failed**（Windows Python `Ran 155 tests ... OK (skipped=14)`，
  跳过项为需要 Linux 专属条件的用例）。新增断言“嵌套 performance 读取/流水线深度/
  可读进度行/旧人工标准兼容/并行无 ETA/UI 口径”全部 PASS。
- `git diff --check` → 退出码 0（仅 LF/CRLF 提示，无空白错误）。

## 6. 真实适用范围与已知限制

- 真实适用范围：结构化事件、键归一、窗口平均、原子落盘、深度隔离与并行 ETA 抑制、
  导出兼容均由真实函数/真实解析器/合成 SQLite 验证；PowerShell 链路由真实生产函数
  执行，只有网络与目录写回被 mock。
- 未做、也不应在本轮做：真实模型推理、真实库读写、服务重启、失败任务重试。旧版
  dtype/CuBLAS 错误不作为现用模型更新依据。
- 旧后端兼容是“渐进协议”：现役旧服务仍会把 `@@image-library-timing@@` JSON 行显示
  在日志中，但 `[n/N]` 行已可恢复进度；监督重启到新版后端后事件行会被隐藏。
- 并行流水线下 `seconds` 是含排队等待的墙钟延迟，仅用于展示口径，不作为串行 ETA。
  若将来需要并行剩余时间，应另采“串行等效吞吐”而不是对延迟求和。
- 通用分类失败项无 `performance`，因此不产生 `seconds`；这是有意的（失败不污染成功
  均值），但意味着失败项的“处理时长”目前不可见。
- 诊断只覆盖启用 profile 的物化行；`analysis_run_history` 若在某些旧库不存在则历史段
  为空，属预期降级。

## 7. 交接

改动已留在工作区，未提交、未重启。监督确认无在途任务后重启验证即可；建议验证点：
一次通用分类（确认事件带 `seconds` 与 `pipelineDepth`、`[n/N]` 进度、退出码 0）、
一次含旧人工复核记录的 `catalog-preview`/导出（确认不再 `artworkPresence` 报错且无
需重跑），以及任务页并行流水线不再显示假 ETA。

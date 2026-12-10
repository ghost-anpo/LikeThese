# image-library 演进路线图（终生个人相册版）

> 权威仓库：WSL `~/Developer/image-library`  
> 更新日期：2026-12-06 · 用户长期愿景见 [user-vision-wishlist.md](user-vision-wishlist.md) · 架构蓝图见 [lifetime-album-architecture.md](lifetime-album-architecture.md)  
> 参考标杆：借鉴 Immich（混合检索/OCR/叠放）、Eagle（以图搜图/主色调/截图搜字）、TagStudio（原图零侵入）、PhotoPrism（本地目录友好），坚持「单文件 SQLite + 原图只读 + 单人/Agent 可控」。

---

## 已完成里程碑（v0.3 底座）
- ✅ 视觉重构 + 三套主题（石墨 / 午夜 / 浅色）+ 命令面板（`Ctrl+K`）+ 沉浸大图灯箱 Pro（胶片条、1–8 快捷分类、内联备注、滚轮缩放拖拽）
- ✅ 全站有效隐私遮挡（覆盖图库、分类相册、复核、批量速审、详情、去重、灯箱，含 `isSensitive` + 文本安全网）
- ✅ 8 大类体系（照片 / 绘画 / 截图 / 游戏 / 表情包·Meme / 文档 / 人体参考 / 其他）+ 人工复核大类速审 + 按建议批量确认 + 复合撤销
- ✅ SigLIP 2 多语言画面向量底座（10× 加速建索引 + 9.5 秒零样本大类预分类 + 自定义智能主题 Smart Collections）
- ✅ 缩略图 8 线程预热 + 浏览器 `immutable` 强缓存（0ms 翻页）+ HTTP 206 视频内联播放 + 资源管理器定位 & 自定义右键菜单
- ✅ 精简高信号测试机制（`make test-quick`）

---

## 当前连续推进计划（A → B → C → D）

### 阶段 A｜一键极速入库 + 智能去重防误判（~25–35 分钟）
- `wsl/ingest.py` + `make ingest` + 任务页一键入口：串联 `scan → thumb-prewarm → metadata → phash(缩略图加速) → semantic-index → zero-shot-triage`。
- **重文档/截图文字感知去重**：修复 pHash 把不同白底文字截图误聚成大组的问题；加入宽高比校验 + SigLIP 2 向量核验 + OCR 文本相似度校验（文字不同绝不判相似）。

### 阶段 B｜截图/文档全文 OCR 搜图 + 混合检索（~40–55 分钟）
- `wsl/ocr_fts.py` + SQLite FTS5（CJK trigram）：仅对 `screenshot` / `document` / `meme` 跑本机 `PP-OCRv6-medium`，实现截图内文字毫秒级全文检索，并为文档去重提供真实文本比对依据。
- 混合检索：`画面语义` 搜图支持叠加 **大类 / 年份 / 隐私 / 有备注** 条件过滤，并支持一键「存为智能主题」与灵敏度调节。

### 阶段 C｜以图搜图 + 主色调筛选 + 连拍逻辑叠放（~35–50 分钟）
- `GET /api/items/<sha>/visual-similar`：基于已有 SigLIP 2 向量毫秒级找画面/画风相似图（详情页与右键菜单直达）。
- `asset_colors` 主色调索引：从 480px 小图提取 3 主色，支持图库 9 色系一键筛选。
- 连拍/高相似逻辑叠放（Stacking）：图库可选折叠高相似连拍组，不改动原图。

### 阶段 D｜批量纠错工作台进化 & 模型升级评估（~30–45 分钟）
- 「按建议批量确认」支持直接把选中的异类一键转归另一大类，并支持按 SigLIP 2 视觉相似度聚类排序。
- 实测对比 `siglip2-so400m-patch14-384` 与 `base-256` 在真实库上的精度/耗时收益。

### 阶段 E（延后）｜日常相册壳层与工程收敛
- 时间线瀑布流视图、收藏星标、多对多手工相册、老板键（一键全屏模糊）、旧测试与工单文档瘦身及 `v0.4` 打 Tag。

## 元信息与地点隐私路线（2026-12-06）
- **已完成（阶段 1–3）**：
  - Schema v21 离线 GPS 提取与纯本地 GeoNames 逆地理编码（`wsl/offline_geocoder.py`，零外网请求）；
  - 去敏复制与去隐私下载（`GET /sanitized/<sha256>`，保留色彩配置并剥离 EXIF/GPS/XMP，原图只读不变），联动全局隐私遮挡隐藏地点与坐标；
  - 分类相册新增离线「地点相册」，概览页新增拍摄地点与常用设备分布，图库支持按地点/设备/是否含 GPS 筛选与关键词直搜地名/机型。
- **后续（阶段 4）**：
  - 视频元信息提取（`ffprobe`/QuickTime `ISO6709` GPS + 拍摄时间/时长）、苹果 Live Photo（`.HEIC + .MOV`）实况配对、详情页手工纠偏「记忆拍摄日期」。

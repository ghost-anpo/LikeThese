# Local Image Library

本项目把本机图片整理为一个只读原图的本地目录库：原图保留在既有目录，分析证据、人工标准、归档台账和运行配置都保存在本机（WSL SQLite + `.runtime`）。当前主流程完全本地运行，由 WSL 目录库和本地控制台负责分类、敏感性融合、分类归档相册、人工复核与导出清单；PhotoPrism/MariaDB Docker 栈保留为旧版可选方案。

当前本地分析模型采用固定提交、关闭采样的确定性配置。语义模型版本和解码策略记录在
`config/semantic_models.json`；每次模型证据仍会记录实际运行时、模型 revision 和时间。

OCR 原文保存在原图库旁的平行 sidecar 树（默认 `<图库路径>.ocr`），方便把图像文字
提取与后续语义/隐私评级拆开。原图库保持只读，SQLite 和任务日志只保存标签、统计、
sidecar 相对引用及模型版本，不保存 OCR 原文。

## 当前实现

- 图片源通过 `-Source` / `library-add` 指定，原图始终只读；
- WSL SQLite 目录库保存路径、SHA-256、通用视觉分类、专项模型证据、人工标准和归档台账；
- 分类与证据模型全部本地运行、固定 revision、离线（`gemma3:12b`、RAM++、WD、PP-OCRv6、Qwen3Guard、Qwen3-4B、NudeNet、Marqo、JoyCaption），不上传图片；
- 敏感性融合按带版本号的策略合成通用、视觉与文本证据，只提升投影并标记冲突，不覆盖原始结果；
- 分类归档把内容按主导分类移入独立目录，保留批次台账、SHA 忽略清单和单张撤销；
- 控制台提供图库、详情、人工复核、分类归档、任务五个视图，只监听 `127.0.0.1` 并使用随机本地令牌；
- `backup` / `backup-verify` 对目录库、配置、注册表和审计清单生成一致快照并逐文件校验；
- 拍摄元信息只保存拍摄时间、相机、镜头和尺寸，不读取 GPS；
- 当前没有上传功能；移动只发生在显式的“执行归档”和“撤销归档”操作中；
- PhotoPrism / MariaDB / Nginx Docker 栈是旧版可选方案，固定镜像与摘要，默认不启动。

旧版 Docker 栈固定为 PhotoPrism `260728`、MariaDB `12.3`、Nginx 网关 `1.30.4-alpine`；三者同时锁定镜像 SHA-256 摘要，避免标签更新改变运行结果。

## 前置条件

- Windows PowerShell 7.2 或更高版本；
- Docker Desktop，包含 Docker Compose v2；
- 建议至少 2 个 CPU 核心、3 GB 可用内存，并为大量图片预留足够的本地 SSD 空间。

## 初始化

图片源必须是项目目录之外的现有目录：

```powershell
.\image-library.ps1 init -Source "D:\Pictures"
.\image-library.ps1 doctor
.\image-library.ps1 snapshot
.\image-library.ps1 pull
.\image-library.ps1 start
```

`init` 会在被 Git 忽略的 `.runtime` 下生成 PhotoPrism 存储目录及随机本地密码。`start` 会创建名为 `image-library-database` 的显式外部 Docker 卷；在本机它保存在 Docker Desktop 的 Linux 磁盘中，避免 MariaDB 把 InnoDB 文件直接放在 Windows NTFS 绑定目录。两者都不会扫描或修改图片。

`snapshot` 会只读计算每个源文件的相对路径、大小、修改时间和 SHA-256，并将基线保存在 `.runtime/audit/source-baseline.json`。索引完成后使用 `verify` 重新计算并确认原文件没有变化：

```powershell
.\image-library.ps1 verify
```

查看初始登录信息：

```powershell
.\image-library.ps1 credentials -ShowPassword
```

Web UI 默认为 <http://localhost:2342/>。

`start` 只有在 localhost UI 返回成功、且 PhotoPrism 报告全部数据库迁移为 `OK` 后才会显示“已启动”；否则命令以错误退出并给出网关或迁移信息。

## 索引与本地分类

> 以下为旧版 Docker/PhotoPrism 流程，仅在你仍维护该 Docker 栈时使用；当前主流程见“WSL SQLite 目录库”和“本地图库控制台”。

普通索引会强制关闭人脸模型，但仍生成常规标签并执行已启用的本地 NSFW 判断：

```powershell
.\image-library.ps1 index
```

完整重扫或只扫一个子目录：

```powershell
.\image-library.ps1 index -Full
.\image-library.ps1 index -Subfolder "Artwork"
```

重新运行标签和 NSFW 模型：

```powershell
.\image-library.ps1 classify -Force
.\image-library.ps1 nsfw -Force
```

这些命令只写入 `.runtime` 中的数据库、缓存和缩略图，不写原图目录。

## 绘画与真实人像

> 旧版 Docker/PhotoPrism 流程；当前 WSL 管线尚无本地人脸聚类，人脸能力在路线图中。

绘画作品仍进入 PhotoPrism 标签数据库，但不进入人脸检测或人物聚类。只有已确认包含真实照片的子目录才使用 `faces`：

```powershell
.\image-library.ps1 faces -FacePath "Photos", "PhoneExport/Camera"
```

`-FacePath` 只接受图片源之下的相对路径，不接受绝对路径或 `..`。不要把 `Artwork`、插画或漫画目录传给该命令。

如果绘画与真实照片混在同一目录，当前版本不会根据不可靠的自动标签直接运行人脸识别；这类文件先进入人工审阅清单，后续再接本地“照片/绘画”分类器。

## 全是绘画的安全测试集

> 旧版 Docker/PhotoPrism 流程；当前测试集已不重要，实际目标是 `iphone16` 照片库，流程见“WSL SQLite 目录库”“分类归档”。

收到包含 SFW 与 NSFW 绘画的测试目录后，使用以下流程：

```powershell
.\image-library.ps1 init -Source "D:\Safe-Art-Testset"
.\image-library.ps1 doctor
.\image-library.ps1 snapshot
.\image-library.ps1 start
.\image-library.ps1 index
.\image-library.ps1 nsfw -Force
.\image-library.ps1 verify
```

此流程不运行 `faces`。验证重点包括：

- 所有支持的图片均已建立索引；
- 标签和搜索信息已写入本地数据库；
- 疑似 NSFW 作品被标记为 Private，SFW 误报可人工复核；
- People/人脸数据保持为空；
- 原图目录的文件数量、名称、大小和修改时间保持不变；
- 容器运行期间无法连接外部网络。

NSFW 结果只是候选隐私标记，不能代替人工判断。证件、账单、聊天截图等非 NSFW 内容也可能敏感。

## 复制人工复核集

> 旧版 Docker/PhotoPrism 流程；当前分类结果以归档相册与虚拟清单为准。

索引和分类完成后，可以按当前 `Private` 候选复制成两个平行目录：

```powershell
.\image-library.ps1 review-copy
```

默认目标为 `<图片源>-SFW` 和 `<图片源>-NSFW`，也可以分别通过 `-SfwDestination`、`-NsfwDestination` 指定。命令保留相对目录和文件名，拒绝覆盖已存在的目标，逐文件核对 SHA-256 后才把临时目录改为正式名称，并将本地清单保存到 `.runtime/audit/review-split-latest.json`。原图片源不会移动或删除。

## WSL SQLite 目录库

目录库位于 WSL Linux 文件系统，默认路径为 `~/.local/share/image-library/catalog.sqlite3`。首次扫描会计算全部文件的 SHA-256；后续扫描复用大小和纳秒级修改时间均未变化的哈希，只重新读取新增或变化文件：

```powershell
.\image-library.ps1 catalog-scan
.\image-library.ps1 catalog-status
.\image-library.ps1 catalog-export
```

`catalog-scan` 跟踪活跃、缺失、新增和内容变化状态。路径仍用于跟踪实际文件，但分类结果以 SHA-256 内容身份复用：文件改名、移入其他子目录或出现完全相同的副本时，会继承已有分类而不再次调用视觉模型；待分类队列也会先按 SHA-256 去重，一份内容只分析一次，再回填所有相同内容的活跃路径。这里的“去重”只去除重复计算，不会删除、硬链接或改写任何原文件。真正内容变化时，旧分类才会失效并重新进入队列。

扫描结果会同时显示文件路径数、唯一内容数、重复路径数和复用分类数。旧路径在目录库中可继续作为 `missing` 历史记录存在，但状态、预览和虚拟清单只统计当前 `active` 路径。数据库路径必须位于 WSL Linux 文件系统，脚本拒绝把它放到 `/mnt` 或图片源目录内。

### 独立命名图片库

当前初始化图片源之外的目录应先注册为独立图片库，而不是用 `-InputPath` 越过来源边界。例如 WSL 中的 iPhone 相册目录：

```powershell
.\image-library.ps1 library-add -Library "iphone16" -LibraryPath "\\wsl.localhost\Ubuntu\home\user\Developer\iphone16"
.\image-library.ps1 library-list
.\image-library.ps1 catalog-scan -Library "iphone16"
.\image-library.ps1 wsl-classify -Library "iphone16" -Random -Limit 20
.\image-library.ps1 catalog-status -Library "iphone16"
.\image-library.ps1 catalog-preview -Library "iphone16" -Limit 200
```

每个图片库在同一个 WSL SQLite 中使用独立来源身份，并使用隔离的相册视图注册表、虚拟清单和预览目录。`-InputPath` 仍可用于所选图片库内部的相对文件或子目录。`library-remove` 只移除本地名称映射，不删除图片、SQLite 历史或预览。

`catalog-export` 在 `.runtime/audit/manifests` 生成 `photos`、`artworks`、`screenshots`、`documents`、`memes`、`social-posts`、`app-ui`、`chat`、`posters`、`text-heavy`、`review`、`unknown` 和 `artwork-export-candidates` 等虚拟清单。这些清单只包含路径、哈希和候选分类，不复制图片。

分类不是单一互斥标签。`contentType` 继续作为稳定的一级分流结果，模型同时给出以下可组合维度：

- `captureType`：`camera`、`screenshot`、`scan`、`standalone`、`mixed`、`unknown`；
- `visualMedium`：`photograph`、`illustration`、`painting`、`manga`、`3d_render`、`text_graphic`、`document`、`mixed`、`unknown`；
- `purposeTags`：`meme`、`social_post`、`app_ui`、`chat`、`poster`、`wallpaper`、`ordinary`、`unknown`；
- `subjectTags`：人物、动物、食物、风景、物体、车辆、建筑、文档文字和文字密集等；
- `sceneTags`：室内、室外、旅行、城市、自然、活动、用餐、自拍、合照、家庭、工作场所、教室、商店、交通和夜景等；
- `documentTags`：证件、护照、驾照、收据、发票、票券、证书、表格、手写笔记、白板、书页、幻灯片、物流标签、医疗记录和菜单等；
- `uiTags`：聊天、社交媒体、购物、支付、地图、设置、游戏、文章、邮件、视频、相册、代码和登录界面等；
- `privacySignals`：人脸、地址、电话号码、邮箱、账户标识、二维码、条码、凭据、签名、位置、车牌和医疗信息等可见线索；只记录线索类型，不转录具体值，也不识别人；
- `qualityTags`：模糊、过暗、过曝、低分辨率、裁切、拼图、水印、旋转和截图压缩等；
- `artworkTags`：动漫、漫画、绘画、3D、像素画、草图、概念设计、平面设计和拟真风格等粗粒度标签。

这些都是受控枚举，不会任由模型生成无限标签。数据库分类规范已升级为 v3：旧成功结果在第一次连接新版目录库时会自动变为 `pending`，清除旧派生标签并等待一次增量重扫；原始文件、SHA-256、路径历史和重复内容关系不受影响。完全相同的内容仍只需分析一次并回填所有路径，不需要使用 `-Force`。

兼容的 `photo / artwork / screenshot / document / mixed / unknown` 分流类型由获取方式和视觉媒介派生。纯绘画候选要求视觉媒介属于插画、绘画、漫画或 3D，同时排除截图、meme、社交帖、App UI、聊天、海报和文字密集内容。

生成旧版、可脱离服务打开的静态缩略图画廊：

```powershell
.\image-library.ps1 catalog-preview -Limit 200 -Open
```

页面支持按照片、绘画、截图、文档、meme、社交帖、App UI、文字密集和人工复核状态筛选，也可以搜索相对路径、摘要和全部标签。排序方式可选择分类时间、路径、内容置信度或敏感度置信度，并提供正序和倒序；默认保持最近分类优先。页面同时显示获取方式、视觉媒介以及用途、主体、场景、文档、界面、隐私线索、质量和绘画标签；无信息的 `none`、`clear` 等占位项不会形成多余徽章。缩略图和 `index.html` 位于 `.runtime/preview`，不进入 Git、不包含原图绝对路径，也不连接网络；默认只显示前 `-Limit` 张已分类图片。`-Force` 会重新生成缩略图，不会修改原图。

如果分类规范升级后暂时没有有效结果，重新运行 `catalog-preview` 会生成明确的空预览页，不会继续展示升级前的过期分类。

### 本地图库控制台与图形化人工复核

推荐打开统一的本地图库控制台：

```powershell
make console
```

`make review` 是兼容别名。控制台整合了原静态预览的相册、类型、搜索和排序能力，并直接读取 SQLite，因此不需要先重建 HTML。图库按 SHA-256 显示唯一内容，可切换已分析、待分析、错误和不支持队列；未分析内容也可预览，并能从卡片启动单图本地分类。搜索会匹配路径、摘要、通用分类标签、模型名称和专项模型标签；例如搜索 `wd` 会显示已有 WD 证据的图片。旁边的“模型证据”和“模型标签”是精确筛选器，标签采用 `vision:content:*`、`vision:sensitivity:*`、`ram:selected:*`、`summary:tag:*`、`wd:general:*`、`ocr:privacy:*`、`nudenet:*`、`marqo:*` 等来源前缀。通用视觉模型也作为 `general_vision_classifier` 版本化证据保存，当前只是将它投影为主分类；将来可以降低其优先级或改用融合策略而不丢失原始判断。卡片按当前主分类、确定性重要摘要、RAM++、WD、PP-OCR 和照片安全模型分组，其中 OCR 标签显示中文含义并在悬停提示中保留原始命名空间值。点击卡片进入详情页后，各模型证据继续独立分块；大图查看器直接加载 JPEG、PNG、WebP 等原文件，HEIC/HEIF 则只在本机生成全分辨率高质量 JPEG 缓存，并提供适应窗口、100%、缩放和拖动查看。浏览器返回/前进键会在图库与详情之间导航并恢复筛选、分页和滚动位置。任务页只运行固定白名单操作，不接受任意命令。

图库卡片和详情页另提供唯一的轻量人工路由开关“纯下载绘画作品（artwork）”。这里的 artwork 专指图片本身就是下载保存的绘画、插画或漫画；照片中的 T 恤印花、屏幕中的局部插画和其他嵌入元素不算。未人工判断时复选框沿用通用模型的 `contentType=artwork` 候选；一旦手动切换或批量接受模型判断，独立人工结果优先于模型，但不会改写通用分类或任何专项模型证据。图库可以选择本页图片后批量接受模型判断、设为 artwork、排除 artwork 或恢复模型判断，也能按人工判断状态筛选。图库的“绘画”类型筛选遵循该人工路由：人工排除的内容不再出现在“绘画”，人工确认的下载绘画即使通用模型判为其他类型也会出现在“绘画”；模型原始分类和全部证据保持不变。

图库工具栏默认只显示最常用的相册、状态、类型、排序和搜索；模型与标签筛选收进“更多筛选”，当前生效条件以可关闭标签显示并可一键清除。筛选视图下拉框内置“未人工 artwork”“绘画为主体”“敏感冲突”“截图候选”“meme 候选”“绘画·露骨候选”“通用模型需重跑”“OCR 未分析”“WD 未分析”和“adult 敏感候选”，也可以保存自己的视图。批量区支持跨页选择当前筛选结果，每次最多 200 张。图库每页数量可在 20–200 之间切换（默认 60，会记住选择），“选择本页”和“选择当前筛选全部”都跟随该设置。按住任意卡片左上角的“选择”框再拖动，可以像手机滑动一样连续选中或取消沿途卡片；拖到窗口边缘会自动滚动，松开鼠标结束。

人工复核支持键盘优先操作：`J` / `↓` 与 `K` / `↑` 切换内容，`A` 通过、`E` 纠正、`D` 暂缓，`U` 撤销最近一次人工操作，空格放大当前图片，`?` 显示快捷键帮助。右上角可开关“决定后自动前进”，进度条按本次会话速度估算剩余时间。`U` 与提示条上的“撤销”按钮只回退该内容最近一次人工决定或 artwork 路由，撤销通过历史游标校验，过期操作会被忽略，模型证据不受影响。

任务页顶部显示通用分类与各专项模型的队列概况（当前版本、待分析、需重跑、失败）；点击“填入任务”只会把对应任务和数量预填到表单，仍需手动确认后再开始。任务下拉框选中后会在表单下方显示用途说明，速查：

- **顺序 / 随机增量分类**：新内容主力任务，通用视觉分类（`gemma3:12b`）产出主分类、标签与敏感性；
- **WD**：动漫 / 绘画域的 Danbooru 标签与评级（照片结果标为域外证据）；
- **RAM++**：通用密集标签与确定性重要摘要（开放词表，不做安全判断）；
- **JoyCaption**：成人内容语义描述与 Rule34 标签（生成式，单项耗时较长）；
- **OCR（`text-scan`）**：截图 / 文档文字提取到 sidecar；
- **文本安全 + 隐私语义**：聊天、证件、银行卡等文字敏感判定；
- **Marqo 全图 NSFW**：照片域成人判定首选（体感最稳）；**NudeNet**：显式身体部位细节；两者合跑即“两套照片安全模型”；
- **增量扫描**：新文件入库第一步；**重试错误项**：只补失败队列；**环境检查**：WSL / GPU / Ollama / FFmpeg 自检。

专项任务（WD、RAM++、JoyCaption、OCR、文本语义、照片安全）在表单里提供“归档范围”：**仅未归档（默认）**、仅已归档或全部。选择已归档时，扫描器直接从归档批次目录读取原文件（同样校验 SHA-256），不会把文件移回图库，也不需要先撤销归档；单图操作不受范围限制。命令行为 `-Scope active|archived|all`，Make 参数为 `SCOPE=`。

任务日志逐行实时刷新（扫描器强制行缓冲，不再等任务结束才输出），任务卡显示 `当前/总数（百分比）` 进度。运行中可随时点“停止任务”：先发送中断信号让当前条目安全结束并保留已完成结果，宽限 5 秒后升级为 SIGTERM，再 5 秒后 SIGKILL；所有批处理都按单条提交，打断不会丢失已写入的证据。

每个专项任务会记录**每张完成用时**（跳过每批第一张的模型加载间隔）；**平均值只统计最近 10 张**（滑动窗口），因此游戏等抢占场景下产生的异常样本不会长期污染预估。累计到够 10 个样本后给出**平均预计用时**，在队列卡片和任务说明里显示“平均 x 秒/项（近 10 张）”，任务运行中同时显示 `平均 x 秒/项 · 预计还需约 …`（按剩余条目 × 平均值估算，每完成一张即时更新）。历史样本仍保留最多 200 条供回看，统计保存在 `.runtime/analysis-timings.json`，只写本地运行目录。

控制台只在 Windows 的 `127.0.0.1:8910` 提供入口，启动时使用随机本地令牌；页面和 API 不接受远程主机访问。界面提供以下操作：

- **标签正确，通过**：把模型的完整标签集登记为人工标准；
- **分类错误，填写标准**：修改一级分类、获取方式、视觉媒介、敏感性质、真人状态和八组多选标签；
- **自定义标签**：补充受控枚举没有覆盖的个人整理标准，每项最多保存 20 个；
- **稍后处理**：从当前队列暂时移开，之后可在“暂缓”队列继续；
- **撤销决定**：已通过或已纠正的项目可以重新打开。
- **纯绘画路由**：预览卡片和详情页可单张切换；批量选择最多 200 张，只影响 artwork 路由，不等同于完整人工复核。
- **单图操作**：详情页可以复制相对路径或 SHA、刷新证据、进入人工复核，或者仅对当前 SHA 强制重跑通用视觉分类、RAM++、WD、PP-OCR、NudeNet、Marqo；任务仍由同一个全局任务锁串行执行，完成后详情页自动重新读取该图的各模型证据。

人工决定按 `source + SHA-256` 保存，因此同一图片的多个重复路径共享一次复核，不会重复劳动。模型原始输出不会被覆盖；当前决定保存在 `review_state`，每次通过、纠正、暂缓和重开都会追加到 `review_history`。人工确认后的有效标签会进入常规虚拟分流，并额外写入 `human-standards.json`；这份清单可以作为之后衡量分类可靠性的人工标准集。

轻量 artwork 路由与完整人工标准分开存放：当前状态位于 `manual_artwork_state`，每次设置、接受模型判断或恢复模型都会追加到 `manual_artwork_history`。虚拟 `artworks` 和 `artwork-export-candidates` 清单优先采用该人工路由；人工排除后即使通用模型仍标为 artwork，也不会重新进入绘画候选。

工作台按需从只读原图生成本地缩略图，只写 `.runtime/preview` 和 WSL SQLite。可以在页面右上角关闭服务，或者运行：

```powershell
make review-stop
```

可以把当前图片源内的子目录注册为命名相册视图：

```powershell
.\image-library.ps1 album-add -AlbumName "手机相册" -AlbumPath "DCIM/Camera"
.\image-library.ps1 album-add -AlbumName "截图" -AlbumPath "Pictures/Screenshots"
.\image-library.ps1 album-list
.\image-library.ps1 catalog-preview -Limit 200
```

重新生成预览后，页面顶部的相册下拉框可以在“全部相册”和已注册目录之间切换，并继续叠加内容筛选、路径搜索和排序。`-Limit` 分别限制“全部相册”和每个命名相册缓存的最近分类图片数，因此较旧相册也不会被全局最近列表挤掉。注册表仅保存在 `.runtime/albums.json`，路径必须是当前图片源内已经存在的普通相对目录；不能使用绝对路径、`..` 或重解析点。更新同名视图可在 `album-add` 后追加 `-Force`。删除名称映射不会删除任何图片：

注册后也可以直接按相册名称限制分类范围；`-AlbumName` 与手写 `-InputPath` 互斥：

```powershell
.\image-library.ps1 wsl-classify -AlbumName "手机相册" -Random -Limit 20
```

```powershell
.\image-library.ps1 album-remove -AlbumName "手机相册"
```

### 拍摄元信息

控制台详情页可以显示拍摄时间、相机、镜头、曝光和尺寸。先按 SHA-256 增量提取本地 EXIF：

```powershell
make metadata LIMIT=200
.\image-library.ps1 metadata-scan -AlbumName "iPhone16" -Limit 50
.\image-library.ps1 metadata-scan -FileExtension "jpg,jpeg,png,heic" -Full
```

结果写入 SQLite `asset_metadata`，HEIC/HEIF/AVIF 通过 `heif-convert` 在内存盘解码后读取 EXIF，GIF 等未支持格式标记为 `unsupported`，失败项会在下次运行时自动重试；成功项在内容哈希不变时不会重复提取，`-Force` 才会重算。脚本只保存拍摄时间、相机与镜头、方向和尺寸，**不读取也不保存 GPS 坐标**，也不修改原图。详情页只列已提取到的字段；尚未提取时不会显示元信息卡片。

HEIC/HEIF 解码链带容错：少数 Apple 文件引用了损坏或不存在的辅助图（depth / gain map / tone map），新版 libheif 会因此拒绝整个文件。共享解码器 `wsl/heif_decode.py` 会先在原文件上尝试，失败时把 `iref` 里的 `auxl` 辅助引用临时改名为惰性类型后在一个副本上重试（只动内存盘副本，原图不变），再回退到 `heif-thumbnailer` 与 FFmpeg。控制台缩略图/原图、元信息、感知哈希、OCR、WD/RAM++/JoyCaption/照片安全与视觉预处理都走这条链。

### 敏感性融合与截图域

目录库中的敏感性不再只取通用视觉模型的单点结论，而是按带版本号的策略（`POLICY_VERSION`）融合全部现有证据：

- **照片域**：以视觉 NSFW 模型为主证据——Marqo 384 优先，NudeNet 320n 次之；
- **截图域**：单独处理。截图的敏感信息多为文字或画面内嵌内容，融合同时采信 OCR 隐私/成人规则，并把“通用判成人但无视觉证据”单独标为截图语境候选；
- **绘画域**：继续使用 WD 评级，归档后不作为主要整理对象；
- 融合**只提升**投影敏感性并标记冲突，不降低、不覆盖、不删除任何模型的原始结果。

图库“更多筛选 → 仅敏感冲突”或预置视图“敏感冲突”可以只看冲突项；卡片显示“敏感冲突×N”徽章，详情页“敏感性融合投影”卡片列出域、投影敏感性、各来源证据和冲突类型。生成只读报告：

```powershell
make sensitivity-report
```

报告写入 `.runtime/audit/sensitivity-conflicts-latest.json`，包含按域/冲突类型统计和冲突明细，可用于评估准确率与抽查。

### 相似与重复候选

当前阶段仍以 SHA-256 完全相同作为“同一内容”；感知哈希只生成人工候选，不做任何自动合并：

```powershell
make hash LIMIT=500
make duplicates MAX_DISTANCE=6
.\image-library.ps1 hash-scan -AlbumName "测试集" -Limit 200
.\image-library.ps1 duplicate-report -MaxDistance 4
```

`hash-scan` 按 SHA-256 增量计算 dHash-64（HEIC/HEIF/AVIF 经 `heif-convert` 在内存盘解码），结果写入 SQLite `perceptual_hashes`；`duplicate-report` 使用 8×8 位分带分组，保证汉明距离不超过 7 的候选都会被比较，并把分组写入 `.runtime/audit/duplicate-groups-latest.json`（每组包含 SHA-256 和所有活动路径）。报告不会移动、合并、删除或硬链接任何文件，是否处理完全由人工决定。

### 分类归档

确认价值较低或不想继续整理的内容后，可以按类型把它们从活动图库移入独立归档目录，并保留可逐项撤销的批次台账。类型只决定默认目录与台账标签，不限制你选择哪些内容：

- `artwork` 绘画 → `<图片源>-Artwork-Archive`
- `figure` 人体参考（真人照片，含 SFW/NSFW 的网络下载与本人拍摄）→ `<图片源>-Figure-Archive`
- `screenshot` 截图 → `<图片源>-Screenshot-Archive`
- `meme` → `<图片源>-Meme-Archive`
- `document` 文档 → `<图片源>-Document-Archive`
- `other` 其他 → `<图片源>-Other-Archive`

1. 在“图库”用筛选或预置视图找到候选内容（如“截图候选”“meme 候选”“绘画·露骨候选”）；
2. 勾选后点击“所选加入归档批次”（支持按住拖动连续选择），在对话框里选择归档类型、批次名称与目录；
3. 在“归档”页打开草稿批次，逐项核对并“剔除所选”，确认无误后点“执行归档”；
4. 执行时逐文件 SHA-256 校验后移动到 `<归档目录>/<批次名>/<原相对路径>`；同名不同内容会拒绝覆盖，批次目录同时写入 `manifest.json`；
5. 之后可对单张或整批“撤销归档”，校验后移回原路径并恢复活动状态。

“归档”页是分类相册而不是批次列表：顶部分类卡片显示各类型已归档数量，下面可以直接按路径、摘要或模型标签搜索，也可以按精确证据标签（如 `ocr:privacy:bank_card`、`textprivacy:level:high`、`textsafe:severity:unsafe`）和敏感性筛选，并点“查看详情”继续核对或修改人工标准——人工标准按 SHA-256 保存，不要求文件仍在活动图库。归档内容仍可打开原图与缩略图：服务端在活动路径之外会回退到归档目录解析文件，HEIC/HEIF 依旧在本机解码，不会把文件复制回原图库。批次只是次要的执行记录，收在“批次记录与待执行草稿”折叠区，用于剔除、执行与撤销。归档只改变活动状态，不改写任何分析证据；已归档内容不再出现在图库和队列中，但批次台账、每个 SHA 的模型证据和人工判断仍然保留。

归档成功的 SHA-256 会进入全局忽略清单：同一内容以后再次出现（重新下载、复制回原目录或加入其他图片库）时，扫描只统计为“忽略归档重现”，不会创建记录、不进入任何模型队列，也不会出现在图库；“归档”页右上角显示累计忽略数。撤销归档会解除对应忽略，恢复后的内容才会重新参与处理。

### 人工隐私标记（私密·本人拍摄）

拍摄自有内容可以在图库批量勾选后点“设为私密·本人拍摄”（或“取消私密标记”），也可以在详情页单张切换；标记按 `source + SHA-256` 保存，支持顶部“撤销”按钮与 `U` 一键回退，历史追加到 `manual_privacy_history`。标记后：

- 图库和归档相册都能按“私密·本人拍摄 / 尚未标记私密”筛选，卡片与归档卡片显示“私密·本人拍摄”标签；
- 敏感性融合策略 `2026-09-27.2` 会把该内容投影提升到至少 `personal_private`，并在证据来源中记录 `manualPrivacy: private_self`，不会覆盖其他模型证据；
- 预置视图“私密·本人拍摄”可直接查看全部自拍内容，“真人参考·NSFW 候选”（照片 + `marqo:nsfw`）用于挑选人体参考类真人照片。

```powershell
make archive-execute BATCH_ID=3
make archive-restore BATCH_ID=3 ITEM_IDS=12,13
```

## Make 常用入口

Windows PowerShell 和 WSL 都可以使用同一份 `Makefile`。默认目标只显示帮助，不会启动分类或 Docker：

```powershell
make
make help
make help TARGET=heic
make help-full
```

常用示例：

```powershell
make status
make scan
make heic LIMIT=10
make classify-random ALBUM="测试集" LIMIT=20
make metadata LIMIT=200
make hash LIMIT=500
make duplicates MAX_DISTANCE=6
make sensitivity-report
make backup
make archive-execute BATCH_ID=3
make archive-restore BATCH_ID=3 ITEM_IDS=12,13
make test
```

运行 `make help` 可以查看全部常用目标，以及 `ALBUM`、`EXT`、`LIMIT`、`DEPTH`、`SCOPE`、`PREVIEW_LIMIT`、`OCR_MAX_SIDE`、`OCR_GPU_MIB`、`SAFETY_GPU_MIB`、`MAX_DISTANCE`、`BATCH_ID`、`ITEM_IDS` 和 `BACKUP` 参数；`make help TARGET=<目标>` 会展开某个目标的原始 PowerShell 命令、参数和示例，`make help-full` 会打印全部映射。Docker/PhotoPrism 的旧命令没有放入 Makefile。

### RAM++ 通用密集标签与确定性摘要

通用主分类保持原样并继续保存为独立证据；另用固定版本 RAM++ 生成较密集的开放词表标签，再由带日期版本的本地确定性规则缩减为最多 16 个重要摘要标签。摘要只引用 RAM++ 分数，不调用生成式模型。RAM++ 官方逐类阈值命中保存为 `ram:selected:*`，较低阈值候选保存为 `ram:candidate:*` 并在界面明确标为“不是正式命中”，摘要保存为 `summary:tag:*`。

```powershell
make ram-install
make ram-tagger ALBUM="测试集" LIMIT=20
```

当前固定 RAM++ 代码提交、模型仓库 revision、BERT tokenizer revision 和 checkpoint SHA-256 都写入精确模型配置。推理强制 Hugging Face 离线模式、固定随机种子、确定性 PyTorch 算法和 CuBLAS 工作区；显式重扫相同图片得到相同的结构化标签与分数。每次运行追加到 `analysis_run_history`，当前结果仍投影在 `specialized_analysis` 便于查询。

每个分析角色在 `model_profiles` 中只有一个启用的精确配置。切换 RAM++、摘要规则或将来的其他角色模型，只会使该角色旧结果显示为“模型版本变化，需重跑”；不会删除旧证据，也不会改变通用分类、WD、OCR、NudeNet、Marqo 或人工标准。图库把模型选择与 `当前版本已分析 / 从未分析 / 需重跑 / 当前版本失败` 做成正交筛选。

### 通用视觉证据与绘画存在维度

`gemma3:12b` 当前仍提供照片、自然风景、截图和文档等宽领域的主分类候选，但它的摘要不是安全审计记录：模型可能用含蓄或概括性措辞描述成人内容，不能据此证明它识别了哪些具体 NSFW 要素。通用模型结果因此作为一份可版本化视觉证据保存，而不是 artwork 路由或 NSFW 结论的唯一来源。

目录另保存正交维度 `artworkPresence`：`dominant` 表示画面主体是绘画，`embedded` 表示截图、页面或照片中嵌有绘画，`absent` 表示没有绘画主体，`unknown` 表示证据不足。该维度目前由已有主分类和视觉媒介确定性派生，界面明确显示为“目录派生”；它不会伪装成通用模型原始输出。切换任一模型只会令该模型证据变成未分析或需重跑，不会删除其他模型或人工标准。

真人 NSFW 能力必须在含真人成人内容的独立基准集上评估。当前测试集没有这类样本，所以 NudeNet、Marqo 或通用模型在该域的召回率均视为尚未验证，不从 artwork 测试结果外推。

### WD 动漫与漫画专项标签

通用视觉分类之外，可以使用固定版本的 `SmilingWolf/wd-eva02-large-tagger-v3` 对动漫、插画和黑白漫画候选进行本地 Danbooru 标签分析。当前固定模型 revision 为 `b25b82a03f7282e41aa2f257a52c7583b710bd1c`，只读取本地文件，不上传图片。

```powershell
make wd-tagger ALBUM="测试集" EXT="jpg,jpeg,png" LIMIT=20
```

网页图库把“分析模型”和“该模型的已分析/未分析状态”作为两个正交筛选条件。选择模型后，卡片操作动态显示“用所选模型分析”或“用所选模型重扫”。结果按图片 SHA-256 去重，并记录模型 ID、模型 revision、实际 provider、预处理版本、阈值、标签表 SHA-256 和分析时间。相同 SHA 与相同模型版本默认不会重复计算，显式重扫才更新该版本的结果。

PowerShell/控制台入口默认让 WD 对全部可解码内容做增量分析，不再依赖通用模型先判为 artwork，因此通用分类漏掉的绘画也能获得 WD 证据。`EXT="jpg,jpeg,png"` 可在当前阶段跳过 HEIC；每批仍可用 `LIMIT=50` 控制队列大小。

WD rating 与标签是专项模型输出，不会自动覆盖通用分类或人工标准。它的训练域是 Danbooru 风格的动漫、插画与漫画：`artworkPresence=dominant/embedded` 时作为域内证据；照片、文档等输入仍可保留结果用于研究，但界面标为“训练域外证据”，标签和 rating 不参与主分类，也不能充当真人照片 NSFW 结论。最终仍可在人工复核界面确认。

### 后期导出工作台中的相似图片

当前阶段只把 SHA-256 完全相同视为同一内容，用于复用分析和人工标准；不会计算感知哈希或向量，也不会把视觉相似图片自动合并。模糊相似功能留给后期导出工作台，届时只作为候选分组和导出选择辅助：精确重复、近重复编辑版本和语义相似将分层显示，任何删除、合并或只保留一张的决定都需要人工确认。本轮不建立相似度索引，也不改变现有 SQLite 身份语义。

### 分离式文字识别、文本安全与隐私语义

文字工作流拆成三个可以独立复用的角色：`PP-OCRv6-medium` 只从图片提取文字和区域；`Qwen3Guard-Gen-4B` 读取 sidecar 做文本安全分类；`Qwen3-4B-Instruct-2507` 读取同一 sidecar 做隐私语义评级。后两个语义模型在一次任务中顺序运行以避免同时占用显存，但分别写入 `text_safety_semantics` 和 `text_privacy_semantics` 版本化证据；任何一个模型切换版本都不会覆盖 OCR、另一语义模型或其他视觉模型的历史结果。

OCR 只接受目录库中的图片输入；识别字符串写入默认位于 `<图库路径>.ocr` 的平行 sidecar 树，JSON 内同时记录原图 SHA、原相对路径、OCR 模型 revision、时间、置信度和区域坐标。SQLite 只保存图片 SHA、无原文派生标签、统计、sidecar 相对引用以及模型/规则版本。详情页将三种证据合并为“文本识别”：文本安全区域、隐私语义区域直接显示，底部的 OCR 文字区域默认折叠。

首次使用在 WSL 用户目录建立独立虚拟环境并下载固定 revision：

```powershell
make text-scan-install
```

增量扫描按图片 SHA-256 去重。原图始终只读；SQLite 的 `specialized_analysis` 保存版本化标签证据，`.runtime/analysis/text-scan/<来源键>/` 同时保留不含原文的本地审计检查点；OCR 原文只存在于平行 sidecar 树：

```powershell
make text-scan ALBUM="iPhone16" EXT="png,jpg,heic" LIMIT=50
make text-scan-random ALBUM="测试集" LIMIT=100
make text-scan ALBUM="iPhone16" LIMIT=50 OCR_SIDECAR_ROOT="E:\Documents\iphone16.ocr"
make text-semantics ALBUM="iPhone16" LIMIT=50
make text-semantics-random ALBUM="测试集" LIMIT=100
make text-pipeline ALBUM="iPhone16" LIMIT=50
```

`text-scan` 只提取或更新 sidecar；旧版虽有 OCR 成功证据、但没有持久化 sidecar 的图片会自动重新进入增量 OCR 队列，不需要 `-Force`。`text-semantics` 不打开原图，只选择已有 sidecar 的图片并绑定执行文本安全与隐私语义；没有 OCR 或只有旧版无 sidecar 证据的图片会留给 `text-scan`，不会被记录成语义模型失败。`text-pipeline` 串联两段。控制台单图详情的“文本识别全流程”使用 `text-pipeline`，任务页则提供可独立批量运行的“文本安全 + 隐私语义”任务，适合先全量 OCR、再分批消化语义模型。

OCR 固定为单进程，首遍和逐框旋转重试分别以最多 32 个裁剪图为一批；跨进程锁会拒绝第二个同时运行的 `text-scan`。默认将检测输入最大边限制为 2560，并把两个 ONNX Runtime CUDA memory arena 的合计预算设为 8192 MiB：

```powershell
make text-scan-random ALBUM="iPhone16" LIMIT=40 OCR_MAX_SIDE=2048 OCR_GPU_MIB=6144
make text-scan ALBUM="测试集" LIMIT=20 OCR_ORIENTATION=four_way OCR_SELECTION=suspect
```

`OCR_GPU_MIB` 是 ORT arena 预算，不是驱动级硬隔离，CUDA/cuDNN 上下文仍会占用少量额外显存；输入最大边和单实例锁是控制峰值的主要保障。网页任务页对 OCR 默认使用 8192 MiB，对照片安全模型仍使用 4096 MiB。若较低预算下某张大图触发明确的 ORT arena 显存分配失败，OCR 会在同一张图内按固定边长阶梯降采样重试，而不会放宽预算；实际边长、尝试序列和重试次数写入 sidecar 与 SQLite 证据，坐标会映射回原图。非显存类推理错误不会被该机制掩盖。若小字识别率下降，可以先提高 `OCR_GPU_MIB` 或 `OCR_MAX_SIDE`，而不是增加并发。

`OCR_ORIENTATION=auto` 只重试低置信度或字符结构可疑的文本框。`four_way` 会执行四向整图检测，按原图坐标合并重合框；`OCR_SELECTION=suspect` 只选过去 OCR 发现低置信度或可疑框的图片。自动画质优先使用普通 JPEG 的本地高清缓存，对结果稀疏异常、低置信度、文字密集或四向精扫使用原图。可用 `OCR_INPUT_QUALITY=original` 固定原图路径。

v2 任务页默认显示核心任务，打开“显示备用与旧任务”可选其他模型、安装和测试任务。批量任务的数量留空或填 0 表示处理全部符合条件的内容。切换任务或筛选条件会自动预检，并显示待处理项、可用的历史速度、预计耗时和 GPU 显存。已排队任务按提交顺序运行，最近任务历史保留结果摘要和可重用参数。详情页的“单图重扫”提供 OCR 四向精扫。

每次运行使用逐条 `fsync` 的 JSONL 检查点，并原子更新 `index.json`；Ctrl+C 前已经完成的图片可以继续复用。同一 SHA、检测模型 revision、识别模型 revision、预处理版本和规则集版本均未变化时不会重复识别；`-Force` 才会重新扫描当前范围。

持久化标签分为隐私候选、成人文字候选和文字内容类型，例如邮箱、电话候选、经校验的银行卡/中国身份证号码、凭据提示、地址、对话、文字密集、成人文本、性服务和性对话。记录只说明哪个无文本区域命中了哪类规则，不保存命中的原值或脱敏片段。OCR 结果属于候选信号，不会覆盖 WD rating、通用视觉分类或人工标准。控制台按 SHA 同时展示多个模型的独立证据；`pending` 仅表示通用分类尚未完成，不代表 WD/OCR 没有结果。

当前固定组件为：

- `PaddlePaddle/PP-OCRv6_medium_det_onnx@61323801669c338b7891481ec7bac61ce31b576a`；
- `PaddlePaddle/PP-OCRv6_medium_rec_onnx@50c7eacafc52fa7bcf4194e8cd08e46f8558504b`；
- `onnxruntime-gpu[cuda,cudnn]==1.26.0`，使用独立 CUDA 12/cuDNN 运行库并拒绝静默 CPU 回退；
- `Qwen/Qwen3Guard-Gen-4B@6ec42827da0c1ff11e7a49dc269d2e810d27e108`，固定关闭采样的文本安全分类；
- `Qwen/Qwen3-4B-Instruct-2507@cdbee75f17c01a7cc42f958dc650907174af0554`，固定格式、关闭采样的隐私语义评级；
- `config/text_scan_rules.json` 中带日期版本的本地规则集，以及 `config/semantic_models.json` 中两个语义角色的精确版本。

### JoyCaption 成人内容语义证据

JoyCaption Beta One 作为独立的生成式语义证据接入，不负责校准后的 NSFW 评级，也不覆盖通用视觉模型、WD、Marqo 或人工标准。它对每张图片执行两次固定推理：第一遍生成客观事实描述，第二遍生成 Rule34 风格详细标签。事实描述和标签原始输出均原样保存在该模型的版本化 SQLite 证据中；标签同时规范化为 `joy:tag:*`，可在控制台搜索和精确筛选。

```powershell
make joycaption-install
make joycaption ALBUM="测试集二" EXT="jpg,jpeg,png" LIMIT=5
```

固定模型为 `fancyfeast/llama-joycaption-beta-one-hf-llava@ebf414ea497a020da0f82df3913e5b6cb8e9663a`。官方 BF16 权重约需 17 GB 显存，因此 RTX 5070 Ti 16 GB 上固定将 Llama 文本主干以 bitsandbytes 4-bit NF4 加载；SigLIP 视觉塔、跨模态投影和输出头保持 BF16，避免把原生注意力权重错误量化为字节张量。运行环境固定 Transformers 4.53.1，关闭采样并使用单 beam，同时记录提示词、量化配置、Torch、Transformers、CUDA 和 GPU 信息。这里的“确定性”是固定权重、固定预处理、固定提示词和固定 greedy 解码，不声称跨驱动或不同 GPU 位级完全一致。

JoyCaption 每张完成后立即提交结果，进程退出时释放显存。详情页默认展开事实描述和规范化标签，原始标签文本折叠显示，便于人工对照模型是否遗漏、委婉化或产生幻觉。由于其标签模式本身不如事实描述稳定，标签只能作为待验证语义证据。

### 非绘画图片的两套独立 NSFW 证据

照片、截图、文档和其他非绘画内容可使用两套小模型；默认路由会排除通用分类已经判定为 `artwork`、`illustration`、`painting`、`manga` 或绘画候选的内容：

- `notAI-tech/NudeNet-320n@3.4.2`：320×320 YOLOv8n 部位检测，输出检测类别、分数和区域；
- `Marqo/nsfw-image-detection-384@0c26ec22111b83f106d72a55f611ec35962bcb65`：5.6M 参数的 384×384 全图 SFW/NSFW 分类。

首次安装和增量运行：

```powershell
make safety-install
make photo-safety ALBUM="iPhone16" LIMIT=100 SAFETY_GPU_MIB=4096
make nudenet-scan ALBUM="iPhone16" LIMIT=100
make marqo-nsfw ALBUM="iPhone16" LIMIT=100
```

`photo-safety` 顺序运行两者，不并发占用显存。数据库分别保存 `explicit_region_detector` 和 `nsfw_image_classifier` 两条版本化证据；当前不融合分数、不覆盖通用分类、WD/OCR 或人工标准。模型文件固定在 WSL 用户目录，运行时离线，原图只读。需要做专项对照时可以显式传 `-IncludeArtwork` 取消默认路由限制。

## WSL 本地视觉分类

项目可以调用 WSL 中已经运行的 Ollama，将 `gemma3:12b` 作为通用视觉分类器。先检查 WSL 服务、GPU、模型能力和本地 API：

```powershell
.\image-library.ps1 wsl-doctor
```

默认从已初始化的图片源中按路径排序处理前 20 张受支持图片，也可以传入源目录内的相对文件或目录。`-InputPath` 不接受绝对路径或 `..`：

```powershell
.\image-library.ps1 wsl-classify -InputPath "Camera/IMG_0001.jpg" -Limit 1
.\image-library.ps1 wsl-classify -InputPath "Camera" -Limit 100
.\image-library.ps1 wsl-classify -InputPath "Camera" -Full
```

默认参数为 `-WslDistribution Ubuntu`、`-Model gemma3:12b`、`-OllamaUri http://127.0.0.1:11434` 和单张超时 `-TimeoutSeconds 300`。首次连接失败时，脚本会自动唤醒指定的 WSL 发行版并等待已启用的 `ollama.service`；如果服务没有自动启动，才通过 WSL root 启动这个固定服务，全程不索取密码。因此 WSL 冷启动后无需先手动运行 Ollama。为防止误上传，脚本只接受 HTTP loopback Ollama 地址，拒绝任何非本机主机；HTTP 请求也显式绕过代理。

WSL 会在 `.runtime/cache/vision` 中把输入只读转换为最长边 1600 像素的临时 JPEG。Apple HEIC/HEIF 会先由 `libheif/heif-convert` 提取主图并排除增益图、深度图等辅助图层；若文件的辅助图引用异常，则改用 `heif-thumbnailer` 提取本地预览，之后由扩展版 FFmpeg 缩放为标准 `yuv420p` JPEG。其他格式直接使用 FFmpeg，失败时才回退到本机已有的 Windows FFmpeg，也可以通过 `-FfmpegPath` 显式指定。支持 `jpg`、`jpeg`、`png`、`webp`、`heic`、`heif`、`avif`、`gif`、`bmp` 和 `tiff`；临时文件在请求后删除，目录库中的 SHA-256 始终针对原文件。结果保存到 `.runtime/audit/wsl-classification-latest.json`，并写回 WSL SQLite 目录库，包括 SHA-256、内容类型、敏感性质、置信度、meme 标志、真实人物候选和人工复核状态。它不写 PhotoPrism 数据库、不运行人脸识别、不复制图片，也不修改原始文件。非正常敏感度、`mixed` / `unknown`、真人判断不确定或置信度低于 0.75 的记录都会进入人工复核候选。

目录库单独记录图像预处理版本。HEIC 解码链升级时，旧 HEIC/HEIF 结果会一次性回到待分类队列，而 JPEG 等其他格式保持有效；可以分批续跑，不需要 `-Force`：

```powershell
.\image-library.ps1 wsl-classify -AlbumName "iPhone16" -FileExtension "heic,heif" -Random -Limit 20
```

默认只从 SQLite 的待分类队列取前 20 张，因此命令可以中断续跑；使用当前预处理版本成功分类且内容哈希未变化的文件不会重复推理。`-Force` 仍表示无条件重新处理当前范围，只有明确需要重复推理时才使用；`-Full` 会处理当前范围内的全部待分类文件。

分类默认使用 `-PipelineDepth 2`：当前图片在 Ollama 中推理时，下一张会在本机完成预处理、编码并进入有界请求队列。它不会把 Ollama 改成双路模型推理，因此不会为第二份上下文额外挤占接近满载的显存。可在 1–4 之间调整；`1` 等同串行，建议先比较 `1`、`2`、`3` 的实际“张/分钟”，不要只以任务管理器瞬时利用率判断。

每张完成结果都会先原子更新 `.runtime/audit/wsl-classification-latest.json`，再以单条 SQLite 事务写回目录库。在 Windows Terminal 等交互式控制台中，第一次按 `Ctrl+C` 会停止投递新图片、等待最多 `PipelineDepth` 张已在途图片完成并保存，然后退出；再次按 `Ctrl+C` 才强制中止。无控制台输入句柄的计划任务或重定向环境会降级为直接中止，但先前逐张写回的结果仍然保留。未完成图片继续处于待分类队列。

需要检查队列中不同位置的常见图片时，可以随机抽取：

```powershell
.\image-library.ps1 wsl-classify -Random -Limit 20
.\image-library.ps1 wsl-classify -InputPath "Camera" -Random -Limit 20
.\image-library.ps1 wsl-classify -RetryErrors -Random -Limit 10
```

`-Random` 只改变当前匹配队列的抽取顺序，不会重新处理已经成功的记录；它不能与 `-Full` 同时使用。

页面上的模型置信度不是分类可靠性的统计估计。可靠性需要对人工标注样本计算各类别的准确率、精确率、召回率和混淆情况。当前混合测试集包含成人内容，因此可以初步衡量 `adult` 的漏报和误报；在加入真实隐私及证件样本之前，不能据此声称 `personal_private` 或 `identity_document` 已通过验证。绘画候选可在通用分类完成后进入独立的本地成人内容二次扫描，二次结果应单独存储模型名、版本及人工复核状态，不覆盖通用内容类型。

分类成功后会自动重建最近分类的 200 张本地预览，浏览器刷新即可看到结果。模型偶尔会用 `95` 表示 `0.95`，脚本会把 0–100 的百分数表示归一化到 0–1，不改变置信度含义。失败记录不会丢失，可以单独重试而不重复处理成功项：

```powershell
.\image-library.ps1 wsl-classify -RetryErrors -Limit 20
```

这里的 `metadataStatus` 暂记为 `weak`：清单验证了文件路径、大小和 SHA-256，但尚未把 EXIF、来源页、作者或语义标签做交叉核验。后续元信息提取应独立于视觉判断接入。

## 本地备份与恢复

分析结果、人工判断和历史清单都在本机，建议在批量任务前后创建备份：

```powershell
.\image-library.ps1 backup
.\image-library.ps1 backup-verify -BackupPath ".runtime\backups\image-library-backup-20260926-120000.zip"
```

`backup` 通过 SQLite 在线备份 API 生成一致性快照，并打包当前配置、图片库与相册注册表、来源基线、分类审计清单和虚拟清单，写入 `.runtime/backups/image-library-backup-<UTC 时间>.zip`，同时写入逐文件大小和 SHA-256 的 `manifest.json`。归档不包含 PhotoPrism 密码与密钥、缩略图预览、视觉缓存和复核服务运行时状态，这些都可以重新生成。

原地恢复步骤：

1. 运行 `.\image-library.ps1 review-stop` 关闭本地控制台；
2. 解压备份，用其中的 `catalog/catalog.sqlite3` 覆盖 WSL 中的 `~/.local/share/image-library/catalog.sqlite3`（覆盖前可先重命名旧文件）；
3. 按需恢复 `runtime/runtime.env`、`runtime/libraries.json`、`runtime/albums.json` 和 `audit/` 清单；
4. 运行 `.\image-library.ps1 catalog-status` 确认模式版本与队列状态，再运行 `catalog-scan` 补齐备份之后的新文件。

`backup-verify` 只读取归档并逐文件核对大小与 SHA-256，校验失败会以错误退出，不会修改任何现有数据。

## 运维命令

> 以下 `status`/`logs`/`stop` 是旧版 Docker 栈命令；WSL 主流程使用 `catalog-status`、`backup`、`review-stop` 和 `make test`。

```powershell
.\image-library.ps1 status
.\image-library.ps1 logs
.\image-library.ps1 logs -Follow
.\image-library.ps1 stop
.\image-library.ps1 test
```

`stop` 仅停止容器，不删除 `.runtime` 中的索引和密码，也不删除外部数据库卷。

## 网络和数据边界

主流程（WSL 目录库与控制台）全程本地运行：控制台只监听 `127.0.0.1` 并要求随机令牌，模型固定 revision 且离线；控制台不会连接任何外部服务。首次安装模型或在 WSL 中安装运行环境时需要联网下载，之后推理阶段不联网。

旧版 Docker 栈在首次 `pull` 时需要联网下载固定版本镜像；这一步不挂载图片源，也不会上传图片。容器启动后，PhotoPrism 只加入无默认外网出口的内部网络。网关不挂载图片源、PhotoPrism 存储或数据库，并以只读、无 Linux capabilities 的非 root 进程运行。

不要把原图复制到本项目，不要提交 `.runtime`。上传功能不存在；移动只允许通过控制台的“执行归档/撤销归档”进行（逐文件 SHA-256 校验、可单张撤销），其他任何移动、改名或删除操作都不属于当前实现。

## 参考

- [PhotoPrism Docker Compose](https://docs.photoprism.app/getting-started/docker-compose/)
- [PhotoPrism 配置项](https://docs.photoprism.app/getting-started/config-options/)
- [PhotoPrism 本地 AI 模型](https://docs.photoprism.app/user-guide/ai/)
- [PhotoPrism NSFW 检测](https://docs.photoprism.app/user-guide/ai/nsfw/)
- [PhotoPrism 人脸命令](https://docs.photoprism.app/user-guide/ai/cli/)
- [Docker Compose internal 网络](https://docs.docker.com/reference/compose-file/networks/#internal)

## 模型协作

开发分工、能力评估和用户确认的历史归属见 [模型协作记录](docs/model-collaboration.md)。后续模型提交须遵循 [协作与 Git 身份规则](AGENTS.md)。

## 许可证

MIT，见 [LICENSE](LICENSE)。

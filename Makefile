.DEFAULT_GOAL := help

ALBUM ?= iPhone16
LIMIT ?= 20
DEPTH ?= 2
EXT ?=
PREVIEW_LIMIT ?= 500
REVIEW_PORT ?= 8910
OCR_MAX_SIDE ?= 2560
OCR_GPU_MIB ?= 8192
OCR_ORIENTATION ?= auto
OCR_SELECTION ?= all
OCR_INPUT_QUALITY ?= auto
OCR_SIDECAR_ROOT ?=
SAFETY_GPU_MIB ?= 4096
SCOPE ?= active
CLASSIFICATION ?= uncategorized
OUTPUT_TARGET ?=
OUTPUT_CATEGORY ?=
OUTPUT_CLASSIFICATION ?= categorized
SHA ?=
PLAN ?=
BACKUP ?=
MAX_DISTANCE ?= 6
BATCH_ID ?=
ITEM_IDS ?=
TARGET ?=

ifeq ($(OS),Windows_NT)
IMAGE_LIBRARY := pwsh -NoProfile -ExecutionPolicy Bypass -File ./image-library.ps1
else
IMAGE_LIBRARY := pwsh.exe -NoProfile -ExecutionPolicy Bypass -File "$$(wslpath -w ./image-library.ps1)"
endif

ALBUM_ARG = $(if $(strip $(ALBUM)),-AlbumName "$(ALBUM)",)
EXT_ARG = $(if $(strip $(EXT)),-FileExtension "$(EXT)",)
CLASSIFICATION_ARG = -Classification $(CLASSIFICATION)
CLASSIFY_ARGS = $(ALBUM_ARG) $(EXT_ARG) -Limit $(LIMIT) -PipelineDepth $(DEPTH) $(CLASSIFICATION_ARG)
METADATA_ARGS = $(ALBUM_ARG) $(EXT_ARG) -Limit $(LIMIT) -Scope $(SCOPE) $(CLASSIFICATION_ARG)
OCR_SIDECAR_ARG = $(if $(strip $(OCR_SIDECAR_ROOT)),-OcrSidecarRoot "$(OCR_SIDECAR_ROOT)",)
TEXT_SCAN_ARGS = $(ALBUM_ARG) $(EXT_ARG) -Limit $(LIMIT) -OcrMaxSide $(OCR_MAX_SIDE) -OcrGpuMemoryLimitMiB $(OCR_GPU_MIB) -OcrOrientationMode $(OCR_ORIENTATION) -OcrSelection $(OCR_SELECTION) -OcrInputQuality $(OCR_INPUT_QUALITY) $(OCR_SIDECAR_ARG) -Scope $(SCOPE) $(CLASSIFICATION_ARG)
SAFETY_ARGS = $(ALBUM_ARG) $(EXT_ARG) -Limit $(LIMIT) -SafetyGpuMemoryLimitMiB $(SAFETY_GPU_MIB) -Scope $(SCOPE) $(CLASSIFICATION_ARG)

.PHONY: help help-full _help-detail doctor status scan preview preview-open console review review-stop backup backup-verify metadata hash duplicates archive-execute archive-restore archive-migrate-plan archive-migrate-execute output-copy-plan output-copy-execute sensitivity-report albums libraries classify classify-random heic retry wd-tagger joycaption-install joycaption ram-install ram-tagger text-scan-install text-scan text-scan-random text-semantics text-semantics-random text-pipeline semantic-models-download safety-install photo-safety nudenet-scan marqo-nsfw test script-help

#?HEADER image-library 常用命令（WSL 本地流程，不启动 Docker）
#?HEADER
#?FOOTER
#?FOOTER 常用参数：
#?FOOTER   ALBUM="iPhone16"   选择已注册相册；设为空表示整个当前图片库
#?FOOTER   LIMIT=20            本批处理数量
#?FOOTER   DEPTH=2             本地流水线深度（1–4）
#?FOOTER   EXT="heic,heif"    可选扩展名筛选
#?FOOTER   PREVIEW_LIMIT=500   预览页最多显示数量
#?FOOTER   REVIEW_PORT=8910    本地人工复核端口
#?FOOTER
#?FOOTER   OCR_MAX_SIDE=2560   OCR 输入最大边；越小越省显存
#?FOOTER   OCR_GPU_MIB=8192    OCR 两个 ORT 会话的 arena 总预算
#?FOOTER   OCR_SIDECAR_ROOT=    可选 OCR sidecar 根目录；默认是当前图库路径加 .ocr
#?FOOTER
#?FOOTER   SAFETY_GPU_MIB=4096 照片安全模型单进程 GPU 内存预算
#?FOOTER   SCOPE=active        专项任务范围：active 仅未归档（默认）、archived 仅已归档、all 全部
#?FOOTER   CLASSIFICATION=uncategorized  人工分类范围：uncategorized 未分类（默认）、categorized 已分类、all 全部
#?FOOTER   OUTPUT_TARGET=       复制输出的图片源外目标位置（output-copy-plan 必填）
#?FOOTER   OUTPUT_CATEGORY=     只输出某一分类相册（可选）
#?FOOTER   OUTPUT_CLASSIFICATION=categorized  输出人工分类范围：categorized 已分类（默认）、uncategorized 未分类、all 全部
#?FOOTER   SHA=                手选输出的 SHA-256，逗号分隔（可选）
#?FOOTER   PLAN=               已核对通过的计划 JSON 路径（archive-migrate-execute / output-copy-execute）
#?FOOTER   MAX_DISTANCE=6      相似分组汉明距离阈值（0–7）
#?FOOTER   BACKUP=              备份 ZIP 路径（backup-verify 使用）
#?FOOTER   BATCH_ID=            归档批次编号（archive-execute/restore 使用）
#?FOOTER   ITEM_IDS=            归档项目编号，逗号分隔（archive-restore 可选）
#?FOOTER
#?FOOTER 示例：
#?FOOTER   make review
#?FOOTER   make heic LIMIT=10
#?FOOTER   make classify-random ALBUM="测试集" LIMIT=20
#?FOOTER   make classify ALBUM= EXT="jpg,png" LIMIT=50
#?FOOTER
#?FOOTER 详细帮助：make help TARGET=heic
#?FOOTER 完整映射：make help-full

help: ## 显示常用命令和可覆盖参数
ifeq ($(OS),Windows_NT)
	@pwsh -NoProfile -EncodedCommand WwBDAG8AbgBzAG8AbABlAF0AOgA6AE8AdQB0AHAAdQB0AEUAbgBjAG8AZABpAG4AZwA9AFsAVABlAHgAdAAuAFUAVABGADgARQBuAGMAbwBkAGkAbgBnAF0AOgA6AG4AZQB3ACgAJABmAGEAbABzAGUAKQAKACQAbABpAG4AZQBzAD0ARwBlAHQALQBDAG8AbgB0AGUAbgB0ACAALQBFAG4AYwBvAGQAaQBuAGcAIABVAFQARgA4ACAATQBhAGsAZQBmAGkAbABlAAoAJABsAGkAbgBlAHMAIAB8ACAAVwBoAGUAcgBlAC0ATwBiAGoAZQBjAHQAIAB7ACAAJABfACAALQBtAGEAdABjAGgAIAAnAF4AIwBcAD8ASABFAEEARABFAFIAIAA/ACgALgAqACkAJwAgAH0AIAB8ACAARgBvAHIARQBhAGMAaAAtAE8AYgBqAGUAYwB0ACAAewAgACQATQBhAHQAYwBoAGUAcwBbADEAXQAgAH0ACgAkAGwAaQBuAGUAcwAgAHwAIABXAGgAZQByAGUALQBPAGIAagBlAGMAdAAgAHsAIAAkAF8AIAAtAG0AYQB0AGMAaAAgACcAXgAoAFsAYQAtAHoAQQAtAFoAMAAtADkAXwAtAF0AKwApADoALgAqACMAIwAgACgALgAqACkAJwAgAH0AIAB8ACAARgBvAHIARQBhAGMAaAAtAE8AYgBqAGUAYwB0ACAAewAgACcAIAAgAHsAMAAsAC0AMQA4AH0AIAB7ADEAfQAnACAALQBmACAAJABNAGEAdABjAGgAZQBzAFsAMQBdACwAJABNAGEAdABjAGgAZQBzAFsAMgBdACAAfQAKACQAbABpAG4AZQBzACAAfAAgAFcAaABlAHIAZQAtAE8AYgBqAGUAYwB0ACAAewAgACQAXwAgAC0AbQBhAHQAYwBoACAAJwBeACMAXAA/AEYATwBPAFQARQBSACAAPwAoAC4AKgApACcAIAB9ACAAfAAgAEYAbwByAEUAYQBjAGgALQBPAGIAagBlAGMAdAAgAHsAIAAkAE0AYQB0AGMAaABlAHMAWwAxAF0AIAB9AA==
else
	@awk '/^#\?HEADER ?/ { sub(/^#\?HEADER ?/, ""); print }' $(MAKEFILE_LIST)
	@awk 'BEGIN { FS = ":.*## " } /^[a-zA-Z0-9_-]+:.*## / { printf "  %-18s %s\n", $$1, $$2 }' $(MAKEFILE_LIST)
	@awk '/^#\?FOOTER ?/ { sub(/^#\?FOOTER ?/, ""); print }' $(MAKEFILE_LIST)
endif
ifneq ($(strip $(TARGET)),)
	@$(MAKE) --no-print-directory _help-detail TARGET="$(TARGET)"
endif

help-full: ## 显示所有 Make 目标对应的原始命令和参数
	@for target in doctor status scan preview preview-open console review review-stop backup backup-verify metadata hash duplicates archive-execute archive-restore archive-migrate-plan archive-migrate-execute output-copy-plan output-copy-execute sensitivity-report albums libraries classify classify-random heic retry wd-tagger joycaption-install joycaption ram-install ram-tagger text-scan-install text-scan text-scan-random text-semantics text-semantics-random text-pipeline semantic-models-download safety-install photo-safety nudenet-scan marqo-nsfw test script-help; do \
	  $(MAKE) --no-print-directory _help-detail TARGET="$$target"; \
	done

_help-detail:
	@case "$(TARGET)" in \
	  doctor) \
	    printf '%s\n' '' '[doctor]' '  原始命令：image-library.ps1 wsl-doctor' '  参数：无 Make 参数' ;; \
	  status) \
	    printf '%s\n' '' '[status]' '  原始命令：image-library.ps1 catalog-status' '  参数：无 Make 参数' ;; \
	  scan) \
	    printf '%s\n' '' '[scan]' '  原始命令：image-library.ps1 catalog-scan' '  参数：无 Make 参数' ;; \
	  preview) \
	    printf '%s\n' '' '[preview]' '  原始命令：image-library.ps1 catalog-preview -Limit $(PREVIEW_LIMIT) -Force' '  参数：PREVIEW_LIMIT（默认 500）' ;; \
	  preview-open) \
	    printf '%s\n' '' '[preview-open]' '  原始命令：image-library.ps1 catalog-preview -Limit $(PREVIEW_LIMIT) -Force -Open' '  参数：PREVIEW_LIMIT（默认 500）' ;; \
	  review) \
	    printf '%s\n' '' '[review]' '  原始命令：image-library.ps1 review-ui -ReviewPort $(REVIEW_PORT) -Open' '  参数：REVIEW_PORT（默认 8910）' '  作用：兼容入口；打开本地图库控制台' ;; \
	  console) \
	    printf '%s\n' '' '[console]' '  原始命令：image-library.ps1 review-ui -ReviewPort $(REVIEW_PORT) -Open' '  参数：REVIEW_PORT（默认 8910）' '  作用：打开图库、未分析预览、人工复核和任务面板' ;; \
	  review-stop) \
	    printf '%s\n' '' '[review-stop]' '  原始命令：image-library.ps1 review-stop' '  参数：无 Make 参数' ;; \
	  backup) \
	    printf '%s\n' '' '[backup]' '  原始命令：image-library.ps1 backup' '  参数：无 Make 参数' '  作用：打包 SQLite 一致快照、配置、注册表和审计清单为本地 ZIP；不含密码与缓存' ;; \
	  backup-verify) \
	    printf '%s\n' '' '[backup-verify]' '  原始命令：image-library.ps1 backup-verify -BackupPath "$(BACKUP)"' '  参数：BACKUP=备份 ZIP 路径' '  作用：逐文件核对大小和 SHA-256；失败时以错误退出' '  示例：make backup-verify BACKUP=".runtime/backups/image-library-backup-20260926-120000.zip"' ;; \
	  metadata) \
	    printf '%s\n' '' '[metadata]' '  原始命令：image-library.ps1 metadata-scan $(METADATA_ARGS)' '  参数：ALBUM、EXT、LIMIT' '  作用：增量提取拍摄时间、相机、镜头和尺寸；不读取 GPS，不修改原图' '  示例：make metadata ALBUM="测试集" LIMIT=100' ;; \
	  hash) \
	    printf '%s\n' '' '[hash]' '  原始命令：image-library.ps1 hash-scan $(METADATA_ARGS)' '  参数：ALBUM、EXT、LIMIT' '  作用：增量计算 dHash-64 感知哈希候选证据；不重命名、不合并、不删除' '  示例：make hash LIMIT=500' ;; \
	  duplicates) \
	    printf '%s\n' '' '[duplicates]' '  原始命令：image-library.ps1 duplicate-report -MaxDistance $(MAX_DISTANCE)' '  参数：MAX_DISTANCE（默认 6，范围 0–7）' '  作用：按汉明距离导出相似/重复候选分组到 .runtime/audit/duplicate-groups-latest.json' '  示例：make duplicates MAX_DISTANCE=4' ;; \
	  archive-execute) \
	    printf '%s\n' '' '[archive-execute]' '  原始命令：image-library.ps1 archive-execute -BatchId $(BATCH_ID)' '  参数：BATCH_ID=控制台创建的草稿批次编号' '  作用：逐文件 SHA-256 校验后移动到 <归档目录>/<批次名>/<原相对路径>；不覆盖不同内容' '  示例：make archive-execute BATCH_ID=3' ;; \
	  archive-restore) \
	    printf '%s\n' '' '[archive-restore]' '  原始命令：image-library.ps1 archive-restore -BatchId $(BATCH_ID) [-ItemId ...]' '  参数：BATCH_ID、ITEM_IDS（逗号分隔，可选；缺省恢复整批）' '  作用：校验后把归档文件移回原路径，并恢复活动状态' '  示例：make archive-restore BATCH_ID=3 ITEM_IDS=12,13' ;; \
	  archive-migrate-plan) \
	    printf '%s\n' '' '[archive-migrate-plan]' '  原始命令：image-library.ps1 archive-migrate-plan [-BatchId N]' '  参数：BATCH_ID（可选，限定单批）' '  作用：只读生成旧归档迁回计划，写入 .runtime/audit/archive-migration-plan-latest.json；不移动文件' ;; \
	  archive-migrate-execute) \
	    printf '%s\n' '' '[archive-migrate-execute]' '  原始命令：image-library.ps1 archive-migrate-execute -PlanPath "$(PLAN)"' '  参数：PLAN=计划 JSON 路径' '  作用：按计划逐文件 SHA-256 校验迁回原位置，冻结人工主类与已分类状态；冲突保留归档文件' '  示例：make archive-migrate-execute PLAN=".runtime/audit/archive-migration-plan-latest.json"' ;; \
	  output-copy-plan) \
	    printf '%s\n' '' '[output-copy-plan]' '  原始命令：image-library.ps1 output-copy-plan -TargetPath "$(OUTPUT_TARGET)" [-OutputCategory X] [-Sha ...] -Scope $(SCOPE) -OutputClassification $(OUTPUT_CLASSIFICATION)' '  参数：OUTPUT_TARGET、OUTPUT_CATEGORY、SHA、SCOPE、OUTPUT_CLASSIFICATION' '  作用：只读生成复制输出计划（数量、大小、冲突）；不复制、不改动源与分类' '  示例：make output-copy-plan OUTPUT_TARGET="E:\\Exports" OUTPUT_CATEGORY=photo' ;; \
	  output-copy-execute) \
	    printf '%s\n' '' '[output-copy-execute]' '  原始命令：image-library.ps1 output-copy-execute -PlanPath "$(PLAN)"' '  参数：PLAN=输出计划 JSON 路径' '  作用：按计划复制并逐文件校验 SHA-256，保留相对结构，同名不同内容拒绝覆盖' ;; \
	  sensitivity-report) \
	    printf '%s\n' '' '[sensitivity-report]' '  原始命令：image-library.ps1 sensitivity-report' '  参数：无 Make 参数' '  作用：只读生成版本化敏感性融合与冲突报告到 .runtime/audit/sensitivity-conflicts-latest.json' '  说明：照片以 Marqo/NudeNet 视觉证据优先；截图单独成域；只提升敏感性并标记冲突' ;; \
	  albums) \
	    printf '%s\n' '' '[albums]' '  原始命令：image-library.ps1 album-list' '  参数：无 Make 参数' ;; \
	  libraries) \
	    printf '%s\n' '' '[libraries]' '  原始命令：image-library.ps1 library-list' '  参数：无 Make 参数' ;; \
	  classify) \
	    printf '%s\n' '' '[classify]' '  原始命令：image-library.ps1 wsl-classify $(CLASSIFY_ARGS)' '  参数：ALBUM、EXT、LIMIT、DEPTH' '  示例：make classify ALBUM="测试集" EXT="jpg,png" LIMIT=20 DEPTH=2' ;; \
	  classify-random) \
	    printf '%s\n' '' '[classify-random]' '  原始命令：image-library.ps1 wsl-classify $(CLASSIFY_ARGS) -Random' '  参数：ALBUM、EXT、LIMIT、DEPTH' '  示例：make classify-random ALBUM="测试集" LIMIT=20' ;; \
	  heic) \
	    printf '%s\n' '' '[heic]' '  原始命令：image-library.ps1 wsl-classify $(ALBUM_ARG) -FileExtension "heic,heif" -Limit $(LIMIT) -PipelineDepth $(DEPTH) -Random' '  参数：ALBUM（默认 iPhone16）、LIMIT、DEPTH' '  示例：make heic LIMIT=10' ;; \
	  retry) \
	    printf '%s\n' '' '[retry]' '  原始命令：image-library.ps1 wsl-classify $(CLASSIFY_ARGS) -RetryErrors -Random' '  参数：ALBUM、EXT、LIMIT、DEPTH' '  示例：make retry ALBUM="iPhone16" EXT="heic,heif" LIMIT=10' ;; \
	  wd-tagger) \
	    printf '%s\n' '' '[wd-tagger]' '  原始命令：image-library.ps1 wd-tagger $(ALBUM_ARG) $(EXT_ARG) -Limit $(LIMIT) -Random' '  参数：ALBUM、EXT、LIMIT' '  作用：用固定版本 WD EVA02-Large 对全部可解码内容增量保存证据；非绘画结果按域外证据显示' '  示例：make wd-tagger ALBUM="测试集" EXT="jpg,jpeg,png" LIMIT=20' ;; \
	  joycaption-install) \
	    printf '%s\n' '' '[joycaption-install]' '  原始命令：image-library.ps1 joycaption-install' '  作用：下载固定 JoyCaption Beta One 官方权重并安装 4-bit NF4 运行环境；约 17 GB' ;; \
	  joycaption) \
	    printf '%s\n' '' '[joycaption]' '  原始命令：image-library.ps1 joycaption $(ALBUM_ARG) $(EXT_ARG) -Limit $(LIMIT) -Random' '  参数：ALBUM、EXT、LIMIT（单批最多 50）' '  作用：保留原始事实描述、原始 Rule34 标签输出与可搜索详细标签；不参与当前综合评级' '  示例：make joycaption ALBUM="测试集二" EXT="jpg,jpeg,png" LIMIT=5' ;; \
	  ram-install) \
	    printf '%s\n' '' '[ram-install]' '  原始命令：image-library.ps1 ram-install' '  作用：安装固定代码版本与官方 RAM++ checkpoint；约 3.01 GB' ;; \
	  ram-tagger) \
	    printf '%s\n' '' '[ram-tagger]' '  原始命令：image-library.ps1 ram-tagger $(ALBUM_ARG) $(EXT_ARG) -Limit $(LIMIT) -Random' '  参数：ALBUM、EXT、LIMIT' '  作用：生成通用密集标签，并用确定性策略生成重要摘要标签' '  示例：make ram-tagger ALBUM="iPhone16" LIMIT=20' ;; \
	  text-scan-install) \
	    printf '%s\n' '' '[text-scan-install]' '  原始命令：image-library.ps1 text-scan-install' '  作用：在 WSL 用户目录安装固定 Python 环境和 PP-OCRv6-medium ONNX 模型' ;; \
	  text-scan) \
	    printf '%s\n' '' '[text-scan]' '  原始命令：image-library.ps1 text-scan $(TEXT_SCAN_ARGS)' '  参数：ALBUM、EXT、LIMIT、OCR_MAX_SIDE、OCR_GPU_MIB、OCR_SIDECAR_ROOT、OCR_ORIENTATION、OCR_SELECTION、OCR_INPUT_QUALITY' '  作用：PP-OCRv6-medium 提取图片文字；原文写入图库旁平行 sidecar 树，SQLite 只保存标签证据' '  示例：make text-scan ALBUM="iPhone16" EXT="png,jpg" LIMIT=20 OCR_ORIENTATION=four_way OCR_SELECTION=suspect' ;; \
	  text-scan-random) \
	    printf '%s\n' '' '[text-scan-random]' '  原始命令：image-library.ps1 text-scan $(TEXT_SCAN_ARGS) -Random' '  参数：ALBUM、EXT、LIMIT' '  示例：make text-scan-random ALBUM="测试集" LIMIT=100' ;; \
	  text-semantics) \
	    printf '%s\n' '' '[text-semantics]' '  原始命令：image-library.ps1 text-semantics $(ALBUM_ARG) $(EXT_ARG) -Limit $(LIMIT) $(OCR_SIDECAR_ARG)' '  参数：ALBUM、EXT、LIMIT、OCR_SIDECAR_ROOT' '  作用：只读 OCR sidecar，顺序运行文本安全与隐私语义模型并分别写证据' ;; \
	  text-semantics-random) \
	    printf '%s\n' '' '[text-semantics-random]' '  原始命令：image-library.ps1 text-semantics $(ALBUM_ARG) $(EXT_ARG) -Limit $(LIMIT) $(OCR_SIDECAR_ARG) -Random' '  参数：ALBUM、EXT、LIMIT、OCR_SIDECAR_ROOT' ;; \
	  text-pipeline) \
	    printf '%s\n' '' '[text-pipeline]' '  原始命令：image-library.ps1 text-pipeline $(TEXT_SCAN_ARGS)' '  作用：串联 OCR sidecar、文本安全与隐私语义；单图详情页使用同一流程' ;; \
	  semantic-models-download) \
	    printf '%s\n' '' '[semantic-models-download]' '  原始命令：image-library.ps1 semantic-models-download' '  作用：下载 config/semantic_models.json 固定的两个 4B 文本语义模型' ;; \
	  safety-install) \
	    printf '%s\n' '' '[safety-install]' '  原始命令：image-library.ps1 photo-safety-install' '  作用：安装固定 NudeNet 320n 与 Marqo NSFW 384 模型；运行时离线' ;; \
	  photo-safety) \
	    printf '%s\n' '' '[photo-safety]' '  原始命令：image-library.ps1 photo-safety $(SAFETY_ARGS) -Random' '  参数：ALBUM、EXT、LIMIT、SAFETY_GPU_MIB' '  作用：顺序运行两套非绘画安全模型，分别保存证据，不融合' ;; \
	  nudenet-scan) \
	    printf '%s\n' '' '[nudenet-scan]' '  原始命令：image-library.ps1 nudenet-scan $(SAFETY_ARGS) -Random' '  作用：仅运行 NudeNet 320n 显式部位检测' ;; \
	  marqo-nsfw) \
	    printf '%s\n' '' '[marqo-nsfw]' '  原始命令：image-library.ps1 marqo-nsfw $(SAFETY_ARGS) -Random' '  作用：仅运行 Marqo 5.6M 全图 SFW/NSFW 分类' ;; \
	  test) \
	    printf '%s\n' '' '[test]' '  原始命令：image-library.ps1 test' '  参数：无 Make 参数' ;; \
	  script-help) \
	    printf '%s\n' '' '[script-help]' '  原始命令：image-library.ps1 help' '  作用：显示 PowerShell 入口的完整参数说明' ;; \
	  *) \
	    printf '%s\n' "未知 Make 目标：$(TARGET)" '请先运行 make help 查看目标名称。' >&2; exit 2 ;; \
	esac

doctor: ## 检查 WSL、GPU、Ollama、FFmpeg 和 HEIC 解码器
	$(IMAGE_LIBRARY) wsl-doctor

status: ## 查看 SQLite 目录库与分类队列状态
	$(IMAGE_LIBRARY) catalog-status

scan: ## 增量扫描当前图片库并计算 SHA-256
	$(IMAGE_LIBRARY) catalog-scan

preview: ## 重建本地静态预览页
	$(IMAGE_LIBRARY) catalog-preview -Limit $(PREVIEW_LIMIT) -Force

preview-open: ## 重建并打开本地静态预览页
	$(IMAGE_LIBRARY) catalog-preview -Limit $(PREVIEW_LIMIT) -Force -Open

console: ## 打开本地图库控制台；包含预览、复核和常用任务
	$(IMAGE_LIBRARY) review-ui -ReviewPort $(REVIEW_PORT) -Open

# review-ui is the launcher command for both asset roots.
review: ## 兼容入口：打开本地图库控制台
	$(IMAGE_LIBRARY) review-ui -ReviewPort $(REVIEW_PORT) -Open

review-stop: ## 关闭本地人工复核服务
	$(IMAGE_LIBRARY) review-stop

backup: ## 打包目录库、配置和审计清单为本地备份 ZIP
	$(IMAGE_LIBRARY) backup

backup-verify: ## 校验备份 ZIP 的大小与 SHA-256；用 BACKUP 指定文件
	$(IMAGE_LIBRARY) backup-verify -BackupPath "$(BACKUP)"

metadata: ## 增量提取拍摄时间、相机、镜头和尺寸（不读 GPS）
	$(IMAGE_LIBRARY) metadata-scan $(METADATA_ARGS)

hash: ## 增量计算 dHash-64 感知哈希候选证据
	$(IMAGE_LIBRARY) hash-scan $(METADATA_ARGS)

duplicates: ## 导出相似/重复候选分组报告（只分组，不删除）
	$(IMAGE_LIBRARY) duplicate-report -MaxDistance $(MAX_DISTANCE)

archive-execute: ## 执行草稿归档批次：校验后移动文件
	$(IMAGE_LIBRARY) archive-execute -BatchId $(BATCH_ID)

archive-restore: ## 撤销归档：按批次或 ITEM_IDS 恢复
	$(IMAGE_LIBRARY) archive-restore -BatchId $(BATCH_ID) $(if $(strip $(ITEM_IDS)),-ItemId "$(ITEM_IDS)",)

archive-migrate-plan: ## 只读生成旧归档迁回计划；用 BATCH_ID 限定批次
	$(IMAGE_LIBRARY) archive-migrate-plan $(if $(strip $(BATCH_ID)),-BatchId $(BATCH_ID),)

archive-migrate-execute: ## 按已核对计划迁回旧归档：PLAN=计划 JSON 路径
	$(IMAGE_LIBRARY) archive-migrate-execute -PlanPath "$(PLAN)"

output-copy-plan: ## 只读生成复制输出计划；TARGET 必填，可传 OUTPUT_CATEGORY、SHA
	$(IMAGE_LIBRARY) output-copy-plan -TargetPath "$(OUTPUT_TARGET)" $(if $(strip $(OUTPUT_CATEGORY)),-OutputCategory "$(OUTPUT_CATEGORY)",) $(if $(strip $(SHA)),-Sha "$(SHA)",) -Scope $(SCOPE) -OutputClassification $(OUTPUT_CLASSIFICATION)

output-copy-execute: ## 按已核对输出计划复制；PLAN=计划 JSON 路径
	$(IMAGE_LIBRARY) output-copy-execute -PlanPath "$(PLAN)"

sensitivity-report: ## 生成版本化敏感性融合与冲突报告（只读）
	$(IMAGE_LIBRARY) sensitivity-report

albums: ## 列出已注册相册
	$(IMAGE_LIBRARY) album-list

libraries: ## 列出已注册图片库
	$(IMAGE_LIBRARY) library-list

classify: ## 按队列顺序增量分类；可传 ALBUM、EXT、LIMIT、DEPTH
	$(IMAGE_LIBRARY) wsl-classify $(CLASSIFY_ARGS)

classify-random: ## 从待分类队列随机抽取；不会重复成功项
	$(IMAGE_LIBRARY) wsl-classify $(CLASSIFY_ARGS) -Random

heic: ## 随机增量重扫相册中的 HEIC/HEIF；默认 iPhone16
	$(IMAGE_LIBRARY) wsl-classify $(ALBUM_ARG) -FileExtension "heic,heif" -Limit $(LIMIT) -PipelineDepth $(DEPTH) -Random $(CLASSIFICATION_ARG)

retry: ## 随机重试错误队列；可传 ALBUM、EXT、LIMIT、DEPTH
	$(IMAGE_LIBRARY) wsl-classify $(CLASSIFY_ARGS) -RetryErrors -Random

wd-tagger: ## 用本地 Danbooru 模型对全内容增量保存独立证据
	$(IMAGE_LIBRARY) wd-tagger $(ALBUM_ARG) $(EXT_ARG) -Limit $(LIMIT) -Scope $(SCOPE) $(CLASSIFICATION_ARG) -Random

joycaption-install: ## 下载固定 JoyCaption Beta One 并安装 4-bit 本地运行环境
	$(IMAGE_LIBRARY) joycaption-install

joycaption: ## 生成原始事实描述与成人语义详细标签；单批最多 50
	$(IMAGE_LIBRARY) joycaption $(ALBUM_ARG) $(EXT_ARG) -Limit $(LIMIT) -Scope $(SCOPE) $(CLASSIFICATION_ARG) -Random

ram-install: ## 安装固定版本 RAM++ 通用密集标签模型
	$(IMAGE_LIBRARY) ram-install

ram-tagger: ## 用 RAM++ 生成通用密集标签与重要摘要标签
	$(IMAGE_LIBRARY) ram-tagger $(ALBUM_ARG) $(EXT_ARG) -Limit $(LIMIT) -Scope $(SCOPE) $(CLASSIFICATION_ARG) -Random

text-scan-install: ## 安装固定版本的 PP-OCRv6-medium 本地环境
	$(IMAGE_LIBRARY) text-scan-install

text-scan: ## 用 PP-OCRv6-medium 提取文字并写入平行 sidecar 树
	$(IMAGE_LIBRARY) text-scan $(TEXT_SCAN_ARGS)

text-scan-random: ## 随机增量文字扫描；原文写入平行 sidecar 树
	$(IMAGE_LIBRARY) text-scan $(TEXT_SCAN_ARGS) -Random

text-semantics: ## 从 OCR sidecar 批量生成文本安全与隐私语义证据
	$(IMAGE_LIBRARY) text-semantics $(ALBUM_ARG) $(EXT_ARG) -Limit $(LIMIT) -Scope $(SCOPE) $(CLASSIFICATION_ARG) $(OCR_SIDECAR_ARG)

text-semantics-random: ## 随机抽取 sidecar 执行两套文本语义模型
	$(IMAGE_LIBRARY) text-semantics $(ALBUM_ARG) $(EXT_ARG) -Limit $(LIMIT) -Scope $(SCOPE) $(CLASSIFICATION_ARG) $(OCR_SIDECAR_ARG) -Random

text-pipeline: ## 串联 OCR 提取、文本安全与隐私语义
	$(IMAGE_LIBRARY) text-pipeline $(TEXT_SCAN_ARGS)

semantic-models-download: ## 下载固定版本的文本安全与隐私语义模型
	$(IMAGE_LIBRARY) semantic-models-download

safety-install: ## 安装固定版本的两套非绘画 NSFW 模型
	$(IMAGE_LIBRARY) photo-safety-install

photo-safety: ## 顺序运行 NudeNet 与 Marqo；各自保存结果，不融合
	$(IMAGE_LIBRARY) photo-safety $(SAFETY_ARGS) -Random

nudenet-scan: ## 用 NudeNet 320n 扫描非绘画图片的显式部位
	$(IMAGE_LIBRARY) nudenet-scan $(SAFETY_ARGS) -Random

marqo-nsfw: ## 用 Marqo 384 扫描非绘画图片的全图 NSFW 概率
	$(IMAGE_LIBRARY) marqo-nsfw $(SAFETY_ARGS) -Random

test: ## 运行 PowerShell 与 Python 回归测试
	$(IMAGE_LIBRARY) test

script-help: ## 显示 image-library.ps1 的完整命令帮助
	$(IMAGE_LIBRARY) help

test-quick: ## 快速运行核心精简回归测试（约 10 秒，跳过慢速历史全量套件）
	@PYTHONPATH=tests python3 -m unittest test_heif_decode test_duplicates_and_insights test_fast_confirm_and_search test_semantic_index test_smart_collections_and_video

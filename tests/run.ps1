#requires -Version 7.2

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$projectRoot = Split-Path -Parent $PSScriptRoot
$composeFile = Join-Path $projectRoot 'compose.yaml'
$entryPoint = Join-Path $projectRoot 'image-library.ps1'
$gitIgnore = Join-Path $projectRoot '.gitignore'
$readme = Join-Path $projectRoot 'README.md'
$catalogFile = Join-Path $projectRoot 'wsl/catalog.py'
$catalogBackupFile = Join-Path $projectRoot 'wsl/catalog_backup.py'
$metadataScannerFile = Join-Path $projectRoot 'wsl/metadata_scanner.py'
$perceptualHashFile = Join-Path $projectRoot 'wsl/perceptual_hash.py'
$archiverFile = Join-Path $projectRoot 'wsl/archiver.py'
$copierFile = Join-Path $projectRoot 'wsl/copier.py'
$fusionFile = Join-Path $projectRoot 'wsl/sensitivity_fusion.py'
$heifDecodeFile = Join-Path $projectRoot 'wsl/heif_decode.py'
$reviewServerFile = Join-Path $projectRoot 'wsl/review_server.py'
$wdTaggerFile = Join-Path $projectRoot 'wsl/wd_tagger.py'
$joyCaptionFile = Join-Path $projectRoot 'wsl/joycaption.py'
$textScannerFile = Join-Path $projectRoot 'wsl/text_scanner.py'
$textSemanticsFile = Join-Path $projectRoot 'wsl/text_semantics.py'
$photoSafetyFile = Join-Path $projectRoot 'wsl/photo_safety_scanner.py'
$ramTaggerFile = Join-Path $projectRoot 'wsl/ram_tagger.py'
$timingEventsFile = Join-Path $projectRoot 'wsl/timing_events.py'
$diagnoseFailuresFile = Join-Path $projectRoot 'wsl/diagnose_failures.py'
$summaryPolicyFile = Join-Path $projectRoot 'wsl/important_tag_summary.py'
$textScanRulesFile = Join-Path $projectRoot 'config/text_scan_rules.json'
$taxonomyFile = Join-Path $projectRoot 'config/taxonomy.json'
$reviewUiFile = Join-Path $projectRoot 'archive/review-ui-v1/app.js'
$reviewIndexFile = Join-Path $projectRoot 'archive/review-ui-v1/index.html'
$reviewStyleFile = Join-Path $projectRoot 'archive/review-ui-v1/styles.css'
$reviewProxyFile = Join-Path $projectRoot 'windows/review_proxy.py'
$makefile = Join-Path $projectRoot 'Makefile'
$script:Passed = 0
$script:Failed = 0

function Assert-Match {
    param(
        [Parameter(Mandatory)][string]$Text,
        [Parameter(Mandatory)][string]$Pattern,
        [Parameter(Mandatory)][string]$Description
    )

    if ($Text -match $Pattern) {
        Write-Host "PASS $Description" -ForegroundColor Green
        $script:Passed++
    }
    else {
        Write-Host "FAIL $Description" -ForegroundColor Red
        $script:Failed++
    }
}

function Assert-True {
    param(
        [Parameter(Mandatory)][bool]$Condition,
        [Parameter(Mandatory)][string]$Description
    )

    if ($Condition) {
        Write-Host "PASS $Description" -ForegroundColor Green
        $script:Passed++
    }
    else {
        Write-Host "FAIL $Description" -ForegroundColor Red
        $script:Failed++
    }
}

$compose = Get-Content -LiteralPath $composeFile -Raw
$scriptText = Get-Content -LiteralPath $entryPoint -Raw
$ignoreText = Get-Content -LiteralPath $gitIgnore -Raw
$readmeText = Get-Content -LiteralPath $readme -Raw
$catalogText = Get-Content -LiteralPath $catalogFile -Raw
$catalogBackupText = Get-Content -LiteralPath $catalogBackupFile -Raw
$metadataScannerText = Get-Content -LiteralPath $metadataScannerFile -Raw
$perceptualHashText = Get-Content -LiteralPath $perceptualHashFile -Raw
$archiverText = Get-Content -LiteralPath $archiverFile -Raw
$copierText = Get-Content -LiteralPath $copierFile -Raw
$fusionText = Get-Content -LiteralPath $fusionFile -Raw
$heifDecodeText = Get-Content -LiteralPath $heifDecodeFile -Raw
$reviewServerText = Get-Content -LiteralPath $reviewServerFile -Raw
$taskTimingsText = Get-Content -LiteralPath (Join-Path $projectRoot 'wsl/task_timings.py') -Raw
$taskHistoryText = Get-Content -LiteralPath (Join-Path $projectRoot 'wsl/task_history.py') -Raw
$wdTaggerText = Get-Content -LiteralPath $wdTaggerFile -Raw
$joyCaptionText = Get-Content -LiteralPath $joyCaptionFile -Raw
$textScannerText = Get-Content -LiteralPath $textScannerFile -Raw
$textSemanticsText = Get-Content -LiteralPath $textSemanticsFile -Raw
$photoSafetyText = Get-Content -LiteralPath $photoSafetyFile -Raw
$ramTaggerText = Get-Content -LiteralPath $ramTaggerFile -Raw
$timingEventsText = Get-Content -LiteralPath $timingEventsFile -Raw
$diagnoseFailuresText = Get-Content -LiteralPath $diagnoseFailuresFile -Raw
$summaryPolicyText = Get-Content -LiteralPath $summaryPolicyFile -Raw
$textScanRulesText = Get-Content -LiteralPath $textScanRulesFile -Raw
$taxonomyText = Get-Content -LiteralPath $taxonomyFile -Raw
$reviewUiText = Get-Content -LiteralPath $reviewUiFile -Raw
$reviewIndexText = Get-Content -LiteralPath $reviewIndexFile -Raw
$reviewStyleText = Get-Content -LiteralPath $reviewStyleFile -Raw
$reviewProxyText = Get-Content -LiteralPath $reviewProxyFile -Raw
$makefileText = Get-Content -LiteralPath $makefile -Raw
$gatewayConfig = Get-Content -LiteralPath (Join-Path $projectRoot 'nginx.conf') -Raw

try {
    [scriptblock]::Create($scriptText) | Out-Null
    Assert-True -Condition $true -Description 'PowerShell 入口脚本语法有效'
}
catch {
    Assert-True -Condition $false -Description "PowerShell 入口脚本语法有效：$($_.Exception.Message)"
}

$tokens = $null
$parseErrors = $null
$entryAst = [System.Management.Automation.Language.Parser]::ParseInput($scriptText, [ref]$tokens, [ref]$parseErrors)
$tagFunction = $entryAst.Find({
    param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
        $node.Name -eq 'ConvertTo-ValidatedVisionTagList'
}, $true)
Invoke-Expression $tagFunction.Extent.Text
$normalizedPurpose = @(ConvertTo-ValidatedVisionTagList -Value @('ordinary', 'meme', 'social_post') -Allowed @('meme', 'social_post', 'ordinary', 'unknown') -Label '测试' -FallbackTags @('ordinary', 'unknown'))
Assert-True -Condition ($normalizedPurpose.Count -eq 2 -and $normalizedPurpose -contains 'meme' -and $normalizedPurpose -contains 'social_post') -Description '多选标签保持扁平并去除占位标签'

Assert-Match -Text $compose -Pattern 'read_only:\s*true' -Description '原图绑定挂载为只读'
Assert-Match -Text $compose -Pattern 'internal:\s*true' -Description '容器网络为 internal'
Assert-Match -Text $compose -Pattern 'host_ip:\s*127\.0\.0\.1' -Description 'Web UI 仅绑定 localhost'
Assert-Match -Text $compose -Pattern 'name:\s*image-library-database' -Description 'MariaDB 使用显式外部卷'
Assert-Match -Text $compose -Pattern 'external:\s*true' -Description '数据库卷不会随 Compose 容器删除'
Assert-Match -Text $compose -Pattern 'gateway:[\s\S]+?read_only:\s*true' -Description 'localhost 网关根文件系统只读'
Assert-Match -Text $compose -Pattern 'gateway:[\s\S]+?cap_drop:[\s\S]+?- ALL' -Description 'localhost 网关移除 Linux capabilities'
Assert-Match -Text $gatewayConfig -Pattern '(?s)client_body_temp_path /tmp/.+proxy_temp_path /tmp/.+fastcgi_temp_path /tmp/.+uwsgi_temp_path /tmp/.+scgi_temp_path /tmp/' -Description '只读网关的临时目录全部位于 tmpfs'
Assert-Match -Text $compose -Pattern 'PHOTOPRISM_READONLY:\s*"true"' -Description 'PhotoPrism 只读模式启用'
Assert-Match -Text $compose -Pattern 'PHOTOPRISM_DISABLE_PLACES:\s*"true"' -Description 'Places 外部服务禁用'
Assert-Match -Text $compose -Pattern 'PHOTOPRISM_DISABLE_WEBDAV:\s*"true"' -Description 'WebDAV 禁用'
Assert-Match -Text $compose -Pattern 'PHOTOPRISM_VISION_URI:\s*""' -Description '远程视觉服务为空'
Assert-Match -Text $compose -Pattern 'PHOTOPRISM_DETECT_NSFW:\s*"true"' -Description '本地 NSFW 检测启用'
Assert-Match -Text $compose -Pattern 'MARIADB_PASSWORD_FILE:' -Description 'MariaDB 使用密钥文件'
Assert-Match -Text $scriptText -Pattern 'photoprism/photoprism:260728@sha256:[0-9a-f]{64}' -Description 'PhotoPrism 固定到稳定版本和摘要'
Assert-Match -Text $scriptText -Pattern 'mariadb:12\.3@sha256:[0-9a-f]{64}' -Description 'MariaDB 固定到版本和摘要'
Assert-Match -Text $scriptText -Pattern 'nginx:1\.30\.4-alpine@sha256:[0-9a-f]{64}' -Description 'localhost 网关固定到版本和摘要'
Assert-True -Condition (-not ($compose -match 'image:\s*[^\r\n]+:latest')) -Description '容器镜像未使用 latest 标签'
Assert-Match -Text $scriptText -Pattern "@\('--disable-faces', 'index'\)" -Description '普通索引强制关闭人脸模型'
Assert-Match -Text $scriptText -Pattern 'faces'', ''index'', \$normalized' -Description '人脸识别要求显式子目录'
Assert-Match -Text $scriptText -Pattern "Get-FileHash.+SHA256" -Description '图片源基线使用 SHA-256'
Assert-Match -Text $scriptText -Pattern 'source-baseline\.json' -Description '基线清单保存在本地运行目录'
Assert-Match -Text $scriptText -Pattern 'lastWriteTimeUtcTicks' -Description '基线使用无格式歧义的 UTC ticks'
Assert-Match -Text $scriptText -Pattern 'resources/bin/docker\.exe' -Description '支持 Docker 自定义安装目录'
Assert-Match -Text $scriptText -Pattern '\$env:PATH = \$dockerBin' -Description '自定义安装目录中的凭据助手可被发现'
Assert-Match -Text $scriptText -Pattern 'Wait-StackReady.+WebPort' -Description 'start 等待 Web UI 就绪'
Assert-Match -Text $scriptText -Pattern '(?s)function Wait-StackReady.+?Test-DockerReady' -Description '就绪检查会先解析 Docker 命令'
Assert-Match -Text $scriptText -Pattern 'migrations status --json' -Description 'start 验证全部数据库迁移'
Assert-Match -Text $scriptText -Pattern 'review-copy' -Description '提供人工复核复制命令'
Assert-Match -Text $scriptText -Pattern '拒绝覆盖' -Description '人工复核复制拒绝覆盖现有目录'
Assert-Match -Text $scriptText -Pattern '\[System\.IO\.File\]::Copy' -Description '人工复核使用复制而非移动原图'
Assert-Match -Text $scriptText -Pattern '复制校验失败' -Description '人工复核复制逐文件校验'
Assert-Match -Text $scriptText -Pattern "'wsl-doctor'.*'wsl-classify'" -Description '提供 WSL 诊断和分类命令'
Assert-Match -Text $scriptText -Pattern 'IPAddress\]::IsLoopback' -Description 'WSL 视觉接口仅允许 loopback'
Assert-Match -Text $scriptText -Pattern 'NoProxy\s*=\s*\$true' -Description '本地视觉请求显式绕过代理'
Assert-Match -Text $scriptText -Pattern '(?s)SwitchParameter.+?IsPresent' -Description '跨工作副本转发把开关参数归一化为布尔值'
Assert-Match -Text $scriptText -Pattern '(?s)Get-PSDrive -PSProvider FileSystem.+?runtime\.env' -Description 'WSL UNC 入口自动复用 Windows 运行目录'
Assert-Match -Text $makefileText -Pattern '\.DEFAULT_GOAL\s*:=\s*help' -Description 'Make 默认目标为帮助'
Assert-Match -Text $makefileText -Pattern 'help-full:.*?##' -Description 'Make 提供完整原始命令映射'
Assert-Match -Text $makefileText -Pattern 'TARGET\s*\?=' -Description 'Make 帮助支持按目标展开参数'
Assert-Match -Text $makefileText -Pattern 'classify-random:.*?##' -Description 'Make 提供随机增量分类入口'
Assert-Match -Text $makefileText -Pattern 'heic:.*?##' -Description 'Make 提供 HEIC 增量重扫入口'
Assert-Match -Text $makefileText -Pattern 'review:.*?##' -Description 'Make 提供图形化人工复核入口'
Assert-Match -Text $makefileText -Pattern 'review-stop:.*?##' -Description 'Make 提供本地复核服务关闭入口'
Assert-Match -Text $makefileText -Pattern '(?m)^backup:' -Description 'Make 提供本地备份入口'
Assert-Match -Text $makefileText -Pattern '(?m)^backup-verify:' -Description 'Make 提供备份校验入口'
Assert-Match -Text $makefileText -Pattern 'console:.*?##' -Description 'Make 提供统一图库控制台入口'
Assert-True -Condition ($makefileText -notmatch '(?m)^\s*docker\b') -Description 'Make 常用入口不会调用 Docker'
Assert-Match -Text $scriptText -Pattern 'function Wait-LocalOllamaReady' -Description 'WSL 冷启动会等待本地 Ollama'
Assert-Match -Text $scriptText -Pattern 'wsl\.exe -d \$WslDistribution -- true' -Description 'WSL 冷启动先以普通用户唤醒发行版'
Assert-Match -Text $scriptText -Pattern 'systemctl start ollama' -Description 'WSL 冷启动会自动启动 Ollama 服务'
Assert-Match -Text $scriptText -Pattern '(?s)if \(\$serviceState -ne ''active''\).+?-u root -- systemctl start ollama' -Description '仅在服务未启动时使用 WSL root'
Assert-Match -Text $scriptText -Pattern "enum = @\('camera', 'screenshot', 'scan', 'standalone', 'mixed', 'unknown'\)" -Description '获取方式使用固定枚举'
Assert-Match -Text $scriptText -Pattern "enum = @\('photograph', 'illustration', 'painting', 'manga', '3d_render', 'text_graphic', 'document', 'mixed', 'unknown'\)" -Description '视觉媒介使用固定枚举'
Assert-Match -Text $taxonomyText -Pattern '"purposeTags"\s*:\s*\["meme", "social_post".+?"unknown"\]' -Description '用途标签使用共享固定枚举'
Assert-Match -Text $taxonomyText -Pattern '"sceneTags"\s*:\s*\["indoor", "outdoor".+?"unknown"\]' -Description '场景标签使用共享固定枚举'
Assert-Match -Text $taxonomyText -Pattern '"documentTags"\s*:\s*\["identity_card", "passport".+?"none"\]' -Description '文档标签使用共享固定枚举'
Assert-Match -Text $taxonomyText -Pattern '"uiTags"\s*:\s*\["chat_ui", "social_media".+?"none"\]' -Description '界面标签使用共享固定枚举'
Assert-Match -Text $taxonomyText -Pattern '"privacySignals"\s*:\s*\["face", "address".+?"none"\]' -Description '隐私线索使用共享固定枚举'
Assert-Match -Text $taxonomyText -Pattern '"qualityTags"\s*:\s*\["blurred", "dark".+?"other"\]' -Description '质量标签使用共享固定枚举'
Assert-Match -Text $taxonomyText -Pattern '"artworkTags"\s*:\s*\["anime", "manga".+?"none"\]' -Description '绘画标签使用共享固定枚举'
Assert-Match -Text $scriptText -Pattern 'TaxonomyFile.+?config/taxonomy\.json' -Description '模型分类和人工复核共享标签定义'
Assert-Match -Text $scriptText -Pattern '(?s)function Save-WslClassificationProgress.+?schemaVersion\s*=\s*3' -Description '分类检查点使用 v3 标签契约'
Assert-Match -Text $scriptText -Pattern 'Resolve-RoutingContentType' -Description '最终内容类型由多维标签派生'
Assert-Match -Text $scriptText -Pattern "FallbackTags @\('ordinary', 'unknown'\)" -Description '具体用途会覆盖 ordinary 和 unknown'
Assert-Match -Text $scriptText -Pattern 'ConvertTo-ModelConfidence' -Description '兼容小数和百分数置信度表示'
Assert-Match -Text $scriptText -Pattern 'New-CatalogPreview -Maximum 200' -Description '分类后自动刷新最近分类预览'
Assert-True -Condition ($scriptText -notmatch '目录库中还没有已分类图片') -Description '零条分类时预览会刷新为空页而不保留过期结果'
Assert-Match -Text $scriptText -Pattern 'currentCatalogStatus' -Description '分类后显示实时队列状态'
Assert-Match -Text $scriptText -Pattern '\$Random -and \$Full' -Description '随机抽取与全量模式互斥'
Assert-Match -Text $scriptText -Pattern '\[int\]\$PipelineDepth = 2' -Description '本地分类默认使用深度 2 的有界流水线'
Assert-Match -Text $scriptText -Pattern 'Start-LocalOllamaChatRequest' -Description '下一张图片可以异步进入 Ollama 队列'
Assert-Match -Text $scriptText -Pattern 'Complete-AndCheckpointVisionWorkItem' -Description '流水线结果逐张完成并检查点写回'
Assert-Match -Text $scriptText -Pattern '\[AllowEmptyCollection\(\)\]\[System\.Collections\.Generic\.List\[object\]\]\$Entries' -Description '首条流水线结果允许从空检查点列表开始'
Assert-Match -Text $scriptText -Pattern 'TreatControlCAsInput = \$true' -Description '分类把首次 Ctrl+C 转为可控输入'
Assert-Match -Text $scriptText -Pattern 'Get-ClassificationInterruptCount' -Description '分类轮询并区分首次和再次 Ctrl+C'
Assert-Match -Text $scriptText -Pattern '当前主机没有交互式控制台' -Description '无控制台环境降级为直接中止'
Assert-Match -Text $scriptText -Pattern 'Write-JsonAtomic.+WslClassificationManifestFile|Write-JsonAtomic -Path \$script:WslClassificationManifestFile' -Description '分类进度清单使用原子替换'
Assert-Match -Text $scriptText -Pattern "enum = @\('normal', 'personal_private', 'identity_document', 'financial', 'conversation', 'adult', 'unknown'\)" -Description '敏感性质使用固定枚举'
Assert-Match -Text $scriptText -Pattern 'faceAnalysisCandidate' -Description 'WSL 清单提供真人后续处理候选'
Assert-Match -Text $scriptText -Pattern 'wsl-classification-latest\.json' -Description 'WSL 分类结果只写本地审计清单'
Assert-Match -Text $scriptText -Pattern 'ReadAllBytes' -Description '视觉分类只读读取图片'
Assert-Match -Text $scriptText -Pattern "'\.heic'.*'\.heif'" -Description '视觉预处理支持手机 HEIC/HEIF'
Assert-Match -Text $scriptText -Pattern "(?s)ffmpeg.+?-map_metadata -1.+?-vframes 1" -Description 'WSL FFmpeg 只取单帧且移除输出元信息'
Assert-Match -Text $scriptText -Pattern '(?s)heif-convert.+?--quiet.+?--quality 95' -Description 'HEIC 优先使用 libheif 提取主图'
Assert-Match -Text $scriptText -Pattern '(?s)heif-convert.+?heif-thumbnailer.+?ffmpeg' -Description 'HEIC 主图异常会继续使用本地缩略图和 FFmpeg 回退'
Assert-Match -Text $scriptText -Pattern 'heif-decoded\.jpg' -Description 'HEIC 解码使用受控临时主图'
Assert-Match -Text $scriptText -Pattern 'format=yuv420p' -Description '视觉 JPEG 统一为标准色彩格式'
Assert-Match -Text $scriptText -Pattern 'FileExtension' -Description '分类支持按扩展名筛选重跑'
Assert-Match -Text $scriptText -Pattern '(?s)SHA256\]::HashData\(\$bytes\).+?ConvertTo-VisionPayload' -Description '目录哈希基于原文件而非转换结果'
Assert-Match -Text $scriptText -Pattern 'Remove-Item -LiteralPath \$temporaryPath' -Description '视觉预处理会清理受控临时文件'
Assert-Match -Text $scriptText -Pattern 'Resolve-WindowsFfmpeg' -Description 'Apple HEIC 可回退到本地 Windows FFmpeg'
Assert-Match -Text $scriptText -Pattern '\$candidates\s*=\s*@\(if \(\$item\.PSIsContainer\)' -Description '单文件视觉输入保持集合语义'
Assert-Match -Text $scriptText -Pattern "'catalog-scan'.*'catalog-status'.*'catalog-export'" -Description '提供目录扫描、状态和清单导出命令'
Assert-Match -Text $scriptText -Pattern "'catalog-preview'" -Description '提供本地分类预览命令'
Assert-Match -Text $scriptText -Pattern "'backup'.*'backup-verify'" -Description '提供本地备份与校验命令'
Assert-Match -Text $scriptText -Pattern 'Compress-Archive' -Description '备份使用本地 ZIP 归档'
Assert-Match -Text $scriptText -Pattern 'catalog_backup\.py' -Description '备份通过 SQLite 在线备份 API 生成一致快照'
Assert-Match -Text $catalogBackupText -Pattern 'source\.backup\(destination\)' -Description '备份脚本使用 sqlite3 backup API'
Assert-Match -Text $scriptText -Pattern "'metadata-scan'" -Description '提供本地拍摄元信息提取命令'
Assert-Match -Text $metadataScannerText -Pattern 'asset_metadata' -Description '元信息扫描器写入独立 SQLite 表'
Assert-Match -Text $metadataScannerText -Pattern 'heif_decode' -Description 'HEIC 元信息使用共享容错解码回退'
Assert-True -Condition ($metadataScannerText -notmatch 'GPSInfo|0x8825|34853') -Description '元信息提取不读取 GPS 标签'
Assert-Match -Text $makefileText -Pattern '(?m)^metadata:' -Description 'Make 提供元信息提取入口'
Assert-Match -Text $scriptText -Pattern "'hash-scan'.*'duplicate-report'" -Description '提供感知哈希与相似分组命令'
Assert-Match -Text $perceptualHashText -Pattern 'difference_hash' -Description '感知哈希使用 dHash-64'
Assert-Match -Text $perceptualHashText -Pattern 'def group_hashes' -Description '相似分组使用本地并查集实现'
Assert-Match -Text $perceptualHashText -Pattern 'BAND_COUNT = 8' -Description '相似分组使用 8×8 位分带保证距离 ≤ 7 完整比较'
Assert-Match -Text $makefileText -Pattern '(?m)^hash:' -Description 'Make 提供感知哈希入口'
Assert-Match -Text $makefileText -Pattern '(?m)^duplicates:' -Description 'Make 提供相似候选报告入口'
Assert-Match -Text $scriptText -Pattern "'archive-execute'.*'archive-restore'" -Description '提供归档执行与撤销命令'
Assert-Match -Text $archiverText -Pattern 'def _move_verified' -Description '归档移动前逐文件校验 SHA-256'
Assert-Match -Text $archiverText -Pattern 'def restore_items' -Description '归档支持逐项与整批撤销'
Assert-Match -Text $archiverText -Pattern 'is_relative_to\(source_root\)' -Description '归档目录不能位于图片源内部'
Assert-Match -Text $archiverText -Pattern 'INSERT INTO ignored_contents' -Description '归档成功后登记全局忽略清单'
Assert-Match -Text $archiverText -Pattern 'DELETE FROM ignored_contents' -Description '撤销归档后解除忽略'
Assert-Match -Text $archiverText -Pattern '"ignoredCount"' -Description '归档接口返回忽略清单计数'
Assert-Match -Text $archiverText -Pattern 'ARCHIVE_CATEGORIES' -Description '归档支持绘画/人体参考/截图/meme/文档/其他分类'
Assert-Match -Text $archiverText -Pattern 'default_archive_root' -Description '归档分类各自派生默认目录'
Assert-Match -Text $reviewServerText -Pattern 'category' -Description '归档接口接收分类参数'
Assert-Match -Text $reviewUiText -Pattern 'archive-dialog-category' -Description '归档对话框可选择归档类型'
Assert-Match -Text $reviewUiText -Pattern 'archive-categories' -Description '归档页以分类相册为主视图'
Assert-Match -Text $reviewUiText -Pattern 'loadArchiveItems' -Description '归档页支持按标签与敏感性搜索归档内容'
Assert-Match -Text $reviewUiText -Pattern 'archive-album-card' -Description '归档内容以相册卡片展示并可打开详情'
Assert-Match -Text $archiverText -Pattern 'categoryCounts' -Description '归档接口返回各分类的已归档数量'
Assert-Match -Text $reviewUiText -Pattern '截图候选' -Description '图库提供截图候选预置视图'
Assert-Match -Text $reviewUiText -Pattern 'meme 候选' -Description '图库提供 meme 候选预置视图'
Assert-Match -Text $fusionText -Pattern 'POLICY_VERSION\s*=\s*"' -Description '敏感性融合策略带版本号'
Assert-Match -Text $fusionText -Pattern 'def project' -Description '融合投影只提升敏感性并标记冲突'
Assert-Match -Text $fusionText -Pattern 'def conflict_sql' -Description '图库冲突筛选与投影共用规则'
Assert-Match -Text $fusionText -Pattern 'screenshot' -Description '截图使用独立敏感性域'
Assert-Match -Text $heifDecodeText -Pattern 'def patch_auxl_references' -Description 'HEIC 解码容错会临时忽略损坏的 auxl 辅助图引用'
Assert-Match -Text $heifDecodeText -Pattern 'def decode_heif' -Description '提供共享的 HEIC/HEIF 解码回退链'
Assert-Match -Text $scriptText -Pattern 'WslHeifDecodeScript' -Description '视觉预处理优先使用共享 HEIC 解码回退'
Assert-Match -Text $metadataScannerText -Pattern 'heif_decode' -Description '元信息提取使用共享 HEIC 解码回退'
Assert-Match -Text $textScannerText -Pattern 'heif_decode' -Description 'OCR 提取使用共享 HEIC 解码回退'
Assert-Match -Text $readmeText -Pattern 'auxl' -Description 'README 说明 HEIC 辅助图引用容错'
Assert-Match -Text $reviewServerText -Pattern 'build_projection' -Description '图库与详情返回融合投影'
Assert-Match -Text $reviewServerText -Pattern 'sensitivity_fusion\.conflict_sql' -Description '图库支持仅敏感冲突筛选'
Assert-Match -Text $reviewUiText -Pattern 'gallery-conflict' -Description '图库提供仅敏感冲突筛选'
Assert-Match -Text $reviewUiText -Pattern '敏感性融合投影' -Description '详情页显示融合投影与冲突'
Assert-Match -Text $makefileText -Pattern '(?m)^sensitivity-report:' -Description 'Make 提供敏感性融合报告入口'
Assert-Match -Text $readmeText -Pattern '敏感性融合' -Description 'README 说明融合策略与截图域'
Assert-Match -Text $reviewServerText -Pattern '/api/archive/batches' -Description '控制台提供归档批次接口'
Assert-Match -Text $reviewServerText -Pattern 'archive-execute' -Description '归档通过白名单任务执行'
Assert-Match -Text $reviewUiText -Pattern 'gallery-output-selected' -Description '图库批量选择可进入复制输出'
Assert-Match -Text $reviewUiText -Pattern '本地令牌已失效' -Description '令牌过期时给出明确的重开提示'
Assert-Match -Text $reviewUiText -Pattern 'renderArchiveDetail' -Description '归档页显示批次明细与状态'
Assert-Match -Text $reviewUiText -Pattern 'archive-restore-selected' -Description '归档页支持单张撤销'
Assert-Match -Text $makefileText -Pattern '(?m)^archive-execute:' -Description 'Make 提供归档执行入口'
Assert-Match -Text $makefileText -Pattern '(?m)^archive-restore:' -Description 'Make 提供归档撤销入口'
Assert-Match -Text $readmeText -Pattern '分类归档' -Description 'README 说明分类归档流程'
Assert-Match -Text $readmeText -Pattern '相似与重复候选' -Description 'README 说明相似候选流程（只分组不删除）'
Assert-Match -Text $reviewUiText -Pattern '拍摄元信息' -Description '详情页显示拍摄元信息卡片'
Assert-Match -Text $readmeText -Pattern '拍摄元信息' -Description 'README 说明拍摄元信息流程'
Assert-Match -Text $readmeText -Pattern '本地备份与恢复' -Description 'README 说明备份与恢复'
Assert-Match -Text $scriptText -Pattern "'review-ui'.*'review-stop'" -Description '提供人工复核服务命令'
Assert-Match -Text $scriptText -Pattern "'album-add'.*'album-list'.*'album-remove'" -Description '提供命名相册视图管理命令'
Assert-Match -Text $scriptText -Pattern "'library-add'.*'library-list'.*'library-remove'" -Description '提供独立命名图片库管理命令'
Assert-Match -Text $scriptText -Pattern 'AlbumRegistryFile.+albums\.json' -Description '命名相册注册表只保存在本地运行目录'
Assert-Match -Text $scriptText -Pattern 'albumRegistryPath\s*=\s*\$linuxAlbumRegistryPath' -Description '控制台接收可动态读取的相册注册表路径'
Assert-Match -Text $scriptText -Pattern 'LibraryRegistryFile.+libraries\.json' -Description '命名图片库注册表只保存在本地运行目录'
Assert-Match -Text $scriptText -Pattern 'Get-SelectedLibraryContext' -Description '目录扫描和分类可选择命名图片库'
Assert-Match -Text $scriptText -Pattern 'Get-SelectedAlbumRelativePath' -Description '分类可按已注册相册名称选择范围'
Assert-Match -Text $scriptText -Pattern 'InputPath 与 AlbumName 不能同时使用' -Description '相册名与相对路径范围互斥'
Assert-Match -Text $scriptText -Pattern 'preview/libraries|PreviewRoot.+libraries' -Description '命名图片库使用隔离预览目录'
Assert-Match -Text $scriptText -Pattern '相册目录越过图片源边界' -Description '命名相册目录不能越过图片源'
Assert-Match -Text $scriptText -Pattern '相册路径不是安全的普通目录' -Description '命名相册拒绝重解析点'
Assert-Match -Text $scriptText -Pattern 'Import-CatalogClassification' -Description '视觉结果写回 WSL 目录库'
Assert-Match -Text $scriptText -Pattern "default-src 'none'" -Description '本地预览默认禁止网络资源'
Assert-Match -Text $scriptText -Pattern "thumbnail = 'thumbs/'" -Description '本地预览只引用相对缩略图路径'
Assert-Match -Text $scriptText -Pattern '预览前 SHA-256 核对失败' -Description '生成预览前核对原文件哈希'
Assert-Match -Text $scriptText -Pattern '<select id="sort"' -Description '本地预览提供排序方式选择'
Assert-Match -Text $scriptText -Pattern '<select id="album"' -Description '本地预览提供命名相册切换'
Assert-Match -Text $scriptText -Pattern "album\.addEventListener\('change', render\)" -Description '切换命名相册会立即刷新预览'
Assert-Match -Text $scriptText -Pattern "sort\.addEventListener\('change', render\)" -Description '切换排序方式会立即重排预览'
Assert-Match -Text $scriptText -Pattern '\.sort\(compareItems\)' -Description '排序可以和筛选结果叠加'
Assert-Match -Text $scriptText -Pattern '(?s)privacySignals.+?qualityTags.+?artworkTags' -Description '本地预览包含扩展标签数据'
Assert-Match -Text $scriptText -Pattern "searchable\.includes\(query\)" -Description '本地预览可搜索路径摘要和标签'
Assert-Match -Text $scriptText -Pattern '(?s)if \(\$Open\).+?Start-Process' -Description '只有显式 Open 才启动浏览器'
Assert-Match -Text $scriptText -Pattern '\$portableWindowsPath = \$WindowsPath\.Replace' -Description 'Windows 路径在传给 wslpath 前统一分隔符'
Assert-Match -Text $scriptText -Pattern 'wsl\.localhost' -Description 'WSL UNC 工作副本可直接转换为 Linux 路径'
Assert-Match -Text $scriptText -Pattern 'IMAGE_LIBRARY_RUNTIME_ROOT' -Description 'WSL 工作副本可复用外置运行目录'
Assert-Match -Text $scriptText -Pattern 'printenv HOME' -Description 'WSL 目录库默认路径由 Linux HOME 展开'
Assert-Match -Text $catalogText -Pattern 'PRAGMA journal_mode = WAL' -Description 'SQLite 目录库使用 WAL'
Assert-Match -Text $catalogText -Pattern 'PRAGMA synchronous = FULL' -Description 'SQLite 目录库使用完整同步'
Assert-Match -Text $catalogText -Pattern 'PRAGMA quick_check' -Description '目录状态会检查 SQLite 完整性'
Assert-Match -Text $catalogText -Pattern 'hashlib\.sha256' -Description 'WSL 目录库存储 SHA-256'
Assert-Match -Text $catalogText -Pattern 'followlinks=False' -Description 'WSL 扫描不跟随符号链接'
Assert-Match -Text $catalogText -Pattern 'classification_status = ''pending''' -Description '内容变化会重新进入分类队列'
Assert-Match -Text $catalogText -Pattern 'blocked_artwork_purposes' -Description 'meme、社交帖和 UI 不进入纯绘画导出候选'
Assert-Match -Text $catalogText -Pattern 'migrate_schema_v1_to_v2' -Description 'SQLite 支持多维标签模式迁移'
Assert-Match -Text $catalogText -Pattern 'migrate_schema_v3_to_v4' -Description 'SQLite 支持扩展标签模式迁移'
Assert-Match -Text $catalogText -Pattern 'migrate_schema_v4_to_v5' -Description 'SQLite 支持人工复核模式迁移'
Assert-Match -Text $catalogText -Pattern 'CLASSIFICATION_SCHEMA_VERSION\s*=\s*3' -Description '旧分类规范会按版本自动失效'
$catalogVersion = [regex]::Match($catalogText, '(?m)^SCHEMA_VERSION\s*=\s*(\d+)\s*$')
Assert-True -Condition ($catalogVersion.Success -and [int]$catalogVersion.Groups[1].Value -ge 19) -Description '当前目录模式包含 v19 引入的独立个人记忆备注'
Assert-Match -Text $catalogText -Pattern 'migrate_schema_v17_to_v18' -Description 'SQLite 支持整理状态模式迁移'
Assert-Match -Text $catalogText -Pattern 'migrate_schema_v18_to_v19' -Description 'SQLite 支持个人记忆备注模式迁移'
Assert-Match -Text $catalogText -Pattern 'CREATE TABLE IF NOT EXISTS memory_notes' -Description 'SQLite 保存按内容 SHA 的独立记忆备注'
Assert-Match -Text $reviewServerText -Pattern '/api/memory-notes' -Description '控制台提供本地记忆备注接口'
Assert-Match -Text $reviewServerText -Pattern 'def list_dates' -Description '服务端提供按日期浏览的年度月度计数'
Assert-Match -Text $reviewServerText -Pattern '/api/dates' -Description '控制台提供日期浏览接口'
Assert-Match -Text $reviewServerText -Pattern 'def list_similar' -Description '服务端读取既有感知哈希的相似候选'
Assert-Match -Text $reviewServerText -Pattern '/api/similar' -Description '控制台提供只读相似候选接口'
Assert-Match -Text $reviewUiText -Pattern 'gallery-date' -Description '图库提供紧凑日期浏览入口'
Assert-Match -Text $reviewUiText -Pattern 'detail-memory-note' -Description '详情页提供独立记忆备注编辑'
Assert-Match -Text $reviewUiText -Pattern 'detail-similar' -Description '详情页提供相似图片比较入口'
Assert-Match -Text $reviewUiText -Pattern 'gallery-has-note' -Description '图库提供有备注筛选'
Assert-Match -Text $reviewServerText -Pattern 'scoreNote' -Description '相似候选明确说明距离仅用于排序'
Assert-Match -Text $catalogText -Pattern 'CREATE TABLE IF NOT EXISTS organization_state' -Description 'SQLite 保存按 SHA 的人工主类与整理状态'
Assert-Match -Text $catalogText -Pattern 'CREATE TABLE IF NOT EXISTS organization_history' -Description 'SQLite 追加保存整理操作历史'
Assert-Match -Text $catalogText -Pattern 'MAIN_CATEGORIES = \("photo", "artwork", "screenshot", "document", "figure", "other"\)' -Description '统一六类主分类顺序稳定'
Assert-Match -Text $catalogText -Pattern 'def propose_main_category' -Description '无人工主类时使用确定性建议映射'
Assert-Match -Text $catalogText -Pattern 'def query_organization' -Description '目录库提供统一整理投影查询'
Assert-Match -Text $catalogText -Pattern 'def organization_counts' -Description '目录库提供六类与三状态计数'
Assert-Match -Text $catalogText -Pattern 'CREATE TABLE IF NOT EXISTS asset_metadata' -Description 'SQLite 保存按 SHA 的拍摄元信息'
Assert-Match -Text $catalogText -Pattern 'CREATE TABLE IF NOT EXISTS perceptual_hashes' -Description 'SQLite 保存按 SHA 的感知哈希候选'
Assert-Match -Text $catalogText -Pattern 'migrate_schema_v12_to_v13' -Description 'SQLite 支持感知哈希模式迁移'
Assert-Match -Text $catalogText -Pattern 'CREATE TABLE IF NOT EXISTS archive_batches' -Description 'SQLite 保存归档批次台账'
Assert-Match -Text $catalogText -Pattern 'CREATE TABLE IF NOT EXISTS archive_items' -Description 'SQLite 保存归档项目状态与撤销记录'
Assert-Match -Text $catalogText -Pattern 'migrate_schema_v13_to_v14' -Description 'SQLite 支持归档模式迁移'
Assert-Match -Text $catalogText -Pattern 'CREATE TABLE IF NOT EXISTS ignored_contents' -Description 'SQLite 保存已归档内容的全局忽略清单'
Assert-Match -Text $catalogText -Pattern 'migrate_schema_v14_to_v15' -Description 'SQLite 支持忽略清单模式迁移'
Assert-Match -Text $catalogText -Pattern 'migrate_schema_v15_to_v16' -Description 'SQLite 支持归档分类模式迁移'
Assert-Match -Text $catalogText -Pattern 'CREATE TABLE IF NOT EXISTS manual_privacy_state' -Description 'SQLite 保存人工私密标记当前状态'
Assert-Match -Text $catalogText -Pattern 'migrate_schema_v16_to_v17' -Description 'SQLite 支持人工隐私标记模式迁移'
Assert-Match -Text $catalogText -Pattern 'ignored_hashes' -Description '扫描时跳过已归档 SHA 的重现内容'
Assert-Match -Text $catalogText -Pattern '"ignoredCount"' -Description '扫描结果报告忽略归档重现数量'
Assert-Match -Text $catalogText -Pattern 'artwork_presence' -Description '目录库保存绘画主体、嵌入、缺席或未知状态'
Assert-Match -Text $catalogText -Pattern 'CREATE TABLE IF NOT EXISTS manual_artwork_state' -Description 'SQLite 保存按 SHA 的人工 artwork 当前判断'
Assert-Match -Text $catalogText -Pattern 'CREATE TABLE IF NOT EXISTS manual_artwork_history' -Description 'SQLite 追加保存人工 artwork 判断历史'
Assert-Match -Text $catalogText -Pattern 'CREATE TABLE IF NOT EXISTS model_profiles' -Description 'SQLite 保存每个证据角色的当前精确模型配置'
Assert-Match -Text $catalogText -Pattern 'CREATE TABLE IF NOT EXISTS analysis_run_history' -Description 'SQLite 追加保存每次模型运行记录'
Assert-Match -Text $catalogText -Pattern 'CREATE TABLE IF NOT EXISTS review_state' -Description 'SQLite 保存当前人工复核状态'
Assert-Match -Text $catalogText -Pattern 'CREATE TABLE IF NOT EXISTS review_history' -Description 'SQLite 保存不可变人工操作历史'
Assert-Match -Text $catalogText -Pattern 'CREATE TABLE IF NOT EXISTS specialized_analysis' -Description 'SQLite 保存版本化专项模型结果'
Assert-Match -Text $catalogText -Pattern '(?s)analysis_kind.+result_schema_version.+result_json.+artifact_versions_json' -Description 'SQLite 专项结果支持任意模型的结构化证据'
Assert-Match -Text $catalogText -Pattern 'general_vision_classifier' -Description '通用视觉分类也保存为版本化模型证据'
Assert-Match -Text $scriptText -Pattern 'modelDigest' -Description '通用视觉证据优先使用 Ollama 模型摘要作为版本'
Assert-Match -Text $catalogText -Pattern 'human-standards' -Description '虚拟清单导出人工标准'
Assert-Match -Text $catalogText -Pattern 'schema-v\{current_version\}-backup' -Description 'SQLite 模式迁移前创建本地备份'
Assert-Match -Text $catalogText -Pattern 'classification_schema_version' -Description '目录记录分类模式版本'
Assert-Match -Text $catalogText -Pattern 'preprocessing_version' -Description '目录记录图像预处理版本'
Assert-Match -Text $catalogText -Pattern 'HEIF_PREPROCESSING_VERSION' -Description 'HEIC 解码升级只失效旧 HEIC/HEIF 结果'
Assert-Match -Text $catalogText -Pattern 'retry-errors' -Description '目录队列支持只重试错误记录'
Assert-Match -Text $catalogText -Pattern 'SystemRandom\(\)\.shuffle' -Description '目录队列在按哈希去重后随机抽样'
Assert-Match -Text $catalogText -Pattern 'reuse_classifications_by_hash' -Description '移动和重复内容按 SHA-256 复用分类'
Assert-Match -Text $catalogText -Pattern 'COUNT\(DISTINCT sha256\)' -Description '待分类队列按唯一内容计数'
Assert-Match -Text $catalogText -Pattern "WHERE source_id = \? AND state = 'active' AND sha256 = \?" -Description '单次分类回填全部相同内容路径'
Assert-Match -Text $catalogText -Pattern 'arguments\.last_only' -Description 'SQLite 目录库支持单条分类检查点导入'
Assert-Match -Text $catalogText -Pattern 'catalog database must stay on the WSL Linux filesystem' -Description 'SQLite 数据库拒绝存放在 Windows 挂载盘'
Assert-Match -Text $ignoreText -Pattern '(?m)^\.runtime/$' -Description '本地数据库和密钥不进入 Git'
Assert-Match -Text $readmeText -Pattern '全是绘画' -Description 'README 包含绘画测试集流程'
Assert-Match -Text $readmeText -Pattern 'WSL 本地视觉分类' -Description 'README 说明 WSL 本地模型流程'
Assert-Match -Text $readmeText -Pattern 'WSL SQLite 目录库' -Description 'README 说明增量目录库流程'
Assert-Match -Text $readmeText -Pattern 'catalog-preview' -Description 'README 说明本地分类画廊'
Assert-Match -Text $readmeText -Pattern 'album-add -AlbumName' -Description 'README 说明命名相册视图'
Assert-Match -Text $readmeText -Pattern 'wsl-classify -AlbumName' -Description 'README 说明按相册名称分类'
Assert-Match -Text $readmeText -Pattern 'library-add -Library' -Description 'README 说明独立命名图片库'
Assert-Match -Text $readmeText -Pattern 'wsl-classify -Random -Limit' -Description 'README 说明随机增量分类'
Assert-Match -Text $readmeText -Pattern '分类可靠性' -Description 'README 区分模型置信度与实测可靠性'
Assert-Match -Text $readmeText -Pattern 'privacySignals' -Description 'README 说明扩展分类标签'
Assert-Match -Text $readmeText -Pattern '自动变为 `pending`' -Description 'README 说明旧标签结果的一次性重扫'
Assert-Match -Text $readmeText -Pattern 'make review' -Description 'README 说明图形化人工复核入口'
Assert-Match -Text $reviewServerText -Pattern '受限 WSL 本机桥接' -Description 'WSL 后端只允许 loopback 或受限本机桥接'
Assert-Match -Text $reviewProxyText -Pattern 'LoopbackProxy\(\("127\.0\.0\.1"' -Description 'Windows 人工复核入口只监听 loopback'
Assert-Match -Text $reviewProxyText -Pattern 'target_ip\.is_private or target_ip\.is_loopback' -Description 'Windows 桥接只连接 WSL 私有地址'
Assert-Match -Text $reviewServerText -Pattern 'X-Review-Token' -Description '人工复核写入要求随机本地令牌'
Assert-Match -Text $reviewServerText -Pattern 'INSERT INTO review_history' -Description '人工决定追加审计历史'
Assert-Match -Text $reviewServerText -Pattern 'sha256.+status.+standard_json' -Description '人工决定按内容哈希保存标准'
Assert-Match -Text $reviewUiText -Pattern "decide\('approved'\)" -Description '图形界面支持通过模型标签'
Assert-Match -Text $reviewUiText -Pattern "decide\('corrected'" -Description '图形界面支持录入人工标准'
Assert-Match -Text $reviewUiText -Pattern "method: 'DELETE'" -Description '图形界面支持撤销人工决定'
Assert-Match -Text $reviewStyleText -Pattern '\[hidden\]\s*\{\s*display:\s*none\s*!important' -Description '缩略图错误遮罩遵守 hidden 状态'
Assert-Match -Text $reviewServerText -Pattern '/api/gallery' -Description '控制台动态预览数据库内容'
Assert-Match -Text $reviewServerText -Pattern '/api/artwork-decisions' -Description '控制台提供原子批量 artwork 人工判断接口'
Assert-Match -Text $reviewServerText -Pattern 'CASE WHEN ma\.decision IS NOT NULL' -Description '图库类型筛选遵循人工 artwork 路由'
Assert-Match -Text $reviewServerText -Pattern 'save_privacy_decisions' -Description '服务端保存人工私密标记'
Assert-Match -Text $reviewServerText -Pattern 'archive_items i JOIN archive_batches b' -Description '原图与缩略图解析回退到归档路径'
Assert-Match -Text $reviewServerText -Pattern '/api/privacy-decisions' -Description '控制台提供人工私密标记接口'
Assert-Match -Text $fusionText -Pattern 'manual_private' -Description '融合投影尊重人工私密标记'
Assert-Match -Text $reviewUiText -Pattern 'gallery-set-private' -Description '图库可批量标记私密·本人拍摄'
Assert-Match -Text $reviewUiText -Pattern 'detail-privacy-check' -Description '详情页可手动标记私密·本人拍摄'
Assert-Match -Text $reviewUiText -Pattern '真人参考·NSFW 候选' -Description '提供真人参考候选预置视图'
Assert-Match -Text $reviewUiText -Pattern '私密·本人拍摄' -Description '提供私密标记预置视图与标签'
Assert-Match -Text $reviewServerText -Pattern 'def undo_last' -Description '服务端按历史游标撤销最近一次人工操作'
Assert-Match -Text $reviewServerText -Pattern '/api/undo' -Description '控制台提供撤销接口且过期游标不生效'
Assert-Match -Text $reviewServerText -Pattern 'def save_organization_decisions' -Description '服务端原子保存整理决定并写入历史'
Assert-Match -Text $reviewServerText -Pattern '/api/organization/decisions' -Description '控制台提供整理决定接口'
Assert-Match -Text $reviewServerText -Pattern 'def list_organization' -Description '服务端提供统一整理投影查询'
Assert-Match -Text $reviewServerText -Pattern '/api/organization/counts' -Description '控制台提供整理状态与六类计数接口'
Assert-Match -Text $reviewServerText -Pattern '_undo_organization_one' -Description '整理决定可一步撤销'
Assert-Match -Text $reviewServerText -Pattern 'BEGIN IMMEDIATE' -Description '整理批量先加写锁再读旧状态保证原子'
Assert-Match -Text $reviewServerText -Pattern '尚无有效分类建议' -Description '完成操作不会伪装成模型分析成功'
Assert-Match -Text $reviewServerText -Pattern 'def queue_overview' -Description '服务端按模型汇总队列状态'
Assert-Match -Text $reviewServerText -Pattern '/api/queues' -Description '控制台提供队列概况接口'
Assert-Match -Text $reviewUiText -Pattern 'queue-cards' -Description '任务页显示按模型的队列卡片'
Assert-Match -Text $reviewUiText -Pattern 'queueKindTasks' -Description '队列卡片映射到对应模型任务'
Assert-Match -Text $reviewUiText -Pattern 'fillTask' -Description '队列卡片只预填任务而不自动运行'
Assert-Match -Text $reviewServerText -Pattern 'sha_only' -Description '图库支持只返回当前筛选的 SHA 列表'
Assert-Match -Text $reviewServerText -Pattern 'TASK_NOTES' -Description '任务白名单带用途说明'
Assert-Match -Text $reviewServerText -Pattern '"note": cls\.TASK_NOTES\.get' -Description '任务接口返回用途说明'
Assert-Match -Text $reviewUiText -Pattern 'task-note' -Description '任务页显示所选任务用途'
Assert-Match -Text $reviewIndexText -Pattern 'task-note' -Description '任务页提供用途说明元素'
Assert-Match -Text $readmeText -Pattern '任务下拉框选中后会在表单下方显示用途说明' -Description 'README 提供任务速查说明'
Assert-Match -Text $reviewUiText -Pattern 'Array\.from\(select\.options\)' -Description '下拉框选项使用 Array.from 兼容不可迭代的 options 集合'
Assert-True -Condition ($reviewUiText -notmatch '\.\.\.select\.options') -Description '界面不展开不可迭代的 options 集合'
Assert-Match -Text $reviewUiText -Pattern 'gallery-active-filters' -Description '图库显示可关闭的生效筛选标签'
Assert-Match -Text $reviewUiText -Pattern 'gallery-more-toggle' -Description '图库工具栏高级筛选默认收起'
Assert-Match -Text $reviewUiText -Pattern 'gallery-view-save' -Description '图库可保存自定义筛选视图'
Assert-Match -Text $reviewUiText -Pattern 'gallery-select-all-filter' -Description '图库可跨页选择当前筛选全部'
Assert-Match -Text $reviewUiText -Pattern 'review-auto-advance' -Description '复核支持决定后自动前进'
Assert-Match -Text $reviewUiText -Pattern 'shortcut-help' -Description '控制台提供键盘快捷键浮层'
Assert-Match -Text $reviewUiText -Pattern 'undoLastAction' -Description '界面可撤销最近一次人工操作'
Assert-Match -Text $reviewUiText -Pattern 'preloadReviewNeighbor' -Description '复核预加载相邻内容缩略图'
Assert-Match -Text $reviewStyleText -Pattern '\.shortcut-help' -Description '快捷键浮层使用本地样式'
Assert-Match -Text $reviewStyleText -Pattern '\.progress-fill' -Description '复核进度条使用本地样式'
Assert-Match -Text $reviewStyleText -Pattern '\.gallery-media img \{ position: absolute' -Description '图库缩略图绝对定位避免长宽比溢出遮挡文字'
Assert-Match -Text $reviewStyleText -Pattern '\.gallery-media \{[^}]*overflow: hidden' -Description '图库缩略图容器裁剪溢出内容'
Assert-Match -Text $reviewStyleText -Pattern '\.image-stage img \{ position: absolute' -Description '复核大图绝对定位避免长宽比溢出'
Assert-Match -Text $reviewIndexText -Pattern 'gallery-page-size' -Description '图库提供每页数量选择'
Assert-Match -Text $reviewUiText -Pattern 'beginPaintSelection' -Description '图库支持按住拖动连续选中'
Assert-Match -Text $reviewUiText -Pattern 'applyPaintToCard' -Description '拖动经过的卡片会实时切换选中'
Assert-Match -Text $reviewUiText -Pattern 'updatePaintAutoScroll' -Description '拖动到窗口边缘会自动滚动'
Assert-Match -Text $reviewUiText -Pattern 'suppressCardClickUntil' -Description '拖动结束后不会误开详情页'
Assert-Match -Text $reviewStyleText -Pattern 'paint-selecting' -Description '拖动选择时禁止文本选择并显示十字光标'
Assert-Match -Text $reviewUiText -Pattern 'pageSizes' -Description '每页数量限制在 20–200'
Assert-Match -Text $reviewIndexText -Pattern 'gallery-saved-view' -Description '筛选视图下拉框使用独立 id'
Assert-Match -Text $reviewUiText -Pattern 'gallery-saved-view' -Description '筛选视图逻辑引用独立 id'
$controlIds = @([regex]::Matches($reviewIndexText, 'id="([^"]+)"') | ForEach-Object { $_.Groups[1].Value })
Assert-True -Condition (($controlIds | Select-Object -Unique).Count -eq $controlIds.Count) -Description '控制台页面 id 不重复'
Assert-Match -Text $reviewUiText -Pattern 'gallery-set-not-artwork' -Description '图库可批量排除非纯绘画内容'
Assert-Match -Text $reviewUiText -Pattern 'detail-artwork-check' -Description '详情页可直接切换纯绘画路由'
Assert-Match -Text $reviewServerText -Pattern 'load_album_registry' -Description '运行中的控制台按需刷新相册注册表'
Assert-Match -Text $reviewUiText -Pattern 'setTimeout\(refreshAlbums, 5000\)' -Description '工作台自动轮询新注册相册'
Assert-Match -Text $reviewIndexText -Pattern 'data-view="output"' -Description '控制台提供复制输出入口'
Assert-Match -Text $reviewIndexText -Pattern 'data-gallery-classification="uncategorized"' -Description '图库默认以未分类为主指标'
Assert-True -Condition ($reviewIndexText -notmatch 'data-view="archive"') -Description '控制台移除文件归档导航入口'
Assert-Match -Text $reviewIndexText -Pattern 'data-view="albums"' -Description '控制台提供分类相册入口'
Assert-Match -Text $reviewIndexText -Pattern 'data-org-status="pending"' -Description '待整理工作台默认只看待整理'
Assert-Match -Text $reviewIndexText -Pattern 'organize-grid' -Description '待整理工作台使用大缩略图网格'
Assert-Match -Text $reviewIndexText -Pattern 'album-category-select' -Description '分类相册用紧凑下拉切换类别'
Assert-Match -Text $reviewUiText -Pattern 'function loadOrganize' -Description '待整理工作台读取统一整理投影'
Assert-Match -Text $reviewUiText -Pattern 'function loadAlbums' -Description '分类相册读取统一整理投影'
Assert-Match -Text $reviewUiText -Pattern 'function saveOrganizationDecisions' -Description '界面把整理决定交给原子批量接口'
Assert-Match -Text $reviewUiText -Pattern "applyOrganizeAction\('categorize_complete'" -Description '界面支持分类并完成'
Assert-Match -Text $reviewUiText -Pattern 'applyOrganizeAction\(''defer''\)' -Description '界面支持暂缓操作'
Assert-Match -Text $reviewUiText -Pattern 'applyOrganizeAction\(''reopen''\)' -Description '界面支持返回待整理'
Assert-Match -Text $reviewUiText -Pattern 'detail-organization-categorize' -Description '详情页可直接改类并完成'
Assert-Match -Text $reviewUiText -Pattern 'organizationCard' -Description '工作台与相册共用整理卡片'
Assert-Match -Text $reviewUiText -Pattern 'restoreOrganizeSnapshot' -Description '浏览器返回恢复待整理筛选与滚动位置'
Assert-Match -Text $reviewUiText -Pattern 'restoreAlbumsSnapshot' -Description '浏览器返回恢复分类相册选择与滚动位置'
Assert-Match -Text $reviewUiText -Pattern 'function lastValidOffset' -Description '批量移出后分页回退到最后有效页'
Assert-Match -Text $reviewStyleText -Pattern '\.organize-toolbar' -Description '待整理工具栏复用控制台样式'
Assert-Match -Text $reviewStyleText -Pattern '\.filter-group' -Description '分类相册与筛选复用控制台分区样式'
Assert-Match -Text $reviewIndexText -Pattern 'gallery-hide-unanalyzed' -Description '顶栏提供隐藏未分析切换'
Assert-Match -Text $reviewIndexText -Pattern 'data-info-density="standard"' -Description '顶栏提供独立的信息密度三档'
Assert-Match -Text $reviewUiText -Pattern 'function setHideUnanalyzed' -Description '隐藏未分析刷新偏好并重载图库或相册'
Assert-Match -Text $reviewUiText -Pattern 'function applyInfoDensity' -Description '信息密度独立于缩略图尺寸'
Assert-Match -Text $reviewUiText -Pattern 'libraryPreferenceKey' -Description '隐藏未分析偏好按图库隔离'
Assert-Match -Text $reviewStyleText -Pattern '\.info-density' -Description '信息密度控件与缩略图密度样式分离'
Assert-Match -Text $catalogText -Pattern 'def analyzed_or_unsupported_condition' -Description '目录库定义隐藏未分析判定'
Assert-Match -Text $reviewServerText -Pattern 'hideUnanalyzed' -Description '图库与相册只读查询支持隐藏未分析参数'
Assert-Match -Text $reviewServerText -Pattern 'class TaskManager' -Description '控制台任务使用本地白名单管理器'
Assert-Match -Text $scriptText -Pattern 'Microsoft\\WindowsApps\\pwsh\.exe' -Description '控制台使用 WSL 可执行的 PowerShell App Execution Alias'
Assert-Match -Text $scriptText -Pattern 'windowsPowerShell\s*=\s*\$linuxWindowsPowerShell' -Description '控制台显式传入 Windows PowerShell 的 WSL 绝对路径'
Assert-Match -Text $reviewServerText -Pattern 'self\.windows_powershell' -Description 'WSL 后端不依赖缺失的 Windows PATH 启动转发任务'
Assert-Match -Text $reviewServerText -Pattern '无法启动本地任务进程' -Description '任务启动失败不会遗留伪运行状态'
Assert-Match -Text $reviewServerText -Pattern 'classify-one' -Description '未分析内容可启动单图分类'
Assert-Match -Text $reviewServerText -Pattern '"-InputPath", relative_path, "-SkipPreview"' -Description '控制台单图分类不重建整套旧静态预览'
Assert-Match -Text $scriptText -Pattern '(?s)\$SkipPreview.+?New-CatalogPreview' -Description '单图分类可跳过与动态控制台无关的旧预览生成'
Assert-Match -Text $reviewServerText -Pattern 'wd-tagger-one' -Description '图库可按 SHA-256 启动 WD 单图分析'
Assert-Match -Text $reviewServerText -Pattern '--all-content' -Description 'WD 批量入口不再依赖通用模型的 artwork 路由'
Assert-Match -Text $reviewServerText -Pattern '"text-scan": "text-scan".+?"text-scan-random": "text-scan"' -Description '控制台白名单提供顺序和随机文字扫描'
Assert-Match -Text $reviewServerText -Pattern '"text-semantics": "text-semantics".+?"text-semantics-random": "text-semantics"' -Description '控制台白名单提供文本安全与隐私语义批量任务'
Assert-Match -Text $reviewUiText -Pattern "'text-scan': \['album', 'scope', 'limit', 'extension', 'ocrMaxSide', 'gpuLimit'\]" -Description '文字扫描快捷任务提供相册、范围、数量、扩展名和资源限制参数'
Assert-Match -Text $reviewUiText -Pattern 'task-scope' -Description '任务表单提供仅未归档/已归档/全部范围'
Assert-Match -Text $scriptText -Pattern "ValidateSet\('active', 'archived', 'all'\)" -Description 'PowerShell 任务支持归档范围参数'
Assert-Match -Text $scriptText -Pattern "arguments\.Add\('--scope'\)" -Description '专项任务把范围参数传给扫描器'
Assert-Match -Text $reviewServerText -Pattern 'def _scope' -Description '任务管理器校验归档范围参数'
Assert-Match -Text $catalogText -Pattern 'def scope_condition' -Description '目录库提供归档范围过滤谓词'
Assert-Match -Text $catalogText -Pattern 'def resolve_content_file' -Description '目录库支持从归档目录解析原文件'
Assert-Match -Text $wdTaggerText -Pattern 'resolve_content_file' -Description 'WD 分析可从归档目录读取文件'
Assert-Match -Text $makefileText -Pattern 'SCOPE \?= active' -Description 'Make 提供 SCOPE 范围参数'
Assert-Match -Text $reviewUiText -Pattern 'make text-scan-random' -Description '控制台显示文字扫描 Make 快捷命令'
Assert-Match -Text $scriptText -Pattern '\$textScanExitCode -eq 2' -Description '文字扫描将单图失败视为可重试的部分完成'
Assert-Match -Text $scriptText -Pattern '(?s)\$textScanExitCode -eq 2.+?\$global:LASTEXITCODE = 0' -Description '文字扫描部分完成不会被跨系统转发器误标失败'
Assert-Match -Text $textScannerText -Pattern 'class ImageDecodeError' -Description '文字扫描区分图像解码与 OCR 推理错误'
Assert-Match -Text $textScannerText -Pattern 'TemporaryDirectory\(prefix="image-library-heif-", dir=ram_root\)' -Description 'HEIC 后备解码仅使用内存文件系统'
Assert-Match -Text $reviewServerText -Pattern 'image-library-review-heif-' -Description '控制台缩略图使用 libheif 主图解码后备'
Assert-Match -Text $reviewServerText -Pattern '"-pix_fmt", "yuvj420p"' -Description '控制台 JPEG 缩略图使用 FFmpeg 兼容的全范围像素格式'
Assert-Match -Text $reviewUiText -Pattern 'WD 专项标签' -Description '图形界面显示 WD 专项模型操作'
Assert-Match -Text $reviewUiText -Pattern 'ocr:privacy:' -Description '图形界面显示 OCR 隐私候选标签'
Assert-Match -Text $reviewUiText -Pattern 'PP-OCR' -Description '详情页明确标识 OCR 标签来源'
Assert-Match -Text $reviewUiText -Pattern 'readableOcrTag' -Description 'OCR 标签使用可读名称并保留原始标签'
Assert-Match -Text $reviewUiText -Pattern 'ocrDetailGroups' -Description 'OCR 详情按文字概况、文字体系和安全候选分组'
Assert-Match -Text $reviewUiText -Pattern '不等同于安全结论' -Description 'OCR 无规则命中显示状态而非安全标签'
Assert-True -Condition ($reviewUiText -notmatch 'ocr:no_candidate') -Description 'OCR 未命中状态不再伪装为模型标签'
Assert-Match -Text $reviewUiText -Pattern '/original/' -Description '详情页面通过受保护接口加载原始分辨率图片'
Assert-Match -Text $reviewUiText -Pattern 'applyDetailZoom' -Description '详情页面支持适应窗口与原始比例缩放'
Assert-Match -Text $reviewUiText -Pattern "window\.addEventListener\('popstate'" -Description '浏览器返回与前进键驱动图库详情导航'
Assert-Match -Text $reviewUiText -Pattern 'galleryHistorySnapshot' -Description '浏览器历史保存图库筛选与滚动位置'
Assert-Match -Text $reviewUiText -Pattern '(?s)history\.pushState.+?detail=' -Description '进入详情页创建可返回的浏览器历史项'
Assert-Match -Text $reviewUiText -Pattern 'detail-back.+?returnFromDetail' -Description '页面返回图库按钮复用浏览器返回语义'
Assert-Match -Text $reviewUiText -Pattern 'text-pipeline-one' -Description '详情页面提供单图 OCR 与文本语义完整流程'
Assert-Match -Text $reviewUiText -Pattern "detailCard\('文本识别" -Description '详情页面把三段文字证据组合为文本识别'
Assert-Match -Text $reviewUiText -Pattern "rawOcr\.open\s*=\s*false" -Description '详情页面默认折叠底部 OCR 文字区域'
Assert-Match -Text $reviewUiText -Pattern 'nudenet-one' -Description '详情页面提供单图 NudeNet 重扫操作'
Assert-Match -Text $reviewUiText -Pattern 'marqo-one' -Description '详情页面提供单图 Marqo 重扫操作'
Assert-Match -Text $reviewUiText -Pattern 'copyDetailValue' -Description '详情页面支持复制路径和 SHA'
Assert-Match -Text $reviewUiText -Pattern 'detail-cancel-task' -Description '详情页可停止占用全局任务锁的任务'
Assert-Match -Text $reviewUiText -Pattern '为避免模型争抢显存' -Description '详情页解释任务运行时按钮暂时停用'
Assert-Match -Text $reviewServerText -Pattern 'keep_alive.+?0' -Description '专项 GPU 任务启动前卸载通用 Ollama 模型缓存'
Assert-Match -Text $reviewUiText -Pattern '已清理通用模型缓存，专项任务已启动' -Description '界面明确提示缓存切换后已启动专项任务'
Assert-Match -Text $reviewServerText -Pattern '_reconcile_locked' -Description '后台会清理已结束但仍显示运行中的任务状态'
Assert-Match -Text $catalogText -Pattern 'def enable_line_buffered_stdio' -Description '扫描器进度强制行缓冲避免日志堆积'
Assert-Match -Text $wdTaggerText -Pattern 'enable_line_buffered_stdio' -Description 'WD 进度实时输出'
Assert-Match -Text $taskTimingsText -Pattern 'class TaskTimings' -Description '任务计时按条目持久化到本地文件'
Assert-Match -Text $taskTimingsText -Pattern 'def record_item' -Description '每张完成记录一次时长样本'
Assert-Match -Text $reviewServerText -Pattern '/api/timings' -Description '控制台提供计时统计接口'
Assert-Match -Text $reviewServerText -Pattern 'etaSeconds' -Description '任务快照包含剩余时间预估'
Assert-Match -Text $reviewUiText -Pattern 'state\.timings' -Description '任务页读取计时统计'
Assert-Match -Text $taskTimingsText -Pattern 'samples\[-TIMING_WINDOW:\]' -Description '任务计时平均值使用最近样本窗口'
Assert-Match -Text $timingEventsText -Pattern 'EVENT_PREFIX' -Description '结构化计时事件使用专用前缀'
Assert-Match -Text $timingEventsText -Pattern 'def emit' -Description '计时事件立即 flush 输出'
Assert-Match -Text $timingEventsText -Pattern 'time\.monotonic' -Description 'worker 用单调时钟显式记录单项时长'
Assert-Match -Text $reviewServerText -Pattern 'timing_events\.EVENT_PREFIX' -Description '后端只解析专用计时事件行'
Assert-True -Condition ($reviewServerText -notmatch 'previous_time') -Description '后端不再用普通日志行间时间采样'
Assert-Match -Text $taskTimingsText -Pattern 'def event_key' -Description '计时样本按模型身份归一'
Assert-Match -Text $taskTimingsText -Pattern '"version": 2' -Description '计时文件新版结构带版本号'
Assert-Match -Text $taskTimingsText -Pattern 'legacy' -Description '旧 analysis-timings.json 以历史估算兼容读取'
Assert-Match -Text $reviewServerText -Pattern 'record_run_key' -Description '任务运行次数按身份累计'
Assert-Match -Text $reviewServerText -Pattern 'PYTHONUNBUFFERED' -Description '后端为 Python 子进程设置无缓冲输出'
Assert-Match -Text $scriptText -Pattern 'function Write-TimingEvent' -Description '通用分类从 PowerShell 发出结构化计时事件'
Assert-Match -Text $scriptText -Pattern 'general_vision_classifier' -Description '通用分类事件使用真实分析 kind'
Assert-Match -Text $scriptText -Pattern "PSObject\.Properties\['performance'\]" -Description '通用分类从嵌套 performance 读取真实耗时'
Assert-Match -Text $scriptText -Pattern 'pipelineDepth = \[int\]\$PipelineDepth' -Description '通用分类事件标注流水线深度'
Assert-Match -Text $scriptText -Pattern '\{0\}/\{1\}' -Description '通用分类为新旧后台保留可读进度行'
Assert-Match -Text $catalogText -Pattern 'if standard_key in human_standard' -Description '导出兼容缺少新维度键的旧人工标准'
Assert-Match -Text $taskTimingsText -Pattern 'def pipeline_depth' -Description '后端按流水线深度隔离计时样本'
Assert-Match -Text $reviewServerText -Pattern 'estimate\.get\("parallel"\)' -Description '并行流水线不用墙钟延迟估算剩余时间'
Assert-Match -Text $reviewUiText -Pattern 'timing\.parallel' -Description '任务页标注并行流水线计时口径'
Assert-Match -Text $scriptText -Pattern 'PYTHONUNBUFFERED=1' -Description 'PowerShell 转发链为 Python 设置无缓冲输出'
Assert-Match -Text $diagnoseFailuresText -Pattern 'mode=ro' -Description '失败诊断以只读方式打开 SQLite'
Assert-Match -Text $diagnoseFailuresText -Pattern 'PRAGMA query_only = ON' -Description '失败诊断禁止写入'
Assert-Match -Text $diagnoseFailuresText -Pattern 'analysis_run_history' -Description '失败诊断区分历史运行记录'
Assert-Match -Text $diagnoseFailuresText -Pattern 'CATEGORY_LABELS' -Description '失败诊断提供中文原因标签'
Assert-Match -Text $diagnoseFailuresText -Pattern '_general_classification_failures' -Description '失败诊断并入当前通用分类失败'
Assert-Match -Text $diagnoseFailuresText -Pattern 'categoryLabels' -Description '失败诊断报告携带类别标签映射'
Assert-Match -Text $reviewServerText -Pattern 'def failure_report' -Description '复核后端提供只读失败诊断'
Assert-Match -Text $reviewServerText -Pattern '"/api/failures"' -Description '失败诊断只读接口受本地令牌保护'
Assert-Match -Text $reviewIndexText -Pattern 'id="failures-refresh"' -Description '任务页提供失败诊断面板'
Assert-Match -Text $reviewUiText -Pattern 'async function loadFailures' -Description '前端加载失败诊断聚合'
Assert-Match -Text $reviewUiText -Pattern 'function renderFailures' -Description '前端分组渲染当前与历史失败'
Assert-Match -Text $reviewUiText -Pattern 'openFailureDetail' -Description '失败项可打开现有详情而不重试'
Assert-Match -Text $taskHistoryText -Pattern 'class TaskHistory' -Description '后端记录有界任务历史'
Assert-Match -Text $taskHistoryText -Pattern 'TASK_HISTORY_MAX = 50' -Description '任务历史上限约 50 次'
Assert-Match -Text $taskHistoryText -Pattern '_mark_interrupted_locked' -Description '重启后在途任务标为中断待核实'
Assert-Match -Text $reviewServerText -Pattern '"/api/jobs/history"' -Description '任务历史只读接口受本地令牌保护'
Assert-Match -Text $taskHistoryText -Pattern 'os\.replace\(temporary, self\.path\)' -Description '任务历史原子落盘且损坏文件降级'
Assert-True -Condition ($taskHistoryText.Contains('部分完成：') -and $taskHistoryText.Contains('收尾失败：')) -Description '任务摘要区分部分完成与收尾失败'
Assert-True -Condition (-not $taskHistoryText.Contains('已保存：成功')) -Description '任务摘要不把成功项谎称已写回'
Assert-Match -Text $reviewIndexText -Pattern 'id="job-history-refresh"' -Description '任务页提供最近任务历史面板'
Assert-Match -Text $reviewUiText -Pattern 'async function loadJobHistory' -Description '前端读取有界任务历史'
Assert-Match -Text $reviewUiText -Pattern '回到结果范围' -Description '任务历史可恢复结果范围筛选'
Assert-Match -Text $reviewServerText -Pattern 'RETRY_TASK_KINDS' -Description '续跑仅允许白名单任务映射到分析角色'
Assert-Match -Text $reviewServerText -Pattern 'def retry_preview' -Description '续跑提供只读范围预览'
Assert-Match -Text $reviewServerText -Pattern 'def start_retry' -Description '续跑执行前重校预览指纹与进程锁'
Assert-Match -Text $reviewServerText -Pattern '_retry_safe_parameters' -Description '续跑参数白名单拒绝任意 SHA 与路径'
Assert-Match -Text $reviewServerText -Pattern 'RETRY_NOT_RECOMMENDED' -Description '文件缺失/解码失败列为不建议直接重试'
Assert-Match -Text $reviewServerText -Pattern '"/api/jobs/retry/preview"' -Description '续跑预览接口受本地令牌保护'
Assert-Match -Text $reviewServerText -Pattern '"/api/jobs/retry"' -Description '续跑启动接口受本地令牌保护'
Assert-Match -Text $reviewIndexText -Pattern 'id="retry-preview"' -Description '任务页提供续跑预览与显式启动'
Assert-Match -Text $reviewUiText -Pattern 'async function previewRetry' -Description '前端先看预览再显式启动续跑'
Assert-Match -Text $reviewUiText -Pattern 'includeRisky' -Description '风险失败需用户显式勾选才纳入'
Assert-Match -Text $reviewServerText -Pattern 'class PreflightChecker' -Description '提供轻量只读启动前预检'
Assert-Match -Text $reviewServerText -Pattern 'TASK_CAPABILITIES' -Description '预检按任务登记所需能力'
Assert-Match -Text $reviewServerText -Pattern 'PREFLIGHT_CACHE_SECONDS' -Description '预检短缓存避免每次点击跑昂贵 doctor'
Assert-Match -Text $reviewServerText -Pattern 'nvidia-smi' -Description '预检只读查询 GPU 空闲显存'
Assert-True -Condition ($reviewServerText -notmatch 'import torch') -Description '预检后端不 import 加载模型'
Assert-Match -Text $reviewServerText -Pattern '"/api/preflight"' -Description '预检只读接口受本地令牌保护'
Assert-Match -Text $reviewServerText -Pattern '启动前预检未通过' -Description '明显缺模型时禁用启动并给修复指引'
Assert-Match -Text $reviewServerText -Pattern 'TEXT_SCAN_DETECTION_REVISION' -Description '预检固定版本文件与安装脚本同源'
Assert-Match -Text $reviewIndexText -Pattern 'id="task-preflight"' -Description '任务表单展示预检状态'
Assert-Match -Text $reviewUiText -Pattern 'async function loadPreflight' -Description '前端选择任务时加载预检'
Assert-Match -Text $reviewUiText -Pattern 'preflightStatusLabels' -Description '前端只展示可运行/需处理/信息不全'
Assert-Match -Text $ramTaggerText -Pattern 'timing_events\.ItemTimer' -Description 'RAM++ 逐项发出结构化事件'
Assert-Match -Text $wdTaggerText -Pattern 'timing_events\.ItemTimer' -Description 'WD 逐项发出结构化事件'
Assert-Match -Text $joyCaptionText -Pattern 'timing_events\.ItemTimer' -Description 'JoyCaption 逐项发出结构化事件'
Assert-Match -Text $textScannerText -Pattern 'timing_events\.item' -Description 'OCR 逐项发出结构化事件'
Assert-Match -Text $textSemanticsText -Pattern 'UNIT_INFERENCE' -Description '文本语义把模型调用标记为推理时长'
Assert-Match -Text $photoSafetyText -Pattern 'timing_events\.ItemTimer' -Description 'NudeNet/Marqo 逐项发出结构化事件'
Assert-Match -Text $reviewUiText -Pattern 'windowSize' -Description '任务页显示滑动窗口大小'
Assert-Match -Text $reviewUiText -Pattern '预计还需约' -Description '任务卡显示预计剩余时间'
Assert-Match -Text $readmeText -Pattern '平均预计用时' -Description 'README 说明任务计时与预估'
Assert-Match -Text $reviewServerText -Pattern 'self\.job\["progress"\]' -Description '任务快照记录条目进度'
Assert-Match -Text $reviewUiText -Pattern '进度 \$\{job\.progress\.current\}' -Description '任务页显示进度百分比'
Assert-Match -Text $reviewServerText -Pattern '_escalate_cancel' -Description '停止任务在宽限期后会升级终止信号'
Assert-Match -Text $wdTaggerText -Pattern 'except KeyboardInterrupt' -Description 'WD 支持安全打断并保留已完成项'
Assert-Match -Text $joycaptionText -Pattern 'except KeyboardInterrupt' -Description 'JoyCaption 支持安全打断并保留已完成项'
Assert-Match -Text $ramTaggerText -Pattern 'except KeyboardInterrupt' -Description 'RAM++ 支持安全打断并保留已完成项'
Assert-Match -Text $reviewServerText -Pattern 'def original_image' -Description '服务端提供 HEIC HEIF 全分辨率适配'
Assert-Match -Text $reviewServerText -Pattern 'decode_heif\(source, decoded_target, quality=100\)' -Description 'HEIC HEIF 使用共享容错解码并保持全分辨率'
Assert-Match -Text $reviewUiText -Pattern '(?s)gallery-model.+gallery-tag' -Description '图库提供模型证据与模型标签筛选'
Assert-Match -Text $reviewUiText -Pattern 'gallery-model-status' -Description '图库将模型与已分析未分析状态拆成正交筛选'
Assert-Match -Text $reviewUiText -Pattern '用所选模型分析' -Description '图库卡片可动态调用当前选择的分析模型'
Assert-Match -Text $reviewServerText -Pattern 'analysis_status.+current.+not_run.+needs_rerun.+failed' -Description '后端区分当前版本、未跑、需重跑和失败'
Assert-Match -Text $scriptText -Pattern '(?s)temperature\s*=\s*0.+?seed\s*=\s*0.+?top_k\s*=\s*1' -Description '通用模型使用固定种子和贪心确定性采样参数'
Assert-Match -Text $reviewUiText -Pattern '通用视觉模型证据' -Description '详情页独立显示通用视觉模型原始判断'
Assert-Match -Text $reviewUiText -Pattern '(?s)nudenet-block.+marqo-block' -Description '图形界面分块显示两套照片安全证据'
Assert-Match -Text $reviewServerText -Pattern '(?s)analysis_kind LIKE.+general_tags_json.+result_json' -Description '自由搜索包含模型来源与专项标签'
Assert-Match -Text $reviewServerText -Pattern '"analyses": analyses' -Description '控制台按 SHA 返回多模型证据'
Assert-Match -Text $wdTaggerText -Pattern 'CUDAExecutionProvider' -Description 'WD Tagger 优先使用 CUDA 且拒绝静默回退'
Assert-Match -Text $wdTaggerText -Pattern '(?s)model_revision.+label_data_sha256.+analyzed_at' -Description 'WD 结果记录模型、标签数据和时间版本'
Assert-Match -Text $makefileText -Pattern '(?m)^wd-tagger:' -Description 'Make 提供 WD 专项增量任务'
Assert-Match -Text $makefileText -Pattern '(?m)^joycaption-install:' -Description 'Make 提供固定 JoyCaption 安装任务'
Assert-Match -Text $makefileText -Pattern '(?m)^joycaption:' -Description 'Make 提供 JoyCaption 版本化语义证据任务'
Assert-Match -Text $joyCaptionText -Pattern '(?s)"doSample": False.+"numBeams": 1' -Description 'JoyCaption 使用固定 greedy 生成参数'
Assert-Match -Text $joyCaptionText -Pattern '(?s)factualDescription.+rawTagOutput.+detailedTags' -Description 'JoyCaption 同时保存逐字描述、逐字标签输出和规范化标签'
Assert-Match -Text $joyCaptionText -Pattern 'skipModules.+vision_tower.+multi_modal_projector.+lm_head' -Description 'JoyCaption 视觉与桥接模块保持原生 BF16'
Assert-Match -Text $reviewUiText -Pattern '原始事实描述（模型原文）' -Description '详情页显示 JoyCaption 原始事实描述'
Assert-Match -Text $makefileText -Pattern '(?m)^ram-install:' -Description 'Make 提供固定 RAM++ 安装任务'
Assert-Match -Text $makefileText -Pattern '(?m)^ram-tagger:' -Description 'Make 提供 RAM++ 密集标签任务'
Assert-Match -Text $ramTaggerText -Pattern 'torch\.use_deterministic_algorithms\(True\)' -Description 'RAM++ 强制确定性 PyTorch 算法'
Assert-Match -Text $ramTaggerText -Pattern '\-\-all-content' -Description 'RAM++ 接受与其他专项模型一致的 --all-content 参数'
Assert-Match -Text $ramTaggerText -Pattern 'CUBLAS_WORKSPACE_CONFIG.+4096:8' -Description 'RAM++ 固定 CuBLAS 工作区以保证复跑一致'
Assert-Match -Text $ramTaggerText -Pattern 'HF_HUB_OFFLINE' -Description 'RAM++ 推理禁止联网回退'
Assert-Match -Text $ramTaggerText -Pattern 'append_analysis_run' -Description 'RAM++ 追加保存每次运行历史'
Assert-Match -Text $summaryPolicyText -Pattern 'POLICY_VERSION\s*=\s*"\d{4}-\d{2}-\d{2}' -Description '重要摘要规则带日期版本'
Assert-Match -Text $reviewUiText -Pattern 'RAM\+\+ 通用密集标签' -Description '界面单独显示 RAM++ 密集标签证据'
Assert-Match -Text $reviewUiText -Pattern '确定性重要摘要' -Description '界面优先显示确定性摘要标签'
Assert-Match -Text $makefileText -Pattern '(?m)^semantic-models-download:' -Description 'Make 提供固定语义模型下载任务'
Assert-Match -Text $scriptText -Pattern 'Qwen3Guard-Gen-4B.+Qwen3-4B-Instruct-2507' -Description '下载任务固定两套文本语义模型'
Assert-Match -Text $makefileText -Pattern '(?m)^text-scan:' -Description 'Make 提供图片文字安全扫描任务'
Assert-Match -Text $makefileText -Pattern '(?m)^text-scan-install:' -Description 'Make 提供固定 OCR 环境安装任务'
Assert-Match -Text $makefileText -Pattern '(?m)^text-semantics:' -Description 'Make 提供只读取 sidecar 的文本语义任务'
Assert-Match -Text $makefileText -Pattern '(?m)^text-pipeline:' -Description 'Make 提供 OCR 与两套语义模型的完整流水线'
Assert-Match -Text $makefileText -Pattern '(?m)^photo-safety:' -Description 'Make 提供两套照片安全模型的顺序任务'
Assert-Match -Text $makefileText -Pattern '(?m)^nudenet-scan:' -Description 'Make 提供独立 NudeNet 任务'
Assert-Match -Text $makefileText -Pattern '(?m)^marqo-nsfw:' -Description 'Make 提供独立 Marqo 任务'
Assert-Match -Text $textScannerText -Pattern 'exclusive_process_lock' -Description 'OCR 使用跨进程单实例锁'
Assert-Match -Text $textScannerText -Pattern '(?s)gpu_mem_limit.+arena_extend_strategy' -Description 'OCR 设置 ORT GPU arena 上限'
Assert-Match -Text $textScannerText -Pattern 'extract_lines_adaptive' -Description 'OCR 对明确的 ORT arena OOM 使用固定降采样重试'
Assert-Match -Text $textScannerText -Pattern 'gpuMemoryRetryCount' -Description 'OCR 证据记录显存重试次数和实际输入边长'
Assert-Match -Text $photoSafetyText -Pattern 'explicit_region_detector' -Description 'NudeNet 保存独立部位检测证据'
Assert-Match -Text $photoSafetyText -Pattern 'nsfw_image_classifier' -Description 'Marqo 保存独立全图 NSFW 证据'
Assert-Match -Text $textScannerText -Pattern 'INSERT INTO specialized_analysis' -Description '文字扫描将 SHA 和无原文标签证据写入 SQLite'
Assert-Match -Text $textScannerText -Pattern 'ANALYSIS_KIND\s*=\s*"text_safety_ocr"' -Description 'OCR 结果使用独立模型证据类型'
Assert-Match -Text $textScannerText -Pattern 'text_amount:dense' -Description 'OCR 保存无原文的文字量派生标签'
Assert-Match -Text $textScannerText -Pattern 'script:mixed' -Description 'OCR 保存无原文的文字体系派生标签'
Assert-Match -Text $textScannerText -Pattern 'def build_sidecar' -Description '文字扫描将 OCR 原文写入版本化 sidecar'
Assert-Match -Text $textScannerText -Pattern 'sidecar_root.+is_relative_to\(source_root\)' -Description 'OCR sidecar 不写入只读原图库'
Assert-Match -Text $scriptText -Pattern 'OcrSidecarRoot' -Description 'PowerShell 与 Make 工作流支持配置 OCR sidecar 根目录'
Assert-Match -Text $textScannerText -Pattern 'recognizedTextPersisted.+bool\(sidecar_relative\)' -Description '文字扫描证据记录 sidecar 持久化状态'
Assert-Match -Text $textScannerText -Pattern '(?s)line\.clear\(\).+?lines\.clear\(\).+?gc\.collect\(\)' -Description '单图完成后清空 OCR 字符串引用'
Assert-True -Condition ($textScannerText -notmatch 'textDigest|text_hash|snippet') -Description '文字扫描不保存 OCR 文字哈希或片段'
Assert-Match -Text $textSemanticsText -Pattern 'TEXT_SAFETY_KIND' -Description '文本安全语义使用独立版本化证据角色'
Assert-Match -Text $textSemanticsText -Pattern 'TEXT_PRIVACY_KIND' -Description '隐私语义使用独立版本化证据角色'
Assert-Match -Text $textSemanticsText -Pattern '(?s)safety_ok.+?analyze_kind.+?privacy_ok.+?analyze_kind' -Description '两套文本语义模型顺序加载以限制显存占用'
Assert-Match -Text $textSemanticsText -Pattern 'sidecar\.get\("lines"' -Description '文本语义任务只消费 OCR sidecar 原文'
Assert-Match -Text $textSemanticsText -Pattern '(?s)rawTextPersisted.+?False.+?rawModelOutputPersisted.+?False' -Description '文本语义数据库证据标明不保存 OCR 原文或模型原始输出'
Assert-Match -Text $textScanRulesText -Pattern '"rulesetVersion"\s*:\s*"\d{4}-\d{2}-\d{2}' -Description '文字安全规则集带日期版本'

Assert-Match -Text $catalogText -Pattern 'CLASSIFICATION_SCOPES = \("uncategorized", "categorized", "all"\)' -Description '目录库定义未分类/已分类/全部三分类范围'
Assert-Match -Text $catalogText -Pattern 'def classification_scope_condition' -Description '目录库提供独立于归档位置的人工分类范围谓词'
Assert-Match -Text $catalogText -Pattern 'choices=CLASSIFICATION_SCOPES, default="uncategorized"' -Description '待分类队列默认只取未分类内容'
Assert-Match -Text $reviewServerText -Pattern 'def _classification' -Description '任务管理器校验分类范围参数'
Assert-Match -Text $reviewServerText -Pattern '"--classification", self\._classification\(parameters\)' -Description 'WD/RAM/JoyCaption 任务把分类范围传给扫描器'
Assert-Match -Text $reviewServerText -Pattern '"-Classification", self\._classification\(parameters\)' -Description 'OCR/照片安全与通用分类任务传递分类范围'
Assert-Match -Text $reviewServerText -Pattern 'CLASSIFICATION_SCOPE_LABELS' -Description '配置接口暴露三分类范围标签'
Assert-Match -Text $reviewServerText -Pattern 'classificationScope' -Description '图库概况返回人工分类计数'
Assert-Match -Text $scriptText -Pattern "ValidateSet\('uncategorized', 'categorized', 'all'\)" -Description 'PowerShell 提供分类范围参数'
Assert-Match -Text $scriptText -Pattern "arguments\.Add\('--classification'\)" -Description '专项扫描器收到分类范围参数'
Assert-Match -Text $makefileText -Pattern 'CLASSIFICATION \?= uncategorized' -Description 'Make 提供分类范围参数且默认未分类'
Assert-Match -Text $reviewIndexText -Pattern 'id="task-classification"' -Description '任务表单提供未分类/已分类/全部'
Assert-True -Condition ($reviewUiText.Contains("classification: elements['task-classification'].value")) -Description '任务表单把分类范围传给后端'
Assert-Match -Text $reviewIndexText -Pattern 'id="gallery-classification"' -Description '图库提供人工分类范围筛选'
Assert-True -Condition ($reviewUiText.Contains("classification: elements['gallery-classification'].value")) -Description '图库查询带上人工分类范围'

$specializedWorkers = [ordered]@{
    'WD' = $wdTaggerText; 'RAM' = $ramTaggerText; 'JoyCaption' = $joyCaptionText;
    'OCR' = $textScannerText; '文本语义' = $textSemanticsText;
    '元信息' = $metadataScannerText; '感知哈希' = $perceptualHashText; '照片安全' = $photoSafetyText
}
foreach ($worker in $specializedWorkers.GetEnumerator()) {
    Assert-Match -Text $worker.Value -Pattern 'classification_scope_condition' -Description "$($worker.Key) worker 选取与人工分类范围相交"
    Assert-Match -Text $worker.Value -Pattern 'choices=catalog\.CLASSIFICATION_SCOPES' -Description "$($worker.Key) worker 接受分类范围参数"
}
Assert-Match -Text $reviewIndexText -Pattern 'id="gallery-org-categorize"' -Description '图库支持批量分类并完成'
Assert-Match -Text $reviewUiText -Pattern "saveOrganizationDecisions\(\[\.\.\.state\.gallery\.selected\], 'categorize_complete'" -Description '图库批量分类走同一原子整理接口'
Assert-Match -Text $archiverText -Pattern 'def migrate_plan' -Description '归档脚本提供只读迁回计划'
Assert-Match -Text $archiverText -Pattern 'def migrate_execute' -Description '归档脚本提供显式迁回执行并写台账'
Assert-Match -Text $archiverText -Pattern 'def _migration_item_row' -Description '迁回执行按 itemId 重读权威台账'
Assert-Match -Text $archiverText -Pattern 'MigrationBlocked' -Description '迁回执行拒绝与台账不一致的计划项'
Assert-Match -Text $archiverText -Pattern '_plain_descendant' -Description '迁回校验源与归档路径的每个组件并拒绝重解析点'
Assert-Match -Text $archiverText -Pattern "migrate-plan" -Description '归档脚本提供 migrate-plan 子命令'
Assert-Match -Text $archiverText -Pattern "migrate-execute" -Description '归档脚本提供 migrate-execute 子命令'
Assert-Match -Text $archiverText -Pattern 'migration_restored' -Description '迁回逐项写入归档审计历史'
Assert-Match -Text $archiverText -Pattern "reason = 'archived'" -Description '迁回只解除旧归档生成的忽略条目'
Assert-Match -Text $archiverText -Pattern 'def _publish_restore' -Description '迁回恢复使用原子无覆盖发布'
Assert-Match -Text $archiverText -Pattern 'tempfile\.mkstemp' -Description '迁回恢复使用唯一临时文件'
Assert-Match -Text $archiverText -Pattern 'os\.link\(' -Description '迁回恢复用硬链接避免覆盖并发文件'
Assert-True -Condition (-not $archiverText.Contains('os.replace(archive_path, source)')) -Description '迁回恢复不再直接替换原路径'
Assert-Match -Text $archiverText -Pattern 'batch = getattr\(arguments, "batch", None\)' -Description 'migrate-plan 允许省略 --batch'
Assert-Match -Text $scriptText -Pattern "archive-migrate-plan'.*archive-migrate-execute" -Description 'PowerShell 暴露迁回计划与执行命令'
Assert-Match -Text $makefileText -Pattern '(?m)^archive-migrate-plan:' -Description 'Make 提供迁回计划目标'
Assert-Match -Text $makefileText -Pattern '(?m)^archive-migrate-execute:' -Description 'Make 提供迁回执行目标'

# archive-migrate-plan 冻结数量在 StrictMode 下的合成执行回归：不连接真实库、不调用 wsl。
$migratePlanDefinitions = @(
    $entryAst.Find({
        param($node)
        $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
            $node.Name -eq 'Get-JsonObjectPropertyCount'
    }, $true)
    $entryAst.Find({
        param($node)
        $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
            $node.Name -eq 'Invoke-ArchiveMigratePlan'
    }, $true)
)
Assert-True -Condition (($migratePlanDefinitions | Where-Object { $_ }).Count -eq 2) -Description '入口脚本提供 archive-migrate-plan 与 JSON 属性计数函数'
Assert-True -Condition ($scriptText -notmatch '\.PSObject\.Properties\.Count') -Description '冻结数量不再直接读取集合 Count（StrictMode 安全）'

if (($migratePlanDefinitions | Where-Object { $_ }).Count -eq 2) {
    foreach ($definition in $migratePlanDefinitions) { Invoke-Expression $definition.Extent.Text }

    $script:WslArchiverScript = $archiverFile
    $script:AuditRoot = Join-Path $projectRoot '.runtime/test-archive-migrate-plan'
    New-Item -ItemType Directory -Path $script:AuditRoot -Force | Out-Null
    function Get-CatalogSourceContext { [pscustomobject]@{ SourceRoot = '/synthetic/source' } }
    function ConvertTo-WslPath { param([Parameter(Mandatory)][string]$WindowsPath) return ($WindowsPath -replace '\\', '/') }
    function Resolve-WslCatalogPath { return '/synthetic/catalog.db' }
    function Write-Step { param([Parameter(Mandatory)][string]$Message) Write-Host "STEP $Message" }
    function wsl.exe { Write-Output $script:MockMigratePlan; $global:LASTEXITCODE = 0 }

    $WslDistribution = 'SyntheticDistro'
    $OutputPath = ''
    $BatchId = 0
    $migrateCounts = '"counts":{"restore":1,"reuse":0,"conflict":0,"missing":0,"unsafe":0}'
    $migrateCases = @(
        @{ Name = '空对象'; Json = ('{' + $migrateCounts + ',"frozenCategories":{}}'); Expected = 0 }
        @{ Name = '两项冻结'; Json = ('{' + $migrateCounts + ',"frozenCategories":{"sha-a":"photo","sha-b":"artwork"}}'); Expected = 2 }
        @{ Name = 'null 冻结'; Json = ('{' + $migrateCounts + ',"frozenCategories":null}'); Expected = 0 }
        @{ Name = '缺少冻结键'; Json = ('{' + $migrateCounts + '}'); Expected = 0 }
    )
    foreach ($migrateCase in $migrateCases) {
        $script:MockMigratePlan = $migrateCase.Json
        try {
            $migrateOutput = (& { Invoke-ArchiveMigratePlan } 6>&1 | Out-String)
            Assert-Match -Text $migrateOutput -Pattern "冻结主类内容：$($migrateCase.Expected) 项" -Description "archive-migrate-plan StrictMode 冻结数量（$($migrateCase.Name)）"
        }
        catch {
            Assert-True -Condition $false -Description "archive-migrate-plan StrictMode 冻结数量（$($migrateCase.Name)）：$($_.Exception.Message)"
        }
    }
    Remove-Item -LiteralPath $script:AuditRoot -Recurse -Force -ErrorAction SilentlyContinue
}

Assert-Match -Text $copierText -Pattern 'def plan_output' -Description '复制输出提供只读计划'
Assert-Match -Text $copierText -Pattern 'def execute_output' -Description '复制输出提供校验复制执行'
Assert-Match -Text $copierText -Pattern 'def validate_target_root' -Description '复制输出拒绝源内、符号链接与重叠目标'
Assert-Match -Text $copierText -Pattern 'MAX_MANUAL_SELECTION = 200' -Description '手选输出有上限而整个相册不截断'
Assert-Match -Text $copierText -Pattern 'def _publish_verified' -Description '复制输出使用无覆盖发布'
Assert-Match -Text $copierText -Pattern 'os\.link\(' -Description '发布用硬链接避免覆盖并发出现的不同内容'
Assert-Match -Text $copierText -Pattern 'def _unique_manifest_path' -Description '输出清单避免同秒命名碰撞'
Assert-Match -Text $copierText -Pattern 'classification: str = "categorized"' -Description '整个分类相册输出默认只取已分类内容'
Assert-Match -Text $reviewServerText -Pattern 'default="categorized"' -Description '输出接口默认已分类'
Assert-Match -Text $scriptText -Pattern "OutputClassification = 'categorized'" -Description 'PowerShell 输出分类默认已分类'
Assert-Match -Text $makefileText -Pattern 'OUTPUT_CLASSIFICATION \?= categorized' -Description 'Make 输出分类默认已分类'
Assert-Match -Text $reviewIndexText -Pattern 'id="output-classification"' -Description '输出页面提供人工分类范围'
Assert-True -Condition ($reviewUiText.Contains("body.classification = elements['output-classification'].value")) -Description '输出计划携带人工分类范围'
Assert-Match -Text $reviewServerText -Pattern '/api/output/plan' -Description '控制台提供输出计划接口'
Assert-Match -Text $reviewServerText -Pattern '/api/output/execute' -Description '控制台提供输出执行接口'
Assert-Match -Text $reviewUiText -Pattern 'function planOutput' -Description '界面先生成输出计划再执行'
Assert-Match -Text $reviewUiText -Pattern 'function executeOutput' -Description '界面执行复制输出并显示结果'
Assert-Match -Text $reviewIndexText -Pattern 'id="output-target"' -Description '输出页面提供目标位置输入'
Assert-Match -Text $reviewIndexText -Pattern 'id="output-execute"' -Description '输出页面提供显式执行按钮'
Assert-Match -Text $makefileText -Pattern '(?m)^output-copy-plan:' -Description 'Make 提供复制输出计划目标'
Assert-Match -Text $makefileText -Pattern '(?m)^output-copy-execute:' -Description 'Make 提供复制输出执行目标'

# output-copy-plan 目标路径合成执行回归：Windows 反斜线+空格路径转 WSL 绝对路径，Linux 绝对路径原样保留；不运行真实复制。
$outputPathDefinitions = @(
    $entryAst.Find({
        param($node)
        $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
            $node.Name -eq 'Resolve-WslOutputTargetPath'
    }, $true)
    $entryAst.Find({
        param($node)
        $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
            $node.Name -eq 'Invoke-OutputCopyPlan'
    }, $true)
)
Assert-True -Condition (($outputPathDefinitions | Where-Object { $_ }).Count -eq 2) -Description '入口脚本提供输出目标路径解析与 output-copy-plan 函数'
Assert-Match -Text $scriptText -Pattern 'Resolve-WslOutputTargetPath -TargetPath' -Description '输出计划通过解析器转换目标路径'

if (($outputPathDefinitions | Where-Object { $_ }).Count -eq 2) {
    foreach ($definition in $outputPathDefinitions) { Invoke-Expression $definition.Extent.Text }
    $convertDefinition = $entryAst.Find({
        param($node)
        $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
            $node.Name -eq 'ConvertTo-WslPath'
    }, $true)
    if ($convertDefinition) { Invoke-Expression $convertDefinition.Extent.Text }

    $script:WslCopierScript = $copierFile
    $script:MockWslPathCalls = 0
    $script:MockWslArgs = @()
    $script:MockTargetMap = @{ 'E:/Documents/image-library output/artwork' = '/mnt/e/Documents/image-library output/artwork' }
    $script:MockOutputPlanJson = '{"targetDisplay":"/mnt/e/Documents/image-library output/artwork","counts":{"copy":490,"skip_identical":0,"conflict":0,"missing":0,"unsafe":0},"planId":"plan-synthetic"}'
    function Resolve-WslCatalogPath { return '/synthetic/catalog.db' }
    function wsl.exe {
        $call = @($args)
        if ($call -contains 'wslpath') {
            $script:MockWslPathCalls++
            $key = [string]$call[[array]::IndexOf($call, 'wslpath') + 3]
            if ($script:MockTargetMap.ContainsKey($key)) { Write-Output $script:MockTargetMap[$key] }
            else { Write-Output $key }
            $global:LASTEXITCODE = 0
            return
        }
        $script:MockWslArgs = $call
        Write-Output $script:MockOutputPlanJson
        $global:LASTEXITCODE = 0
    }

    $WslDistribution = 'Ubuntu'
    $Scope = 'active'
    $OutputClassification = 'categorized'
    $OutputCategory = ''
    $Sha = @()
    $OutputPath = ''

    $TargetPath = 'E:\Documents\image-library output\artwork'
    try {
        $null = (& { Invoke-OutputCopyPlan } 6>&1 | Out-String)
        $targetIndex = [array]::IndexOf($script:MockWslArgs, '--target')
        $resolvedTarget = if ($targetIndex -ge 0) { [string]$script:MockWslArgs[$targetIndex + 1] } else { '' }
        Assert-True -Condition ($resolvedTarget -eq '/mnt/e/Documents/image-library output/artwork') -Description 'Windows 空格目标路径转换为 WSL 绝对路径后传给输出计划'
        Assert-True -Condition ($script:MockWslArgs -notcontains 'E:\Documents\image-library output\artwork') -Description '输出计划不把原始 Windows 反斜线路径传给 wsl'
    }
    catch {
        Assert-True -Condition $false -Description "output-copy-plan Windows 目标路径：$($_.Exception.Message)"
    }

    $script:MockWslPathCalls = 0
    $script:MockWslArgs = @()
    $TargetPath = '/home/user/image-library output'
    try {
        $null = (& { Invoke-OutputCopyPlan } 6>&1 | Out-String)
        $targetIndex = [array]::IndexOf($script:MockWslArgs, '--target')
        $resolvedTarget = if ($targetIndex -ge 0) { [string]$script:MockWslArgs[$targetIndex + 1] } else { '' }
        Assert-True -Condition ($resolvedTarget -eq '/home/user/image-library output') -Description 'Linux 绝对目标路径原样传给输出计划'
        Assert-True -Condition ($script:MockWslPathCalls -eq 0) -Description 'Linux 绝对目标路径不调用 wslpath'
    }
    catch {
        Assert-True -Condition $false -Description "output-copy-plan Linux 目标路径：$($_.Exception.Message)"
    }
}


$helpOutput = & pwsh -NoProfile -ExecutionPolicy Bypass -File $entryPoint help 2>&1 | Out-String
Assert-True -Condition ($LASTEXITCODE -eq 0) -Description 'help 命令可执行'
Assert-Match -Text $helpOutput -Pattern 'index 总是关闭人脸模型' -Description 'help 显示人脸安全边界'
Assert-Match -Text $helpOutput -Pattern 'wsl-classify' -Description 'help 显示 WSL 分类入口'
Assert-Match -Text $helpOutput -Pattern 'catalog-scan' -Description 'help 显示 WSL 目录库入口'
Assert-Match -Text $helpOutput -Pattern 'catalog-preview' -Description 'help 显示本地预览入口'
Assert-Match -Text $helpOutput -Pattern 'backup-verify' -Description 'help 显示备份校验入口'
Assert-Match -Text $helpOutput -Pattern 'review-ui' -Description 'help 显示图形化人工复核入口'
Assert-Match -Text $helpOutput -Pattern 'album-add' -Description 'help 显示命名相册注册入口'
Assert-Match -Text $helpOutput -Pattern 'album-remove' -Description 'help 显示命名相册移除入口'
Assert-Match -Text $helpOutput -Pattern 'wsl-classify -Library' -Description 'help 显示按命名图片库分类入口'

$python = Get-Command python -ErrorAction SilentlyContinue
if ($python) {
    & $python.Source -m unittest discover -s $PSScriptRoot -p 'test_*.py'
    Assert-True -Condition ($LASTEXITCODE -eq 0) -Description '目录库与无 OCR 原文持久化端到端测试'
}
else {
    Write-Host 'SKIP 目录库端到端测试（Windows Python 不可用）' -ForegroundColor Yellow
}

$node = Get-Command node -ErrorAction SilentlyContinue
if ($node) {
    & $node.Source (Join-Path $PSScriptRoot 'test_bootstrap.cjs')
    Assert-True -Condition ($LASTEXITCODE -eq 0) -Description '旧服务与辅助接口失败不阻断图库初始化'
}
else {
    Write-Host 'SKIP 图库初始化回归测试（Node.js 不可用）' -ForegroundColor Yellow
}

Write-Host "`nResult: $($script:Passed) passed, $($script:Failed) failed"
if ($script:Failed -gt 0) {
    exit 1
}

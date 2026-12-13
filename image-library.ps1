#requires -Version 7.2

[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet('init', 'snapshot', 'verify', 'windows-setup', 'start-windows', 'plugin', 'review-ui', 'review-stop', 'wsl-doctor', 'backup', 'backup-verify', 'library-add', 'library-list', 'library-remove', 'album-add', 'album-list', 'album-remove', 'help')]
    [string]$Command = 'help',

    [string]$Source,

    [ValidateRange(1024, 65535)]
    [int]$Port = 8910,

    [ValidateRange(1024, 65535)]
    [int]$ReviewPort = 8910,

    [string]$DataRoot,

    [string]$SfwDestination,

    [string]$NsfwDestination,

    [string]$BackupPath,

    [string]$InputPath,

    [string]$FileExtension,

    [string]$Library,

    [string]$LibraryPath,

    [string]$AlbumName,

    [string]$AlbumPath,

    [string]$Model = 'gemma3:12b',

    [string]$OllamaUri = 'http://127.0.0.1:11434',

    [string]$WslDistribution = 'Ubuntu',

    [string]$CatalogPath = '~/.local/share/image-library/catalog.sqlite3',

    [ValidateSet('active', 'archived', 'all')]
    [string]$Scope = 'active',

    [ValidateSet('uncategorized', 'categorized', 'all')]
    [string]$Classification = 'uncategorized',

    [string]$TargetPath,

    [string]$OutputCategory,

    [ValidateSet('uncategorized', 'categorized', 'all')]
    [string]$OutputClassification = 'categorized',

    [string[]]$Sha,

    [string]$PlanPath,

    [string]$OutputPath,

    [string]$FfmpegPath,

    [Parameter(DontShow)]
    [string]$RuntimeRootOverride,

    [Parameter(DontShow)]
    [string]$ReviewSourceRoot,

    [Parameter(DontShow)]
    [string]$ReviewSourceIdentity,

    [Parameter(DontShow)]
    [string]$ReviewAlbumRegistryPath,

    [Parameter(DontShow)]
    [switch]$PreviewTotalLimit,

    [ValidateRange('NonNegative')]
    [long]$Limit = 20,

    [ValidateRange(10, 3600)]
    [int]$TimeoutSeconds = 300,

    [ValidateRange(1024, 4000)]
    [int]$OcrMaxSide = 2560,

    [ValidateRange(2048, 14336)]
    [int]$OcrGpuMemoryLimitMiB = 8192,

    [ValidateSet('auto', 'four_way')]
    [string]$OcrOrientationMode = 'auto',

    [ValidateSet('all', 'suspect')]
    [string]$OcrSelection = 'all',

    [ValidateSet('auto', 'original', 'hq_cache')]
    [string]$OcrInputQuality = 'auto',

    [string]$OcrSidecarRoot,

    [ValidateRange(512, 14336)]
    [int]$SafetyGpuMemoryLimitMiB = 4096,

    [ValidateRange(0, 7)]
    [int]$MaxDistance = 6,

    [switch]$IncludeArtwork,

    [switch]$Full,
    [switch]$Force,
    [switch]$Random,
    [switch]$Open,
    [Parameter(ValueFromRemainingArguments)]
    [string[]]$PluginArguments
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# The WSL review server reads captured PowerShell stdout and stderr as UTF-8.
if ($IsWindows -and ([Console]::IsOutputRedirected -or [Console]::IsErrorRedirected)) {
    [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
}

function Invoke-ImageLibraryRelay {
    param(
        [Parameter(Mandatory)]
        [string]$PowerShellPath,

        [Parameter(Mandatory)]
        [string]$ScriptPath,

        [Parameter(Mandatory)]
        [hashtable]$Parameters
    )

    $normalizedParameters = @{}
    foreach ($parameter in $Parameters.GetEnumerator()) {
        $normalizedParameters[$parameter.Key] = if ($parameter.Value -is [System.Management.Automation.SwitchParameter]) {
            [bool]$parameter.Value.IsPresent
        }
        else {
            $parameter.Value
        }
    }

    $relayPayload = @{
        ScriptPath = $ScriptPath
        Parameters = $normalizedParameters
    } | ConvertTo-Json -Depth 8 -Compress
    $relayPayloadBase64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($relayPayload))
    $payloadVariableName = 'IMAGE_LIBRARY_RELAY_PAYLOAD'
    $previousPayload = [Environment]::GetEnvironmentVariable($payloadVariableName, 'Process')
    $previousWslEnv = [Environment]::GetEnvironmentVariable('WSLENV', 'Process')
    $relayCommand = @'
$payloadJson = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($env:IMAGE_LIBRARY_RELAY_PAYLOAD))
$payload = $payloadJson | ConvertFrom-Json -AsHashtable
$scriptPath = $payload.ScriptPath
$parameters = $payload.Parameters
& $scriptPath @parameters
exit $LASTEXITCODE
'@
    try {
        [Environment]::SetEnvironmentVariable($payloadVariableName, $relayPayloadBase64, 'Process')
        if ($IsLinux) {
            $relayWslEnvEntry = "$payloadVariableName/w"
            $nextWslEnv = if ($previousWslEnv) {
                "$previousWslEnv`:$relayWslEnvEntry"
            }
            else {
                $relayWslEnvEntry
            }
            [Environment]::SetEnvironmentVariable('WSLENV', $nextWslEnv, 'Process')
        }
        & $PowerShellPath -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command $relayCommand
        exit $LASTEXITCODE
    }
    finally {
        [Environment]::SetEnvironmentVariable($payloadVariableName, $previousPayload, 'Process')
        if ($IsLinux) {
            [Environment]::SetEnvironmentVariable('WSLENV', $previousWslEnv, 'Process')
        }
    }
}

if ($IsLinux -and $Command -eq 'plugin') {
    & python3 (Join-Path $PSScriptRoot 'wsl/cli.py') plugin @PluginArguments
    exit $LASTEXITCODE
}

if ($IsLinux) {
    $windowsPowerShell = Get-Command pwsh.exe -ErrorAction SilentlyContinue
    $wslPath = Get-Command wslpath -ErrorAction SilentlyContinue
    if (-not $windowsPowerShell -or -not $wslPath) {
        throw '从 WSL 原生执行需要 Windows pwsh.exe 和 wslpath。'
    }

    $windowsScriptPath = (& $wslPath.Source -w $PSCommandPath).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $windowsScriptPath) {
        throw "无法转换主脚本路径：$PSCommandPath"
    }

    $runtimePath = $RuntimeRootOverride
    if (-not $runtimePath) {
        $runtimePath = [Environment]::GetEnvironmentVariable('IMAGE_LIBRARY_RUNTIME_ROOT', 'Process')
    }
    if (-not $runtimePath) {
        $runtimePath = Join-Path $PSScriptRoot '.runtime'
    }
    $windowsRuntimePath = if ($runtimePath -match '^[A-Za-z]:[\\/]') {
        $runtimePath
    }
    else {
        (& $wslPath.Source -w $runtimePath).Trim()
    }

    $relayParameters = @{}
    foreach ($parameter in $PSBoundParameters.GetEnumerator()) {
        if ($parameter.Key -ne 'RuntimeRootOverride') {
            $relayParameters[$parameter.Key] = $parameter.Value
        }
    }
    $relayParameters['RuntimeRootOverride'] = $windowsRuntimePath
    Invoke-ImageLibraryRelay `
        -PowerShellPath $windowsPowerShell.Source `
        -ScriptPath $windowsScriptPath `
        -Parameters $relayParameters
}

$script:ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$runtimeOverride = if ($RuntimeRootOverride) {
    $RuntimeRootOverride
}
elseif ([Environment]::GetEnvironmentVariable('IMAGE_LIBRARY_RUNTIME_ROOT', 'Process')) {
    [Environment]::GetEnvironmentVariable('IMAGE_LIBRARY_RUNTIME_ROOT', 'Process')
}
else {
    $null
}
$script:RuntimeRoot = if ($runtimeOverride) {
    [System.IO.Path]::GetFullPath($runtimeOverride)
}
elseif ($IsWindows -and -not (Test-Path -LiteralPath (Join-Path $script:ProjectRoot '.runtime'))) {
    Join-Path $env:LOCALAPPDATA 'image-library/runtime'
}
else {
    Join-Path $script:ProjectRoot '.runtime'
}
$script:AuditRoot = Join-Path $script:RuntimeRoot 'audit'
$script:TaxonomyFile = Join-Path $script:ProjectRoot 'config/taxonomy.json'
if (-not (Test-Path -LiteralPath $script:TaxonomyFile -PathType Leaf)) {
    throw "缺少分类标签定义：$script:TaxonomyFile"
}

function Write-Step {
    param([Parameter(Mandatory)][string]$Message)
    Write-Host "[image-library] $Message" -ForegroundColor Cyan
}

function Write-Ok {
    param([Parameter(Mandatory)][string]$Message)
    Write-Host "  OK  $Message" -ForegroundColor Green
}

function Write-JsonAtomic {
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][object]$Value,
        [ValidateRange(2, 100)][int]$Depth = 15
    )

    $parent = Split-Path -Parent $Path
    if ($parent -and -not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    $temporaryPath = Join-Path $parent ('.' + [System.IO.Path]::GetFileName($Path) + '.' + [Guid]::NewGuid().ToString('N') + '.tmp')
    try {
        $content = ($Value | ConvertTo-Json -Depth $Depth) + [Environment]::NewLine
        [System.IO.File]::WriteAllText($temporaryPath, $content, [System.Text.UTF8Encoding]::new($false))
        [System.IO.File]::Move($temporaryPath, $Path, $true)
    }
    finally {
        if (Test-Path -LiteralPath $temporaryPath -PathType Leaf) {
            Remove-Item -LiteralPath $temporaryPath -Force
        }
    }
}

function Get-LocalOllamaEndpoint {
    try {
        $endpoint = [System.Uri]::new($OllamaUri, [System.UriKind]::Absolute)
    }
    catch {
        throw "OllamaUri 不是有效的绝对 URI：$OllamaUri"
    }

    if ($endpoint.Scheme -ne 'http' -or $endpoint.UserInfo -or $endpoint.Query -or $endpoint.Fragment) {
        throw 'OllamaUri 必须是无凭据、无查询参数的本机 HTTP 地址。'
    }

    $isLoopback = $endpoint.Host -ieq 'localhost'
    $ipAddress = $null
    if ([System.Net.IPAddress]::TryParse($endpoint.Host, [ref]$ipAddress)) {
        $isLoopback = [System.Net.IPAddress]::IsLoopback($ipAddress)
    }
    if (-not $isLoopback) {
        throw "为防止图片上传，OllamaUri 只允许 loopback 地址：$($endpoint.Host)"
    }

    return $endpoint.AbsoluteUri.TrimEnd('/')
}

function Invoke-LocalOllamaRequest {
    param(
        [Parameter(Mandatory)][ValidateSet('Get', 'Post')][string]$Method,
        [Parameter(Mandatory)][string]$Path,
        [object]$Body
    )

    $endpoint = Get-LocalOllamaEndpoint
    $parameters = @{
        Uri        = $endpoint + $Path
        Method     = $Method
        TimeoutSec = $TimeoutSeconds
        NoProxy    = $true
    }
    if ($PSBoundParameters.ContainsKey('Body')) {
        $parameters.ContentType = 'application/json; charset=utf-8'
        $parameters.Body = $Body | ConvertTo-Json -Depth 15 -Compress
    }

    try {
        return Invoke-RestMethod @parameters
    }
    catch {
        throw "本地 Ollama 请求失败（$Method $Path）：$($_.Exception.Message)"
    }
}

function Wait-LocalOllamaReady {
    param([ValidateRange(1, 120)][int]$StartupTimeoutSeconds = 30)

    $endpoint = Get-LocalOllamaEndpoint
    $versionUri = $endpoint + '/api/version'
    try {
        return Invoke-RestMethod -Uri $versionUri -Method Get -TimeoutSec 5 -NoProxy -ErrorAction Stop
    }
    catch {
        # A stopped WSL VM can race with the first Ollama request. Wake it below.
    }

    if ($WslDistribution -notmatch '^[A-Za-z0-9._-]+$') {
        throw "WSL 发行版名称包含不支持的字符：$WslDistribution"
    }
    if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
        throw "本地 Ollama 不可达，且未找到 wsl.exe：$versionUri"
    }

    Write-Step "本地 Ollama 尚未就绪；正在唤醒 WSL：$WslDistribution"
    $wakeOutput = (& wsl.exe -d $WslDistribution -- true 2>&1 | Out-String).Trim()
    if ($LASTEXITCODE -ne 0) {
        throw "无法唤醒 WSL 发行版 $WslDistribution：$wakeOutput"
    }

    $deadline = [DateTime]::UtcNow.AddSeconds($StartupTimeoutSeconds)
    $automaticStartDeadline = [DateTime]::UtcNow.AddSeconds([Math]::Min(10, $StartupTimeoutSeconds))
    do {
        try {
            $version = Invoke-RestMethod -Uri $versionUri -Method Get -TimeoutSec 5 -NoProxy -ErrorAction Stop
            Write-Ok "WSL Ollama 已就绪：$($version.version)"
            return $version
        }
        catch {
            Start-Sleep -Milliseconds 500
        }
    } while ([DateTime]::UtcNow -lt $automaticStartDeadline)

    $serviceState = (& wsl.exe -d $WslDistribution -- systemctl is-active ollama 2>&1 | Out-String).Trim()
    if ($serviceState -ne 'active') {
        Write-Step 'ollama.service 未自动启动；正在通过 WSL root 启动固定的本地服务。'
        $startOutput = (& wsl.exe -d $WslDistribution -u root -- systemctl start ollama 2>&1 | Out-String).Trim()
        if ($LASTEXITCODE -ne 0) {
            throw "无法启动 WSL ollama.service：$startOutput"
        }
    }

    do {
        try {
            $version = Invoke-RestMethod -Uri $versionUri -Method Get -TimeoutSec 5 -NoProxy -ErrorAction Stop
            Write-Ok "WSL Ollama 已就绪：$($version.version)"
            return $version
        }
        catch {
            Start-Sleep -Milliseconds 500
        }
    } while ([DateTime]::UtcNow -lt $deadline)

    $serviceState = (& wsl.exe -d $WslDistribution -- systemctl is-active ollama 2>&1 | Out-String).Trim()
    throw "已启动 WSL ollama.service，但 $StartupTimeoutSeconds 秒内本地 API 仍不可达：$versionUri；服务状态：$serviceState"
}

function Assert-LocalVisionBackend {
    $version = Wait-LocalOllamaReady
    $tags = Invoke-LocalOllamaRequest -Method Get -Path '/api/tags'
    $available = @($tags.models | ForEach-Object { [string]$_.name })
    if ($Model -notin $available) {
        throw "本地 Ollama 没有模型 $Model。现有模型：$($available -join ', ')"
    }

    $details = Invoke-LocalOllamaRequest -Method Post -Path '/api/show' -Body @{ model = $Model }
    $capabilities = @($details.capabilities | ForEach-Object { [string]$_ })
    if ('vision' -notin $capabilities) {
        throw "模型 $Model 不支持图像输入。能力：$($capabilities -join ', ')"
    }

    $modelRecord = @($tags.models | Where-Object { $_.name -eq $Model })[0]
    return [pscustomobject]@{
        endpoint     = Get-LocalOllamaEndpoint
        version      = [string]$version.version
        model        = $Model
        modelDigest  = [string]$modelRecord.digest
        modelBytes   = [Int64]$modelRecord.size
        capabilities = $capabilities
    }
}

function Get-WindowsCorePython {
    Join-Path $env:LOCALAPPDATA 'image-library/venv/Scripts/python.exe'
}

function Invoke-CoreCommand {
    param([Parameter(Mandatory)][string]$Action)

    $python = Get-WindowsCorePython
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
        throw '找不到 Windows 核心环境，请先运行 windows-setup。'
    }
    $arguments = @('--distribution', $WslDistribution, $Action, '--runtime-root', $script:RuntimeRoot)
    if ($Action -in @('start', 'stop')) {
        $listenPort = if ($script:WindowsPortSpecified) { $Port } else { $ReviewPort }
        $arguments += @('--port', $listenPort)
    }
    if ($Action -eq 'start') {
        $arguments += '--wsl-workers'
        $options = @{
            '--data-root' = $DataRoot
            '--library' = $Library
            '--source-root' = $ReviewSourceRoot
            '--source-identity' = $ReviewSourceIdentity
            '--album-registry-path' = $ReviewAlbumRegistryPath
            '--ffmpeg-path' = $FfmpegPath
            '--ollama-uri' = $OllamaUri
            '--model' = $Model
        }
        foreach ($option in $options.GetEnumerator()) {
            if ($option.Value) {
                $arguments += @($option.Key, $option.Value)
            }
        }
        if ($Open) { $arguments += '--open' }
    }
    elseif ($Action -eq 'init' -and $Source) {
        $arguments += @('--source', $Source)
    }
    elseif ($Action -eq 'backup') {
        if ($DataRoot) { $arguments += @('--data-root', $DataRoot) }
        if ($Library) { $arguments += @('--library', $Library) }
    }
    elseif ($Action -eq 'backup-verify' -and $BackupPath) {
        $arguments += $BackupPath
    }
    elseif ($Action -like 'library-*' -or $Action -like 'album-*') {
        if ($Action -like 'library-*') {
            if ($Library -and $Action -ne 'library-list') { $arguments += @('--name', $Library) }
            if ($LibraryPath -and $Action -eq 'library-add') { $arguments += @('--path', $LibraryPath) }
        }
        else {
            if ($Library) { $arguments += @('--library', $Library) }
            if ($AlbumName -and $Action -ne 'album-list') { $arguments += @('--name', $AlbumName) }
            if ($AlbumPath -and $Action -eq 'album-add') { $arguments += @('--path', $AlbumPath) }
        }
        if ($Force -and $Action -like '*-add') { $arguments += '--force' }
    }
    & $python (Join-Path $script:ProjectRoot 'wsl/cli.py') @arguments
    exit $LASTEXITCODE
}

function Invoke-WslDoctor {
    if ($WslDistribution -notmatch '^[A-Za-z0-9._-]+$') {
        throw "WSL 发行版名称包含不支持的字符：$WslDistribution"
    }
    if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
        throw '未找到 wsl.exe。'
    }

    Write-Step "检查 WSL 本地视觉后端：$WslDistribution"
    Wait-LocalOllamaReady | Out-Null
    $serviceState = (& wsl.exe -d $WslDistribution -- systemctl is-active ollama 2>&1 | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or $serviceState -ne 'active') {
        throw "WSL 中的 ollama.service 未运行：$serviceState"
    }
    Write-Ok 'WSL ollama.service 正在运行'

    $gpu = (& wsl.exe -d $WslDistribution -- nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>&1 | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $gpu) {
        throw "WSL 无法访问 NVIDIA GPU：$gpu"
    }
    Write-Ok "GPU 可用：$gpu"

    $ffmpeg = @(& wsl.exe -d $WslDistribution -- ffmpeg -version 2>&1)
    if ($LASTEXITCODE -ne 0 -or $ffmpeg.Count -eq 0) {
        throw "WSL FFmpeg 不可用：$(($ffmpeg | Out-String).Trim())"
    }
    Write-Ok "本地图像预处理可用：$($ffmpeg[0])"

    $heifDecoders = @(& wsl.exe -d $WslDistribution -- heif-convert --list-decoders 2>&1)
    if ($LASTEXITCODE -ne 0 -or ($heifDecoders -join "`n") -notmatch 'HEIC decoders:') {
        throw "WSL libheif/HEIC 解码器不可用：$(($heifDecoders | Out-String).Trim())"
    }
    Write-Ok 'HEIC 主图解码可用：libheif/heif-convert'

    $heifThumbnailer = @(& wsl.exe -d $WslDistribution -- bash -lc 'command -v heif-thumbnailer' 2>&1)
    if ($LASTEXITCODE -ne 0 -or -not (($heifThumbnailer | Out-String).Trim())) {
        throw 'WSL HEIC 缩略图回退不可用：heif-thumbnailer'
    }
    Write-Ok 'HEIC 辅助图异常回退可用：heif-thumbnailer'

    $backend = Assert-LocalVisionBackend
    Write-Ok "Ollama $($backend.version)：$($backend.endpoint)"
    Write-Ok "视觉模型：$($backend.model)（$([Math]::Round($backend.modelBytes / 1GB, 1)) GiB）"
    Write-Step 'WSL 本地视觉后端检查通过；请求只允许发送到 loopback。'
}

function Show-Help {
    @'
本地图片资料库命令

  .\image-library.ps1 init -Source "D:\Pictures"
  .\image-library.ps1 snapshot
  .\image-library.ps1 verify
  .\image-library.ps1 wsl-doctor [-WslDistribution Ubuntu] [-Model gemma3:12b]
  .\image-library.ps1 backup
  .\image-library.ps1 backup-verify -BackupPath ".runtime\backups\image-library-backup-YYYYMMDD-HHMMSS.zip"
  .\image-library.ps1 review-ui [-ReviewPort 8910] [-Open]
  .\image-library.ps1 windows-setup
  .\image-library.ps1 start-windows [-DataRoot <目录>] [-Port 8910] [-Open]
  .\image-library.ps1 plugin list
  .\image-library.ps1 plugin install <插件 ID> [--dry-run]
  .\image-library.ps1 plugin use <能力> <插件 ID...>
  .\image-library.ps1 review-stop [-Port 8910]
  .\image-library.ps1 library-add -Library "iphone16" -LibraryPath "\\wsl.localhost\Ubuntu\home\user\Pictures\iphone16"
  .\image-library.ps1 library-list
  .\image-library.ps1 library-remove -Library "iphone16"
  .\image-library.ps1 album-add -AlbumName "手机相册" -AlbumPath "DCIM/Camera"
  .\image-library.ps1 album-list
  .\image-library.ps1 album-remove -AlbumName "手机相册"

安全约定：
  - backup 只打包 SQLite 一致快照、配置、注册表和审计清单；不含密码、缩略图和缓存。
  - backup-verify 逐文件核对大小和 SHA-256；校验失败会以错误退出。
  - review-ui 只监听 127.0.0.1；可通过、纠正、暂缓或撤销人工决定，并按 SHA-256 复用。
  - 人工标准单独保存在 SQLite，保留模型原始结果和不可变的操作历史；不会修改原图。
  - Library 选择已注册的独立图片库；扫描、队列、相册视图和预览按来源隔离。
  - library-remove 只删除名称映射，不删除图片、SQLite 历史或预览。
  - album-add 只注册图片源内的相对目录名称；预览页可在“全部相册”和命名相册之间切换。
  - album-remove 只删除 .runtime 中的名称映射，不删除目录或图片。
'@ | Write-Host
}

$script:WindowsPortSpecified = $PSBoundParameters.ContainsKey('Port')
try {
    switch ($Command) {
        'windows-setup' {
            & py -3.13 (Join-Path $script:ProjectRoot 'wsl/cli.py') setup
            exit $LASTEXITCODE
        }
        'start-windows' {
            Invoke-CoreCommand start
        }
        'plugin' {
            $python = Get-WindowsCorePython
            if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
                throw '找不到 Windows 核心环境，请先运行 windows-setup。'
            }
            & $python (Join-Path $script:ProjectRoot 'wsl/cli.py') --distribution $WslDistribution plugin @PluginArguments
            exit $LASTEXITCODE
        }
        'init' {
            Invoke-CoreCommand init
        }
        'snapshot' {
            Invoke-CoreCommand snapshot
        }
        'verify' {
            Invoke-CoreCommand verify
        }
        'wsl-doctor' {
            Invoke-WslDoctor
        }
        'backup' {
            Invoke-CoreCommand backup
        }
        'backup-verify' {
            Invoke-CoreCommand backup-verify
        }
        'review-ui' {
            Invoke-CoreCommand start
        }
        'review-stop' {
            Invoke-CoreCommand stop
        }
        'library-add' {
            Invoke-CoreCommand library-add
        }
        'library-list' {
            Invoke-CoreCommand library-list
        }
        'library-remove' {
            Invoke-CoreCommand library-remove
        }
        'album-add' {
            Invoke-CoreCommand album-add
        }
        'album-list' {
            Invoke-CoreCommand album-list
        }
        'album-remove' {
            Invoke-CoreCommand album-remove
        }
        'help' {
            Show-Help
        }
    }
}
catch [System.OperationCanceledException] {
    Write-Host "[image-library] $($_.Exception.Message) 已完成的检查点仍保留。" -ForegroundColor Yellow
    exit 130
}
catch {
    Write-Host "[image-library] ERROR: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}

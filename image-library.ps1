#requires -Version 7.2

[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet('init', 'doctor', 'snapshot', 'verify', 'pull', 'start', 'stop', 'status', 'index', 'classify', 'nsfw', 'faces', 'review-copy', 'review-ui', 'review-stop', 'wsl-doctor', 'wsl-classify', 'wd-tagger', 'joycaption-install', 'joycaption', 'ram-install', 'ram-tagger', 'text-scan-install', 'text-scan', 'text-semantics', 'text-pipeline', 'semantic-models-download', 'photo-safety-install', 'photo-safety', 'nudenet-scan', 'marqo-nsfw', 'catalog-scan', 'catalog-status', 'catalog-export', 'catalog-preview', 'backup', 'backup-verify', 'metadata-scan', 'hash-scan', 'duplicate-report', 'archive-execute', 'archive-restore', 'archive-migrate-plan', 'archive-migrate-execute', 'output-copy-plan', 'output-copy-execute', 'sensitivity-report', 'library-add', 'library-list', 'library-remove', 'album-add', 'album-list', 'album-remove', 'logs', 'credentials', 'test', 'help')]
    [string]$Command = 'help',

    [string]$Source,

    [ValidateRange(1024, 65535)]
    [int]$Port = 2342,

    [ValidateRange(1024, 65535)]
    [int]$ReviewPort = 8910,

    [string]$Subfolder,

    [string[]]$FacePath,

    [string]$Filter,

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
    [switch]$SkipPreview,

    [Parameter(DontShow)]
    [switch]$PreviewTotalLimit,

    [ValidateRange('NonNegative')]
    [long]$Limit = 20,

    [ValidateRange(10, 3600)]
    [int]$TimeoutSeconds = 300,

    [ValidateRange(1, 4)]
    [int]$PipelineDepth = 2,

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

    [int]$BatchId,

    [int[]]$ItemId,

    [switch]$IncludeArtwork,

    [switch]$Full,
    [switch]$Force,
    [switch]$RetryErrors,
    [switch]$Random,
    [switch]$EnableFacesUi,
    [switch]$Follow,
    [switch]$Open,
    [switch]$ShowPassword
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

if ($IsWindows -and $PSCommandPath -notmatch '^\\\\wsl(?:\.localhost|\$)\\') {
    if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
        throw '未找到 wsl.exe，无法定位 image-library 的 WSL 工作副本。'
    }

    $linuxWorktree = [Environment]::GetEnvironmentVariable('IMAGE_LIBRARY_WORKTREE', 'Process')
    if (-not $linuxWorktree) {
        $linuxHome = (& wsl.exe -d $WslDistribution -- bash -lc 'printf "%s" "$HOME"').Trim()
        if ($LASTEXITCODE -ne 0 -or -not $linuxHome) {
            throw "无法读取 WSL/$WslDistribution 的 HOME。"
        }
        $linuxWorktree = "$linuxHome/Developer/image-library"
    }

    & wsl.exe -d $WslDistribution -- test -f "$linuxWorktree/image-library.ps1"
    if ($LASTEXITCODE -ne 0) {
        throw "WSL image-library 工作副本不存在：$linuxWorktree"
    }
    $windowsScriptPath = (& wsl.exe -d $WslDistribution -- wslpath -w "$linuxWorktree/image-library.ps1").Trim()
    if ($LASTEXITCODE -ne 0 -or -not $windowsScriptPath) {
        throw "无法把 WSL 工作副本转换为 Windows 路径：$linuxWorktree"
    }

    $relayParameters = @{}
    foreach ($parameter in $PSBoundParameters.GetEnumerator()) {
        if ($parameter.Key -ne 'RuntimeRootOverride') {
            $relayParameters[$parameter.Key] = $parameter.Value
        }
    }
    $relayParameters['RuntimeRootOverride'] = if ($RuntimeRootOverride) {
        $RuntimeRootOverride
    }
    else {
        Join-Path $PSScriptRoot '.runtime'
    }

    Invoke-ImageLibraryRelay `
        -PowerShellPath (Get-Command pwsh).Source `
        -ScriptPath $windowsScriptPath `
        -Parameters $relayParameters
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
        $runtimePath = Get-ChildItem -LiteralPath '/mnt' -Directory -ErrorAction SilentlyContinue |
            ForEach-Object { Join-Path $_.FullName 'Developer/image-library/.runtime' } |
            Where-Object { Test-Path -LiteralPath $_ -PathType Container } |
            Select-Object -First 1
    }
    if (-not $runtimePath) {
        throw '无法自动定位 Windows .runtime；请从 Windows 仓库入口执行，或设置 IMAGE_LIBRARY_RUNTIME_ROOT。'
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
$script:ComposeFile = Join-Path $script:ProjectRoot 'compose.yaml'
$script:GatewayConfigFile = Join-Path $script:ProjectRoot 'nginx.conf'
$runtimeOverride = if ($RuntimeRootOverride) {
    $RuntimeRootOverride
}
elseif ([Environment]::GetEnvironmentVariable('IMAGE_LIBRARY_RUNTIME_ROOT', 'Process')) {
    [Environment]::GetEnvironmentVariable('IMAGE_LIBRARY_RUNTIME_ROOT', 'Process')
}
elseif ($IsWindows -and $PSCommandPath -match '^\\\\wsl(?:\.localhost|\$)\\') {
    Get-PSDrive -PSProvider FileSystem |
        ForEach-Object { Join-Path $_.Root 'Developer/image-library/.runtime' } |
        Where-Object {
            (Test-Path -LiteralPath $_ -PathType Container) -and
            (Test-Path -LiteralPath (Join-Path $_ 'runtime.env') -PathType Leaf)
        } |
        Select-Object -First 1
}
else {
    $null
}
$script:RuntimeRoot = if ($runtimeOverride) {
    [System.IO.Path]::GetFullPath($runtimeOverride)
}
else {
    Join-Path $script:ProjectRoot '.runtime'
}
$script:RuntimeEnvFile = Join-Path $script:RuntimeRoot 'runtime.env'
$script:StorageRoot = Join-Path $script:RuntimeRoot 'storage'
$script:SecretsRoot = Join-Path $script:RuntimeRoot 'secrets'
$script:AuditRoot = Join-Path $script:RuntimeRoot 'audit'
$script:BaselineFile = Join-Path $script:AuditRoot 'source-baseline.json'
$script:ReviewSplitManifestFile = Join-Path $script:AuditRoot 'review-split-latest.json'
$script:WslClassificationManifestFile = Join-Path $script:AuditRoot 'wsl-classification-latest.json'
$script:CatalogManifestRoot = Join-Path $script:AuditRoot 'manifests'
$script:VisionCacheRoot = Join-Path $script:RuntimeRoot 'cache/vision'
$script:PreviewRoot = Join-Path $script:RuntimeRoot 'preview'
$script:AlbumRegistryFile = Join-Path $script:RuntimeRoot 'albums.json'
$script:LibraryRegistryFile = Join-Path $script:RuntimeRoot 'libraries.json'
$script:WslCatalogScript = Join-Path $script:ProjectRoot 'wsl/catalog.py'
$script:WslCatalogBackupScript = Join-Path $script:ProjectRoot 'wsl/catalog_backup.py'
$script:WslMetadataScannerScript = Join-Path $script:ProjectRoot 'wsl/metadata_scanner.py'
$script:WslPerceptualHashScript = Join-Path $script:ProjectRoot 'wsl/perceptual_hash.py'
$script:WslArchiverScript = Join-Path $script:ProjectRoot 'wsl/archiver.py'
$script:WslCopierScript = Join-Path $script:ProjectRoot 'wsl/copier.py'
$script:WslFusionScript = Join-Path $script:ProjectRoot 'wsl/sensitivity_fusion.py'
$script:WslHeifDecodeScript = Join-Path $script:ProjectRoot 'wsl/heif_decode.py'
$script:WslWdTaggerScript = Join-Path $script:ProjectRoot 'wsl/wd_tagger.py'
$script:WslJoyCaptionScript = Join-Path $script:ProjectRoot 'wsl/joycaption.py'
$script:WslJoyCaptionInstallScript = Join-Path $script:ProjectRoot 'wsl/install_joycaption.sh'
$script:WslRamTaggerScript = Join-Path $script:ProjectRoot 'wsl/ram_tagger.py'
$script:WslRamInstallScript = Join-Path $script:ProjectRoot 'wsl/install_ram_plus.sh'
$script:WslTextScannerScript = Join-Path $script:ProjectRoot 'wsl/text_scanner.py'
$script:WslTextSemanticsScript = Join-Path $script:ProjectRoot 'wsl/text_semantics.py'
$script:WslTextScannerInstallScript = Join-Path $script:ProjectRoot 'wsl/install_text_scan.sh'
$script:WslSemanticModelDownloadScript = Join-Path $script:ProjectRoot 'wsl/download_semantic_models.sh'
$script:WslPhotoSafetyScript = Join-Path $script:ProjectRoot 'wsl/photo_safety_scanner.py'
$script:WslPhotoSafetyInstallScript = Join-Path $script:ProjectRoot 'wsl/install_photo_safety.sh'
$script:TextScanRulesFile = Join-Path $script:ProjectRoot 'config/text_scan_rules.json'
$script:TextScanOutputRoot = Join-Path $script:RuntimeRoot 'analysis/text-scan'
$script:WslReviewServerScript = Join-Path $script:ProjectRoot 'wsl/review_server.py'
$script:WindowsReviewProxyScript = Join-Path $script:ProjectRoot 'windows/review_proxy.py'
$script:LegacyAssetsRoot = Join-Path $script:ProjectRoot 'archive/review-ui-v1'
$script:V2AssetsRoot = Join-Path $script:ProjectRoot 'review-ui-v2'
$script:ReviewServerStateFile = Join-Path $script:RuntimeRoot 'review-server.json'
$script:TaxonomyFile = Join-Path $script:ProjectRoot 'config/taxonomy.json'
$script:VisionExtensions = @('.avif', '.bmp', '.gif', '.heic', '.heif', '.jpe', '.jpeg', '.jpg', '.png', '.tif', '.tiff', '.webp')
$script:DefaultVisionPreprocessingVersion = 1
$script:HeifVisionPreprocessingVersion = 2
if (-not (Test-Path -LiteralPath $script:TaxonomyFile -PathType Leaf)) {
    throw "缺少分类标签定义：$script:TaxonomyFile"
}
$script:VisionTagEnums = Get-Content -LiteralPath $script:TaxonomyFile -Raw | ConvertFrom-Json
$script:AdminSecretFile = Join-Path $script:SecretsRoot 'admin_password.txt'
$script:DbSecretFile = Join-Path $script:SecretsRoot 'db_password.txt'
$script:DbRootSecretFile = Join-Path $script:SecretsRoot 'db_root_password.txt'
$script:OptionsFile = Join-Path $script:StorageRoot 'config/options.yml'
$script:PhotoPrismImage = 'photoprism/photoprism:260728@sha256:95864222022316a4372f2969151d18710a7533112b43a2b0da22f509f008fbac'
$script:MariaDbImage = 'mariadb:12.3@sha256:759869cb6f003234a95c6384cdee245b4bce7de26913fe607a8110362c0c007d'
$script:GatewayImage = 'nginx:1.30.4-alpine@sha256:97d490c12ba55b4946b01546d1c3ed324e8d41ab1c9fcb2a616aa470620e5b46'
$script:DatabaseVolumeName = 'image-library-database'
$script:DockerCommand = $null

function Write-Step {
    param([Parameter(Mandatory)][string]$Message)
    Write-Host "[image-library] $Message" -ForegroundColor Cyan
}

function Write-Ok {
    param([Parameter(Mandatory)][string]$Message)
    Write-Host "  OK  $Message" -ForegroundColor Green
}

function Write-Utf8NoBom {
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][string]$Content
    )

    $parent = Split-Path -Parent $Path
    if ($parent -and -not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }

    [System.IO.File]::WriteAllText($Path, $Content, [System.Text.UTF8Encoding]::new($false))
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

function New-SecureSecret {
    $bytes = [byte[]]::new(32)
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $rng.GetBytes($bytes)
    }
    finally {
        $rng.Dispose()
    }

    return [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

function Get-CanonicalDirectory {
    param([Parameter(Mandatory)][string]$Path)

    if (-not (Test-Path -LiteralPath $Path -PathType Container)) {
        throw "图片源目录不存在或不是目录：$Path"
    }

    return (Get-Item -LiteralPath $Path).FullName.TrimEnd(
        [System.IO.Path]::DirectorySeparatorChar,
        [System.IO.Path]::AltDirectorySeparatorChar
    )
}

function Test-PathWithin {
    param(
        [Parameter(Mandatory)][string]$Candidate,
        [Parameter(Mandatory)][string]$Parent
    )

    $candidateFull = [System.IO.Path]::GetFullPath($Candidate).TrimEnd('\', '/')
    $parentFull = [System.IO.Path]::GetFullPath($Parent).TrimEnd('\', '/')
    $comparison = if ($IsWindows) {
        [System.StringComparison]::OrdinalIgnoreCase
    }
    else {
        [System.StringComparison]::Ordinal
    }

    if ($candidateFull.Equals($parentFull, $comparison)) {
        return $true
    }

    return $candidateFull.StartsWith($parentFull + [System.IO.Path]::DirectorySeparatorChar, $comparison)
}

function ConvertTo-DotEnvValue {
    param([Parameter(Mandatory)][string]$Value)

    # Compose treats single-quoted .env values literally. Escaping the rare
    # embedded quote keeps spaces, #, $, and Windows drive prefixes intact.
    return "'" + $Value.Replace("'", "\'") + "'"
}

function Read-RuntimeEnv {
    if (-not (Test-Path -LiteralPath $script:RuntimeEnvFile -PathType Leaf)) {
        throw "尚未初始化。请先运行：.\image-library.ps1 init -Source <目录>"
    }

    $values = @{}
    foreach ($line in Get-Content -LiteralPath $script:RuntimeEnvFile) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith('#')) {
            continue
        }

        $separator = $trimmed.IndexOf('=')
        if ($separator -lt 1) {
            continue
        }

        $name = $trimmed.Substring(0, $separator).Trim()
        $value = $trimmed.Substring($separator + 1).Trim()
        if ($value.Length -ge 2 -and $value[0] -eq "'" -and $value[$value.Length - 1] -eq "'") {
            $value = $value.Substring(1, $value.Length - 2).Replace("\'", "'")
        }
        elseif ($value.Length -ge 2 -and $value[0] -eq '"' -and $value[$value.Length - 1] -eq '"') {
            $value = $value.Substring(1, $value.Length - 2)
        }

        $values[$name] = $value
    }

    return $values
}

function Assert-RuntimeInitialized {
    $runtime = Read-RuntimeEnv
    foreach ($required in @(
        $script:StorageRoot,
        $script:SecretsRoot,
        $script:AdminSecretFile,
        $script:DbSecretFile,
        $script:DbRootSecretFile,
        $script:OptionsFile
    )) {
        if (-not (Test-Path -LiteralPath $required)) {
            throw "运行目录不完整，缺少：$required"
        }
    }

    if (-not $runtime.ContainsKey('IMAGE_LIBRARY_SOURCE')) {
        throw 'runtime.env 缺少 IMAGE_LIBRARY_SOURCE。'
    }
    if (-not (Test-Path -LiteralPath $runtime.IMAGE_LIBRARY_SOURCE -PathType Container)) {
        throw "配置的图片源已不可用：$($runtime.IMAGE_LIBRARY_SOURCE)"
    }

    return $runtime
}

function Resolve-DockerCommand {
    $pathCommand = Get-Command docker -ErrorAction SilentlyContinue
    if ($pathCommand) {
        return $pathCommand.Source
    }

    $registryPaths = @(
        'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*'
        'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*'
        'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*'
    )
    $installations = @(Get-ItemProperty -Path $registryPaths -ErrorAction SilentlyContinue |
        Where-Object {
            $_.PSObject.Properties.Name -contains 'DisplayName' -and
            $_.DisplayName -like 'Docker Desktop*'
        })
    foreach ($installation in $installations) {
        if (-not $installation.InstallLocation) {
            continue
        }
        $candidate = Join-Path $installation.InstallLocation 'resources/bin/docker.exe'
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return $candidate
        }
    }

    throw '未找到 Docker。请先安装并启动 Docker Desktop（需要 Docker Compose v2）。'
}

function Test-DockerReady {
    if (-not $script:DockerCommand) {
        $script:DockerCommand = Resolve-DockerCommand
    }

    $dockerBin = Split-Path -Parent $script:DockerCommand
    $pathEntries = @($env:PATH -split [System.IO.Path]::PathSeparator)
    if (-not ($pathEntries | Where-Object { $_.TrimEnd('\', '/') -ieq $dockerBin.TrimEnd('\', '/') })) {
        $env:PATH = $dockerBin + [System.IO.Path]::PathSeparator + $env:PATH
    }

    $serverVersion = & $script:DockerCommand info --format '{{.ServerVersion}}' 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "Docker 命令存在，但引擎未就绪：$serverVersion"
    }

    $composeVersion = & $script:DockerCommand compose version --short 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "Docker Compose v2 不可用：$composeVersion"
    }

    return [pscustomobject]@{
        ServerVersion  = ($serverVersion | Out-String).Trim()
        ComposeVersion = ($composeVersion | Out-String).Trim()
    }
}

function Invoke-Compose {
    param([Parameter(Mandatory)][string[]]$ComposeArguments)

    Assert-RuntimeInitialized | Out-Null
    Test-DockerReady | Out-Null

    $dockerArguments = @(
        'compose',
        '--project-name', 'image-library',
        '--env-file', $script:RuntimeEnvFile,
        '--file', $script:ComposeFile
    ) + $ComposeArguments

    Push-Location $script:ProjectRoot
    try {
        & $script:DockerCommand @dockerArguments
        if ($LASTEXITCODE -ne 0) {
            throw "Docker Compose 命令失败，退出码：$LASTEXITCODE"
        }
    }
    finally {
        Pop-Location
    }
}

function Ensure-DatabaseVolume {
    Test-DockerReady | Out-Null

    & $script:DockerCommand volume inspect $script:DatabaseVolumeName *> $null
    if ($LASTEXITCODE -eq 0) {
        Write-Ok "MariaDB 外部卷存在：$script:DatabaseVolumeName"
        return
    }

    $created = & $script:DockerCommand volume create `
        --label 'app=image-library' `
        --label 'image-library.persistence=database' `
        $script:DatabaseVolumeName 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "无法创建 MariaDB 外部卷：$created"
    }

    Write-Ok "MariaDB 外部卷已创建：$script:DatabaseVolumeName"
}

function Wait-StackReady {
    param(
        [Parameter(Mandatory)][int]$WebPort,
        [ValidateRange(10, 300)][int]$TimeoutSeconds = 120
    )

    Test-DockerReady | Out-Null

    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
    $url = "http://127.0.0.1:$WebPort/"
    $lastProblem = '服务尚未就绪'

    do {
        $gatewayState = (& $script:DockerCommand inspect image-library-gateway-1 --format '{{.State.Status}}' 2>$null | Out-String).Trim()
        $photoPrismState = (& $script:DockerCommand inspect image-library-photoprism-1 --format '{{.State.Status}}' 2>$null | Out-String).Trim()

        if ($gatewayState -eq 'exited' -or $gatewayState -eq 'dead') {
            $gatewayLog = (& $script:DockerCommand logs --tail 30 image-library-gateway-1 2>&1 | Out-String).Trim()
            throw "localhost 网关启动失败：$gatewayLog"
        }

        if ($gatewayState -eq 'running' -and $photoPrismState -eq 'running') {
            try {
                $response = Invoke-WebRequest -UseBasicParsing -Uri $url -TimeoutSec 5
                if ($response.StatusCode -eq 200) {
                    break
                }
                $lastProblem = "Web UI 返回 HTTP $($response.StatusCode)"
            }
            catch {
                $lastProblem = $_.Exception.Message
            }
        }
        else {
            $lastProblem = "gateway=$gatewayState, photoprism=$photoPrismState"
        }

        Start-Sleep -Seconds 2
    } while ([DateTime]::UtcNow -lt $deadline)

    if ([DateTime]::UtcNow -ge $deadline) {
        throw "等待 PhotoPrism 就绪超时：$lastProblem"
    }

    $migrationJson = (& $script:DockerCommand exec image-library-photoprism-1 photoprism migrations status --json 2>$null | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $migrationJson) {
        throw '无法读取 PhotoPrism 数据库迁移状态。'
    }

    try {
        $migrations = @($migrationJson | ConvertFrom-Json)
    }
    catch {
        throw 'PhotoPrism 返回了无法识别的数据库迁移状态。'
    }

    $failed = @($migrations | Where-Object { $_.status -ne 'OK' })
    if ($failed.Count -gt 0) {
        $ids = ($failed.id -join ', ')
        throw "PhotoPrism 有 $($failed.Count) 条数据库迁移未通过：$ids"
    }

    Write-Ok "Web UI 可达，$($migrations.Count) 条数据库迁移全部通过"
}

function Invoke-PhotoPrism {
    param([Parameter(Mandatory)][string[]]$PhotoPrismArguments)

    Invoke-Compose -ComposeArguments (@(
        'exec', '-T', 'photoprism', 'photoprism'
    ) + $PhotoPrismArguments)
}

function Normalize-PhotoPrismSubfolder {
    param([Parameter(Mandatory)][string]$Path)

    $normalized = $Path.Trim().Replace('\', '/').Trim('/')
    if (-not $normalized) {
        throw '子目录不能为空。'
    }
    if ($normalized -match '(^|/)\.\.(/|$)' -or $normalized -match '^[A-Za-z]:' -or $normalized.StartsWith('/')) {
        throw "必须传入图片源之下的相对子目录，不能使用绝对路径或 ..：$Path"
    }

    return $normalized
}

function Get-NormalizedAlbumName {
    if (-not $AlbumName) {
        throw '必须提供 -AlbumName <名称>。'
    }
    $name = $AlbumName.Trim()
    if (-not $name -or $name.Length -gt 80 -or $name -match '[\x00-\x1f\x7f]') {
        throw '相册名称必须是 1–80 个不含控制字符的字符。'
    }
    if ($name -ieq '全部') {
        throw '“全部”是预览页保留名称，请换一个相册名称。'
    }
    return $name
}

function Get-NormalizedLibraryName {
    if (-not $Library) {
        throw '必须提供 -Library <名称>。'
    }
    $name = $Library.Trim()
    if (-not $name -or $name.Length -gt 80 -or $name -match '[\x00-\x1f\x7f]') {
        throw '图片库名称必须是 1–80 个不含控制字符的字符。'
    }
    if ($name -ieq 'default') {
        throw 'default 是默认图片源的保留名称，请换一个名称。'
    }
    return $name
}

function Get-LibraryRegistry {
    if (-not (Test-Path -LiteralPath $script:LibraryRegistryFile -PathType Leaf)) {
        return [pscustomobject]@{ schemaVersion = 1; libraries = @() }
    }
    try {
        $registry = Get-Content -LiteralPath $script:LibraryRegistryFile -Raw | ConvertFrom-Json
    }
    catch {
        throw "无法读取本地图片库注册表：$($_.Exception.Message)"
    }
    if ([int]$registry.schemaVersion -ne 1) {
        throw "不支持的图片库注册表版本：$($registry.schemaVersion)"
    }
    return $registry
}

function Save-LibraryRegistry {
    param([Parameter(Mandatory)][AllowEmptyCollection()][object[]]$Libraries)

    Write-JsonAtomic -Path $script:LibraryRegistryFile -Value ([pscustomobject]@{
        schemaVersion = 1
        updatedAtUtc = [DateTime]::UtcNow.ToString('O')
        libraries = @($Libraries | Sort-Object @{ Expression = { [string]$_.name }; Ascending = $true })
    }) -Depth 6
}

function Register-Library {
    $name = Get-NormalizedLibraryName
    if (-not $LibraryPath) {
        throw 'library-add 必须提供 -LibraryPath <现有图片目录>。'
    }
    $sourceRoot = Get-CanonicalDirectory -Path $LibraryPath
    $directory = Get-Item -LiteralPath $sourceRoot -Force -ErrorAction Stop
    if (-not $directory.PSIsContainer -or ($directory.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw "图片库路径不是安全的普通目录：$LibraryPath"
    }
    if ((Test-PathWithin -Candidate $sourceRoot -Parent $script:ProjectRoot) -or
        (Test-PathWithin -Candidate $script:ProjectRoot -Parent $sourceRoot)) {
        throw '图片库不能位于项目源码目录内，也不能包含项目源码目录。'
    }

    $registry = Get-LibraryRegistry
    $libraries = [System.Collections.Generic.List[object]]::new()
    $existingByName = @($registry.libraries | Where-Object { [string]$_.name -ieq $name })
    if ($existingByName.Count -gt 0 -and -not $Force) {
        throw "图片库名称已注册：$name；如需更新路径请追加 -Force。"
    }
    $duplicatePath = @($registry.libraries | Where-Object {
        ([string]$_.path) -ieq $sourceRoot -and ([string]$_.name) -ine $name
    })
    if ($duplicatePath.Count -gt 0) {
        throw "该目录已经注册为图片库 [$($duplicatePath[0].name)]。"
    }
    foreach ($item in @($registry.libraries)) {
        if ([string]$item.name -ine $name) {
            $libraries.Add($item)
        }
    }
    $libraries.Add([pscustomobject]@{
        name = $name
        path = $sourceRoot
        registeredAtUtc = [DateTime]::UtcNow.ToString('O')
    })
    Save-LibraryRegistry -Libraries @($libraries)
    Write-Step "已注册命名图片库：$name"
    Write-Host "  目录：$sourceRoot"
    Write-Host "  分类：.\image-library.ps1 wsl-classify -Library `"$name`" -Random -Limit 20"
}

function Show-Libraries {
    $runtime = Assert-RuntimeInitialized
    $registry = Get-LibraryRegistry
    Write-Step '可选择的图片库：'
    Write-Host "  default：$((Get-CanonicalDirectory -Path $runtime.IMAGE_LIBRARY_SOURCE))"
    foreach ($item in @($registry.libraries | Sort-Object name)) {
        Write-Host "  $($item.name)：$($item.path)"
    }
}

function Unregister-Library {
    $name = Get-NormalizedLibraryName
    $registry = Get-LibraryRegistry
    $existing = @($registry.libraries | Where-Object { [string]$_.name -ieq $name })
    if ($existing.Count -eq 0) {
        throw "未注册图片库：$name"
    }
    Save-LibraryRegistry -Libraries @($registry.libraries | Where-Object { [string]$_.name -ine $name })
    Write-Step "已移除命名图片库：$($existing[0].name)"
    Write-Host '  只删除名称映射，没有删除图片、SQLite 记录或预览。'
}

function Get-SelectedLibraryContext {
    if ($ReviewSourceRoot) {
        $windowsRoot = if ($ReviewSourceRoot -match '^/mnt/([a-z])(?:/(.*))?$') {
            $Matches[1].ToUpperInvariant() + ':\' + ([string]$Matches[2]).Replace('/', '\')
        } else {
            "\\wsl.localhost\$WslDistribution" + $ReviewSourceRoot.Replace('/', '\')
        }
        return [pscustomobject]@{
            Name = $ReviewSourceIdentity
            IsDefault = $false
            SourceRoot = Get-CanonicalDirectory -Path $windowsRoot
        }
    }
    $runtime = Assert-RuntimeInitialized
    if (-not $Library) {
        return [pscustomobject]@{
            Name = 'default'
            IsDefault = $true
            SourceRoot = Get-CanonicalDirectory -Path $runtime.IMAGE_LIBRARY_SOURCE
        }
    }
    $name = Get-NormalizedLibraryName
    $registry = Get-LibraryRegistry
    $match = @($registry.libraries | Where-Object { [string]$_.name -ieq $name })
    if ($match.Count -eq 0) {
        throw "未注册图片库：$name；请先运行 library-add。"
    }
    return [pscustomobject]@{
        Name = [string]$match[0].name
        IsDefault = $false
        SourceRoot = Get-CanonicalDirectory -Path ([string]$match[0].path)
    }
}

function Get-LibraryStorageKey {
    param([Parameter(Mandatory)][string]$Name)

    $bytes = [System.Text.Encoding]::UTF8.GetBytes($Name.ToLowerInvariant())
    $digest = [Convert]::ToHexString([System.Security.Cryptography.SHA256]::HashData($bytes)).ToLowerInvariant()
    return $digest.Substring(0, 16)
}

function Get-ActiveAlbumRegistryFile {
    if ($ReviewAlbumRegistryPath) {
        if ($ReviewAlbumRegistryPath -match '^/mnt/([a-z])/(.*)$') {
            return $Matches[1].ToUpperInvariant() + ':\' + $Matches[2].Replace('/', '\')
        }
        return "\\wsl.localhost\$WslDistribution" + $ReviewAlbumRegistryPath.Replace('/', '\')
    }
    $context = Get-SelectedLibraryContext
    if ($context.IsDefault) {
        return $script:AlbumRegistryFile
    }
    return Join-Path $script:RuntimeRoot "albums/libraries/$((Get-LibraryStorageKey -Name $context.Name)).json"
}

function Get-ActivePreviewRoot {
    $context = Get-SelectedLibraryContext
    if ($context.IsDefault) {
        return $script:PreviewRoot
    }
    return Join-Path $script:PreviewRoot "libraries/$((Get-LibraryStorageKey -Name $context.Name))"
}

function Get-ActiveCatalogManifestRoot {
    $context = Get-SelectedLibraryContext
    if ($context.IsDefault) {
        return $script:CatalogManifestRoot
    }
    return Join-Path $script:CatalogManifestRoot "libraries/$((Get-LibraryStorageKey -Name $context.Name))"
}

function Get-AlbumRegistryContext {
    $libraryContext = Get-SelectedLibraryContext
    $sourceRoot = $libraryContext.SourceRoot
    $registryFile = Get-ActiveAlbumRegistryFile
    $registry = [pscustomobject]@{
        schemaVersion = 1
        sourceRoot = $sourceRoot
        albums = @()
    }
    if (Test-Path -LiteralPath $registryFile -PathType Leaf) {
        try {
            $registry = Get-Content -LiteralPath $registryFile -Raw | ConvertFrom-Json
        }
        catch {
            throw "无法读取本地相册注册表：$($_.Exception.Message)"
        }
        if ([int]$registry.schemaVersion -ne 1) {
            throw "不支持的相册注册表版本：$($registry.schemaVersion)"
        }
        if ([string]$registry.sourceRoot -ne $sourceRoot) {
            throw "相册注册表属于另一个图片源：$($registry.sourceRoot)；当前图片源：$sourceRoot"
        }
    }
    return [pscustomobject]@{ SourceRoot = $sourceRoot; RegistryFile = $registryFile; Registry = $registry }
}

function Get-SelectedAlbumRelativePath {
    if (-not $AlbumName) {
        return $null
    }
    $name = Get-NormalizedAlbumName
    $context = Get-AlbumRegistryContext
    $match = @($context.Registry.albums | Where-Object { [string]$_.name -ieq $name })
    if ($match.Count -eq 0) {
        throw "未注册相册：$name；请先运行 album-add。"
    }
    return Normalize-PhotoPrismSubfolder -Path ([string]$match[0].path)
}

function Save-AlbumRegistry {
    param(
        [Parameter(Mandatory)][string]$SourceRoot,
        [Parameter(Mandatory)][AllowEmptyCollection()][object[]]$Albums
    )

    $registry = [pscustomobject]@{
        schemaVersion = 1
        updatedAtUtc = [DateTime]::UtcNow.ToString('O')
        sourceRoot = $SourceRoot
        albums = @($Albums | Sort-Object @{ Expression = { [string]$_.name }; Ascending = $true })
    }
    Write-JsonAtomic -Path (Get-ActiveAlbumRegistryFile) -Value $registry -Depth 6
}

function Register-AlbumView {
    $name = Get-NormalizedAlbumName
    if (-not $AlbumPath) {
        throw 'album-add 必须提供 -AlbumPath <图片源内相对目录>。'
    }
    $relativePath = Normalize-PhotoPrismSubfolder -Path $AlbumPath
    $context = Get-AlbumRegistryContext
    $candidate = [System.IO.Path]::GetFullPath((Join-Path $context.SourceRoot $relativePath.Replace('/', [System.IO.Path]::DirectorySeparatorChar)))
    if (-not (Test-PathWithin -Candidate $candidate -Parent $context.SourceRoot)) {
        throw "相册目录越过图片源边界：$AlbumPath"
    }
    $directory = Get-Item -LiteralPath $candidate -Force -ErrorAction Stop
    if (-not $directory.PSIsContainer -or ($directory.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw "相册路径不是安全的普通目录：$AlbumPath"
    }
    $relativePath = [System.IO.Path]::GetRelativePath($context.SourceRoot, $directory.FullName).Replace('\', '/')

    $albums = [System.Collections.Generic.List[object]]::new()
    $existingByName = @($context.Registry.albums | Where-Object { [string]$_.name -ieq $name })
    if ($existingByName.Count -gt 0 -and -not $Force) {
        throw "相册名称已注册：$name；如需更新目录请追加 -Force。"
    }
    $duplicatePath = @($context.Registry.albums | Where-Object {
        ([string]$_.path) -ieq $relativePath -and ([string]$_.name) -ine $name
    })
    if ($duplicatePath.Count -gt 0) {
        throw "该目录已经注册为相册 [$($duplicatePath[0].name)]：$relativePath"
    }
    foreach ($album in @($context.Registry.albums)) {
        if ([string]$album.name -ine $name) {
            $albums.Add($album)
        }
    }
    $albums.Add([pscustomobject]@{
        name = $name
        path = $relativePath
        registeredAtUtc = [DateTime]::UtcNow.ToString('O')
    })
    Save-AlbumRegistry -SourceRoot $context.SourceRoot -Albums @($albums)
    Write-Step "已注册本地相册视图：$name"
    Write-Host "  相对目录：$relativePath"
    Write-Host '  运行 catalog-preview 后可在网页下拉框中切换。'
}

function Show-AlbumViews {
    $context = Get-AlbumRegistryContext
    $albums = @($context.Registry.albums | Sort-Object name)
    Write-Step "当前图片源的命名相册：$($albums.Count) 个"
    if ($albums.Count -eq 0) {
        Write-Host '  尚未注册。'
        return
    }
    foreach ($album in $albums) {
        Write-Host "  $($album.name)：$($album.path)"
    }
}

function Unregister-AlbumView {
    $name = Get-NormalizedAlbumName
    $context = Get-AlbumRegistryContext
    $existing = @($context.Registry.albums | Where-Object { [string]$_.name -ieq $name })
    if ($existing.Count -eq 0) {
        throw "未注册相册：$name"
    }
    $remaining = @($context.Registry.albums | Where-Object { [string]$_.name -ine $name })
    Save-AlbumRegistry -SourceRoot $context.SourceRoot -Albums $remaining
    Write-Step "已移除本地相册视图：$($existing[0].name)"
    Write-Host '  只删除名称映射，没有删除或移动任何图片。'
}

function Get-SourceInventory {
    $runtime = Assert-RuntimeInitialized
    $sourceRoot = Get-CanonicalDirectory -Path $runtime.IMAGE_LIBRARY_SOURCE
    $items = @(Get-ChildItem -LiteralPath $sourceRoot -Recurse -Force -ErrorAction Stop)
    $reparsePoints = @($items | Where-Object {
        ($_.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
    })
    if ($reparsePoints.Count -gt 0) {
        throw "图片源包含 $($reparsePoints.Count) 个重解析点/符号链接。为避免越过源目录边界，当前版本拒绝建立基线。"
    }

    $files = @($items | Where-Object { -not $_.PSIsContainer } | Sort-Object FullName)
    $entries = [System.Collections.Generic.List[object]]::new()
    $processed = 0
    foreach ($file in $files) {
        $processed++
        if ($processed -eq 1 -or $processed % 50 -eq 0 -or $processed -eq $files.Count) {
            Write-Progress -Activity '计算图片源 SHA-256 基线' -Status "$processed / $($files.Count)" -PercentComplete (($processed / [Math]::Max(1, $files.Count)) * 100)
        }

        $relativePath = [System.IO.Path]::GetRelativePath($sourceRoot, $file.FullName).Replace('\', '/')
        $hash = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        $entries.Add([pscustomobject]@{
            path                      = $relativePath
            length                    = [Int64]$file.Length
            lastWriteTimeUtc          = $file.LastWriteTimeUtc.ToString('O')
            lastWriteTimeUtcTicks     = [Int64]$file.LastWriteTimeUtc.Ticks
            sha256                    = $hash
        })
    }
    Write-Progress -Activity '计算图片源 SHA-256 基线' -Completed

    return [pscustomobject]@{
        schemaVersion = 2
        generatedAtUtc = [DateTime]::UtcNow.ToString('O')
        sourceRoot = $sourceRoot
        hashAlgorithm = 'SHA256'
        fileCount = $entries.Count
        totalBytes = [Int64](($entries | Measure-Object -Property length -Sum).Sum)
        files = @($entries)
    }
}

function Save-SourceBaseline {
    Write-Step '只读计算图片源基线；不会修改图片。'
    $inventory = Get-SourceInventory
    $json = $inventory | ConvertTo-Json -Depth 5
    Write-Utf8NoBom -Path $script:BaselineFile -Content ($json + [Environment]::NewLine)
    Write-Step "基线已保存：$script:BaselineFile"
    Write-Host "  文件数：$($inventory.fileCount)"
    Write-Host "  总字节：$($inventory.totalBytes)"
    Write-Host '  哈希：SHA-256'
}

function Test-SourceBaseline {
    if (-not (Test-Path -LiteralPath $script:BaselineFile -PathType Leaf)) {
        throw '尚无图片源基线。请先运行：.\image-library.ps1 snapshot'
    }

    Write-Step '重新计算 SHA-256 并核对图片源。'
    $baseline = Get-Content -LiteralPath $script:BaselineFile -Raw | ConvertFrom-Json
    if ($baseline.schemaVersion -ne 2 -or $baseline.hashAlgorithm -ne 'SHA256') {
        throw '无法识别基线清单格式。'
    }

    $current = Get-SourceInventory
    $comparison = if ($IsWindows) {
        [System.StringComparison]::OrdinalIgnoreCase
    }
    else {
        [System.StringComparison]::Ordinal
    }
    if (-not ([string]$baseline.sourceRoot).Equals([string]$current.sourceRoot, $comparison)) {
        throw "基线图片源与当前配置不同：$($baseline.sourceRoot) != $($current.sourceRoot)"
    }

    $comparer = if ($IsWindows) {
        [System.StringComparer]::OrdinalIgnoreCase
    }
    else {
        [System.StringComparer]::Ordinal
    }
    $baselineByPath = [System.Collections.Generic.Dictionary[string, object]]::new($comparer)
    $currentByPath = [System.Collections.Generic.Dictionary[string, object]]::new($comparer)
    foreach ($entry in $baseline.files) {
        $baselineByPath.Add([string]$entry.path, $entry)
    }
    foreach ($entry in $current.files) {
        $currentByPath.Add([string]$entry.path, $entry)
    }

    $changes = [System.Collections.Generic.List[string]]::new()
    foreach ($path in $baselineByPath.Keys) {
        if (-not $currentByPath.ContainsKey($path)) {
            $changes.Add("missing: $path")
            continue
        }

        $before = $baselineByPath[$path]
        $after = $currentByPath[$path]
        if ([Int64]$before.length -ne [Int64]$after.length -or
            [Int64]$before.lastWriteTimeUtcTicks -ne [Int64]$after.lastWriteTimeUtcTicks -or
            [string]$before.sha256 -ne [string]$after.sha256) {
            $changes.Add("changed: $path")
        }
    }
    foreach ($path in $currentByPath.Keys) {
        if (-not $baselineByPath.ContainsKey($path)) {
            $changes.Add("added: $path")
        }
    }

    if ($changes.Count -gt 0) {
        foreach ($change in $changes | Select-Object -First 20) {
            Write-Host "  $change" -ForegroundColor Red
        }
        if ($changes.Count -gt 20) {
            Write-Host "  ... 另有 $($changes.Count - 20) 项变化" -ForegroundColor Red
        }
        throw "原图片源发生 $($changes.Count) 项变化。"
    }

    Write-Step "图片源复核通过：$($current.fileCount) 个文件的路径、大小、时间戳和 SHA-256 均未变化。"
}

function Get-ReviewClassification {
    Test-DockerReady | Out-Null

    $query = 'SELECT p.photo_private, CAST(f.file_name AS CHAR) FROM files f INNER JOIN photos p ON p.photo_uid = f.photo_uid WHERE f.file_missing = 0 AND f.deleted_at IS NULL AND p.deleted_at IS NULL ORDER BY f.file_name;'
    $linuxCommand = 'mariadb --user=root --password="$(cat /run/secrets/db_root_password)" --batch --skip-column-names photoprism -e "' + $query + '"'
    $rows = @(& $script:DockerCommand exec image-library-mariadb-1 sh -lc $linuxCommand 2>&1)
    if ($LASTEXITCODE -ne 0) {
        throw "无法读取 PhotoPrism 分流结果：$(($rows | Out-String).Trim())"
    }

    $comparison = if ($IsWindows) {
        [System.StringComparer]::OrdinalIgnoreCase
    }
    else {
        [System.StringComparer]::Ordinal
    }
    $result = [System.Collections.Generic.Dictionary[string, bool]]::new($comparison)

    foreach ($row in $rows) {
        $parts = ([string]$row) -split "`t", 2
        if ($parts.Count -ne 2 -or $parts[0] -notmatch '^[01]$') {
            throw "PhotoPrism 返回了无法识别的分流记录。"
        }

        $relativePath = $parts[1].Replace('\', '/').TrimStart('/')
        if (-not $relativePath -or $relativePath -match '(^|/)\.\.(/|$)' -or [System.IO.Path]::IsPathRooted($relativePath)) {
            throw "PhotoPrism 返回了不安全的相对路径：$relativePath"
        }
        if ($result.ContainsKey($relativePath)) {
            throw "PhotoPrism 返回了重复文件：$relativePath"
        }

        $result.Add($relativePath, $parts[0] -eq '1')
    }

    return $result
}

function Resolve-NewDestination {
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][string]$Label
    )

    $fullPath = [System.IO.Path]::GetFullPath($Path).TrimEnd('\', '/')
    $parent = Split-Path -Parent $fullPath
    if (-not $parent -or -not (Test-Path -LiteralPath $parent -PathType Container)) {
        throw "$Label 的父目录不存在：$parent"
    }
    if (Test-Path -LiteralPath $fullPath) {
        throw "$Label 已存在，为避免混入旧文件，拒绝覆盖：$fullPath"
    }

    return $fullPath
}

function Export-ReviewCopies {
    $runtime = Assert-RuntimeInitialized
    if (-not (Test-Path -LiteralPath $script:BaselineFile -PathType Leaf)) {
        throw '尚无图片源基线。请先运行：.\image-library.ps1 snapshot'
    }

    Test-SourceBaseline
    Wait-StackReady -WebPort ([int]$runtime.IMAGE_LIBRARY_PORT)

    $sourceRoot = Get-CanonicalDirectory -Path $runtime.IMAGE_LIBRARY_SOURCE
    $defaultSfw = $sourceRoot + '-SFW'
    $defaultNsfw = $sourceRoot + '-NSFW'
    $sfwRoot = Resolve-NewDestination -Path $(if ($SfwDestination) { $SfwDestination } else { $defaultSfw }) -Label 'SFW 目标目录'
    $nsfwRoot = Resolve-NewDestination -Path $(if ($NsfwDestination) { $NsfwDestination } else { $defaultNsfw }) -Label 'NSFW 目标目录'

    $pathComparison = if ($IsWindows) {
        [System.StringComparison]::OrdinalIgnoreCase
    }
    else {
        [System.StringComparison]::Ordinal
    }
    if ($sfwRoot.Equals($nsfwRoot, $pathComparison)) {
        throw 'SFW 与 NSFW 目标目录不能相同。'
    }
    foreach ($target in @($sfwRoot, $nsfwRoot)) {
        if ((Test-PathWithin -Candidate $target -Parent $sourceRoot) -or
            (Test-PathWithin -Candidate $sourceRoot -Parent $target) -or
            (Test-PathWithin -Candidate $target -Parent $script:ProjectRoot) -or
            (Test-PathWithin -Candidate $script:ProjectRoot -Parent $target)) {
            throw "分流目标不能与图片源或项目目录相互包含：$target"
        }
    }

    $baseline = Get-Content -LiteralPath $script:BaselineFile -Raw | ConvertFrom-Json
    $classification = Get-ReviewClassification
    if ($classification.Count -ne [int]$baseline.fileCount) {
        throw "PhotoPrism 中有 $($classification.Count) 个文件，基线中有 $($baseline.fileCount) 个；请重新索引并建立基线后再分流。"
    }

    $manifestEntries = [System.Collections.Generic.List[object]]::new()
    $sfwCount = 0
    $nsfwCount = 0
    $sfwBytes = [Int64]0
    $nsfwBytes = [Int64]0
    foreach ($entry in $baseline.files) {
        $relativePath = [string]$entry.path
        if (-not $classification.ContainsKey($relativePath)) {
            throw "PhotoPrism 缺少基线文件：$relativePath"
        }

        $isNsfw = $classification[$relativePath]
        if ($isNsfw) {
            $nsfwCount++
            $nsfwBytes += [Int64]$entry.length
        }
        else {
            $sfwCount++
            $sfwBytes += [Int64]$entry.length
        }
        $manifestEntries.Add([pscustomobject]@{
            path = $relativePath
            bucket = if ($isNsfw) { 'NSFW' } else { 'SFW' }
            length = [Int64]$entry.length
            sha256 = [string]$entry.sha256
        })
    }

    $requiredByDrive = @{}
    foreach ($item in @(
        @{ Path = $sfwRoot; Bytes = $sfwBytes },
        @{ Path = $nsfwRoot; Bytes = $nsfwBytes }
    )) {
        $driveRoot = [System.IO.Path]::GetPathRoot($item.Path)
        if (-not $requiredByDrive.ContainsKey($driveRoot)) {
            $requiredByDrive[$driveRoot] = [Int64]0
        }
        $requiredByDrive[$driveRoot] += [Int64]$item.Bytes
    }
    foreach ($driveRoot in $requiredByDrive.Keys) {
        $driveInfo = [System.IO.DriveInfo]::new($driveRoot)
        $reserve = [Math]::Max(268435456, [Int64]($requiredByDrive[$driveRoot] * 0.1))
        if ($driveInfo.AvailableFreeSpace -lt ($requiredByDrive[$driveRoot] + $reserve)) {
            throw "磁盘空间不足：$driveRoot 需要至少 $($requiredByDrive[$driveRoot] + $reserve) 字节可用空间。"
        }
    }

    $suffix = [Guid]::NewGuid().ToString('N')
    $sfwStaging = Join-Path (Split-Path -Parent $sfwRoot) ('.' + (Split-Path -Leaf $sfwRoot) + ".partial-$suffix")
    $nsfwStaging = Join-Path (Split-Path -Parent $nsfwRoot) ('.' + (Split-Path -Leaf $nsfwRoot) + ".partial-$suffix")
    New-Item -ItemType Directory -Path $sfwStaging, $nsfwStaging | Out-Null

    Write-Step "复制并校验人工复核集：SFW $sfwCount 个，NSFW $nsfwCount 个。"
    $processed = 0
    foreach ($entry in $manifestEntries) {
        $processed++
        if ($processed -eq 1 -or $processed % 25 -eq 0 -or $processed -eq $manifestEntries.Count) {
            Write-Progress -Activity '复制并校验人工复核集' -Status "$processed / $($manifestEntries.Count)" -PercentComplete (($processed / [Math]::Max(1, $manifestEntries.Count)) * 100)
        }

        $relativeSystemPath = $entry.path.Replace('/', [System.IO.Path]::DirectorySeparatorChar)
        $sourceFile = Join-Path $sourceRoot $relativeSystemPath
        $stagingRoot = if ($entry.bucket -eq 'NSFW') { $nsfwStaging } else { $sfwStaging }
        $destinationFile = Join-Path $stagingRoot $relativeSystemPath
        if (-not (Test-PathWithin -Candidate $destinationFile -Parent $stagingRoot)) {
            throw "目标文件越过分流目录边界：$($entry.path)"
        }

        $destinationParent = Split-Path -Parent $destinationFile
        if (-not (Test-Path -LiteralPath $destinationParent -PathType Container)) {
            New-Item -ItemType Directory -Path $destinationParent -Force | Out-Null
        }
        [System.IO.File]::Copy($sourceFile, $destinationFile, $false)
        [System.IO.File]::SetLastWriteTimeUtc($destinationFile, (Get-Item -LiteralPath $sourceFile).LastWriteTimeUtc)

        $copied = Get-Item -LiteralPath $destinationFile
        $copiedHash = (Get-FileHash -LiteralPath $destinationFile -Algorithm SHA256).Hash.ToLowerInvariant()
        if ([Int64]$copied.Length -ne [Int64]$entry.length -or $copiedHash -ne [string]$entry.sha256) {
            throw "复制校验失败：$($entry.path)。临时目录已保留以便排查：$stagingRoot"
        }
    }
    Write-Progress -Activity '复制并校验人工复核集' -Completed

    $manifest = [pscustomobject]@{
        schemaVersion = 1
        generatedAtUtc = [DateTime]::UtcNow.ToString('O')
        sourceRoot = $sourceRoot
        sfwRoot = $sfwRoot
        nsfwRoot = $nsfwRoot
        sfwCount = $sfwCount
        nsfwCount = $nsfwCount
        sfwBytes = $sfwBytes
        nsfwBytes = $nsfwBytes
        files = @($manifestEntries)
    }
    Write-Utf8NoBom -Path $script:ReviewSplitManifestFile -Content (($manifest | ConvertTo-Json -Depth 5) + [Environment]::NewLine)

    Move-Item -LiteralPath $sfwStaging -Destination $sfwRoot
    Move-Item -LiteralPath $nsfwStaging -Destination $nsfwRoot
    Test-SourceBaseline

    Write-Step '人工复核集复制完成，源目录未修改。'
    Write-Host "  SFW：$sfwRoot（$sfwCount 个，$sfwBytes 字节）"
    Write-Host "  NSFW：$nsfwRoot（$nsfwCount 个，$nsfwBytes 字节）"
    Write-Host "  清单：$script:ReviewSplitManifestFile"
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

function Initialize-ClassificationInterruptControl {
    $script:ClassificationInterruptCount = 0
    $script:ClassificationInterruptActive = $false
    try {
        $script:OriginalTreatControlCAsInput = [Console]::TreatControlCAsInput
        [Console]::TreatControlCAsInput = $true
        $script:ClassificationInterruptActive = $true
    }
    catch {
        $script:OriginalTreatControlCAsInput = $null
        Write-Host '  当前主机没有交互式控制台；逐张检查点仍启用，Ctrl+C 将直接中止。' -ForegroundColor Yellow
    }
}

function Get-ClassificationInterruptCount {
    if (-not $script:ClassificationInterruptActive) {
        return $script:ClassificationInterruptCount
    }

    while ([Console]::KeyAvailable) {
        $key = [Console]::ReadKey($true)
        if ($key.Key -eq [ConsoleKey]::C -and ($key.Modifiers -band [ConsoleModifiers]::Control)) {
            $script:ClassificationInterruptCount++
            if ($script:ClassificationInterruptCount -eq 1) {
                Write-Host "`n[image-library] 已请求安全停止：不再投递新图片，正在保存已在途结果；再次按 Ctrl+C 将强制退出。" -ForegroundColor Yellow
            }
            else {
                throw [System.OperationCanceledException]::new('用户第二次按下 Ctrl+C，已强制中断。')
            }
        }
    }
    return $script:ClassificationInterruptCount
}

function Stop-ClassificationInterruptControl {
    if ($script:ClassificationInterruptActive) {
        [Console]::TreatControlCAsInput = $script:OriginalTreatControlCAsInput
        $script:ClassificationInterruptActive = $false
    }
}

function New-LocalOllamaHttpClient {
    $handler = [System.Net.Http.HttpClientHandler]::new()
    $handler.UseProxy = $false
    $client = [System.Net.Http.HttpClient]::new($handler, $true)
    $client.Timeout = [System.Threading.Timeout]::InfiniteTimeSpan
    return $client
}

function Start-LocalOllamaChatRequest {
    param(
        [Parameter(Mandatory)][System.Net.Http.HttpClient]$Client,
        [Parameter(Mandatory)][object]$Body
    )

    $endpoint = Get-LocalOllamaEndpoint
    $request = $null
    $cancellation = $null
    $stopwatch = [System.Diagnostics.Stopwatch]::StartNew()
    try {
        $json = $Body | ConvertTo-Json -Depth 15 -Compress
        $request = [System.Net.Http.HttpRequestMessage]::new(
            [System.Net.Http.HttpMethod]::Post,
            $endpoint + '/api/chat'
        )
        $request.Content = [System.Net.Http.StringContent]::new(
            $json,
            [System.Text.Encoding]::UTF8,
            'application/json'
        )
        $cancellation = [System.Threading.CancellationTokenSource]::new()
        $cancellation.CancelAfter([TimeSpan]::FromSeconds($TimeoutSeconds))
        $task = $Client.SendAsync(
            $request,
            [System.Net.Http.HttpCompletionOption]::ResponseContentRead,
            $cancellation.Token
        )
        return [pscustomobject]@{
            Task = $task
            Request = $request
            Cancellation = $cancellation
            Stopwatch = $stopwatch
        }
    }
    catch {
        $stopwatch.Stop()
        if ($cancellation) { $cancellation.Dispose() }
        if ($request) { $request.Dispose() }
        throw
    }
}

function Complete-LocalOllamaChatRequest {
    param([Parameter(Mandatory)][object]$PendingRequest)

    $response = $null
    try {
        while (-not $PendingRequest.Task.IsCompleted) {
            Get-ClassificationInterruptCount | Out-Null
            Start-Sleep -Milliseconds 100
        }
        $response = $PendingRequest.Task.GetAwaiter().GetResult()
        $responseBody = $response.Content.ReadAsStringAsync().GetAwaiter().GetResult()
        if (-not $response.IsSuccessStatusCode) {
            throw "HTTP $([int]$response.StatusCode) $($response.ReasonPhrase)"
        }
        return [pscustomobject]@{
            Response = $responseBody | ConvertFrom-Json
            ClientElapsedMilliseconds = [Math]::Round($PendingRequest.Stopwatch.Elapsed.TotalMilliseconds, 1)
        }
    }
    catch [System.Management.Automation.PipelineStoppedException] {
        throw
    }
    catch [System.Threading.Tasks.TaskCanceledException] {
        throw "本地 Ollama 请求超过 $TimeoutSeconds 秒。"
    }
    catch [System.OperationCanceledException] {
        throw
    }
    catch {
        throw "本地 Ollama 请求失败（Post /api/chat）：$($_.Exception.Message)"
    }
    finally {
        $PendingRequest.Stopwatch.Stop()
        if ($response) { $response.Dispose() }
        $PendingRequest.Cancellation.Dispose()
        $PendingRequest.Request.Dispose()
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

function ConvertTo-WslPath {
    param([Parameter(Mandatory)][string]$WindowsPath)

    if ($WslDistribution -notmatch '^[A-Za-z0-9._-]+$') {
        throw "WSL 发行版名称包含不支持的字符：$WslDistribution"
    }
    $wslUncPrefix = "\\wsl.localhost\$WslDistribution\"
    if ($WindowsPath.StartsWith($wslUncPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        $linuxRelativePath = $WindowsPath.Substring($wslUncPrefix.Length).Replace('\', '/')
        return '/' + $linuxRelativePath.TrimStart('/')
    }
    if ($WindowsPath -match '^([A-Za-z]):[\\/](.*)$') {
        $drive = $Matches[1].ToLowerInvariant()
        $rest = $Matches[2].Replace('\', '/').TrimStart('/')
        return "/mnt/$drive/$rest"
    }
    $portableWindowsPath = $WindowsPath.Replace('\', '/')
    $converted = (& wsl.exe -d $WslDistribution -- wslpath -a -u $portableWindowsPath 2>&1 | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $converted) {
        throw "无法将 Windows 路径转换为 WSL 路径：$WindowsPath；$converted"
    }
    return $converted
}

function Resolve-WslOutputTargetPath {
    param([Parameter(Mandatory)][string]$TargetPath)

    if ($TargetPath.StartsWith('/')) {
        return $TargetPath
    }
    return ConvertTo-WslPath -WindowsPath $TargetPath
}

function Resolve-WslCatalogPath {
    if ($CatalogPath -eq '~' -or $CatalogPath.StartsWith('~/')) {
        $linuxHome = (& wsl.exe -d $WslDistribution -- printenv HOME 2>&1 | Out-String).Trim()
        if ($LASTEXITCODE -ne 0 -or -not $linuxHome.StartsWith('/')) {
            throw "无法读取 WSL 用户主目录：$linuxHome"
        }
        if ($CatalogPath -eq '~') {
            return $linuxHome
        }
        return $linuxHome.TrimEnd('/') + '/' + $CatalogPath.Substring(2)
    }
    if (-not $CatalogPath.StartsWith('/')) {
        throw 'CatalogPath 必须是 WSL Linux 绝对路径或以 ~/ 开头。'
    }
    return $CatalogPath
}

function Invoke-WslCatalogCommand {
    param([Parameter(Mandatory)][string[]]$Arguments)

    if (-not (Test-Path -LiteralPath $script:WslCatalogScript -PathType Leaf)) {
        throw "缺少 WSL 目录库脚本：$script:WslCatalogScript"
    }
    if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
        throw '未找到 wsl.exe。'
    }

    $linuxScript = ConvertTo-WslPath -WindowsPath $script:WslCatalogScript
    $linuxCatalogPath = Resolve-WslCatalogPath
    $output = @(& wsl.exe -d $WslDistribution -- python3 $linuxScript --database $linuxCatalogPath @Arguments 2>&1)
    if ($LASTEXITCODE -ne 0) {
        throw "WSL 目录库命令失败：$(($output | Out-String).Trim())"
    }
    $json = ($output | Out-String).Trim()
    try {
        return $json | ConvertFrom-Json
    }
    catch {
        throw "WSL 目录库返回了无法识别的结果：$json"
    }
}

function Get-CatalogSourceContext {
    $libraryContext = Get-SelectedLibraryContext
    $sourceRoot = $libraryContext.SourceRoot
    return [pscustomobject]@{
        LibraryName = $libraryContext.Name
        SourceRoot = $sourceRoot
        LinuxSourceRoot = if ($ReviewSourceRoot) { $ReviewSourceRoot } else { ConvertTo-WslPath -WindowsPath $sourceRoot }
        SourceIdentity = if ($ReviewSourceIdentity) { $ReviewSourceIdentity } else { $sourceRoot }
    }
}

function Invoke-CatalogScan {
    param([switch]$Quiet, [long]$ScanLimit = 0)

    $context = Get-CatalogSourceContext
    if (-not $Quiet) {
        Write-Step '在 WSL SQLite 中增量扫描路径、文件状态和 SHA-256；只读打开源文件。'
    }
    $result = Invoke-WslCatalogCommand -Arguments @(
        'scan',
        '--source', $context.LinuxSourceRoot,
        '--source-identity', $context.SourceIdentity,
        '--limit', [string]$ScanLimit
    )
    if (-not $Quiet) {
        Write-Host "  数据库：$($result.database)"
        Write-Host "  图片库：$($context.LibraryName)；源目录：$($context.SourceRoot)"
        Write-Host "  文件：$($result.fileCount)；新增：$($result.newCount)；内容变化：$($result.changedCount)；未变化：$($result.unchangedCount)；缺失：$($result.missingCount)；忽略归档重现：$($result.ignoredCount)"
        Write-Host "  唯一内容：$($result.uniqueContentCount)；重复路径：$($result.duplicatePathCount)；复用已有分类：$($result.reusedClassificationCount)"
    }
    return $result
}

function Invoke-WdTagger {
    if (-not (Test-Path -LiteralPath $script:WslWdTaggerScript -PathType Leaf)) {
        throw "缺少 WD Tagger 脚本：$script:WslWdTaggerScript"
    }
    $context = Get-CatalogSourceContext
    $linuxHome = (& wsl.exe -d $WslDistribution -- bash -lc 'printf "%s" "$HOME"').Trim()
    if ($LASTEXITCODE -ne 0 -or -not $linuxHome) {
        throw '无法读取 WSL HOME。'
    }
    $revision = 'b25b82a03f7282e41aa2f257a52c7583b710bd1c'
    $python = "$linuxHome/.local/share/image-library/venvs/wd-tagger/bin/python"
    $modelDirectory = "$linuxHome/.local/share/image-library/models/wd-eva02-large-tagger-v3/$revision"
    foreach ($required in @($python, "$modelDirectory/model.onnx", "$modelDirectory/selected_tags.csv")) {
        & wsl.exe -d $WslDistribution -- test -f $required
        if ($LASTEXITCODE -ne 0) {
            throw "WD Tagger 运行文件不存在：$required"
        }
    }
    $arguments = [System.Collections.Generic.List[string]]::new()
    foreach ($argument in @(
        (ConvertTo-WslPath -WindowsPath $script:WslWdTaggerScript),
        '--database', (Resolve-WslCatalogPath), '--model-dir', $modelDirectory,
        'analyze', '--source-identity', $context.SourceIdentity, '--limit', [string]$Limit
    )) {
        $arguments.Add($argument)
    }
    $albumPath = Get-SelectedAlbumRelativePath
    if ($albumPath) {
        $arguments.Add('--album')
        $arguments.Add($albumPath)
    }
    if ($Random) { $arguments.Add('--random') }
    if ($Force) { $arguments.Add('--force') }
    if ($FileExtension) {
        $arguments.Add('--extension')
        $arguments.Add($FileExtension)
    }
    $arguments.Add('--all-content')
    $arguments.Add('--scope')
    $arguments.Add($Scope)
    $arguments.Add('--classification')
    $arguments.Add($Classification)
    Write-Step "使用本地 WD EVA02-Large Tagger v3 对全部可解码内容增量生成独立证据；非绘画输入视为训练域外，不参与主分类或照片 NSFW 结论；模型版本 $($revision.Substring(0, 12))，源目录只读。"
    & wsl.exe -d $WslDistribution -- env PYTHONUNBUFFERED=1 $python @arguments
    if ($LASTEXITCODE -ne 0) {
        throw "WD Tagger 任务失败，退出码：$LASTEXITCODE"
    }
}

function Install-JoyCaptionRuntime {
    if (-not (Test-Path -LiteralPath $script:WslJoyCaptionInstallScript -PathType Leaf)) {
        throw "缺少 JoyCaption 安装脚本：$script:WslJoyCaptionInstallScript"
    }
    Write-Step '安装固定 revision 的 JoyCaption Beta One 官方权重与独立 4-bit NF4 运行环境；模型约 17 GB，全部保存在 WSL 用户目录。'
    & wsl.exe -d $WslDistribution -- bash (ConvertTo-WslPath -WindowsPath $script:WslJoyCaptionInstallScript)
    if ($LASTEXITCODE -ne 0) {
        throw "JoyCaption 安装失败，退出码：$LASTEXITCODE"
    }
}

function Invoke-JoyCaption {
    if (-not (Test-Path -LiteralPath $script:WslJoyCaptionScript -PathType Leaf)) {
        throw "缺少 JoyCaption 分析脚本：$script:WslJoyCaptionScript"
    }
    if ($InputPath) {
        throw 'JoyCaption 当前按 SHA 或相册范围运行；单图请从控制台详情页启动。'
    }
    $context = Get-CatalogSourceContext
    $linuxHome = (& wsl.exe -d $WslDistribution -- bash -lc 'printf "%s" "$HOME"').Trim()
    if ($LASTEXITCODE -ne 0 -or -not $linuxHome) {
        throw '无法读取 WSL HOME。'
    }
    $revision = 'ebf414ea497a020da0f82df3913e5b6cb8e9663a'
    $python = "$linuxHome/.local/share/image-library/venvs/joycaption/bin/python"
    $modelDirectory = "$linuxHome/.local/share/image-library/models/llama-joycaption-beta-one-hf-llava/$revision"
    foreach ($required in @($python, "$modelDirectory/config.json", "$modelDirectory/model.safetensors.index.json", "$modelDirectory/tokenizer.json")) {
        & wsl.exe -d $WslDistribution -- test -f $required
        if ($LASTEXITCODE -ne 0) {
            throw "JoyCaption 运行文件不存在：$required。请先运行 joycaption-install 或 make joycaption-install。"
        }
    }
    $arguments = [System.Collections.Generic.List[string]]::new()
    foreach ($argument in @(
        (ConvertTo-WslPath -WindowsPath $script:WslJoyCaptionScript),
        '--database', (Resolve-WslCatalogPath), '--model-dir', $modelDirectory,
        'analyze', '--source-identity', $context.SourceIdentity, '--limit', [string]$Limit
    )) {
        $arguments.Add($argument)
    }
    $albumPath = Get-SelectedAlbumRelativePath
    if ($albumPath) {
        $arguments.Add('--album')
        $arguments.Add($albumPath)
    }
    if ($FileExtension) {
        $arguments.Add('--extension')
        $arguments.Add($FileExtension)
    }
    if ($Random) { $arguments.Add('--random') }
    if ($Force) { $arguments.Add('--force') }
    $arguments.Add('--scope')
    $arguments.Add($Scope)
    $arguments.Add('--classification')
    $arguments.Add($Classification)
    Write-Step "使用 JoyCaption Beta One 顺序生成原始事实描述与详细 Rule34 标签；固定 greedy 解码、4-bit NF4，模型版本 $($revision.Substring(0, 12))；结果独立留证，不参与当前主分类或综合评级。"
    & wsl.exe -d $WslDistribution -- env PYTHONUNBUFFERED=1 CUBLAS_WORKSPACE_CONFIG=:4096:8 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false $python @arguments
    $exitCode = $LASTEXITCODE
    if ($exitCode -eq 2) {
        Write-Warning 'JoyCaption 已完成，但有个别图片失败；成功结果已逐张提交。'
        $global:LASTEXITCODE = 0
        return
    }
    if ($exitCode -ne 0) {
        throw "JoyCaption 任务失败，退出码：$exitCode"
    }
}

function Install-RamPlusRuntime {
    if (-not (Test-Path -LiteralPath $script:WslRamInstallScript -PathType Leaf)) {
        throw "缺少 RAM++ 安装脚本：$script:WslRamInstallScript"
    }
    Write-Step '安装固定版本 RAM++ 代码、BERT tokenizer 与 3.01 GB 官方 checkpoint；全部保存在 WSL 用户目录。'
    & wsl.exe -d $WslDistribution -- bash (ConvertTo-WslPath -WindowsPath $script:WslRamInstallScript)
    if ($LASTEXITCODE -ne 0) {
        throw "RAM++ 安装失败，退出码：$LASTEXITCODE"
    }
}

function Invoke-RamTagger {
    if (-not (Test-Path -LiteralPath $script:WslRamTaggerScript -PathType Leaf)) {
        throw "缺少 RAM++ Tagger 脚本：$script:WslRamTaggerScript"
    }
    if ($InputPath -and $AlbumName) {
        throw 'InputPath 与 AlbumName 不能同时使用。'
    }
    if ($Random -and $Full) {
        throw 'Random 与 Full 不能同时使用；随机抽取必须通过 Limit 指定样本数。'
    }
    $context = Get-CatalogSourceContext
    $linuxHome = (& wsl.exe -d $WslDistribution -- bash -lc 'printf "%s" "$HOME"').Trim()
    if ($LASTEXITCODE -ne 0 -or -not $linuxHome) {
        throw '无法读取 WSL HOME。'
    }
    $revision = '84d4aee3a0265c4e0df1f714f0572011d1bf2ec3'
    $python = "$linuxHome/.local/share/image-library/venvs/photo-safety/bin/python"
    $modelDirectory = "$linuxHome/.local/share/image-library/models/recognize-anything-plus/$revision"
    foreach ($required in @($python, "$modelDirectory/ram_plus_swin_large_14m.pth")) {
        & wsl.exe -d $WslDistribution -- test -f $required
        if ($LASTEXITCODE -ne 0) {
            throw "RAM++ 运行文件不存在：$required。请先运行 ram-install 或 make ram-install。"
        }
    }
    $arguments = [System.Collections.Generic.List[string]]::new()
    foreach ($argument in @(
        (ConvertTo-WslPath -WindowsPath $script:WslRamTaggerScript),
        '--database', (Resolve-WslCatalogPath), '--model-dir', $modelDirectory,
        'analyze', '--source-identity', $context.SourceIdentity,
        '--limit', [string]$(if ($Full) { 0 } else { $Limit })
    )) {
        $arguments.Add($argument)
    }
    $albumPath = Get-SelectedAlbumRelativePath
    if ($albumPath) {
        $arguments.Add('--album')
        $arguments.Add($albumPath)
    }
    if ($InputPath) {
        throw 'RAM++ 当前按 SHA 或相册范围运行；单图请从控制台详情页启动。'
    }
    if ($FileExtension) {
        $arguments.Add('--extension')
        $arguments.Add($FileExtension)
    }
    if ($Random) { $arguments.Add('--random') }
    if ($Force) { $arguments.Add('--force') }
    $arguments.Add('--scope')
    $arguments.Add($Scope)
    $arguments.Add('--classification')
    $arguments.Add($Classification)
    Write-Step "使用固定 RAM++ 模型生成通用密集标签与确定性重要摘要；模型版本 $($revision.Substring(0, 12))，源目录只读。"
    & wsl.exe -d $WslDistribution -- env PYTHONUNBUFFERED=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 $python @arguments
    if ($LASTEXITCODE -ne 0) {
        throw "RAM++ 任务失败，退出码：$LASTEXITCODE"
    }
}

function Invoke-TextScan {
    if (-not (Test-Path -LiteralPath $script:WslTextScannerScript -PathType Leaf)) {
        throw "缺少文字安全扫描脚本：$script:WslTextScannerScript"
    }
    if (-not (Test-Path -LiteralPath $script:TextScanRulesFile -PathType Leaf)) {
        throw "缺少文字安全规则集：$script:TextScanRulesFile"
    }
    if ($InputPath -and $AlbumName) {
        throw 'InputPath 与 AlbumName 不能同时使用。'
    }
    if ($Random -and $Full) {
        throw 'Random 与 Full 不能同时使用；随机抽取必须通过 Limit 指定样本数。'
    }
    $context = Get-CatalogSourceContext
    $linuxHome = (& wsl.exe -d $WslDistribution -- bash -lc 'printf "%s" "$HOME"').Trim()
    if ($LASTEXITCODE -ne 0 -or -not $linuxHome) {
        throw '无法读取 WSL HOME。'
    }
    $detectionRevision = '61323801669c338b7891481ec7bac61ce31b576a'
    $recognitionRevision = '50c7eacafc52fa7bcf4194e8cd08e46f8558504b'
    $python = "$linuxHome/.local/share/image-library/venvs/text-scan/bin/python"
    $detectionModel = "$linuxHome/.local/share/image-library/models/pp-ocrv6-medium/det/$detectionRevision"
    $recognitionModel = "$linuxHome/.local/share/image-library/models/pp-ocrv6-medium/rec/$recognitionRevision"
    foreach ($required in @($python, "$detectionModel/inference.onnx", "$detectionModel/inference.json", "$recognitionModel/inference.onnx", "$recognitionModel/inference.json")) {
        & wsl.exe -d $WslDistribution -- test -f $required
        if ($LASTEXITCODE -ne 0) {
            throw "文字安全扫描运行文件不存在：$required"
        }
    }
    if (-not (Test-Path -LiteralPath $script:TextScanOutputRoot -PathType Container)) {
        New-Item -ItemType Directory -Path $script:TextScanOutputRoot -Force | Out-Null
    }
    $sidecarRoot = if ($OcrSidecarRoot) {
        [System.IO.Path]::GetFullPath($OcrSidecarRoot)
    }
    else {
        [System.IO.Path]::GetFullPath("$($context.SourceRoot).ocr")
    }
    if (Test-PathWithin -Candidate $sidecarRoot -Parent $context.SourceRoot) {
        throw 'OCR sidecar 目录不能位于只读原图库内部。'
    }
    if (-not (Test-Path -LiteralPath $sidecarRoot -PathType Container)) {
        New-Item -ItemType Directory -Path $sidecarRoot -Force | Out-Null
    }
    $arguments = [System.Collections.Generic.List[string]]::new()
    foreach ($argument in @(
        (ConvertTo-WslPath -WindowsPath $script:WslTextScannerScript),
        '--database', (Resolve-WslCatalogPath),
        '--detection-model-dir', $detectionModel,
        '--recognition-model-dir', $recognitionModel,
        '--rules', (ConvertTo-WslPath -WindowsPath $script:TextScanRulesFile),
        '--output-root', (ConvertTo-WslPath -WindowsPath $script:TextScanOutputRoot),
        '--sidecar-root', (ConvertTo-WslPath -WindowsPath $sidecarRoot),
        '--max-side', [string]$OcrMaxSide,
        '--gpu-memory-limit-mib', [string]$OcrGpuMemoryLimitMiB,
        '--orientation-mode', $OcrOrientationMode,
        '--input-quality', $OcrInputQuality,
        'analyze', '--source-identity', $context.SourceIdentity,
        '--ocr-selection', $OcrSelection,
        '--limit', $(if ($Full) { '0' } else { [string]$Limit })
    )) {
        $arguments.Add($argument)
    }
    $albumPath = Get-SelectedAlbumRelativePath
    if ($albumPath) {
        $arguments.Add('--album')
        $arguments.Add($albumPath)
    }
    elseif ($InputPath) {
        $arguments.Add('--input-path')
        $arguments.Add((Normalize-PhotoPrismSubfolder -Path $InputPath))
    }
    foreach ($extension in @($FileExtension -split ',' | Where-Object { $_ })) {
        $arguments.Add('--extension')
        $arguments.Add($extension.Trim())
    }
    if ($Random) { $arguments.Add('--random') }
    if ($Force) { $arguments.Add('--force') }
    $arguments.Add('--scope')
    $arguments.Add($Scope)
    $arguments.Add('--classification')
    $arguments.Add($Classification)
    Write-Step "使用 PP-OCRv6-medium 提取文字并生成版本化 sidecar；单实例，最大边 $OcrMaxSide，ORT GPU arena 总预算 $OcrGpuMemoryLimitMiB MiB；原图保持只读。"
    Write-Host "  OCR sidecar：$sidecarRoot"
    & wsl.exe -d $WslDistribution -- env PYTHONUNBUFFERED=1 $python @arguments
    $textScanExitCode = $LASTEXITCODE
    if ($textScanExitCode -eq 2) {
        Write-Warning '文字安全扫描已完成，但有个别图片处理失败；成功结果已保存，失败项会在下次增量扫描时自动重试。'
        $global:LASTEXITCODE = 0
        return
    }
    if ($textScanExitCode -ne 0) {
        throw "文字安全扫描任务失败，退出码：$textScanExitCode"
    }
}

function Resolve-OcrSidecarRoot {
    param([Parameter(Mandatory)][pscustomobject]$Context)
    $sidecarRoot = if ($OcrSidecarRoot) {
        [System.IO.Path]::GetFullPath($OcrSidecarRoot)
    }
    else {
        [System.IO.Path]::GetFullPath("$($Context.SourceRoot).ocr")
    }
    if (Test-PathWithin -Candidate $sidecarRoot -Parent $Context.SourceRoot) {
        throw 'OCR sidecar 目录不能位于只读原图库内部。'
    }
    return $sidecarRoot
}

function Invoke-TextSemantics {
    if (-not (Test-Path -LiteralPath $script:WslTextSemanticsScript -PathType Leaf)) {
        throw "缺少文本语义分析脚本：$script:WslTextSemanticsScript"
    }
    if ($InputPath -and $AlbumName) {
        throw 'InputPath 与 AlbumName 不能同时使用。'
    }
    if ($Random -and $Full) {
        throw 'Random 与 Full 不能同时使用；随机抽取必须通过 Limit 指定样本数。'
    }
    $context = Get-CatalogSourceContext
    $linuxHome = (& wsl.exe -d $WslDistribution -- bash -lc 'printf "%s" "$HOME"').Trim()
    if ($LASTEXITCODE -ne 0 -or -not $linuxHome) {
        throw '无法读取 WSL HOME。'
    }
    $safetyRevision = '6ec42827da0c1ff11e7a49dc269d2e810d27e108'
    $privacyRevision = 'cdbee75f17c01a7cc42f958dc650907174af0554'
    $python = "$linuxHome/.local/share/image-library/venvs/photo-safety/bin/python"
    $safetyModel = "$linuxHome/.local/share/image-library/models/qwen3guard-gen-4b/$safetyRevision"
    $privacyModel = "$linuxHome/.local/share/image-library/models/qwen3-4b-instruct-2507/$privacyRevision"
    foreach ($required in @($python, "$safetyModel/config.json", "$safetyModel/model.safetensors.index.json", "$privacyModel/config.json", "$privacyModel/model.safetensors.index.json")) {
        & wsl.exe -d $WslDistribution -- test -f $required
        if ($LASTEXITCODE -ne 0) {
            throw "文本语义模型运行文件不存在：$required。请先运行 semantic-models-download。"
        }
    }
    $sidecarRoot = Resolve-OcrSidecarRoot -Context $context
    if (-not (Test-Path -LiteralPath $sidecarRoot -PathType Container)) {
        throw "OCR sidecar 目录不存在：$sidecarRoot。请先运行 text-scan。"
    }
    $arguments = [System.Collections.Generic.List[string]]::new()
    foreach ($argument in @(
        (ConvertTo-WslPath -WindowsPath $script:WslTextSemanticsScript),
        '--database', (Resolve-WslCatalogPath),
        '--sidecar-root', (ConvertTo-WslPath -WindowsPath $sidecarRoot),
        '--safety-model-dir', $safetyModel,
        '--privacy-model-dir', $privacyModel,
        'analyze', '--source-identity', $context.SourceIdentity,
        '--limit', $(if ($Full) { '0' } else { [string]$Limit })
    )) {
        $arguments.Add($argument)
    }
    $albumPath = Get-SelectedAlbumRelativePath
    if ($albumPath) {
        $arguments.Add('--album')
        $arguments.Add($albumPath)
    }
    elseif ($InputPath) {
        $arguments.Add('--input-path')
        $arguments.Add((Normalize-PhotoPrismSubfolder -Path $InputPath))
    }
    foreach ($extension in @($FileExtension -split ',' | Where-Object { $_ })) {
        $arguments.Add('--extension')
        $arguments.Add($extension.Trim())
    }
    if ($Random) { $arguments.Add('--random') }
    if ($Force) { $arguments.Add('--force') }
    $arguments.Add('--scope')
    $arguments.Add($Scope)
    $arguments.Add('--classification')
    $arguments.Add($Classification)
    Write-Step '读取版本化 OCR sidecar，顺序运行文本安全与隐私语义模型；两份证据分别写入 SQLite，原文和原始模型输出不入库。'
    Write-Host "  OCR sidecar：$sidecarRoot"
    & wsl.exe -d $WslDistribution -- env PYTHONUNBUFFERED=1 CUBLAS_WORKSPACE_CONFIG=:4096:8 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 $python @arguments
    $semanticExitCode = $LASTEXITCODE
    if ($semanticExitCode -eq 2) {
        Write-Warning '文本语义分析已完成，但有个别 sidecar 或推理失败；成功证据已逐条保存。'
        $global:LASTEXITCODE = 0
        return
    }
    if ($semanticExitCode -ne 0) {
        throw "文本语义分析任务失败，退出码：$semanticExitCode"
    }
}

function Invoke-TextPipeline {
    Write-Step '执行单图/范围文本识别流程：OCR sidecar → 文本安全 → 隐私语义。'
    Invoke-TextScan
    Invoke-TextSemantics
}

function Invoke-MetadataScan {
    if (-not (Test-Path -LiteralPath $script:WslMetadataScannerScript -PathType Leaf)) {
        throw "缺少元信息扫描脚本：$($script:WslMetadataScannerScript)"
    }
    if ($InputPath -and $AlbumName) {
        throw 'InputPath 与 AlbumName 不能同时使用。'
    }
    if ($Random -and $Full) {
        throw 'Random 与 Full 不能同时使用；随机抽取必须通过 Limit 指定样本数。'
    }
    $context = Get-CatalogSourceContext
    $arguments = [System.Collections.Generic.List[string]]::new()
    foreach ($argument in @(
        (ConvertTo-WslPath -WindowsPath $script:WslMetadataScannerScript),
        '--database', (Resolve-WslCatalogPath),
        'analyze', '--source-identity', $context.SourceIdentity,
        '--limit', $(if ($Full) { '0' } else { [string]$Limit })
    )) {
        $arguments.Add($argument)
    }
    $albumPath = Get-SelectedAlbumRelativePath
    if ($albumPath) {
        $arguments.Add('--album')
        $arguments.Add($albumPath)
    }
    elseif ($InputPath) {
        $arguments.Add('--input-path')
        $arguments.Add((Normalize-PhotoPrismSubfolder -Path $InputPath))
    }
    foreach ($extension in @($FileExtension -split ',' | Where-Object { $_ })) {
        $arguments.Add('--extension')
        $arguments.Add($extension.Trim())
    }
    if ($Random) { $arguments.Add('--random') }
    if ($Force) { $arguments.Add('--force') }
    $arguments.Add('--scope')
    $arguments.Add($Scope)
    $arguments.Add('--classification')
    $arguments.Add($Classification)
    Write-Step '提取拍摄时间、相机、镜头和尺寸；不读取 GPS，原图保持只读。'
    & wsl.exe -d $WslDistribution -- python3 @arguments
    $metadataExitCode = $LASTEXITCODE
    if ($metadataExitCode -eq 2) {
        Write-Warning '元信息提取已完成，但有个别文件失败；成功结果已保存，失败项会在下次增量扫描时自动重试。'
        $global:LASTEXITCODE = 0
        return
    }
    if ($metadataExitCode -ne 0) {
        throw "元信息提取失败，退出码：$metadataExitCode"
    }
}

function Invoke-PerceptualHashScan {
    if (-not (Test-Path -LiteralPath $script:WslPerceptualHashScript -PathType Leaf)) {
        throw "缺少感知哈希脚本：$($script:WslPerceptualHashScript)"
    }
    if ($InputPath -and $AlbumName) {
        throw 'InputPath 与 AlbumName 不能同时使用。'
    }
    if ($Random -and $Full) {
        throw 'Random 与 Full 不能同时使用；随机抽取必须通过 Limit 指定样本数。'
    }
    $context = Get-CatalogSourceContext
    $arguments = [System.Collections.Generic.List[string]]::new()
    foreach ($argument in @(
        (ConvertTo-WslPath -WindowsPath $script:WslPerceptualHashScript),
        '--database', (Resolve-WslCatalogPath),
        'analyze', '--source-identity', $context.SourceIdentity,
        '--limit', $(if ($Full) { '0' } else { [string]$Limit })
    )) {
        $arguments.Add($argument)
    }
    $albumPath = Get-SelectedAlbumRelativePath
    if ($albumPath) {
        $arguments.Add('--album')
        $arguments.Add($albumPath)
    }
    elseif ($InputPath) {
        $arguments.Add('--input-path')
        $arguments.Add((Normalize-PhotoPrismSubfolder -Path $InputPath))
    }
    foreach ($extension in @($FileExtension -split ',' | Where-Object { $_ })) {
        $arguments.Add('--extension')
        $arguments.Add($extension.Trim())
    }
    if ($Random) { $arguments.Add('--random') }
    if ($Force) { $arguments.Add('--force') }
    $arguments.Add('--scope')
    $arguments.Add($Scope)
    $arguments.Add('--classification')
    $arguments.Add($Classification)
    Write-Step '计算 dHash-64 感知哈希；只写入候选证据，不重命名、不合并、不删除任何文件。'
    & wsl.exe -d $WslDistribution -- python3 @arguments
    $hashExitCode = $LASTEXITCODE
    if ($hashExitCode -eq 2) {
        Write-Warning '感知哈希已完成，但有个别文件失败；成功结果已保存，失败项会在下次增量扫描时自动重试。'
        $global:LASTEXITCODE = 0
        return
    }
    if ($hashExitCode -ne 0) {
        throw "感知哈希任务失败，退出码：$hashExitCode"
    }
}

function Export-DuplicateGroups {
    if (-not (Test-Path -LiteralPath $script:WslPerceptualHashScript -PathType Leaf)) {
        throw "缺少感知哈希脚本：$($script:WslPerceptualHashScript)"
    }
    $context = Get-CatalogSourceContext
    New-Item -ItemType Directory -Path $script:AuditRoot -Force | Out-Null
    $outputPath = Join-Path $script:AuditRoot 'duplicate-groups-latest.json'
    $linuxOutput = ConvertTo-WslPath -WindowsPath $outputPath
    $output = @(& wsl.exe -d $WslDistribution -- python3 (ConvertTo-WslPath -WindowsPath $script:WslPerceptualHashScript) `
        --database (Resolve-WslCatalogPath) report --source-identity $context.SourceIdentity `
        --max-distance $MaxDistance --output $linuxOutput 2>&1)
    if ($LASTEXITCODE -ne 0) {
        throw "生成相似候选报告失败：$(($output | Out-String).Trim())"
    }
    $result = (($output | Out-String).Trim() | ConvertFrom-Json)
    Write-Step '相似/重复候选报告已生成。'
    Write-Host "  已哈希内容：$($result.hashedContent)；候选分组：$($result.groupCount)；涉及内容：$($result.groupedContent)；路径：$($result.pathCount)"
    Write-Host "  报告：$outputPath"
    Write-Host '  这里只生成人工复核候选，不会自动移动、合并或删除文件。'
}

function Invoke-ArchiveExecute {
    if (-not (Test-Path -LiteralPath $script:WslArchiverScript -PathType Leaf)) {
        throw "缺少归档脚本：$($script:WslArchiverScript)"
    }
    if ($BatchId -lt 1) {
        throw 'archive-execute 必须通过 -BatchId 指定批次。'
    }
    $context = Get-CatalogSourceContext
    Write-Step "执行归档批次 $BatchId：逐文件 SHA-256 校验后移动到批次目录，不覆盖不同内容。"
    & wsl.exe -d $WslDistribution -- python3 (ConvertTo-WslPath -WindowsPath $script:WslArchiverScript) `
        --database (Resolve-WslCatalogPath) execute `
        --source-identity $context.SourceIdentity --batch $BatchId
    $archiveExitCode = $LASTEXITCODE
    if ($archiveExitCode -eq 2) {
        Write-Warning '归档已完成，但有个别项目失败；成功项目已入库，失败原因可在控制台归档页查看。'
        $global:LASTEXITCODE = 0
        return
    }
    if ($archiveExitCode -ne 0) {
        throw "归档执行失败，退出码：$archiveExitCode"
    }
}

function Invoke-ArchiveRestore {
    if (-not (Test-Path -LiteralPath $script:WslArchiverScript -PathType Leaf)) {
        throw "缺少归档脚本：$($script:WslArchiverScript)"
    }
    if ($BatchId -lt 1) {
        throw 'archive-restore 必须通过 -BatchId 指定批次。'
    }
    $context = Get-CatalogSourceContext
    $arguments = [System.Collections.Generic.List[string]]::new()
    foreach ($argument in @(
        (ConvertTo-WslPath -WindowsPath $script:WslArchiverScript),
        '--database', (Resolve-WslCatalogPath),
        'restore', '--source-identity', $context.SourceIdentity, '--batch', [string]$BatchId
    )) {
        $arguments.Add($argument)
    }
    foreach ($item in @($ItemId)) {
        if ($item) {
            $arguments.Add('--item')
            $arguments.Add([string]$item)
        }
    }
    $scope = if (@($ItemId).Count -gt 0) { "$(@($ItemId).Count) 项" } else { '全部已归档项目' }
    Write-Step "撤销归档批次 $BatchId 的 $scope：校验后移回原路径，不覆盖不同内容。"
    & wsl.exe -d $WslDistribution -- python3 @arguments
    $restoreExitCode = $LASTEXITCODE
    if ($restoreExitCode -eq 2) {
        Write-Warning '撤销归档已完成，但有个别项目失败；成功项目已恢复，失败原因可在控制台查看。'
        $global:LASTEXITCODE = 0
        return
    }
    if ($restoreExitCode -ne 0) {
        throw "撤销归档失败，退出码：$restoreExitCode"
    }
}

function Get-JsonObjectPropertyCount {
    param(
        [Parameter(Mandatory)][AllowNull()][object]$InputObject,
        [Parameter(Mandatory)][string]$Name
    )

    if ($null -eq $InputObject) {
        return 0
    }
    $property = $InputObject.PSObject.Properties[$Name]
    if ($null -eq $property -or $null -eq $property.Value) {
        return 0
    }
    return @($property.Value.PSObject.Properties).Count
}

function Invoke-ArchiveMigratePlan {
    if (-not (Test-Path -LiteralPath $script:WslArchiverScript -PathType Leaf)) {
        throw "缺少归档脚本：$($script:WslArchiverScript)"
    }
    $context = Get-CatalogSourceContext
    New-Item -ItemType Directory -Path $script:AuditRoot -Force | Out-Null
    $outputPath = if ($OutputPath) {
        [System.IO.Path]::GetFullPath($OutputPath)
    }
    else {
        Join-Path $script:AuditRoot 'archive-migration-plan-latest.json'
    }
    $arguments = [System.Collections.Generic.List[string]]::new()
    foreach ($argument in @(
        (ConvertTo-WslPath -WindowsPath $script:WslArchiverScript),
        '--database', (Resolve-WslCatalogPath),
        'migrate-plan', '--source-identity', $context.SourceIdentity,
        '--output', (ConvertTo-WslPath -WindowsPath $outputPath)
    )) {
        $arguments.Add($argument)
    }
    if ($BatchId -ge 1) {
        $arguments.Add('--batch')
        $arguments.Add([string]$BatchId)
    }
    $output = @(& wsl.exe -d $WslDistribution -- python3 @arguments 2>&1)
    if ($LASTEXITCODE -ne 0) {
        throw "旧归档迁回计划失败：$(($output | Out-String).Trim())"
    }
    $plan = (($output | Out-String).Trim() | ConvertFrom-Json)
    Write-Step '已生成旧归档迁回计划（只读，未移动任何文件）。'
    Write-Host "  可恢复：$($plan.counts.restore)；可复用：$($plan.counts.reuse)；冲突：$($plan.counts.conflict)；缺失：$($plan.counts.missing)；不安全：$($plan.counts.unsafe)"
    Write-Host "  冻结主类内容：$(Get-JsonObjectPropertyCount -InputObject $plan -Name 'frozenCategories') 项；计划：$outputPath"
    Write-Host '  核对计划后，运行 archive-migrate-execute -PlanPath 指定该文件执行迁回。'
}

function Invoke-ArchiveMigrateExecute {
    if (-not (Test-Path -LiteralPath $script:WslArchiverScript -PathType Leaf)) {
        throw "缺少归档脚本：$($script:WslArchiverScript)"
    }
    if (-not $PlanPath) {
        throw 'archive-migrate-execute 必须通过 -PlanPath 指定已核对通过的计划文件。'
    }
    $planFile = [System.IO.Path]::GetFullPath($PlanPath)
    if (-not (Test-Path -LiteralPath $planFile -PathType Leaf)) {
        throw "迁回计划文件不存在：$planFile"
    }
    $context = Get-CatalogSourceContext
    Write-Step '按计划逐文件校验 SHA-256 迁回原位置，并冻结人工主类与已分类状态；冲突保留归档文件。'
    & wsl.exe -d $WslDistribution -- python3 (ConvertTo-WslPath -WindowsPath $script:WslArchiverScript) `
        --database (Resolve-WslCatalogPath) migrate-execute `
        --source-identity $context.SourceIdentity --plan (ConvertTo-WslPath -WindowsPath $planFile)
    $migrationExitCode = $LASTEXITCODE
    if ($migrationExitCode -eq 2) {
        Write-Warning '迁回已完成，但个别项目失败或冲突；成功项目已恢复，失败原因可在归档台账查看。'
        $global:LASTEXITCODE = 0
        return
    }
    if ($migrationExitCode -ne 0) {
        throw "旧归档迁回失败，退出码：$migrationExitCode"
    }
}

function Invoke-OutputCopyPlan {
    if (-not (Test-Path -LiteralPath $script:WslCopierScript -PathType Leaf)) {
        throw "缺少输出复制脚本：$($script:WslCopierScript)"
    }
    if (-not $TargetPath) {
        throw 'output-copy-plan 必须通过 -TargetPath 指定图片源外的输出位置。'
    }
    $context = Get-CatalogSourceContext
    $arguments = [System.Collections.Generic.List[string]]::new()
    foreach ($argument in @(
        (ConvertTo-WslPath -WindowsPath $script:WslCopierScript),
        '--database', (Resolve-WslCatalogPath),
        'plan', '--source-identity', $context.SourceIdentity,
        '--target', (Resolve-WslOutputTargetPath -TargetPath $TargetPath), '--scope', $Scope,
        '--classification', $OutputClassification
    )) {
        $arguments.Add($argument)
    }
    if ($OutputCategory) {
        $arguments.Add('--category')
        $arguments.Add($OutputCategory)
    }
    foreach ($sha in @($Sha)) {
        if ($sha) {
            $arguments.Add('--sha')
            $arguments.Add($sha)
        }
    }
    $outputPath = if ($OutputPath) { [System.IO.Path]::GetFullPath($OutputPath) } else { '' }
    if ($outputPath) {
        $arguments.Add('--output')
        $arguments.Add((ConvertTo-WslPath -WindowsPath $outputPath))
    }
    $output = @(& wsl.exe -d $WslDistribution -- python3 @arguments 2>&1)
    if ($LASTEXITCODE -ne 0) {
        throw "生成输出计划失败：$(($output | Out-String).Trim())"
    }
    $plan = (($output | Out-String).Trim() | ConvertFrom-Json)
    Write-Step '已生成复制输出计划（只读，未复制任何文件）。'
    Write-Host "  输出位置：$($plan.targetDisplay)"
    Write-Host "  内容：$($plan.counts.copy) 可复制；$($plan.counts.skip_identical) 已存在相同内容；$($plan.counts.conflict) 冲突；$($plan.counts.missing) 缺失；$($plan.counts.unsafe) 不安全"
    Write-Host "  计划编号：$($plan.planId)；确认后运行 output-copy-execute -PlanPath 对应计划文件。"
    if ($outputPath) { Write-Host "  计划：$outputPath" }
}

function Invoke-OutputCopyExecute {
    if (-not (Test-Path -LiteralPath $script:WslCopierScript -PathType Leaf)) {
        throw "缺少输出复制脚本：$($script:WslCopierScript)"
    }
    if (-not $PlanPath) {
        throw 'output-copy-execute 必须通过 -PlanPath 指定已核对的输出计划文件。'
    }
    $planFile = [System.IO.Path]::GetFullPath($PlanPath)
    if (-not (Test-Path -LiteralPath $planFile -PathType Leaf)) {
        throw "输出计划文件不存在：$planFile"
    }
    Write-Step '按计划复制并逐文件校验 SHA-256；源文件与分类状态保持不变，同名不同内容拒绝覆盖。'
    & wsl.exe -d $WslDistribution -- python3 (ConvertTo-WslPath -WindowsPath $script:WslCopierScript) `
        --database (Resolve-WslCatalogPath) execute `
        --plan (ConvertTo-WslPath -WindowsPath $planFile)
    $copyExitCode = $LASTEXITCODE
    if ($copyExitCode -eq 2) {
        Write-Warning '复制输出已完成，但个别项目失败；已复制的副本与清单仍可用，可再次运行续跑。'
        $global:LASTEXITCODE = 0
        return
    }
    if ($copyExitCode -ne 0) {
        throw "复制输出失败，退出码：$copyExitCode"
    }
}

function Invoke-SensitivityFusion {
    if (-not (Test-Path -LiteralPath $script:WslFusionScript -PathType Leaf)) {
        throw "缺少敏感性融合脚本：$($script:WslFusionScript)"
    }
    $context = Get-CatalogSourceContext
    New-Item -ItemType Directory -Path $script:AuditRoot -Force | Out-Null
    $outputPath = Join-Path $script:AuditRoot 'sensitivity-conflicts-latest.json'
    $linuxOutput = ConvertTo-WslPath -WindowsPath $outputPath
    $output = @(& wsl.exe -d $WslDistribution -- python3 (ConvertTo-WslPath -WindowsPath $script:WslFusionScript) `
        --database (Resolve-WslCatalogPath) report --source-identity $context.SourceIdentity `
        --output $linuxOutput 2>&1)
    if ($LASTEXITCODE -ne 0) {
        throw "敏感性融合报告失败：$(($output | Out-String).Trim())"
    }
    $result = (($output | Out-String).Trim() | ConvertFrom-Json)
    Write-Step '敏感性融合报告已生成（只读，不修改任何证据）。'
    Write-Host "  内容：$($result.contentCount)；冲突：$($result.conflictCount)；策略：$($result.policyVersion)"
    Write-Host "  域分布：$(($result.domains.PSObject.Properties | ForEach-Object { $_.Name + '=' + $_.Value }) -join ', ')"
    Write-Host "  投影敏感性：$(($result.projectedSensitivity.PSObject.Properties | ForEach-Object { $_.Name + '=' + $_.Value }) -join ', ')"
    Write-Host "  冲突类型：$(($result.conflictKinds.PSObject.Properties | ForEach-Object { $_.Name + '=' + $_.Value }) -join ', ')"
    Write-Host "  报告：$outputPath"
}

function Install-TextScanRuntime {
    if (-not (Test-Path -LiteralPath $script:WslTextScannerInstallScript -PathType Leaf)) {
        throw "缺少文字安全扫描安装脚本：$script:WslTextScannerInstallScript"
    }
    $linuxScript = ConvertTo-WslPath -WindowsPath $script:WslTextScannerInstallScript
    Write-Step '在 WSL 用户目录安装固定版本 PP-OCRv6-medium 和独立 Python 环境。'
    & wsl.exe -d $WslDistribution -- bash $linuxScript
    if ($LASTEXITCODE -ne 0) {
        throw "文字安全扫描环境安装失败，退出码：$LASTEXITCODE"
    }
}

function Install-SemanticModels {
    if (-not (Test-Path -LiteralPath $script:WslSemanticModelDownloadScript -PathType Leaf)) {
        throw "缺少固定语义模型下载脚本：$script:WslSemanticModelDownloadScript"
    }
    $linuxScript = ConvertTo-WslPath -WindowsPath $script:WslSemanticModelDownloadScript
    Write-Step '下载固定 revision 的 Qwen3Guard-Gen-4B 与 Qwen3-4B-Instruct-2507。'
    & wsl.exe -d $WslDistribution -- bash $linuxScript
    if ($LASTEXITCODE -ne 0) {
        throw "固定语义模型下载失败，退出码：$LASTEXITCODE"
    }
}

function Invoke-PhotoSafetyModel {
    param(
        [Parameter(Mandatory)]
        [ValidateSet('nudenet', 'marqo')]
        [string]$SafetyModel
    )

    if (-not (Test-Path -LiteralPath $script:WslPhotoSafetyScript -PathType Leaf)) {
        throw "缺少照片安全扫描脚本：$script:WslPhotoSafetyScript"
    }
    if ($InputPath -and $AlbumName) {
        throw 'InputPath 与 AlbumName 不能同时使用。'
    }
    if ($Random -and $Full) {
        throw 'Random 与 Full 不能同时使用。'
    }
    $context = Get-CatalogSourceContext
    $linuxHome = (& wsl.exe -d $WslDistribution -- bash -lc 'printf "%s" "$HOME"').Trim()
    if ($LASTEXITCODE -ne 0 -or -not $linuxHome) {
        throw '无法读取 WSL HOME。'
    }
    $python = if ($SafetyModel -eq 'nudenet') {
        "$linuxHome/.local/share/image-library/venvs/wd-tagger/bin/python"
    }
    else {
        "$linuxHome/.local/share/image-library/venvs/photo-safety/bin/python"
    }
    $modelDirectory = if ($SafetyModel -eq 'nudenet') {
        "$linuxHome/.local/share/image-library/models/nudenet-320n/3.4.2"
    }
    else {
        "$linuxHome/.local/share/image-library/models/marqo-nsfw-image-detection-384/0c26ec22111b83f106d72a55f611ec35962bcb65"
    }
    foreach ($required in @($python, $modelDirectory)) {
        & wsl.exe -d $WslDistribution -- test -e $required
        if ($LASTEXITCODE -ne 0) {
            throw "照片安全扫描运行文件不存在：$required；请先运行 photo-safety-install。"
        }
    }
    $arguments = [System.Collections.Generic.List[string]]::new()
    foreach ($argument in @(
        (ConvertTo-WslPath -WindowsPath $script:WslPhotoSafetyScript),
        '--database', (Resolve-WslCatalogPath), '--model', $SafetyModel,
        '--model-dir', $modelDirectory,
        '--gpu-memory-limit-mib', [string]$SafetyGpuMemoryLimitMiB,
        'analyze', '--source-identity', $context.SourceIdentity,
        '--limit', $(if ($Full) { '0' } else { [string]$Limit })
    )) {
        $arguments.Add($argument)
    }
    $albumPath = Get-SelectedAlbumRelativePath
    if ($albumPath) {
        $arguments.Add('--album')
        $arguments.Add($albumPath)
    }
    elseif ($InputPath) {
        $arguments.Add('--input-path')
        $arguments.Add((Normalize-PhotoPrismSubfolder -Path $InputPath))
    }
    foreach ($extension in @($FileExtension -split ',' | Where-Object { $_ })) {
        $arguments.Add('--extension')
        $arguments.Add($extension.Trim())
    }
    if ($Random) { $arguments.Add('--random') }
    if ($Force) { $arguments.Add('--force') }
    if ($IncludeArtwork) { $arguments.Add('--all-content') }
    $label = if ($SafetyModel -eq 'nudenet') { 'NudeNet 320n 部位检测' } else { 'Marqo 384 全图 NSFW 分类' }
    $arguments.Add('--scope')
    $arguments.Add($Scope)
    $arguments.Add('--classification')
    $arguments.Add($Classification)
    Write-Step "运行 $label；结果作为独立模型证据写入 SQLite，不做融合；GPU 内存预算 $SafetyGpuMemoryLimitMiB MiB。"
    & wsl.exe -d $WslDistribution -- env PYTHONUNBUFFERED=1 $python @arguments
    $exitCode = $LASTEXITCODE
    if ($exitCode -eq 2) {
        Write-Warning "$label 已完成，但有个别图片失败；成功结果已逐张提交。"
        $global:LASTEXITCODE = 0
        return
    }
    if ($exitCode -ne 0) {
        throw "$label 失败，退出码：$exitCode"
    }
}

function Install-PhotoSafetyRuntime {
    if (-not (Test-Path -LiteralPath $script:WslPhotoSafetyInstallScript -PathType Leaf)) {
        throw "缺少照片安全模型安装脚本：$script:WslPhotoSafetyInstallScript"
    }
    Write-Step '在 WSL 用户目录安装固定版本 NudeNet 320n 与 Marqo NSFW 384；运行时不访问网络。'
    & wsl.exe -d $WslDistribution -- bash (ConvertTo-WslPath -WindowsPath $script:WslPhotoSafetyInstallScript)
    if ($LASTEXITCODE -ne 0) {
        throw "照片安全模型安装失败，退出码：$LASTEXITCODE"
    }
}

function Get-CatalogPending {
    param(
        [Parameter(Mandatory)][string]$SourceIdentity,
        [string]$RelativeInputPath
    )

    if ($Random -and $Full) {
        throw 'Random 与 Full 不能同时使用；随机抽取必须通过 Limit 指定样本数。'
    }
    $arguments = [System.Collections.Generic.List[string]]::new()
    foreach ($argument in @(
        'pending', '--source-identity', $SourceIdentity,
        '--limit', $(if ($Full) { '0' } else { [string]$Limit }),
        '--classification', $Classification
    )) {
        $arguments.Add($argument)
    }
    if ($RelativeInputPath) {
        $arguments.Add('--input-path')
        $arguments.Add((Normalize-PhotoPrismSubfolder -Path $RelativeInputPath))
    }
    foreach ($extension in @($FileExtension -split ',' | Where-Object { $_ })) {
        $normalizedExtension = '.' + $extension.Trim().TrimStart('.').ToLowerInvariant()
        if ($normalizedExtension -notin $script:VisionExtensions) {
            throw "不支持的文件扩展名筛选：$extension"
        }
        $arguments.Add('--extension')
        $arguments.Add($normalizedExtension)
    }
    if ($Force) {
        $arguments.Add('--force')
    }
    elseif ($RetryErrors) {
        $arguments.Add('--retry-errors')
    }
    if ($Random) {
        $arguments.Add('--random')
    }
    return Invoke-WslCatalogCommand -Arguments @($arguments)
}

function Import-CatalogClassification {
    param(
        [Parameter(Mandatory)][string]$SourceIdentity,
        [string]$ManifestPath = $script:WslClassificationManifestFile,
        [switch]$LastOnly
    )

    $linuxManifest = ConvertTo-WslPath -WindowsPath $ManifestPath
    $arguments = [System.Collections.Generic.List[string]]::new()
    foreach ($argument in @(
        'import', '--source-identity', $SourceIdentity, '--manifest', $linuxManifest
    )) {
        $arguments.Add($argument)
    }
    if ($LastOnly) {
        $arguments.Add('--last-only')
    }
    return Invoke-WslCatalogCommand -Arguments @($arguments)
}

function Export-CatalogManifests {
    $context = Get-CatalogSourceContext
    $manifestRoot = Get-ActiveCatalogManifestRoot
    if (-not (Test-Path -LiteralPath $manifestRoot -PathType Container)) {
        New-Item -ItemType Directory -Path $manifestRoot -Force | Out-Null
    }
    $linuxOutput = ConvertTo-WslPath -WindowsPath $manifestRoot
    $result = Invoke-WslCatalogCommand -Arguments @(
        'export', '--source-identity', $context.SourceIdentity, '--output-directory', $linuxOutput
    )
    Write-Step "虚拟分流清单已更新：$manifestRoot"
    foreach ($property in $result.manifests.PSObject.Properties | Sort-Object Name) {
        Write-Host "  $($property.Name)：$($property.Value.count)"
    }
    return $result
}

function Show-CatalogStatus {
    $context = Get-CatalogSourceContext
    $result = Invoke-WslCatalogCommand -Arguments @('status', '--source-identity', $context.SourceIdentity)
    Write-Step "WSL 目录库状态：$($result.database)"
    Write-Host "  图片库：$($context.LibraryName)；源目录：$($context.SourceRoot)"
    Write-Host "  SQLite 完整性：$($result.integrityCheck)"
    Write-Host "  活跃文件：$($result.activeCount)"
    Write-Host "  唯一内容：$($result.uniqueContentCount)；重复路径：$($result.duplicatePathCount)；唯一待分类：$($result.pendingUniqueCount)"
    Write-Host "  分类状态：$((@($result.classificationStates.PSObject.Properties | ForEach-Object { $_.Name + '=' + $_.Value })) -join ', ')"
    Write-Host "  内容类型：$((@($result.contentTypes.PSObject.Properties | ForEach-Object { $_.Name + '=' + $_.Value })) -join ', ')"
    Write-Host "  获取方式：$((@($result.captureTypes.PSObject.Properties | ForEach-Object { $_.Name + '=' + $_.Value })) -join ', ')"
    Write-Host "  视觉媒介：$((@($result.visualMedia.PSObject.Properties | ForEach-Object { $_.Name + '=' + $_.Value })) -join ', ')"
    Write-Host "  绘画存在：$((@($result.artworkPresence.PSObject.Properties | ForEach-Object { $_.Name + '=' + $_.Value })) -join ', ')"
    Write-Host "  用途标签：$((@($result.purposeTags.PSObject.Properties | ForEach-Object { $_.Name + '=' + $_.Value })) -join ', ')"
    Write-Host "  主体标签：$((@($result.subjectTags.PSObject.Properties | ForEach-Object { $_.Name + '=' + $_.Value })) -join ', ')"
    Write-Host "  场景标签：$((@($result.sceneTags.PSObject.Properties | ForEach-Object { $_.Name + '=' + $_.Value })) -join ', ')"
    Write-Host "  文档标签：$((@($result.documentTags.PSObject.Properties | ForEach-Object { $_.Name + '=' + $_.Value })) -join ', ')"
    Write-Host "  界面标签：$((@($result.uiTags.PSObject.Properties | ForEach-Object { $_.Name + '=' + $_.Value })) -join ', ')"
    Write-Host "  隐私线索：$((@($result.privacySignals.PSObject.Properties | ForEach-Object { $_.Name + '=' + $_.Value })) -join ', ')"
    Write-Host "  质量标签：$((@($result.qualityTags.PSObject.Properties | ForEach-Object { $_.Name + '=' + $_.Value })) -join ', ')"
    Write-Host "  绘画标签：$((@($result.artworkTags.PSObject.Properties | ForEach-Object { $_.Name + '=' + $_.Value })) -join ', ')"
    Write-Host "  meme：$($result.memeCount)"
    Write-Host "  纯绘画导出候选：$($result.artworkCandidateCount)"
    Write-Host "  人脸分析候选：$($result.faceCandidateCount)"
    Write-Host "  人工复核：$($result.reviewRequiredCount)"
    Write-Host "  人工决定：$((@($result.humanReviewStates.PSObject.Properties | ForEach-Object { $_.Name + '=' + $_.Value })) -join ', ')"
}

function Get-ReviewServerState {
    if (-not (Test-Path -LiteralPath $script:ReviewServerStateFile -PathType Leaf)) {
        return $null
    }
    try {
        return Get-Content -LiteralPath $script:ReviewServerStateFile -Raw | ConvertFrom-Json
    }
    catch {
        return $null
    }
}

function Test-ReviewServerState {
    param([Parameter(Mandatory)][object]$State)

    try {
        $headers = @{ 'X-Review-Token' = [string]$State.token }
        $result = Invoke-RestMethod -Uri ([string]$State.baseUrl + '/api/health') -Headers $headers -TimeoutSec 2 -NoProxy
        return $result.status -eq 'ok'
    }
    catch {
        return $false
    }
}

function Stop-ReviewServerProcesses {
    param([Parameter(Mandatory)][object]$State)

    foreach ($propertyName in @('proxyProcessId', 'backendProcessId')) {
        $property = $State.PSObject.Properties[$propertyName]
        if (-not $property -or -not $property.Value) {
            continue
        }
        $process = Get-Process -Id ([int]$property.Value) -ErrorAction SilentlyContinue
        if ($process -and $process.ProcessName -in @('python', 'python3', 'wsl')) {
            Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
        }
    }
}

function Start-LocalReviewUi {
    $existing = Get-ReviewServerState
    if ($existing -and (Test-ReviewServerState -State $existing)) {
        $existingUrl = [string]$existing.baseUrl + '/?token=' + [Uri]::EscapeDataString([string]$existing.token)
        Write-Step "本地图库控制台已在运行：$($existing.baseUrl)"
        if ($Open) {
            Start-Process $existingUrl
        }
        return
    }
    if ($existing) {
        Stop-ReviewServerProcesses -State $existing
        Remove-Item -LiteralPath $script:ReviewServerStateFile -Force -ErrorAction SilentlyContinue
    }

    $requiredPaths = @(
        $script:WslReviewServerScript
        $script:WindowsReviewProxyScript
        $script:TaxonomyFile
        (Join-Path $script:LegacyAssetsRoot 'index.html')
        (Join-Path $script:LegacyAssetsRoot 'app.js')
        (Join-Path $script:LegacyAssetsRoot 'styles.css')
        (Join-Path $script:V2AssetsRoot 'index.html')
        (Join-Path $script:V2AssetsRoot 'js/app.js')
        (Join-Path $script:V2AssetsRoot 'styles.css')
    )
    foreach ($requiredPath in $requiredPaths) {
        if (-not (Test-Path -LiteralPath $requiredPath -PathType Leaf)) {
            throw "缺少人工复核组件：$requiredPath"
        }
    }
    if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
        throw '未找到 wsl.exe。'
    }
    $windowsPython = Get-Command python.exe -ErrorAction SilentlyContinue
    if (-not $windowsPython) {
        throw '未找到 Windows Python，无法建立仅限本机的 WSL 复核桥接。'
    }
    $windowsPowerShellAlias = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'Microsoft\WindowsApps\pwsh.exe'
    if (-not (Test-Path -LiteralPath $windowsPowerShellAlias -PathType Leaf)) {
        throw '未找到 Windows PowerShell 7，无法从 WSL 控制台启动分类任务。'
    }

    $context = Get-CatalogSourceContext
    $albumContext = Get-AlbumRegistryContext
    $linuxServerScript = ConvertTo-WslPath -WindowsPath $script:WslReviewServerScript
    $linuxLegacyAssetsRoot = ConvertTo-WslPath -WindowsPath $script:LegacyAssetsRoot
    $linuxV2AssetsRoot = ConvertTo-WslPath -WindowsPath $script:V2AssetsRoot
    $linuxPreviewRoot = ConvertTo-WslPath -WindowsPath (Get-ActivePreviewRoot)
    $linuxTaxonomyPath = ConvertTo-WslPath -WindowsPath $script:TaxonomyFile
    $linuxAlbumRegistryPath = ConvertTo-WslPath -WindowsPath $albumContext.RegistryFile
    $linuxWindowsPowerShell = ConvertTo-WslPath -WindowsPath $windowsPowerShellAlias
    $wslNet = (& wsl.exe -d $WslDistribution -- sh -c 'echo "$HOME/.local/share/image-library/catalog.sqlite3"; hostname -I; ip route show default' 2>&1 | Out-String).Trim() -split "`r?`n"
    $linuxCatalogPath = if ($CatalogPath) { $CatalogPath } elseif ($wslNet.Count -ge 1 -and $wslNet[0].Trim()) { $wslNet[0].Trim() } else { Resolve-WslCatalogPath }
    $wslAddress = if ($wslNet.Count -ge 2) { ($wslNet[1].Trim() -split '\s+')[0] } else { '' }
    $defaultRoute = if ($wslNet.Count -ge 3) { $wslNet[2].Trim() -split '\s+' } else { @() }
    $wslGateway = if ($defaultRoute.Count -ge 3 -and $defaultRoute[0] -eq 'default' -and $defaultRoute[1] -eq 'via') { $defaultRoute[2] } else { $null }
    if ($wslAddress -notmatch '^\d{1,3}(\.\d{1,3}){3}$' -or $wslGateway -notmatch '^\d{1,3}(\.\d{1,3}){3}$') {
        throw '无法确定 WSL 本机桥接地址。'
    }
    $catalogSourceIdentity = ($context.SourceRoot -replace '[\\/]+', '')
    $tokenBytes = [byte[]]::new(32)
    [System.Security.Cryptography.RandomNumberGenerator]::Fill($tokenBytes)
    $token = [Convert]::ToHexString($tokenBytes).ToLowerInvariant()
    $config = @{
        host = '0.0.0.0'
        bridgeClient = $wslGateway
        port = $ReviewPort
        token = $token
        database = $linuxCatalogPath
        sourceIdentity = $catalogSourceIdentity
        legacyAssetsRoot = $linuxLegacyAssetsRoot
        v2AssetsRoot = $linuxV2AssetsRoot
        previewRoot = $linuxPreviewRoot
        taxonomyPath = $linuxTaxonomyPath
        albumRegistryPath = $linuxAlbumRegistryPath
        libraryName = $context.LibraryName
        albums = @($albumContext.Registry.albums | Sort-Object name | ForEach-Object {
            @{ name = [string]$_.name; path = [string]$_.path }
        })
        windowsEntry = (Join-Path $script:ProjectRoot 'image-library.ps1')
        windowsPowerShell = $linuxWindowsPowerShell
        runtimeRoot = $script:RuntimeRoot
        distribution = $WslDistribution
        ollamaUri = $OllamaUri
        ollamaModel = $Model
    }
    $configJson = $config | ConvertTo-Json -Compress
    $configBase64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($configJson))
    $backendProcess = Start-Process `
        -FilePath (Get-Command wsl.exe).Source `
        -ArgumentList @('-d', $WslDistribution, '--', 'python3', $linuxServerScript, '--config-base64', $configBase64) `
        -WindowStyle Hidden `
        -PassThru
    $proxyProcess = Start-Process `
        -FilePath $windowsPython.Source `
        -ArgumentList @($script:WindowsReviewProxyScript, '--listen-port', $ReviewPort, '--target-host', $wslAddress, '--target-port', $ReviewPort) `
        -WindowStyle Hidden `
        -PassThru
    $baseUrl = "http://127.0.0.1:$ReviewPort"
    $state = [pscustomobject]@{
        schemaVersion = 1
        baseUrl = $baseUrl
        token = $token
        backendProcessId = $backendProcess.Id
        proxyProcessId = $proxyProcess.Id
        library = $context.LibraryName
        sourceIdentity = $context.SourceRoot
        startedAtUtc = [DateTime]::UtcNow.ToString('O')
    }
    $ready = $false
    for ($attempt = 0; $attempt -lt 60; $attempt++) {
        if ($backendProcess.HasExited -or $proxyProcess.HasExited) {
            break
        }
        if (Test-ReviewServerState -State $state) {
            $ready = $true
            break
        }
        Start-Sleep -Milliseconds 60
    }
    if (-not $ready) {
        Stop-ReviewServerProcesses -State $state
        throw '人工复核服务启动失败；本地端口可能已被占用。'
    }
    Write-JsonAtomic -Path $script:ReviewServerStateFile -Value $state -Depth 5
    $url = $baseUrl + '/?token=' + [Uri]::EscapeDataString($token)
    Write-Step "本地图库控制台已启动：$baseUrl"
    Write-Host '  仅监听 127.0.0.1；支持多图库预览、人工复核、白名单任务和项目回收站。'
    if ($Open) {
        Start-Process $url
    }
}

function Stop-LocalReviewUi {
    $state = Get-ReviewServerState
    if (-not $state) {
        Write-Step '没有已登记的人工复核服务。'
        return
    }
    if (Test-ReviewServerState -State $state) {
        try {
            Invoke-RestMethod `
                -Uri ([string]$state.baseUrl + '/api/shutdown') `
                -Method Post `
                -Headers @{ 'X-Review-Token' = [string]$state.token } `
                -TimeoutSec 5 `
                -NoProxy | Out-Null
        }
        catch {
            throw "无法安全关闭人工复核服务：$($_.Exception.Message)"
        }
    }
    Start-Sleep -Milliseconds 350
    Stop-ReviewServerProcesses -State $state
    Remove-Item -LiteralPath $script:ReviewServerStateFile -Force -ErrorAction SilentlyContinue
    Write-Step '人工复核服务已关闭。'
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

function Resolve-VisionInput {
    $context = Get-CatalogSourceContext
    $sourceRoot = $context.SourceRoot
    if ($InputPath -and $AlbumName) {
        throw 'InputPath 与 AlbumName 不能同时使用；请选择一个分类范围。'
    }

    $relativeInputPath = if ($AlbumName) {
        Get-SelectedAlbumRelativePath
    }
    elseif ($InputPath) {
        Normalize-PhotoPrismSubfolder -Path $InputPath
    }
    else {
        $null
    }
    if (-not $relativeInputPath) {
        return [pscustomobject]@{ SourceRoot = $sourceRoot; SourceIdentity = $context.SourceIdentity; Input = $sourceRoot; RelativeInputPath = $null }
    }

    $candidate = [System.IO.Path]::GetFullPath((Join-Path $sourceRoot $relativeInputPath.Replace('/', [System.IO.Path]::DirectorySeparatorChar)))
    if (-not (Test-PathWithin -Candidate $candidate -Parent $sourceRoot)) {
        throw "输入越过图片源边界：$relativeInputPath"
    }
    if (-not (Test-Path -LiteralPath $candidate)) {
        throw "图片源内不存在输入路径：$relativeInputPath"
    }

    return [pscustomobject]@{ SourceRoot = $sourceRoot; SourceIdentity = $context.SourceIdentity; Input = $candidate; RelativeInputPath = $relativeInputPath }
}

function Get-VisionInputFiles {
    param([Parameter(Mandatory)][string]$Path)

    $item = Get-Item -LiteralPath $Path -Force
    $candidates = @(if ($item.PSIsContainer) {
        Get-ChildItem -LiteralPath $item.FullName -File -Recurse -Force | Sort-Object FullName
    }
    else {
        $item
    })

    $reparsePoints = @($candidates | Where-Object {
        ($_.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
    })
    if ($reparsePoints.Count -gt 0) {
        throw '输入包含重解析点/符号链接；为避免越过图片源边界，拒绝分类。'
    }

    $supported = @($candidates | Where-Object { $_.Extension.ToLowerInvariant() -in $script:VisionExtensions })
    if (-not $item.PSIsContainer -and $supported.Count -eq 0) {
        throw "当前视觉后端不支持此文件格式：$($item.Extension)。"
    }
    if ($supported.Count -eq 0) {
        throw '输入中没有受支持的图片。'
    }

    $selected = @(if ($Full -or $Limit -eq 0 -or $Limit -ge $supported.Count) {
        $supported
    } else {
        $supported | Select-Object -First $Limit
    })
    return [pscustomobject]@{
        Files            = @($selected)
        SupportedCount   = $supported.Count
        UnsupportedCount = $candidates.Count - $supported.Count
    }
}

function Resolve-WindowsFfmpeg {
    if ($FfmpegPath) {
        if (-not (Test-Path -LiteralPath $FfmpegPath -PathType Leaf)) {
            throw "FfmpegPath 不存在：$FfmpegPath"
        }
        return (Get-Item -LiteralPath $FfmpegPath).FullName
    }
    $pathCommand = Get-Command ffmpeg.exe -ErrorAction SilentlyContinue
    if ($pathCommand) {
        return $pathCommand.Source
    }
    foreach ($candidate in @('C:\ffmpeg\bin\ffmpeg.exe', 'D:\Install\ffmpeg\bin\ffmpeg.exe')) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return $candidate
        }
    }
    return $null
}

function Get-VisionPreprocessingVersion {
    param([Parameter(Mandatory)][object]$File)

    if ([string]$File.Extension -in @('.heic', '.HEIC', '.heif', '.HEIF')) {
        return $script:HeifVisionPreprocessingVersion
    }
    return $script:DefaultVisionPreprocessingVersion
}

function ConvertTo-VisionPayload {
    param(
        [Parameter(Mandatory)][System.IO.FileInfo]$File,
        [Parameter(Mandatory)][byte[]]$SourceBytes,
        [ValidateRange(128, 4096)][int]$MaxDimension = 1600
    )

    if ($File.Extension.ToLowerInvariant() -notin $script:VisionExtensions) {
        throw "不支持的视觉输入格式：$($File.Extension)"
    }
    if (-not (Test-Path -LiteralPath $script:VisionCacheRoot -PathType Container)) {
        New-Item -ItemType Directory -Path $script:VisionCacheRoot -Force | Out-Null
    }
    $temporaryPath = Join-Path $script:VisionCacheRoot (([Guid]::NewGuid().ToString('N')) + '.jpg')
    $decodedHeifPath = Join-Path $script:VisionCacheRoot (([Guid]::NewGuid().ToString('N')) + '.heif-decoded.jpg')
    if (-not (Test-PathWithin -Candidate $temporaryPath -Parent $script:VisionCacheRoot)) {
        throw '临时视觉文件越过缓存目录边界。'
    }

    $linuxSource = ConvertTo-WslPath -WindowsPath $File.FullName
    $linuxTemporary = ConvertTo-WslPath -WindowsPath $temporaryPath
    $scaleFilter = "scale=w=${MaxDimension}:h=${MaxDimension}:force_original_aspect_ratio=decrease:flags=lanczos,format=yuv420p"
    try {
        $ffmpegInput = $linuxSource
        $heifProblem = $null
        if ($File.Extension.ToLowerInvariant() -in @('.heic', '.heif')) {
            $linuxDecodedHeif = ConvertTo-WslPath -WindowsPath $decodedHeifPath
            $linuxHeifDecoder = ConvertTo-WslPath -WindowsPath $script:WslHeifDecodeScript
            $helperOutput = @(& wsl.exe -d $WslDistribution -- python3 $linuxHeifDecoder `
                --input $linuxSource --output $linuxDecodedHeif --quality 95 2>&1)
            if ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath $decodedHeifPath -PathType Leaf)) {
                $ffmpegInput = $linuxDecodedHeif
            }
            else {
                $heifProblem = "heif_decode：$(($helperOutput | Out-String).Trim())"
                if (Test-Path -LiteralPath $decodedHeifPath -PathType Leaf) {
                    Remove-Item -LiteralPath $decodedHeifPath -Force
                }
                $heifOutput = @(& wsl.exe -d $WslDistribution -- heif-convert `
                    --quiet --quality 95 $linuxSource $linuxDecodedHeif 2>&1)
                if ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath $decodedHeifPath -PathType Leaf)) {
                    $ffmpegInput = $linuxDecodedHeif
                }
                else {
                    $heifProblem += "；libheif：$(($heifOutput | Out-String).Trim())"
                    if (Test-Path -LiteralPath $decodedHeifPath -PathType Leaf) {
                        Remove-Item -LiteralPath $decodedHeifPath -Force
                    }
                    $thumbnailOutput = @(& wsl.exe -d $WslDistribution -- heif-thumbnailer `
                        -s $MaxDimension $linuxSource $linuxDecodedHeif 2>&1)
                    if ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath $decodedHeifPath -PathType Leaf)) {
                        $ffmpegInput = $linuxDecodedHeif
                    }
                    else {
                        $heifProblem += "；heif-thumbnailer：$(($thumbnailOutput | Out-String).Trim())"
                    }
                }
            }
        }
        $ffmpegOutput = @(& wsl.exe -d $WslDistribution -- ffmpeg `
            -v error -nostdin -i $ffmpegInput -map_metadata -1 -vframes 1 `
            -vf $scaleFilter `
            -qscale 3 -y $linuxTemporary 2>&1)
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $temporaryPath -PathType Leaf)) {
            $wslProblem = ($ffmpegOutput | Out-String).Trim()
            $windowsFfmpeg = Resolve-WindowsFfmpeg
            if (-not $windowsFfmpeg) {
                throw "本地解码链失败，且未找到 Windows FFmpeg：$heifProblem；WSL FFmpeg：$wslProblem"
            }
            $windowsOutput = @(& $windowsFfmpeg `
                -v error -nostdin -i $File.FullName -map_metadata -1 -vframes 1 `
                -vf $scaleFilter `
                -qscale 3 -y $temporaryPath 2>&1)
            if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $temporaryPath -PathType Leaf)) {
                throw "本地解码链全部失败。$heifProblem；WSL FFmpeg：$wslProblem；Windows FFmpeg：$(($windowsOutput | Out-String).Trim())"
            }
        }
        return ,([System.IO.File]::ReadAllBytes($temporaryPath))
    }
    finally {
        if (Test-Path -LiteralPath $temporaryPath -PathType Leaf) {
            Remove-Item -LiteralPath $temporaryPath -Force
        }
        if (Test-Path -LiteralPath $decodedHeifPath -PathType Leaf) {
            Remove-Item -LiteralPath $decodedHeifPath -Force
        }
    }
}

function Resolve-RoutingContentType {
    param(
        [Parameter(Mandatory)][string]$CaptureType,
        [Parameter(Mandatory)][string]$VisualMedium
    )

    if ($CaptureType -eq 'screenshot') {
        return 'screenshot'
    }
    if ($CaptureType -eq 'mixed' -or $VisualMedium -eq 'mixed') {
        return 'mixed'
    }
    if ($VisualMedium -eq 'document' -or
        ($CaptureType -eq 'scan' -and $VisualMedium -eq 'text_graphic')) {
        return 'document'
    }
    if ($VisualMedium -in @('illustration', 'painting', 'manga', '3d_render')) {
        return 'artwork'
    }
    if ($VisualMedium -eq 'photograph') {
        return 'photo'
    }
    return 'unknown'
}

function ConvertTo-ModelConfidence {
    param(
        [Parameter(Mandatory)][object]$Value,
        [Parameter(Mandatory)][string]$Label
    )

    try {
        $number = [double]$Value
    }
    catch {
        throw "$Label 不是有效数字。"
    }
    if ([double]::IsNaN($number) -or [double]::IsInfinity($number) -or $number -lt 0) {
        throw "$Label 不是有效的非负有限数字。"
    }
    if ($number -le 1) {
        return $number
    }
    if ($number -le 100) {
        return $number / 100
    }
    throw "$Label 超出 0–1 或 0–100 范围。"
}

function Get-OllamaDurationMilliseconds {
    param(
        [Parameter(Mandatory)][object]$Response,
        [Parameter(Mandatory)][string]$PropertyName
    )

    $property = $Response.PSObject.Properties[$PropertyName]
    if (-not $property -or $null -eq $property.Value) {
        return $null
    }
    return [Math]::Round(([double]$property.Value / 1000000), 1)
}

function ConvertTo-ValidatedVisionTagList {
    param(
        [Parameter(Mandatory)][object]$Value,
        [Parameter(Mandatory)][string[]]$Allowed,
        [Parameter(Mandatory)][string]$Label,
        [string[]]$FallbackTags = @()
    )

    $tags = @($Value | ForEach-Object { [string]$_ } | Select-Object -Unique)
    if ($tags.Count -eq 0 -or @($tags | Where-Object { $_ -notin $Allowed }).Count -gt 0) {
        throw "模型返回了无效$Label。"
    }
    $specific = @($tags | Where-Object { $_ -notin $FallbackTags })
    if ($specific.Count -gt 0) {
        return $specific
    }
    foreach ($fallback in $FallbackTags) {
        if ($tags -contains $fallback) {
            return $fallback
        }
    }
    return $tags
}

function ConvertFrom-VisionClassificationResponse {
    param(
        [Parameter(Mandatory)][object]$Response,
        [Parameter(Mandatory)][object]$File,
        [Parameter(Mandatory)][string]$RelativePath,
        [Parameter(Mandatory)][string]$Sha256,
        [Parameter(Mandatory)][double]$ClientElapsedMilliseconds
    )

    $classification = [string]$Response.message.content | ConvertFrom-Json
    $requiredProperties = @(
        'captureType', 'visualMedium', 'purposeTags', 'subjectTags', 'sceneTags',
        'documentTags', 'uiTags', 'privacySignals', 'qualityTags', 'artworkTags',
        'sensitivity', 'contentConfidence', 'sensitivityConfidence', 'realPerson',
        'memeConfidence', 'summary', 'signals'
    )
    foreach ($property in $requiredProperties) {
        if ($property -notin $classification.PSObject.Properties.Name) {
            throw "模型结果缺少字段：$property"
        }
    }

    if ($classification.captureType -notin @('camera', 'screenshot', 'scan', 'standalone', 'mixed', 'unknown')) {
        throw "模型返回了无效获取类型：$($classification.captureType)"
    }
    if ($classification.visualMedium -notin @('photograph', 'illustration', 'painting', 'manga', '3d_render', 'text_graphic', 'document', 'mixed', 'unknown')) {
        throw "模型返回了无效视觉媒介：$($classification.visualMedium)"
    }
    if ($classification.sensitivity -notin @('normal', 'personal_private', 'identity_document', 'financial', 'conversation', 'adult', 'unknown')) {
        throw "模型返回了无效敏感类型：$($classification.sensitivity)"
    }
    if ($classification.realPerson -notin @('none', 'present', 'uncertain')) {
        throw "模型返回了无效真人状态：$($classification.realPerson)"
    }

    $purposeTags = @(ConvertTo-ValidatedVisionTagList -Value $classification.purposeTags -Allowed $script:VisionTagEnums.purposeTags -Label '用途标签' -FallbackTags @('ordinary', 'unknown'))
    $subjectTags = @(ConvertTo-ValidatedVisionTagList -Value $classification.subjectTags -Allowed $script:VisionTagEnums.subjectTags -Label '主体标签')
    $sceneTags = @(ConvertTo-ValidatedVisionTagList -Value $classification.sceneTags -Allowed $script:VisionTagEnums.sceneTags -Label '场景标签' -FallbackTags @('unknown'))
    $documentTags = @(ConvertTo-ValidatedVisionTagList -Value $classification.documentTags -Allowed $script:VisionTagEnums.documentTags -Label '文档标签' -FallbackTags @('none'))
    $uiTags = @(ConvertTo-ValidatedVisionTagList -Value $classification.uiTags -Allowed $script:VisionTagEnums.uiTags -Label '界面标签' -FallbackTags @('none'))
    $privacySignals = @(ConvertTo-ValidatedVisionTagList -Value $classification.privacySignals -Allowed $script:VisionTagEnums.privacySignals -Label '隐私信号' -FallbackTags @('none'))
    $qualityTags = @(ConvertTo-ValidatedVisionTagList -Value $classification.qualityTags -Allowed $script:VisionTagEnums.qualityTags -Label '质量标签' -FallbackTags @('clear'))
    $artworkTags = @(ConvertTo-ValidatedVisionTagList -Value $classification.artworkTags -Allowed $script:VisionTagEnums.artworkTags -Label '绘画标签' -FallbackTags @('none'))

    $contentConfidence = ConvertTo-ModelConfidence -Value $classification.contentConfidence -Label '内容置信度'
    $sensitivityConfidence = ConvertTo-ModelConfidence -Value $classification.sensitivityConfidence -Label '敏感度置信度'
    $memeConfidence = ConvertTo-ModelConfidence -Value $classification.memeConfidence -Label 'Meme 置信度'
    $contentType = Resolve-RoutingContentType -CaptureType $classification.captureType -VisualMedium $classification.visualMedium
    $isMeme = $purposeTags -contains 'meme'
    $reviewPrivacySignals = @('address', 'phone_number', 'email_address', 'account_identifier', 'credential', 'signature', 'location', 'license_plate', 'medical_information')
    $reviewRequired = (
        $contentType -in @('mixed', 'unknown') -or
        $classification.captureType -in @('mixed', 'unknown') -or
        $classification.visualMedium -in @('mixed', 'unknown') -or
        $purposeTags -contains 'unknown' -or
        $classification.sensitivity -ne 'normal' -or
        $classification.realPerson -eq 'uncertain' -or
        @($privacySignals | Where-Object { $_ -in $reviewPrivacySignals }).Count -gt 0 -or
        $contentConfidence -lt 0.75 -or
        $sensitivityConfidence -lt 0.75
    )

    return [pscustomobject]@{
        path = $RelativePath
        sha256 = $Sha256
        length = [Int64]$File.Length
        status = 'classified'
        preprocessingVersion = Get-VisionPreprocessingVersion -File $File
        contentType = $contentType
        captureType = [string]$classification.captureType
        visualMedium = [string]$classification.visualMedium
        purposeTags = $purposeTags
        subjectTags = $subjectTags
        sceneTags = $sceneTags
        documentTags = $documentTags
        uiTags = $uiTags
        privacySignals = $privacySignals
        qualityTags = $qualityTags
        artworkTags = $artworkTags
        sensitivity = [string]$classification.sensitivity
        contentConfidence = $contentConfidence
        sensitivityConfidence = $sensitivityConfidence
        realPerson = [string]$classification.realPerson
        isMeme = $isMeme
        memeConfidence = $memeConfidence
        faceAnalysisCandidate = ($contentType -eq 'photo' -and $classification.realPerson -eq 'present')
        metadataStatus = 'weak'
        reviewRequired = $reviewRequired
        summary = [string]$classification.summary
        signals = @($classification.signals | ForEach-Object { [string]$_ })
        performance = [pscustomobject]@{
            clientElapsedMilliseconds = $ClientElapsedMilliseconds
            totalMilliseconds = Get-OllamaDurationMilliseconds -Response $Response -PropertyName 'total_duration'
            loadMilliseconds = Get-OllamaDurationMilliseconds -Response $Response -PropertyName 'load_duration'
            promptEvalMilliseconds = Get-OllamaDurationMilliseconds -Response $Response -PropertyName 'prompt_eval_duration'
            evalMilliseconds = Get-OllamaDurationMilliseconds -Response $Response -PropertyName 'eval_duration'
        }
    }
}

function New-VisionClassificationErrorEntry {
    param(
        [Parameter(Mandatory)][object]$File,
        [Parameter(Mandatory)][string]$RelativePath,
        [Parameter(Mandatory)][string]$Message
    )

    return [pscustomobject]@{
        path = $RelativePath
        length = [Int64]$File.Length
        status = 'error'
        preprocessingVersion = Get-VisionPreprocessingVersion -File $File
        metadataStatus = 'weak'
        reviewRequired = $true
        error = $Message
    }
}

function Save-WslClassificationProgress {
    param(
        [Parameter(Mandatory)][object]$Backend,
        [Parameter(Mandatory)][object]$Resolved,
        [Parameter(Mandatory)][object]$Selection,
        [Parameter(Mandatory)][AllowEmptyCollection()][System.Collections.Generic.List[object]]$Entries,
        [Parameter(Mandatory)][int]$ErrorCount,
        [Parameter(Mandatory)][bool]$Interrupted,
        [Parameter(Mandatory)][double]$ElapsedSeconds
    )

    $manifest = [pscustomobject]@{
        schemaVersion = 3
        generatedAtUtc = [DateTime]::UtcNow.ToString('O')
        sourceRoot = $Resolved.SourceRoot
        inputPath = $InputPath
        backend = 'wsl-ollama'
        endpoint = $Backend.endpoint
        ollamaVersion = $Backend.version
        model = $Backend.model
        modelDigest = $Backend.modelDigest
        pipelineDepth = $PipelineDepth
        selectedCount = $Selection.Files.Count
        completedCount = $Entries.Count
        interrupted = $Interrupted
        elapsedSeconds = [Math]::Round($ElapsedSeconds, 1)
        supportedCount = $Selection.SupportedCount
        unsupportedCount = $Selection.UnsupportedCount
        errorCount = $ErrorCount
        files = @($Entries)
    }
    Write-JsonAtomic -Path $script:WslClassificationManifestFile -Value $manifest -Depth 12
    return $manifest
}

function Write-TimingEvent {
    param(
        [Parameter(Mandatory)][string]$Type,
        [Parameter(Mandatory)][hashtable]$Fields
    )

    $payload = [ordered]@{ v = 1; type = $Type }
    foreach ($key in $Fields.Keys) {
        $payload[$key] = $Fields[$key]
    }
    $json = $payload | ConvertTo-Json -Depth 8 -Compress
    [Console]::Out.WriteLine('@@image-library-timing@@ ' + $json)
    [Console]::Out.Flush()
}

function Complete-VisionClassificationWorkItem {
    param([Parameter(Mandatory)][object]$WorkItem)

    try {
        $completed = Complete-LocalOllamaChatRequest -PendingRequest $WorkItem.PendingRequest
        $entry = ConvertFrom-VisionClassificationResponse `
            -Response $completed.Response `
            -File $WorkItem.File `
            -RelativePath $WorkItem.RelativePath `
            -Sha256 $WorkItem.Sha256 `
            -ClientElapsedMilliseconds $completed.ClientElapsedMilliseconds
        return [pscustomobject]@{ Entry = $entry; IsError = $false }
    }
    catch [System.Management.Automation.PipelineStoppedException] {
        throw
    }
    catch [System.OperationCanceledException] {
        throw
    }
    catch {
        return [pscustomobject]@{
            Entry = New-VisionClassificationErrorEntry -File $WorkItem.File -RelativePath $WorkItem.RelativePath -Message $_.Exception.Message
            IsError = $true
        }
    }
}

function Complete-AndCheckpointVisionWorkItem {
    param(
        [Parameter(Mandatory)][System.Collections.Generic.Queue[object]]$Queue,
        [Parameter(Mandatory)][AllowEmptyCollection()][System.Collections.Generic.List[object]]$Entries,
        [Parameter(Mandatory)][object]$State,
        [Parameter(Mandatory)][object]$Backend,
        [Parameter(Mandatory)][object]$Resolved,
        [Parameter(Mandatory)][object]$Selection,
        [Parameter(Mandatory)][System.Diagnostics.Stopwatch]$RunStopwatch
    )

    $workItem = $Queue.Dequeue()
    $result = Complete-VisionClassificationWorkItem -WorkItem $workItem
    $Entries.Add($result.Entry)
    $State.Completed++
    if ($result.IsError) {
        $State.Errors++
    }
    $itemFields = @{
        analysisKind = 'general_vision_classifier'
        task = 'classify'
        status = $(if ($result.IsError) { 'failed' } else { 'succeeded' })
        unit = 'processing'
        modelId = [string]$Backend.model
        modelRevision = [string]$Backend.modelDigest
        provider = 'Ollama'
        index = [int]$State.Completed
        total = [int]$Selection.Files.Count
        pipelineDepth = [int]$PipelineDepth
    }
    # The client elapsed time is stored by ConvertFrom-VisionClassificationResponse
    # under Entry.performance.clientElapsedMilliseconds, not directly on the entry.
    # With PipelineDepth above 1 this is wall-clock latency including the queue wait,
    # so it must not be treated as serial per-item throughput.
    $clientMilliseconds = $null
    if (-not $result.IsError) {
        $performanceProperty = $result.Entry.PSObject.Properties['performance']
        if ($performanceProperty -and $null -ne $performanceProperty.Value) {
            $clientProperty = $performanceProperty.Value.PSObject.Properties['clientElapsedMilliseconds']
            if ($clientProperty) { $clientMilliseconds = $clientProperty.Value }
        }
    }
    if ($null -ne $clientMilliseconds) {
        $itemFields.seconds = [Math]::Round(([double]$clientMilliseconds) / 1000, 4)
    }
    Write-TimingEvent -Type 'item' -Fields $itemFields

    # Human-readable progress for backends that predate the structured event.
    $progressSha = if ($result.Entry.PSObject.Properties['sha256'] -and $result.Entry.sha256) {
        [string]$result.Entry.sha256
    }
    else {
        [string]$workItem.Sha256
    }
    $progressShortSha = if ($progressSha.Length -gt 12) { $progressSha.Substring(0, 12) } else { $progressSha }
    Write-Host ("[{0}/{1}] {2} {3}" -f (
        [int]$State.Completed), [int]$Selection.Files.Count, $progressShortSha,
        $(if ($result.IsError) { 'ERROR' } else { 'done' }))

    Save-WslClassificationProgress `
        -Backend $Backend `
        -Resolved $Resolved `
        -Selection $Selection `
        -Entries $Entries `
        -ErrorCount $State.Errors `
        -Interrupted ((Get-ClassificationInterruptCount) -gt 0) `
        -ElapsedSeconds $RunStopwatch.Elapsed.TotalSeconds | Out-Null
    $identityProperty = $Resolved.PSObject.Properties['SourceIdentity']
    $sourceIdentity = if ($identityProperty) { $identityProperty.Value } else { $Resolved.SourceRoot }
    $catalogImport = Import-CatalogClassification -SourceIdentity $sourceIdentity -LastOnly
    $State.Imported += [int]$catalogImport.importedCount
    $State.ReusedPaths += [int]$catalogImport.reusedPathCount
    $State.Skipped += [int]$catalogImport.skippedCount
    $State.CatalogErrors += [int]$catalogImport.errorCount

    Write-Progress `
        -Activity 'WSL 本地视觉分类' `
        -Status "$($State.Completed) / $($Selection.Files.Count)；在途 $($Queue.Count)" `
        -PercentComplete (($State.Completed / $Selection.Files.Count) * 100)
}

function Invoke-WslImageClassification {
    $backend = Assert-LocalVisionBackend
    $resolved = Resolve-VisionInput
    if ((Test-Path -LiteralPath $resolved.Input -PathType Leaf)) {
        Get-VisionInputFiles -Path $resolved.Input | Out-Null
    }
    $scan = Invoke-CatalogScan -Quiet
    $pending = Get-CatalogPending -SourceIdentity $resolved.SourceIdentity -RelativeInputPath $resolved.RelativeInputPath
    $selectedFiles = [System.Collections.Generic.List[object]]::new()
    foreach ($record in @($pending.files)) {
        $relativeSystemPath = ([string]$record.relative_path).Replace('/', [System.IO.Path]::DirectorySeparatorChar)
        $fullPath = [System.IO.Path]::GetFullPath((Join-Path $resolved.SourceRoot $relativeSystemPath))
        if (-not (Test-PathWithin -Candidate $fullPath -Parent $resolved.SourceRoot)) {
            throw "目录库返回了越过图片源边界的路径：$($record.relative_path)"
        }
        $file = Get-Item -LiteralPath $fullPath -Force
        if ($file.PSIsContainer -or ($file.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "目录库返回了不安全的文件：$($record.relative_path)"
        }
        $selectedFiles.Add($file)
    }
    $selection = [pscustomobject]@{
        Files = @($selectedFiles)
        SupportedCount = [int]$scan.supportedCount
        UnsupportedCount = [int]$scan.fileCount - [int]$scan.supportedCount
    }
    if (-not (Test-Path -LiteralPath $script:AuditRoot -PathType Container)) {
        New-Item -ItemType Directory -Path $script:AuditRoot -Force | Out-Null
    }

    if ($selection.Files.Count -eq 0) {
        Write-Step '当前范围没有待分类图片；目录库已经是最新状态。'
        Export-CatalogManifests | Out-Null
        return
    }

    $format = @{
        type = 'object'
        properties = @{
            captureType = @{ type = 'string'; enum = @('camera', 'screenshot', 'scan', 'standalone', 'mixed', 'unknown') }
            visualMedium = @{ type = 'string'; enum = @('photograph', 'illustration', 'painting', 'manga', '3d_render', 'text_graphic', 'document', 'mixed', 'unknown') }
            purposeTags = @{ type = 'array'; minItems = 1; maxItems = 5; uniqueItems = $true; items = @{ type = 'string'; enum = $script:VisionTagEnums.purposeTags } }
            subjectTags = @{ type = 'array'; minItems = 1; maxItems = 8; uniqueItems = $true; items = @{ type = 'string'; enum = $script:VisionTagEnums.subjectTags } }
            sceneTags = @{ type = 'array'; minItems = 1; maxItems = 6; uniqueItems = $true; items = @{ type = 'string'; enum = $script:VisionTagEnums.sceneTags } }
            documentTags = @{ type = 'array'; minItems = 1; maxItems = 6; uniqueItems = $true; items = @{ type = 'string'; enum = $script:VisionTagEnums.documentTags } }
            uiTags = @{ type = 'array'; minItems = 1; maxItems = 6; uniqueItems = $true; items = @{ type = 'string'; enum = $script:VisionTagEnums.uiTags } }
            privacySignals = @{ type = 'array'; minItems = 1; maxItems = 6; uniqueItems = $true; items = @{ type = 'string'; enum = $script:VisionTagEnums.privacySignals } }
            qualityTags = @{ type = 'array'; minItems = 1; maxItems = 6; uniqueItems = $true; items = @{ type = 'string'; enum = $script:VisionTagEnums.qualityTags } }
            artworkTags = @{ type = 'array'; minItems = 1; maxItems = 6; uniqueItems = $true; items = @{ type = 'string'; enum = $script:VisionTagEnums.artworkTags } }
            sensitivity = @{ type = 'string'; enum = @('normal', 'personal_private', 'identity_document', 'financial', 'conversation', 'adult', 'unknown') }
            contentConfidence = @{ type = 'number'; minimum = 0; maximum = 1 }
            sensitivityConfidence = @{ type = 'number'; minimum = 0; maximum = 1 }
            realPerson = @{ type = 'string'; enum = @('none', 'present', 'uncertain') }
            memeConfidence = @{ type = 'number'; minimum = 0; maximum = 1 }
            summary = @{ type = 'string'; maxLength = 160 }
            signals = @{ type = 'array'; maxItems = 5; items = @{ type = 'string'; maxLength = 80 } }
        }
        required = @(
            'captureType', 'visualMedium', 'purposeTags', 'subjectTags', 'sceneTags',
            'documentTags', 'uiTags', 'privacySignals', 'qualityTags', 'artworkTags',
            'sensitivity', 'contentConfidence', 'sensitivityConfidence', 'realPerson',
            'memeConfidence', 'summary', 'signals'
        )
        additionalProperties = $false
    }
    $prompt = @'
Classify this image for a private, fully local photo-library triage system. Use independent dimensions instead of forcing all evidence into one label.

Choose exactly one captureType:
- camera: captured by a camera, including a photographed screen, sign, artwork, or document
- screenshot: direct screen capture with visible or strongly implied UI, app, web, or device-screen layout
- scan: a flat scan or scan-like reproduction
- standalone: a saved image without camera, scan, or screenshot evidence
- mixed: multiple acquisition/presentation modes are equally important
- unknown: insufficient evidence; do not infer download history from pixels

Choose exactly one visualMedium for the primary visible content:
- photograph: real-world photographic imagery, including photographed handwriting or a blackboard
- illustration: drawn or generated illustration
- painting: traditional or digital painting
- manga: manga, comic, or sequential-art imagery
- 3d_render: rendered 3D imagery
- text_graphic: typography, diagram, quote card, or text-led graphic
- document: identity card, form, receipt, bill, certificate, or page-like record
- mixed: multiple visual media are equally important
- unknown

Choose one or more purposeTags. Use ordinary by itself only when none of the special purposes apply. Use unknown by itself only when purpose cannot be judged:
- meme, social_post, app_ui, chat, poster, wallpaper, ordinary, unknown

Choose one or more subjectTags:
- person, animal, food, landscape, object, vehicle, architecture, document_text, text_heavy, other

Choose sceneTags for the visible setting. Use unknown by itself only when the setting cannot be inferred:
- indoor, outdoor, travel, city, nature, event, meal, selfie, group_photo, home, workplace, classroom, store, transport, night, other, unknown

Choose documentTags for visible document kinds. Use none by itself when no document kind applies:
- identity_card, passport, driver_license, receipt, invoice, ticket, certificate, form, handwritten_note, whiteboard, book_page, slide, shipping_label, medical_record, menu, other, none

Choose uiTags for visible software or screen contexts. Use none by itself when no UI context applies:
- chat_ui, social_media, shopping, payment, map, settings, game, article, email, video, photo_gallery, code, login, other, none

Choose privacySignals only for visibly present privacy-relevant features. Use none by itself when none are visible. Do not transcribe values, infer hidden information, or identify people:
- face, address, phone_number, email_address, account_identifier, qr_code, barcode, credential, signature, location, license_plate, medical_information, none

Choose qualityTags for visible technical or presentation properties. Use clear by itself when none of the listed issues applies:
- blurred, dark, overexposed, low_resolution, cropped, collage, watermark, rotated, screenshot_compressed, clear, other

Choose artworkTags only for artwork or designed imagery. Use none by itself when the image is not artwork:
- anime, manga, painting, 3d, pixel_art, sketch, concept_art, graphic_design, photorealistic, other, none

A screenshot of an illustration remains captureType=screenshot and visualMedium=illustration. A photographed blackboard is captureType=camera and visualMedium=photograph. Meme, social_post, and app_ui are purposes, not visual media.

Choose exactly one sensitivity:
- normal
- personal_private: private personal scene or information not covered below
- identity_document: identity card, passport, license, certificate, or identifying form
- financial: payment, banking, invoice, account, or financial records
- conversation: chat, email, direct message, or communication record
- adult: explicit sexual content or prominent nudity, whether photographic or illustrated
- unknown

Use meme when the image is primarily an internet meme, reaction image, captioned joke, image macro, or recognizable meme template. Do not mark an ordinary comic panel, illustration, or screenshot as a meme without clear humorous/template context.

realPerson is present only for a real photographic human. Use none for drawings, paintings, manga, anime, statues, and fictional characters. Use uncertain when realism makes the distinction unreliable. Do not identify any person. Keep summary and signals neutral and concise. Return only the requested JSON object.
'@

    $entries = [System.Collections.Generic.List[object]]::new()
    $queue = [System.Collections.Generic.Queue[object]]::new()
    $state = [pscustomobject]@{
        Submitted = 0
        Completed = 0
        Errors = 0
        Imported = 0
        ReusedPaths = 0
        Skipped = 0
        CatalogErrors = 0
    }
    $runStopwatch = [System.Diagnostics.Stopwatch]::StartNew()
    $client = New-LocalOllamaHttpClient
    Initialize-ClassificationInterruptControl
    Write-Step "使用 WSL Ollama/$Model 分类 $($selection.Files.Count) 张图片；流水线深度 $PipelineDepth，源目录保持只读。"
    Write-Host '  Ctrl+C：首次安全停止并保存已在途结果；再次按下将强制退出。'
    try {
        foreach ($file in $selection.Files) {
            if ((Get-ClassificationInterruptCount) -gt 0) {
                break
            }

            $relativePath = [System.IO.Path]::GetRelativePath($resolved.SourceRoot, $file.FullName).Replace('\', '/')
            try {
                $bytes = [System.IO.File]::ReadAllBytes($file.FullName)
                $sha256 = [Convert]::ToHexString([System.Security.Cryptography.SHA256]::HashData($bytes)).ToLowerInvariant()
                $visionBytes = ConvertTo-VisionPayload -File $file -SourceBytes $bytes
                if ((Get-ClassificationInterruptCount) -gt 0) {
                    break
                }
                $request = @{
                    model = $Model
                    stream = $false
                    format = $format
                    keep_alive = '5m'
                    options = @{
                        temperature = 0
                        seed = 0
                        top_k = 1
                        top_p = 1.0
                    }
                    messages = @(@{
                        role = 'user'
                        content = $prompt
                        images = @([Convert]::ToBase64String($visionBytes))
                    })
                }
                $pendingRequest = Start-LocalOllamaChatRequest -Client $client -Body $request
                $queue.Enqueue([pscustomobject]@{
                    File = $file
                    RelativePath = $relativePath
                    Sha256 = $sha256
                    PendingRequest = $pendingRequest
                })
                $state.Submitted++
            }
            catch [System.Management.Automation.PipelineStoppedException] {
                throw
            }
            catch [System.OperationCanceledException] {
                throw
            }
            catch {
                $entries.Add((New-VisionClassificationErrorEntry -File $file -RelativePath $relativePath -Message $_.Exception.Message))
                $state.Completed++
                $state.Errors++
                Save-WslClassificationProgress `
                    -Backend $backend -Resolved $resolved -Selection $selection -Entries $entries `
                    -ErrorCount $state.Errors -Interrupted ((Get-ClassificationInterruptCount) -gt 0) `
                    -ElapsedSeconds $runStopwatch.Elapsed.TotalSeconds | Out-Null
                $catalogImport = Import-CatalogClassification -SourceIdentity $resolved.SourceIdentity -LastOnly
                $state.Imported += [int]$catalogImport.importedCount
                $state.ReusedPaths += [int]$catalogImport.reusedPathCount
                $state.Skipped += [int]$catalogImport.skippedCount
                $state.CatalogErrors += [int]$catalogImport.errorCount
            }

            if ($queue.Count -ge $PipelineDepth) {
                Complete-AndCheckpointVisionWorkItem `
                    -Queue $queue -Entries $entries -State $state -Backend $backend `
                    -Resolved $resolved -Selection $selection -RunStopwatch $runStopwatch
            }
        }

        while ($queue.Count -gt 0) {
            Complete-AndCheckpointVisionWorkItem `
                -Queue $queue -Entries $entries -State $state -Backend $backend `
                -Resolved $resolved -Selection $selection -RunStopwatch $runStopwatch
        }
    }
    finally {
        $runStopwatch.Stop()
        while ($queue.Count -gt 0) {
            $abandoned = $queue.Dequeue()
            $abandoned.PendingRequest.Cancellation.Cancel()
            $abandoned.PendingRequest.Cancellation.Dispose()
            $abandoned.PendingRequest.Request.Dispose()
            $abandoned.PendingRequest.Stopwatch.Stop()
        }
        $client.Dispose()
        Stop-ClassificationInterruptControl
        Write-Progress -Activity 'WSL 本地视觉分类' -Completed
    }

    $interrupted = (Get-ClassificationInterruptCount) -gt 0
    Save-WslClassificationProgress `
        -Backend $backend -Resolved $resolved -Selection $selection -Entries $entries `
        -ErrorCount $state.Errors -Interrupted $interrupted `
        -ElapsedSeconds $runStopwatch.Elapsed.TotalSeconds | Out-Null

    if (-not $SkipPreview -and -not $interrupted -and ($state.Completed - $state.Errors) -gt 0) {
        New-CatalogPreview -Maximum 200
    }
    $currentCatalogStatus = Invoke-WslCatalogCommand -Arguments @('status', '--source-identity', $resolved.SourceIdentity)
    $pendingProperty = $currentCatalogStatus.classificationStates.PSObject.Properties['pending']
    $errorProperty = $currentCatalogStatus.classificationStates.PSObject.Properties['error']
    $pendingAfter = if ($pendingProperty) { [int]$pendingProperty.Value } else { 0 }
    $errorsAfter = if ($errorProperty) { [int]$errorProperty.Value } else { 0 }

    Write-Step "分类清单已保存：$script:WslClassificationManifestFile"
    Write-Host "  分类写回：$($state.Imported)；同内容路径复用：$($state.ReusedPaths)；错误状态写回：$($state.CatalogErrors)；跳过：$($state.Skipped)"
    Write-Host "  本次完成：$($state.Completed) / $($selection.Files.Count)；成功：$($state.Completed - $state.Errors)；错误：$($state.Errors)"
    if ($state.Completed -gt 0 -and $runStopwatch.Elapsed.TotalMinutes -gt 0) {
        Write-Host "  平均吞吐：$([Math]::Round($state.Completed / $runStopwatch.Elapsed.TotalMinutes, 2)) 张/分钟；流水线深度：$PipelineDepth"
    }
    Write-Host "  当前待分类队列：$pendingAfter"
    Write-Host "  当前错误队列：$errorsAfter"
    Write-Host "  需人工复核：$(@($entries | Where-Object reviewRequired).Count)"
    if ($interrupted) {
        Write-Step '已安全停止；完成结果均已写回，未投递图片仍保留在待分类队列。'
    }
    if (-not $interrupted -and $state.Errors -eq $selection.Files.Count) {
        throw '本次所有图片均分类失败；请检查清单中的错误。'
    }
}

function New-CatalogPreview {
    param([ValidateRange('NonNegative')][long]$Maximum = $Limit)

    $context = Get-CatalogSourceContext
    $albumContext = Get-AlbumRegistryContext
    $manifestRoot = Get-ActiveCatalogManifestRoot
    $previewRoot = Get-ActivePreviewRoot
    Export-CatalogManifests | Out-Null
    $allManifestPath = Join-Path $manifestRoot 'all-active.json'
    if (-not (Test-Path -LiteralPath $allManifestPath -PathType Leaf)) {
        throw "缺少目录清单：$allManifestPath"
    }

    $catalogManifest = Get-Content -LiteralPath $allManifestPath -Raw | ConvertFrom-Json
    $classified = @($catalogManifest.files |
        Where-Object { $_.classification_status -eq 'classified' } |
        Sort-Object @{ Expression = { [DateTime]$_.classified_at }; Descending = $true }, relative_path)
    $take = if ($Maximum -eq 0) { $classified.Count } else { [Math]::Min($Maximum, $classified.Count) }
    $albums = @($albumContext.Registry.albums | Sort-Object name)
    $pathComparer = if ($IsWindows) { [System.StringComparer]::OrdinalIgnoreCase } else { [System.StringComparer]::Ordinal }
    $selectedPaths = [System.Collections.Generic.HashSet[string]]::new($pathComparer)
    $selectedItems = [System.Collections.Generic.List[object]]::new()
    foreach ($entry in @($classified | Select-Object -First $take)) {
        if ($selectedPaths.Add([string]$entry.relative_path)) {
            $selectedItems.Add($entry)
        }
    }
    foreach ($album in $(if (-not $PreviewTotalLimit) { $albums })) {
        $albumPath = Normalize-PhotoPrismSubfolder -Path ([string]$album.path)
        $albumPrefix = $albumPath.TrimEnd('/') + '/'
        $albumEntries = @($classified | Where-Object {
            ([string]$_.relative_path).StartsWith($albumPrefix, [System.StringComparison]::OrdinalIgnoreCase)
        } | Select-Object -First $take)
        foreach ($entry in $albumEntries) {
            if ($selectedPaths.Add([string]$entry.relative_path)) {
                $selectedItems.Add($entry)
            }
        }
    }
    $selected = @($selectedItems)
    $thumbnailRoot = Join-Path $previewRoot 'thumbs'
    foreach ($directory in @($previewRoot, $thumbnailRoot)) {
        if (-not (Test-Path -LiteralPath $directory -PathType Container)) {
            New-Item -ItemType Directory -Path $directory -Force | Out-Null
        }
    }

    $items = [System.Collections.Generic.List[object]]::new()
    $processed = 0
    Write-Step "生成本地分类预览：$($selected.Count) / $($classified.Count) 张已分类图片。"
    foreach ($entry in $selected) {
        $processed++
        Write-Progress -Activity '生成本地预览缩略图' -Status "$processed / $($selected.Count)" -PercentComplete (($processed / $selected.Count) * 100)
        $relativePath = [string]$entry.relative_path
        if (-not $relativePath -or $relativePath -match '(^|/)\.\.(/|$)' -or [System.IO.Path]::IsPathRooted($relativePath)) {
            throw "目录库包含不安全的相对路径：$relativePath"
        }
        $sourceFilePath = [System.IO.Path]::GetFullPath((Join-Path $context.SourceRoot $relativePath.Replace('/', [System.IO.Path]::DirectorySeparatorChar)))
        if (-not (Test-PathWithin -Candidate $sourceFilePath -Parent $context.SourceRoot)) {
            throw "预览文件越过图片源边界：$relativePath"
        }
        $sourceFile = Get-Item -LiteralPath $sourceFilePath -Force
        if ($sourceFile.PSIsContainer -or ($sourceFile.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "预览输入不是安全的普通文件：$relativePath"
        }

        $sourceBytes = [System.IO.File]::ReadAllBytes($sourceFile.FullName)
        $sourceHash = [Convert]::ToHexString([System.Security.Cryptography.SHA256]::HashData($sourceBytes)).ToLowerInvariant()
        if ($sourceHash -ne [string]$entry.sha256) {
            throw "预览前 SHA-256 核对失败；请重新扫描：$relativePath"
        }
        $thumbnailName = $sourceHash + '.jpg'
        $thumbnailPath = Join-Path $thumbnailRoot $thumbnailName
        if ($Force -or -not (Test-Path -LiteralPath $thumbnailPath -PathType Leaf)) {
            $thumbnailBytes = ConvertTo-VisionPayload -File $sourceFile -SourceBytes $sourceBytes -MaxDimension 360
            [System.IO.File]::WriteAllBytes($thumbnailPath, $thumbnailBytes)
        }

        $items.Add([pscustomobject]@{
            path = $relativePath
            thumbnail = 'thumbs/' + $thumbnailName
            contentType = [string]$entry.content_type
            captureType = [string]$entry.capture_type
            visualMedium = [string]$entry.visual_medium
            purposeTags = @($entry.purpose_tags | ForEach-Object { [string]$_ })
            subjectTags = @($entry.subject_tags | ForEach-Object { [string]$_ })
            sceneTags = @($entry.scene_tags | ForEach-Object { [string]$_ })
            documentTags = @($entry.document_tags | ForEach-Object { [string]$_ })
            uiTags = @($entry.ui_tags | ForEach-Object { [string]$_ })
            privacySignals = @($entry.privacy_signals | ForEach-Object { [string]$_ })
            qualityTags = @($entry.quality_tags | ForEach-Object { [string]$_ })
            artworkTags = @($entry.artwork_tags | ForEach-Object { [string]$_ })
            sensitivity = [string]$entry.sensitivity
            contentConfidence = $entry.content_confidence
            sensitivityConfidence = $entry.sensitivity_confidence
            realPerson = [string]$entry.real_person
            isMeme = [bool]$entry.is_meme
            faceCandidate = [bool]$entry.face_candidate
            artworkCandidate = [bool]$entry.artwork_candidate
            reviewRequired = [bool]$entry.review_required
            classifiedAt = [string]$entry.classified_at
            summary = [string]$entry.summary
        })
    }
    Write-Progress -Activity '生成本地预览缩略图' -Completed

    $generatedAt = [DateTime]::Now.ToString('yyyy-MM-dd HH:mm:ss zzz')
    $dataJson = (@{
        generatedAt = $generatedAt
        shownCount = $items.Count
        classifiedCount = $classified.Count
        albums = @($albums | ForEach-Object {
            [pscustomobject]@{ name = [string]$_.name; path = [string]$_.path }
        })
        items = @($items)
    } | ConvertTo-Json -Depth 6 -Compress).Replace('</', '<\/')

    $htmlTemplate = @'
<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' file: data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
  <title>image-library 本地分类预览</title>
  <style>
    :root { color-scheme: dark; font-family: Inter, "Segoe UI", sans-serif; background: #101214; color: #eef1f4; }
    * { box-sizing: border-box; }
    body { margin: 0; background: #101214; }
    header { position: sticky; top: 0; z-index: 3; padding: 18px 24px 14px; background: rgba(16,18,20,.94); backdrop-filter: blur(12px); border-bottom: 1px solid #30343a; }
    h1 { margin: 0 0 5px; font-size: 20px; }
    .summary { color: #9ea7b1; font-size: 13px; }
    .controls { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; }
    button, input, select { border: 1px solid #3b4148; background: #1b1f24; color: #e9edf1; border-radius: 8px; padding: 8px 11px; }
    button { cursor: pointer; }
    button.active { background: #dcecff; color: #0d253d; border-color: #dcecff; }
    input { min-width: 220px; flex: 1; }
    select { min-width: 170px; cursor: pointer; }
    main { padding: 18px 24px 40px; }
    #grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(210px, 1fr)); gap: 14px; }
    .card { overflow: hidden; border: 1px solid #30343a; border-radius: 12px; background: #181b1f; }
    .thumb { width: 100%; height: 190px; display: block; object-fit: contain; background: #090a0b; }
    .details { padding: 11px; }
    .path { display: block; overflow-wrap: anywhere; color: #dfe6ee; font: 12px/1.35 ui-monospace, Consolas, monospace; }
    .badges { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 9px; }
    .badge { border-radius: 999px; padding: 3px 7px; background: #2a3037; color: #c9d1da; font-size: 11px; }
    .badge.type { background: #183d5c; color: #cfeaff; }
    .badge.meme { background: #583c12; color: #ffe2a8; }
    .badge.sensitive, .badge.review { background: #5d2228; color: #ffd4d8; }
    .meta { margin-top: 8px; color: #929ca6; font-size: 11px; }
    #empty { display: none; padding: 50px 0; color: #9ea7b1; text-align: center; }
  </style>
</head>
<body>
  <header>
    <h1>image-library 本地分类预览</h1>
    <div class="summary"><span id="visible-summary">当前显示 0 张</span> · 已缓存 __SHOWN__ / __TOTAL__ 张已分类图片 · 生成于 __GENERATED__ · 缩略图仅保存在本机 .runtime</div>
    <div class="controls" id="filters">
      <select id="album" aria-label="相册目录">
        <option value="">全部相册</option>
      </select>
      <button class="active" data-filter="all">全部</button>
      <button data-filter="photo">照片</button>
      <button data-filter="artwork">绘画</button>
      <button data-filter="screenshot">截图</button>
      <button data-filter="document">文档</button>
      <button data-filter="meme">Memes</button>
      <button data-filter="social_post">社交帖</button>
      <button data-filter="app_ui">App UI</button>
      <button data-filter="text_heavy">文字密集</button>
      <button data-filter="review">需复核</button>
      <select id="sort" aria-label="图片排序方式">
        <option value="classified-desc">最近分类</option>
        <option value="classified-asc">最早分类</option>
        <option value="path-asc">路径 A–Z</option>
        <option value="path-desc">路径 Z–A</option>
        <option value="content-desc">内容置信度：高到低</option>
        <option value="content-asc">内容置信度：低到高</option>
        <option value="sensitivity-desc">敏感度置信度：高到低</option>
        <option value="sensitivity-asc">敏感度置信度：低到高</option>
      </select>
      <input id="search" type="search" placeholder="搜索路径、摘要或标签">
    </div>
  </header>
  <main>
    <div id="grid"></div>
    <div id="empty">当前筛选条件下没有图片。</div>
  </main>
  <script id="catalog-data" type="application/json">__DATA__</script>
  <script>
    const catalog = JSON.parse(document.getElementById('catalog-data').textContent);
    const grid = document.getElementById('grid');
    const empty = document.getElementById('empty');
    const search = document.getElementById('search');
    const sort = document.getElementById('sort');
    const album = document.getElementById('album');
    const visibleSummary = document.getElementById('visible-summary');
    let activeFilter = 'all';

    function itemIsInAlbum(item, albumPath) {
      return !albumPath || item.path.toLocaleLowerCase().startsWith(albumPath.replace(/\/$/, '').toLocaleLowerCase() + '/');
    }

    for (const registered of (catalog.albums || [])) {
      const count = catalog.items.filter((item) => itemIsInAlbum(item, registered.path)).length;
      const option = document.createElement('option');
      option.value = registered.path;
      option.textContent = registered.name + ' (' + count + ')';
      album.append(option);
    }

    function badge(text, className) {
      const element = document.createElement('span');
      element.className = 'badge ' + (className || '');
      element.textContent = text;
      return element;
    }

    function comparePath(left, right) {
      return left.path.localeCompare(right.path, 'zh-CN', { numeric: true, sensitivity: 'base' });
    }

    function compareItems(left, right) {
      const direction = sort.value.endsWith('-asc') ? 1 : -1;
      let result = 0;
      if (sort.value.startsWith('classified-')) {
        result = (Date.parse(left.classifiedAt) || 0) - (Date.parse(right.classifiedAt) || 0);
      } else if (sort.value.startsWith('content-')) {
        result = Number(left.contentConfidence || 0) - Number(right.contentConfidence || 0);
      } else if (sort.value.startsWith('sensitivity-')) {
        result = Number(left.sensitivityConfidence || 0) - Number(right.sensitivityConfidence || 0);
      } else {
        result = comparePath(left, right);
        return direction * result;
      }
      return direction * result || comparePath(left, right);
    }

    function render() {
      const query = search.value.trim().toLocaleLowerCase();
      const visible = catalog.items.filter((item) => {
        const matchesAlbum = itemIsInAlbum(item, album.value);
        const searchable = [
          item.path, item.summary, item.contentType, item.captureType, item.visualMedium, item.sensitivity,
          ...(item.purposeTags || []), ...(item.subjectTags || []), ...(item.sceneTags || []),
          ...(item.documentTags || []), ...(item.uiTags || []), ...(item.privacySignals || []),
          ...(item.qualityTags || []), ...(item.artworkTags || [])
        ].filter(Boolean).join(' ').toLocaleLowerCase();
        const matchesText = !query || searchable.includes(query);
        const matchesFilter = activeFilter === 'all'
          || item.contentType === activeFilter
          || (item.purposeTags || []).includes(activeFilter)
          || (item.subjectTags || []).includes(activeFilter)
          || (item.sceneTags || []).includes(activeFilter)
          || (item.documentTags || []).includes(activeFilter)
          || (item.uiTags || []).includes(activeFilter)
          || (item.privacySignals || []).includes(activeFilter)
          || (item.qualityTags || []).includes(activeFilter)
          || (item.artworkTags || []).includes(activeFilter)
          || (activeFilter === 'review' && item.reviewRequired);
        return matchesAlbum && matchesText && matchesFilter;
      }).sort(compareItems);
      const albumLabel = album.selectedOptions[0] ? album.selectedOptions[0].textContent.replace(/ \(\d+\)$/, '') : '全部相册';
      visibleSummary.textContent = albumLabel + ' · 当前显示 ' + visible.length + ' 张';
      grid.replaceChildren();
      for (const item of visible) {
        const card = document.createElement('article');
        card.className = 'card';
        const image = document.createElement('img');
        image.className = 'thumb';
        image.loading = 'lazy';
        image.src = item.thumbnail;
        image.alt = '';
        const details = document.createElement('div');
        details.className = 'details';
        const path = document.createElement('code');
        path.className = 'path';
        path.textContent = item.path;
        const badges = document.createElement('div');
        badges.className = 'badges';
        badges.append(badge(item.contentType || 'unknown', 'type'));
        badges.append(badge('capture:' + (item.captureType || 'unknown')));
        badges.append(badge('medium:' + (item.visualMedium || 'unknown')));
        for (const purpose of (item.purposeTags || [])) {
          if (purpose !== 'ordinary') badges.append(badge(purpose, purpose === 'meme' ? 'meme' : ''));
        }
        for (const subject of (item.subjectTags || [])) badges.append(badge(subject));
        for (const scene of (item.sceneTags || [])) {
          if (scene !== 'unknown') badges.append(badge('scene:' + scene));
        }
        for (const documentTag of (item.documentTags || [])) {
          if (documentTag !== 'none') badges.append(badge('doc:' + documentTag));
        }
        for (const uiTag of (item.uiTags || [])) {
          if (uiTag !== 'none') badges.append(badge('ui:' + uiTag));
        }
        for (const privacySignal of (item.privacySignals || [])) {
          if (privacySignal !== 'none') badges.append(badge('privacy:' + privacySignal, 'sensitive'));
        }
        for (const qualityTag of (item.qualityTags || [])) {
          if (qualityTag !== 'clear') badges.append(badge('quality:' + qualityTag));
        }
        for (const artworkTag of (item.artworkTags || [])) {
          if (artworkTag !== 'none') badges.append(badge('art:' + artworkTag));
        }
        if (item.sensitivity && item.sensitivity !== 'normal') badges.append(badge(item.sensitivity, 'sensitive'));
        if (item.faceCandidate) badges.append(badge('真人候选'));
        if (item.artworkCandidate) badges.append(badge('纯绘画候选'));
        if (item.reviewRequired) badges.append(badge('需复核', 'review'));
        const meta = document.createElement('div');
        meta.className = 'meta';
        meta.textContent = '内容置信度 ' + Math.round((item.contentConfidence || 0) * 100) + '% · 敏感度置信度 ' + Math.round((item.sensitivityConfidence || 0) * 100) + '%';
        details.append(path, badges, meta);
        card.append(image, details);
        grid.append(card);
      }
      empty.style.display = visible.length ? 'none' : 'block';
    }

    document.getElementById('filters').addEventListener('click', (event) => {
      const button = event.target.closest('button[data-filter]');
      if (!button) return;
      activeFilter = button.dataset.filter;
      document.querySelectorAll('button[data-filter]').forEach((item) => item.classList.toggle('active', item === button));
      render();
    });
    search.addEventListener('input', render);
    sort.addEventListener('change', render);
    album.addEventListener('change', render);
    render();
  </script>
</body>
</html>
'@
    $html = $htmlTemplate.Replace('__SHOWN__', [string]$items.Count).
        Replace('__TOTAL__', [string]$classified.Count).
        Replace('__GENERATED__', $generatedAt).
        Replace('__DATA__', $dataJson)
    $indexPath = Join-Path $previewRoot 'index.html'
    Write-Utf8NoBom -Path $indexPath -Content ($html + [Environment]::NewLine)
    Write-Step "本地预览已生成：$indexPath"
    Write-Host "  分类图片：$($classified.Count)；本页显示：$($items.Count)"
    Write-Host '  页面不包含原图绝对路径，也不会连接网络。'
    if ($Open) {
        Start-Process -FilePath $indexPath | Out-Null
        Write-Host '  已使用默认浏览器打开。'
    }
}

function New-LocalBackup {
    $runtime = Assert-RuntimeInitialized
    $context = Get-SelectedLibraryContext
    if (-not (Test-Path -LiteralPath $script:WslCatalogBackupScript -PathType Leaf)) {
        throw "缺少备份脚本：$($script:WslCatalogBackupScript)"
    }
    if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
        throw '未找到 wsl.exe。'
    }

    $backupRoot = Join-Path $script:RuntimeRoot 'backups'
    New-Item -ItemType Directory -Path $backupRoot -Force | Out-Null
    $timestamp = [DateTime]::UtcNow.ToString('yyyyMMdd-HHmmss')
    $zipPath = Join-Path $backupRoot "image-library-backup-$timestamp.zip"
    $stagingRoot = Join-Path ([System.IO.Path]::GetTempPath()) "image-library-backup-$([Guid]::NewGuid().ToString('N'))"
    New-Item -ItemType Directory -Path $stagingRoot -Force | Out-Null

    try {
        Write-Step '创建一致性 SQLite 快照并收集配置、注册表和审计清单。'
        $catalogSnapshot = Join-Path $stagingRoot 'catalog/catalog.sqlite3'
        New-Item -ItemType Directory -Path (Split-Path -Parent $catalogSnapshot) -Force | Out-Null
        $linuxBackupScript = ConvertTo-WslPath -WindowsPath $script:WslCatalogBackupScript
        $linuxSnapshot = ConvertTo-WslPath -WindowsPath $catalogSnapshot
        $output = @(& wsl.exe -d $WslDistribution -- python3 $linuxBackupScript --source (Resolve-WslCatalogPath) --destination $linuxSnapshot 2>&1)
        if ($LASTEXITCODE -ne 0) {
            throw "SQLite 快照失败：$(($output | Out-String).Trim())"
        }
        $snapshotInfo = (($output | Out-String).Trim() | ConvertFrom-Json)

        $stagedFiles = [ordered]@{}
        $stagedFiles['catalog/catalog.sqlite3'] = $catalogSnapshot
        foreach ($pair in @(
            @{ Source = $script:RuntimeEnvFile; Target = 'runtime/runtime.env' },
            @{ Source = $script:LibraryRegistryFile; Target = 'runtime/libraries.json' },
            @{ Source = $script:AlbumRegistryFile; Target = 'runtime/albums.json' },
            @{ Source = (Join-Path $script:ProjectRoot 'config/taxonomy.json'); Target = 'config/taxonomy.json' },
            @{ Source = (Join-Path $script:ProjectRoot 'config/semantic_models.json'); Target = 'config/semantic_models.json' },
            @{ Source = (Join-Path $script:ProjectRoot 'config/text_scan_rules.json'); Target = 'config/text_scan_rules.json' },
            @{ Source = (Join-Path $script:AuditRoot 'source-baseline.json'); Target = 'audit/source-baseline.json' },
            @{ Source = (Join-Path $script:AuditRoot 'wsl-classification-latest.json'); Target = 'audit/wsl-classification-latest.json' },
            @{ Source = (Join-Path $script:AuditRoot 'review-split-latest.json'); Target = 'audit/review-split-latest.json' }
        )) {
            if (-not (Test-Path -LiteralPath $pair.Source -PathType Leaf)) {
                continue
            }
            $targetPath = Join-Path $stagingRoot ($pair.Target.Replace('/', [System.IO.Path]::DirectorySeparatorChar))
            New-Item -ItemType Directory -Path (Split-Path -Parent $targetPath) -Force | Out-Null
            Copy-Item -LiteralPath $pair.Source -Destination $targetPath -Force
            $stagedFiles[$pair.Target] = $targetPath
        }
        if (Test-Path -LiteralPath $script:CatalogManifestRoot -PathType Container) {
            foreach ($manifestFile in Get-ChildItem -LiteralPath $script:CatalogManifestRoot -Recurse -File -Filter '*.json') {
                $relative = [System.IO.Path]::GetRelativePath($script:CatalogManifestRoot, $manifestFile.FullName).Replace('\', '/')
                $targetPath = Join-Path $stagingRoot ("audit/manifests/$relative".Replace('/', [System.IO.Path]::DirectorySeparatorChar))
                New-Item -ItemType Directory -Path (Split-Path -Parent $targetPath) -Force | Out-Null
                Copy-Item -LiteralPath $manifestFile.FullName -Destination $targetPath -Force
                $stagedFiles["audit/manifests/$relative"] = $targetPath
            }
        }

        $files = [System.Collections.Generic.List[object]]::new()
        $totalBytes = [long]0
        foreach ($entry in $stagedFiles.GetEnumerator()) {
            $item = Get-Item -LiteralPath $entry.Value
            $totalBytes += $item.Length
            $files.Add([pscustomobject]@{
                path = $entry.Key
                size = [long]$item.Length
                sha256 = (Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
            })
        }
        $manifest = [pscustomobject]@{
            schemaVersion = 1
            createdAtUtc = [DateTime]::UtcNow.ToString('O')
            library = $context.Name
            sourceRoot = $context.SourceRoot
            catalogSchemaVersion = [int]$snapshotInfo.schemaVersion
            fileCount = $files.Count
            totalBytes = $totalBytes
            files = @($files)
            excluded = @(
                'PhotoPrism 密码与密钥 (.runtime/secrets)',
                '缩略图预览 (.runtime/preview)',
                '视觉转换缓存 (.runtime/cache)',
                '复核服务运行时状态 (.runtime/review-server.json)'
            )
        }
        Write-JsonAtomic -Path (Join-Path $stagingRoot 'manifest.json') -Value $manifest -Depth 6
        Compress-Archive -Path (Join-Path $stagingRoot '*') -DestinationPath $zipPath -CompressionLevel Optimal -Force
        $zipSize = (Get-Item -LiteralPath $zipPath).Length
        Write-Step '本地备份已完成。'
        Write-Host "  归档：$zipPath"
        Write-Host "  内容：$($files.Count) 个文件；归档 $([Math]::Round($zipSize / 1MB, 1)) MB；SQLite 模式 v$($manifest.catalogSchemaVersion)"
        Write-Host '  不含 PhotoPrism 密码、缩略图和视觉缓存；使用 backup-verify 校验完整性。'
    }
    finally {
        Remove-Item -LiteralPath $stagingRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Test-LocalBackup {
    param([Parameter(Mandatory)][string]$Path)

    $zipPath = [System.IO.Path]::GetFullPath($Path)
    if (-not (Test-Path -LiteralPath $zipPath -PathType Leaf)) {
        throw "备份文件不存在：$zipPath"
    }
    $stagingRoot = Join-Path ([System.IO.Path]::GetTempPath()) "image-library-verify-$([Guid]::NewGuid().ToString('N'))"
    New-Item -ItemType Directory -Path $stagingRoot -Force | Out-Null
    try {
        Write-Step "校验本地备份：$zipPath"
        Expand-Archive -LiteralPath $zipPath -DestinationPath $stagingRoot -Force
        $manifestPath = Join-Path $stagingRoot 'manifest.json'
        if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) {
            throw '备份缺少 manifest.json。'
        }
        $manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
        $failures = [System.Collections.Generic.List[string]]::new()
        foreach ($entry in @($manifest.files)) {
            $relativePath = ([string]$entry.path).Replace('/', [System.IO.Path]::DirectorySeparatorChar)
            $target = Join-Path $stagingRoot $relativePath
            if (-not (Test-Path -LiteralPath $target -PathType Leaf)) {
                $failures.Add("缺失：$($entry.path)")
                continue
            }
            $item = Get-Item -LiteralPath $target
            if ($item.Length -ne [long]$entry.size) {
                $failures.Add("大小不符：$($entry.path)")
                continue
            }
            if ((Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash.ToLowerInvariant() -ne [string]$entry.sha256) {
                $failures.Add("SHA-256 不符：$($entry.path)")
            }
        }
        if ($failures.Count -gt 0) {
            throw "备份校验失败：`n  - $(($failures | Select-Object -First 10) -join "`n  - ")"
        }
        Write-Ok "备份校验通过：$($manifest.fileCount) 个文件，SQLite 模式 v$($manifest.catalogSchemaVersion)，创建于 $($manifest.createdAtUtc)"
    }
    finally {
        Remove-Item -LiteralPath $stagingRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Initialize-ProjectRuntime {
    if (-not $Source) {
        throw 'init 必须提供 -Source <图片目录>。'
    }

    $sourcePath = Get-CanonicalDirectory -Path $Source
    if ((Test-PathWithin -Candidate $sourcePath -Parent $script:ProjectRoot) -or
        (Test-PathWithin -Candidate $script:ProjectRoot -Parent $sourcePath)) {
        throw '图片源不能位于项目目录内，也不能包含项目目录。请使用独立的图片目录。'
    }

    foreach ($directory in @(
        $script:RuntimeRoot,
        $script:StorageRoot,
        $script:SecretsRoot,
        $script:AuditRoot,
        (Split-Path -Parent $script:OptionsFile)
    )) {
        New-Item -ItemType Directory -Path $directory -Force | Out-Null
    }

    foreach ($secretFile in @($script:AdminSecretFile, $script:DbSecretFile, $script:DbRootSecretFile)) {
        if (-not (Test-Path -LiteralPath $secretFile -PathType Leaf)) {
            Write-Utf8NoBom -Path $secretFile -Content (New-SecureSecret)
        }
    }

    $adminPassword = (Get-Content -LiteralPath $script:AdminSecretFile -Raw).Trim()
    $databasePassword = (Get-Content -LiteralPath $script:DbSecretFile -Raw).Trim()

    if (-not (Test-Path -LiteralPath $script:OptionsFile -PathType Leaf)) {
        $options = @"
# Generated by image-library.ps1. This file contains local secrets and is
# stored under .runtime/, which is excluded from version control.
AdminPassword: "$adminPassword"
DatabasePassword: "$databasePassword"
ReadOnly: true
DisableWebDAV: true
DisableMCP: true
DisablePlaces: true
DisableClassification: false
VisionApi: false
VisionUri: ""
Experimental: false
DetectNSFW: true
"@
        Write-Utf8NoBom -Path $script:OptionsFile -Content ($options.TrimStart() + [Environment]::NewLine)
    }

    $composeSourcePath = $sourcePath.Replace('\', '/')
    $disableFaces = if ($EnableFacesUi) { 'false' } else { 'true' }
    $runtimeEnv = @(
        '# Generated by image-library.ps1; contains machine-local paths only.',
        "IMAGE_LIBRARY_SOURCE=$(ConvertTo-DotEnvValue $composeSourcePath)",
        "IMAGE_LIBRARY_PORT=$(ConvertTo-DotEnvValue ([string]$Port))",
        "IMAGE_LIBRARY_DISABLE_FACES=$(ConvertTo-DotEnvValue $disableFaces)",
        "PHOTOPRISM_IMAGE=$(ConvertTo-DotEnvValue $script:PhotoPrismImage)",
        "MARIADB_IMAGE=$(ConvertTo-DotEnvValue $script:MariaDbImage)",
        "GATEWAY_IMAGE=$(ConvertTo-DotEnvValue $script:GatewayImage)"
    ) -join [Environment]::NewLine
    Write-Utf8NoBom -Path $script:RuntimeEnvFile -Content ($runtimeEnv + [Environment]::NewLine)

    Write-Step '本地运行配置已初始化。'
    Write-Host "  图片源：$sourcePath"
    Write-Host '  原图挂载：只读'
    Write-Host "  Web UI：http://localhost:$Port/"
    Write-Host "  人脸 UI：$(if ($EnableFacesUi) { '启用；索引仍需显式指定真实照片目录' } else { '禁用（绘画测试集的安全默认值）' })"
    Write-Host '  密码：已生成到 .runtime；使用 credentials -ShowPassword 查看初始登录密码。'
}

function Invoke-Doctor {
    $failures = [System.Collections.Generic.List[string]]::new()
    Write-Step '检查项目与本地运行环境。'

    try {
        $runtime = Assert-RuntimeInitialized
        Write-Ok "图片源存在：$($runtime.IMAGE_LIBRARY_SOURCE)"
        Write-Ok '运行目录、本地存储和密钥齐全'
        if (-not (Test-Path -LiteralPath $script:GatewayConfigFile -PathType Leaf)) {
            throw "缺少 localhost 网关配置：$script:GatewayConfigFile"
        }
        Write-Ok 'localhost 网关配置存在'
    }
    catch {
        $failures.Add($_.Exception.Message)
        Write-Host "  FAIL $($_.Exception.Message)" -ForegroundColor Red
    }

    $composeText = Get-Content -LiteralPath $script:ComposeFile -Raw
    foreach ($invariant in @(
        @{ Pattern = 'read_only:\s*true'; Message = '原图卷为只读挂载' },
        @{ Pattern = 'internal:\s*true'; Message = '容器网络禁止外部连接' },
        @{ Pattern = 'host_ip:\s*127\.0\.0\.1'; Message = 'Web UI 仅绑定 localhost' },
        @{ Pattern = 'name:\s*image-library-database'; Message = 'MariaDB 使用显式外部卷' },
        @{ Pattern = 'PHOTOPRISM_DISABLE_PLACES:\s*"true"'; Message = '远程地图与地理编码已禁用' },
        @{ Pattern = 'PHOTOPRISM_VISION_URI:\s*""'; Message = '未配置远程视觉服务' },
        @{ Pattern = 'PHOTOPRISM_DETECT_NSFW:\s*"true"'; Message = '本地 NSFW 检测已启用' }
    )) {
        if ($composeText -match $invariant.Pattern) {
            Write-Ok $invariant.Message
        }
        else {
            $failures.Add("安全配置缺失：$($invariant.Message)")
            Write-Host "  FAIL 安全配置缺失：$($invariant.Message)" -ForegroundColor Red
        }
    }

    try {
        $docker = Test-DockerReady
        Write-Ok "Docker Engine $($docker.ServerVersion)"
        Write-Ok "Docker Compose $($docker.ComposeVersion)"

        if (Test-Path -LiteralPath $script:RuntimeEnvFile) {
            Invoke-Compose -ComposeArguments @('config', '--quiet')
            Write-Ok 'Compose 配置可以解析'
        }
    }
    catch {
        $failures.Add($_.Exception.Message)
        Write-Host "  FAIL $($_.Exception.Message)" -ForegroundColor Red
    }

    if ($failures.Count -gt 0) {
        throw "doctor 检查未通过（$($failures.Count) 项）。"
    }

    Write-Step '全部检查通过。'
}

function Show-Credentials {
    Assert-RuntimeInitialized | Out-Null
    Write-Host '用户名：admin'
    if ($ShowPassword) {
        $password = (Get-Content -LiteralPath $script:AdminSecretFile -Raw).Trim()
        Write-Host "初始密码：$password"
        Write-Host '如果已在 PhotoPrism 中修改密码，此处保存的初始密码不会自动更新。'
    }
    else {
        Write-Host '密码默认隐藏。若确认终端环境安全，请追加 -ShowPassword。'
    }
}

function Show-Help {
    @'
本地图片资料库命令

  .\image-library.ps1 init -Source "D:\Pictures" [-Port 2342]
  .\image-library.ps1 doctor
  .\image-library.ps1 snapshot
  .\image-library.ps1 verify
  .\image-library.ps1 pull
  .\image-library.ps1 start
  .\image-library.ps1 index [-Full] [-Subfolder "Artwork"]
  .\image-library.ps1 classify [-Force] [-Filter 'path:"Artwork"']
  .\image-library.ps1 nsfw [-Force] [-Filter 'path:"Artwork"']
  .\image-library.ps1 faces -FacePath "Photos", "PhoneExport/Camera"
  .\image-library.ps1 review-copy [-SfwDestination <目录>] [-NsfwDestination <目录>]
  .\image-library.ps1 wsl-doctor [-WslDistribution Ubuntu] [-Model gemma3:12b]
  .\image-library.ps1 catalog-scan [-CatalogPath <WSL Linux 路径>]
  .\image-library.ps1 catalog-status
  .\image-library.ps1 catalog-export
  .\image-library.ps1 catalog-preview [-Limit 200] [-Open] [-Force]
  .\image-library.ps1 backup
  .\image-library.ps1 backup-verify -BackupPath ".runtime\backups\image-library-backup-YYYYMMDD-HHMMSS.zip"
  .\image-library.ps1 metadata-scan [-AlbumName "测试集"] [-FileExtension "jpg,jpeg,png,heic"] [-Limit 50] [-Random] [-Force]
  .\image-library.ps1 hash-scan [-AlbumName "测试集"] [-Limit 500] [-Random] [-Force]
  .\image-library.ps1 duplicate-report [-MaxDistance 6]
  .\image-library.ps1 archive-execute -BatchId 12
  .\image-library.ps1 archive-restore -BatchId 12 [-ItemId 34, 35]
  .\image-library.ps1 sensitivity-report
  .\image-library.ps1 review-ui [-ReviewPort 8910] [-Open]
  .\image-library.ps1 review-stop
  .\image-library.ps1 library-add -Library "iphone16" -LibraryPath "\\wsl.localhost\Ubuntu\home\user\Pictures\iphone16"
  .\image-library.ps1 library-list
  .\image-library.ps1 library-remove -Library "iphone16"
  .\image-library.ps1 album-add -AlbumName "手机相册" -AlbumPath "DCIM/Camera"
  .\image-library.ps1 album-list
  .\image-library.ps1 album-remove -AlbumName "手机相册"
  .\image-library.ps1 wsl-classify [-InputPath <源内相对文件或目录>] [-Limit 20] [-PipelineDepth 2] [-Model gemma3:12b]
  .\image-library.ps1 wsl-classify -Random -Limit 20
  .\image-library.ps1 wsl-classify -Library "iphone16" -Random -Limit 20
  .\image-library.ps1 wsl-classify -AlbumName "手机相册" -Random -Limit 20
  .\image-library.ps1 wsl-classify -AlbumName "手机相册" -FileExtension heic -Force -Full
  .\image-library.ps1 wsl-classify -RetryErrors [-Limit 20]
  .\image-library.ps1 wd-tagger [-AlbumName "测试集"] [-FileExtension "jpg,jpeg,png"] [-Limit 20] [-Random] [-Force]
  .\image-library.ps1 joycaption-install
  .\image-library.ps1 joycaption [-AlbumName "测试集二"] [-FileExtension "jpg,jpeg,png"] [-Limit 5] [-Random] [-Force]
  .\image-library.ps1 ram-install
  .\image-library.ps1 ram-tagger [-AlbumName "测试集"] [-FileExtension "jpg,png,heic"] [-Limit 20] [-Random] [-Force]
  .\image-library.ps1 text-scan-install
  .\image-library.ps1 text-scan [-AlbumName "iPhone16"] [-FileExtension "png,jpg"] [-Limit 20] [-Random] [-Force] [-OcrMaxSide 2560] [-OcrGpuMemoryLimitMiB 8192] [-OcrSidecarRoot "E:\path\library.ocr"]
  .\image-library.ps1 text-scan [-InputPath "Screenshots"] [-Full]
  .\image-library.ps1 text-semantics [-AlbumName "iPhone16"] [-FileExtension "png,jpg"] [-Limit 20] [-Random] [-Force]
  .\image-library.ps1 text-pipeline -InputPath "Screenshots/example.png" -Limit 1 -Force
  .\image-library.ps1 semantic-models-download
  .\image-library.ps1 photo-safety-install
  .\image-library.ps1 photo-safety [-AlbumName "iPhone16"] [-Limit 20] [-Random]
  .\image-library.ps1 nudenet-scan [-AlbumName "iPhone16"] [-Limit 20] [-Random]
  .\image-library.ps1 marqo-nsfw [-AlbumName "iPhone16"] [-Limit 20] [-Random]
  .\image-library.ps1 wsl-classify -InputPath "Camera/IMG_0001.jpg" -Limit 1
  .\image-library.ps1 wsl-classify -InputPath "Camera" -Full
  .\image-library.ps1 status
  .\image-library.ps1 logs [-Follow]
  .\image-library.ps1 credentials [-ShowPassword]
  .\image-library.ps1 stop
  .\image-library.ps1 test

安全约定：
  - index 总是关闭人脸模型；绘画不会进入人脸聚类。
  - faces 只接受图片源之下的相对子目录，必须显式指定真实照片目录。
  - 原图只读挂载，容器使用无外网的 internal 网络，Web UI 仅监听 localhost。
  - classify 和 nsfw 使用 PhotoPrism 随镜像提供的本地 TensorFlow 模型。
  - wsl-classify 只允许连接 loopback Ollama，图片不会发送到云端。
  - WSL 分类只写 .runtime/audit 清单，不写 PhotoPrism 数据库，不运行人脸识别。
  - wsl-classify 成功后自动刷新最近 200 张的本地预览；RetryErrors 只重试错误队列。
  - PipelineDepth 控制有界本地请求流水线；默认 2，范围 1–4。
  - wsl-classify 每张完成后立即写回；首次 Ctrl+C 安全停止，再次按下才强制退出。
  - wd-tagger 使用固定版本的本地 Danbooru 标签模型扫描全部可解码内容，结果按 SHA-256、模型版本和时间保存。
  - WD 对 dominant/embedded 绘画属于域内证据；照片和文档结果标为域外，不参与主分类或真人 NSFW 结论。
  - joycaption 使用固定官方权重、4-bit NF4 与 greedy 解码，分别保留原始事实描述、原始标签输出和规范化详细标签。
  - JoyCaption 保存成人内容语义描述，每完成一张就提交结果。
  - 通用模型摘要不是 NSFW 审计轨迹；真人 NSFW 能力需用独立真人基准集验证，不能从当前 artwork 测试集外推。
  - ram-tagger 使用固定 RAM++ checkpoint 生成通用密集标签，并以版本化确定性规则派生重要摘要；两份证据独立保存。
  - 切换 RAM++ 权重、预处理或摘要策略只会产生新的模型 profile；其他模型结果不会被改写。
  - text-scan 使用固定版本 PP-OCRv6-medium；默认单实例、最大边 2560、ORT GPU arena 总预算 8192 MiB。
  - text-scan 将 OCR 文本写入原图库旁的平行 sidecar 树；原图目录仍不改动，SQLite 与日志不保存原文。
  - text-semantics 只读取 sidecar，依次运行文本安全与隐私语义模型；两个 profile 分别写版本化证据。
  - text-pipeline 串联 OCR、文本安全和隐私语义；单图详情页使用此入口。
  - semantic-models-download 按完整 commit SHA 下载 Qwen3Guard-Gen-4B 和 Qwen3-4B-Instruct-2507。
  - photo-safety 默认只扫非绘画图片，依次运行 NudeNet 与 Marqo；两者分别保存，绝不自动融合。
  - IncludeArtwork 可显式取消照片安全扫描的非绘画路由限制；默认不会扫描 artwork。
  - Random 从当前队列随机抽取 Limit 张；不能与 Full 同时使用。
  - AlbumName 把分类范围限制到已注册相册；不能与 InputPath 同时使用。
  - FileExtension 可把队列限制到 heic、jpg 等本地支持格式；可重复指定。
  - catalog-scan 增量维护 WSL SQLite；数据库路径拒绝位于 /mnt 下。
  - catalog-export 只生成路径清单，不复制、移动或删除图片。
  - catalog-preview 只在 .runtime 中生成本地缩略图和静态 HTML，不嵌入原图绝对路径。
  - backup 只打包 SQLite 一致快照、配置、注册表和审计清单；不含密码、缩略图和缓存。
  - backup-verify 逐文件核对大小和 SHA-256；校验失败会以错误退出。
  - metadata-scan 只保存拍摄时间、相机、镜头和尺寸；不读取 GPS，不修改原图。
  - hash-scan 只计算 dHash-64 候选证据；duplicate-report 只分组，不自动合并或删除。
  - 相似分组使用 8×8 位分带，保证距离 ≤ 7 的候选都被比较；报告只写入 .runtime/audit。
  - 归档批次在执行前只是草稿；执行时逐文件 SHA-256 校验后移动到 <归档目录>/<批次名>/<原相对路径>。
  - archive-execute 不覆盖不同内容；archive-restore 可按项目或整批撤销，校验失败会拒绝并保留原状。
  - sensitivity-report 只读取现有证据并生成版本化融合报告；照片以 Marqo/NudeNet 视觉证据优先，截图单独成域。
  - 融合只提升敏感性并标记冲突，不覆盖、不删除任何模型原始结果；不修改原图或目录库。
  - review-ui 只监听 127.0.0.1；可通过、纠正、暂缓或撤销人工决定，并按 SHA-256 复用。
  - 人工标准单独保存在 SQLite，保留模型原始结果和不可变的操作历史；不会修改原图。
  - Library 选择已注册的独立图片库；扫描、队列、相册视图和预览按来源隔离。
  - library-remove 只删除名称映射，不删除图片、SQLite 历史或预览。
  - album-add 只注册图片源内的相对目录名称；预览页可在“全部相册”和命名相册之间切换。
  - album-remove 只删除 .runtime 中的名称映射，不删除目录或图片。
  - review-copy 按当前 Private 候选复制为两个人工复核目录，拒绝覆盖现有目标。
'@ | Write-Host
}

try {
    switch ($Command) {
        'init' {
            Initialize-ProjectRuntime
        }
        'doctor' {
            Invoke-Doctor
        }
        'snapshot' {
            Save-SourceBaseline
        }
        'verify' {
            Test-SourceBaseline
        }
        'pull' {
            Invoke-Compose -ComposeArguments @('pull')
        }
        'start' {
            Ensure-DatabaseVolume
            Invoke-Compose -ComposeArguments @('up', '-d')
            $runtime = Read-RuntimeEnv
            Wait-StackReady -WebPort ([int]$runtime.IMAGE_LIBRARY_PORT)
            Write-Step "PhotoPrism 已启动：http://localhost:$($runtime.IMAGE_LIBRARY_PORT)/"
            Write-Host '使用 .\image-library.ps1 credentials -ShowPassword 查看初始登录密码。'
        }
        'stop' {
            Invoke-Compose -ComposeArguments @('stop')
        }
        'status' {
            Invoke-Compose -ComposeArguments @('ps')
        }
        'index' {
            $arguments = @('--disable-faces', 'index')
            if ($Full) {
                $arguments += '-f'
            }
            if ($Subfolder) {
                $arguments += Normalize-PhotoPrismSubfolder -Path $Subfolder
            }
            Write-Step '开始只读索引；本次强制关闭人脸识别。'
            Invoke-PhotoPrism -PhotoPrismArguments $arguments
        }
        'classify' {
            $arguments = @('vision', 'run', '--models=labels,nsfw')
            if ($Force) {
                $arguments += '--force'
            }
            if ($Filter) {
                $arguments += $Filter
            }
            Invoke-PhotoPrism -PhotoPrismArguments $arguments
        }
        'nsfw' {
            $arguments = @('vision', 'run', '--models=nsfw')
            if ($Force) {
                $arguments += '--force'
            }
            if ($Filter) {
                $arguments += $Filter
            }
            Invoke-PhotoPrism -PhotoPrismArguments $arguments
        }
        'faces' {
            if (-not $FacePath -or $FacePath.Count -eq 0) {
                throw 'faces 必须通过 -FacePath 指定至少一个真实照片子目录。'
            }

            foreach ($path in $FacePath) {
                $normalized = Normalize-PhotoPrismSubfolder -Path $path
                Write-Step "仅对真实照片子目录运行人脸检测：$normalized"
                Invoke-PhotoPrism -PhotoPrismArguments @('--disable-faces=false', 'faces', 'index', $normalized)
            }
            Invoke-PhotoPrism -PhotoPrismArguments @('--disable-faces=false', 'faces', 'update')
            Invoke-PhotoPrism -PhotoPrismArguments @('--disable-faces=false', 'faces', 'optimize')
        }
        'review-copy' {
            Export-ReviewCopies
        }
        'wsl-doctor' {
            Invoke-WslDoctor
        }
        'wsl-classify' {
            Invoke-WslImageClassification
        }
        'wd-tagger' {
            Invoke-WdTagger
        }
        'joycaption-install' {
            Install-JoyCaptionRuntime
        }
        'joycaption' {
            Invoke-JoyCaption
        }
        'ram-install' {
            Install-RamPlusRuntime
        }
        'ram-tagger' {
            Invoke-RamTagger
        }
        'text-scan-install' {
            Install-TextScanRuntime
        }
        'text-scan' {
            Invoke-TextScan
        }
        'text-semantics' {
            Invoke-TextSemantics
        }
        'text-pipeline' {
            Invoke-TextPipeline
        }
        'semantic-models-download' {
            Install-SemanticModels
        }
        'photo-safety-install' {
            Install-PhotoSafetyRuntime
        }
        'photo-safety' {
            Invoke-PhotoSafetyModel -SafetyModel nudenet
            Invoke-PhotoSafetyModel -SafetyModel marqo
        }
        'nudenet-scan' {
            Invoke-PhotoSafetyModel -SafetyModel nudenet
        }
        'marqo-nsfw' {
            Invoke-PhotoSafetyModel -SafetyModel marqo
        }
        'catalog-scan' {
            $scanLimit = if ($Full -or -not $PSBoundParameters.ContainsKey('Limit')) { 0 } else { $Limit }
            Invoke-CatalogScan -ScanLimit $scanLimit | Out-Null
        }
        'catalog-status' {
            Show-CatalogStatus
        }
        'catalog-export' {
            Export-CatalogManifests | Out-Null
        }
        'catalog-preview' {
            New-CatalogPreview
        }
        'backup' {
            New-LocalBackup
        }
        'backup-verify' {
            if (-not $BackupPath) {
                throw 'backup-verify 必须通过 -BackupPath 指定备份 ZIP。'
            }
            Test-LocalBackup -Path $BackupPath
        }
        'metadata-scan' {
            Invoke-MetadataScan
        }
        'hash-scan' {
            Invoke-PerceptualHashScan
        }
        'duplicate-report' {
            Export-DuplicateGroups
        }
        'archive-execute' {
            Invoke-ArchiveExecute
        }
        'archive-restore' {
            Invoke-ArchiveRestore
        }
        'archive-migrate-plan' {
            Invoke-ArchiveMigratePlan
        }
        'archive-migrate-execute' {
            Invoke-ArchiveMigrateExecute
        }
        'output-copy-plan' {
            Invoke-OutputCopyPlan
        }
        'output-copy-execute' {
            Invoke-OutputCopyExecute
        }
        'sensitivity-report' {
            Invoke-SensitivityFusion
        }
        'review-ui' {
            Start-LocalReviewUi
        }
        'review-stop' {
            Stop-LocalReviewUi
        }
        'library-add' {
            Register-Library
        }
        'library-list' {
            Show-Libraries
        }
        'library-remove' {
            Unregister-Library
        }
        'album-add' {
            Register-AlbumView
        }
        'album-list' {
            Show-AlbumViews
        }
        'album-remove' {
            Unregister-AlbumView
        }
        'logs' {
            $arguments = @('logs', '--tail', '200')
            if ($Follow) {
                $arguments += '--follow'
            }
            $arguments += @('gateway', 'photoprism', 'mariadb')
            Invoke-Compose -ComposeArguments $arguments
        }
        'credentials' {
            Show-Credentials
        }
        'test' {
            & pwsh -NoProfile -ExecutionPolicy Bypass -File (Join-Path $script:ProjectRoot 'tests/run.ps1')
            if ($LASTEXITCODE -ne 0) {
                throw "测试失败，退出码：$LASTEXITCODE"
            }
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

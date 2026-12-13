#requires -Version 7.2

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$projectRoot = Split-Path -Parent $PSScriptRoot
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

$scriptText = Get-Content -LiteralPath (Join-Path $projectRoot 'image-library.ps1') -Raw
$catalogText = Get-Content -LiteralPath (Join-Path $projectRoot 'wsl/catalog.py') -Raw
$textScannerText = Get-Content -LiteralPath (Join-Path $projectRoot 'wsl/text_scanner.py') -Raw

# 只保留直接保护原图不被改写的断言。
Assert-Match -Text $scriptText -Pattern '拒绝覆盖' -Description '人工复核复制拒绝覆盖现有目录'
Assert-Match -Text $scriptText -Pattern '\[System\.IO\.File\]::Copy' -Description '人工复核使用复制而非移动原图'
Assert-Match -Text $scriptText -Pattern '复制校验失败' -Description '人工复核复制逐文件校验'
Assert-Match -Text $scriptText -Pattern '相册目录越过图片源边界' -Description '命名相册目录不能越过图片源'
Assert-Match -Text $scriptText -Pattern '相册路径不是安全的普通目录' -Description '命名相册拒绝重解析点'
Assert-Match -Text $catalogText -Pattern 'followlinks=False' -Description 'WSL 扫描不跟随符号链接'
Assert-Match -Text $textScannerText -Pattern 'sidecar_root.+is_relative_to\(source_root\)' -Description 'OCR sidecar 不写入只读原图库'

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

#requires -Version 7.2

# Synthetic probe for the real PowerShell vision timing chain.
#
# It extracts the production functions from image-library.ps1 via the AST,
# mocks only the network boundary (Complete-LocalOllamaChatRequest) and the
# catalog writes, then runs the real Complete-AndCheckpointVisionWorkItem so
# the emitted @@image-library-timing@@ line can be parsed by the backend.
# No model, GPU, real database, or source image is touched.

param(
    [Parameter(Mandatory)][string]$EntryPoint,
    [Parameter(Mandatory)][string]$TaxonomyFile,
    [int]$PipelineDepth = 2
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$tokens = $null
$parseErrors = $null
$sourceText = Get-Content -LiteralPath $EntryPoint -Raw
$entryAst = [System.Management.Automation.Language.Parser]::ParseInput(
    $sourceText, [ref]$tokens, [ref]$parseErrors
)
if ($parseErrors.Count -gt 0) {
    throw "无法解析入口脚本：$($parseErrors[0].Message)"
}

$functionNames = @(
    'Write-TimingEvent',
    'ConvertTo-ValidatedVisionTagList',
    'Resolve-RoutingContentType',
    'ConvertTo-ModelConfidence',
    'Get-OllamaDurationMilliseconds',
    'Get-VisionPreprocessingVersion',
    'ConvertFrom-VisionClassificationResponse',
    'Complete-VisionClassificationWorkItem',
    'Complete-AndCheckpointVisionWorkItem'
)
foreach ($name in $functionNames) {
    $definition = $entryAst.Find({
            param($node)
            $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
                $node.Name -eq $name
        }, $true)
    if (-not $definition) {
        throw "入口脚本缺少函数：$name"
    }
    Invoke-Expression $definition.Extent.Text
}

$script:DefaultVisionPreprocessingVersion = 1
$script:HeifVisionPreprocessingVersion = 2
$script:VisionTagEnums = Get-Content -LiteralPath $TaxonomyFile -Raw | ConvertFrom-Json

# Mock the HTTP boundary with a well-formed classification response.
function Complete-LocalOllamaChatRequest {
    param([Parameter(Mandatory)][object]$PendingRequest)

    $classification = [ordered]@{
        captureType           = 'camera'
        visualMedium          = 'photograph'
        purposeTags           = @('ordinary')
        subjectTags           = @('object')
        sceneTags             = @('outdoor')
        documentTags          = @('none')
        uiTags                = @('none')
        privacySignals        = @('none')
        qualityTags           = @('clear')
        artworkTags           = @('none')
        sensitivity           = 'normal'
        contentConfidence     = 0.9
        sensitivityConfidence = 0.9
        realPerson            = 'none'
        memeConfidence        = 0.1
        summary               = 'synthetic mock classification'
        signals               = @('synthetic')
    }
    return [pscustomobject]@{
        Response = [pscustomobject]@{
            message = [pscustomobject]@{ content = ($classification | ConvertTo-Json -Depth 8 -Compress) }
        }
        ClientElapsedMilliseconds = 2500.0
    }
}

function Save-WslClassificationProgress {
    param($Backend, $Resolved, $Selection, $Entries, $ErrorCount, $Interrupted, $ElapsedSeconds)
    return $null
}

function Import-CatalogClassification {
    param($SourceIdentity, [switch]$LastOnly)
    return [pscustomobject]@{ importedCount = 1; reusedPathCount = 0; skippedCount = 0; errorCount = 0 }
}

function Get-ClassificationInterruptCount { return 0 }

$file = [pscustomobject]@{ Length = 1234; Extension = '.jpg'; FullName = 'synthetic.jpg' }
$workItem = [pscustomobject]@{
    File           = $file
    RelativePath   = 'synthetic.jpg'
    Sha256         = ('a' * 64)
    PendingRequest = [pscustomobject]@{}
}
$queue = [System.Collections.Generic.Queue[object]]::new()
$queue.Enqueue($workItem)
$entries = [System.Collections.Generic.List[object]]::new()
$state = [pscustomobject]@{
    Submitted = 1; Completed = 0; Errors = 0; Imported = 0
    ReusedPaths = 0; Skipped = 0; CatalogErrors = 0
}
$backend = [pscustomobject]@{ model = 'synthetic-ollama-model'; modelDigest = 'deadbeefcafebabe' }
$resolved = [pscustomobject]@{ SourceRoot = 'synthetic-source' }
$selection = [pscustomobject]@{ Files = @($file); SupportedCount = 1; UnsupportedCount = 0 }
$runStopwatch = [System.Diagnostics.Stopwatch]::StartNew()

Complete-AndCheckpointVisionWorkItem `
    -Queue $queue -Entries $entries -State $state -Backend $backend `
    -Resolved $resolved -Selection $selection -RunStopwatch $runStopwatch

$runStopwatch.Stop()

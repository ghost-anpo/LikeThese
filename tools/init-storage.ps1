[CmdletBinding()]
param([Parameter(Mandatory)][string]$Directory, [switch]$LocalOnly)

$ErrorActionPreference = 'Stop'
$entry = Join-Path $env:LOCALAPPDATA 'image-library'
if (!$LocalOnly -and (Get-Item -Force -LiteralPath $entry -ErrorAction SilentlyContinue)) {
    throw '本机已有图库环境。此命令仅用于首次启动前，不会替换已有数据。'
}
if ($Directory -notmatch '^[a-zA-Z]:[\\/]') { throw '请指定本地磁盘上的绝对路径。' }
$target = [IO.Path]::GetFullPath($Directory)
if ((Test-Path -LiteralPath $target) -or !(Test-Path -LiteralPath (Split-Path $target) -PathType Container)) {
    throw '请选择尚未创建的目录，并确认其上级目录已存在。'
}
# Keep database files and previews private even on a shared data drive.
$acl = [Security.AccessControl.DirectorySecurity]::new()
$acl.SetAccessRuleProtection($true, $false)
foreach ($sid in @([Security.Principal.WindowsIdentity]::GetCurrent().User.Value, 'S-1-5-18', 'S-1-5-32-544')) {
    $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
        [Security.Principal.SecurityIdentifier]::new($sid), 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow'))
}
[IO.Directory]::CreateDirectory($target, $acl) | Out-Null
if ($LocalOnly) { return }
New-Item -ItemType Junction -Path $entry -Target $target | Out-Null
Write-Output "数据目录已设为 $target，请运行 start.cmd。"

"""Read-only enumeration fallback for DrvFS directory entries Linux cannot list."""

import base64
import json
import re
import shutil
import subprocess


def inventory(root):
    match = re.fullmatch(r"/mnt/([a-z])/(.+)", str(root))
    powershell = shutil.which("powershell.exe")
    if not match or not powershell:
        raise ValueError("无法从 WSL 枚举此目录")
    windows_root = (match[1].upper() + ":/" + match[2]).replace("/", "\\").replace("'", "''")
    script = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$utf8 = [System.Text.Encoding]::UTF8
$root = 'ROOT'
function Read-Directory([string]$directory) {
    foreach ($item in Get-ChildItem -LiteralPath $directory -Force) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw "扫描目录含重解析点"
        }
        if ($item.PSIsContainer) {
            Read-Directory $item.FullName
            continue
        }
        $relative = $item.FullName.Substring($root.Length + 1).Replace('\', '/')
        $digest = $null
        if (@($relative.Split('/') | Where-Object { $utf8.GetByteCount($_) -gt 255 }).Count) {
            $stream = [IO.File]::OpenRead($item.FullName)
            $sha = [Security.Cryptography.SHA256]::Create()
            try {
                $digest = [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '').ToLowerInvariant()
            } finally {
                $sha.Dispose()
                $stream.Dispose()
            }
        }
        @{path=$relative; size=$item.Length; ticks=$item.LastWriteTimeUtc.Ticks; sha256=$digest} |
            ConvertTo-Json -Compress
    }
}
Read-Directory $root
""".replace("'ROOT'", "'" + windows_root + "'")
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    result = subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace", check=False,
    )
    if result.returncode:
        raise ValueError("Windows 只读目录扫描失败")
    return [json.loads(line) for line in result.stdout.split("\n") if line.strip()]

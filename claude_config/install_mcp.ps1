# Claude Code に MCP サーバーを登録する (Windows 向け)
# 登録する一覧は同じフォルダの mcp_servers.json。os が windows のものだけを登録する。
# scope が local のサーバーは、このスクリプトを実行したフォルダ (カレントディレクトリ) だけに登録される。
# 使い方:
#   pwsh ~/dotfiles/claude_config/install_mcp.ps1                 # 一覧の scope のまま登録
#   pwsh ~/dotfiles/claude_config/install_mcp.ps1 -Scope user     # scope を上書き
#   pwsh ~/dotfiles/claude_config/install_mcp.ps1 -Only windows-mcp
#   pwsh ~/dotfiles/claude_config/install_mcp.ps1 -Force          # 登録済みでも消して登録し直す
param(
    [ValidateSet('local', 'user')][string]$Scope,
    [string[]]$Only,
    [switch]$Force
)
$ErrorActionPreference = 'Stop'

if (-not (Get-Command claude -ErrorAction SilentlyContinue)) { throw 'claude が見つからない。先に Claude Code を入れる。' }

$list = Get-Content -Raw -Encoding utf8 (Join-Path $PSScriptRoot 'mcp_servers.json') | ConvertFrom-Json
$backedUp = $false

foreach ($prop in $list.servers.PSObject.Properties) {
    $name = $prop.Name
    $s = $prop.Value
    if ($Only -and $name -notin $Only) { continue }
    if ('windows' -notin $s.os) { Write-Host "[skip] $name (この OS では使わない)"; continue }
    $sc = if ($Scope) { $Scope } else { $s.scope }

    foreach ($cmd in @($s.config.command)) {
        if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
            Write-Warning "$name : $cmd が見つからない。scripts/install_essentials.ps1 を先に実行する。スキップした。"
            continue 2
        }
    }

    claude mcp get $name *> $null
    $exists = ($LASTEXITCODE -eq 0)
    if ($exists -and -not $Force) { Write-Host "[skip] $name は登録済み (登録し直すなら -Force)"; continue }

    # ~/.claude.json を書き換える前に、最初の 1 回だけ ~/.claude/backups に残す
    if (-not $backedUp) {
        $src = Join-Path $HOME '.claude.json'
        if (Test-Path $src) {
            $dir = Join-Path $HOME '.claude/backups'
            New-Item -ItemType Directory -Force -Path $dir | Out-Null
            $dst = Join-Path $dir ("claude.json." + (Get-Date -Format 'yyyyMMdd-HHmmss'))
            Copy-Item $src $dst
            Write-Host "[backup] $dst"
        }
        $backedUp = $true
    }

    if ($exists) {
        claude mcp remove $name -s $sc | Out-Null
        Write-Host "[remove] $name ($sc)"
    }
    $json = $s.config | ConvertTo-Json -Depth 10 -Compress
    claude mcp add-json $name $json --scope $sc
    if ($LASTEXITCODE -ne 0) { Write-Warning "$name の登録に失敗した"; continue }
    $where = if ($sc -eq 'local') { " (フォルダ: $((Get-Location).Path))" } else { '' }
    Write-Host "[add] $name ($sc)$where"
}

Write-Host '登録した MCP は、Claude Code を起動し直すと使える。確認: claude mcp list'

# claude_wait_watch.py（返事待ちのウィンドウを psmux のステータスバーに出す）を起動する。Windows（psmux）用。
#
# 呼ばれるところ: .tmux.conf の run-shell -b（psmux の起動時・Prefix + r）と、タスクスケジューラ（5 分ごと・ログオン時。
#   register_claude_wait_task.ps1 で登録する）。どこから何回呼んでもよい（動いていればすぐ終わる）。
#
# psmux では、ペインの中から起動したプロセスは、そのウィンドウを閉じると一緒に終わる（Start-Process で切り離しても同じ）。
# そのため WMI（Win32_Process.Create）でペインの外に起動する（2026-12-03 に確認。claude_wait_watch.py の 11/26 の停止の原因）。
$ErrorActionPreference = 'Stop'
$state = Join-Path $HOME '.claude/state'
$pidFile = Join-Path $state 'claude-wait-watch.pid'
$py = Join-Path $PSScriptRoot 'claude_wait_watch.py'

# 1. もう動いていれば終わる（PID ファイルの PID が claude_wait_watch.py の python なら）
if (Test-Path $pidFile) {
    $old = (Get-Content $pidFile -Raw -ErrorAction SilentlyContinue)
    if ($old -match '^\s*(\d+)\s*$') {
        $p = Get-CimInstance Win32_Process -Filter "ProcessId=$($Matches[1])" -ErrorAction SilentlyContinue
        if ($p -and $p.CommandLine -like '*claude_wait_watch.py*') { exit 0 }
    }
}

# 2. psmux のサーバーが動いていなければ起動しない（タスクスケジューラから呼ばれたとき、無駄に Python を起動しない）
tmux ls *> $null
if ($LASTEXITCODE -ne 0) { exit 0 }

# 3. WMI で、ウィンドウを出さずに起動する
$uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $uv) { $uv = Join-Path $HOME '.local/bin/uv.exe' }
$startup = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ ShowWindow = [uint16]0 }
$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
    CommandLine               = "`"$uv`" run --no-project python `"$py`""
    CurrentDirectory          = $HOME
    ProcessStartupInformation = $startup
}
if ($r.ReturnValue -ne 0) { Write-Error "claude_wait_watch: Win32_Process.Create failed ($($r.ReturnValue))" }

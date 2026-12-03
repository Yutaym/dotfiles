# claude_wait_watch.ps1 を 5 分ごとと、ログオン時に動かすタスク（タスクスケジューラ）を登録する。Windows（psmux）用。
# 返事待ちのウィンドウを出す claude_wait_watch.py が何かの理由で止まっても、5 分以内に起動し直すため（psmux はフックが動かないので、
# Mac・Linux の tmux のようにフックで起動し直せない）。動いていれば ps1 はすぐ終わる。何回実行してもよい（登録し直す）。
# 消すとき: Unregister-ScheduledTask -TaskName ClaudeWaitWatch -Confirm:$false
$ErrorActionPreference = 'Stop'
$name = 'ClaudeWaitWatch'
$ps1 = Join-Path $PSScriptRoot 'claude_wait_watch.ps1'
$pwsh = (Get-Command pwsh).Source

# conhost --headless で、実行のたびにコンソールの画面が一瞬出ないようにする
$action = New-ScheduledTaskAction -Execute "$env:WINDIR\System32\conhost.exe" `
    -Argument "--headless `"$pwsh`" -NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$ps1`""
$user = "$env:USERDOMAIN\$env:USERNAME"
$every = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 5)
$logon = New-ScheduledTaskTrigger -AtLogOn -User $user
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 2)
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $name -Action $action -Trigger $every, $logon -Settings $settings -Principal $principal `
    -Description 'claude_wait_watch.py（psmux の返事待ちの表示）が止まっていれば起動し直す（~/dotfiles/tmux_config）' -Force | Out-Null
Write-Host "[done] scheduled task registered: $name (every 5 min + at logon)"

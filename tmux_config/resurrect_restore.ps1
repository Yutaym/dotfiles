# Prefix + Ctrl-r（psmux）: psmux-resurrect でウィンドウ・ペイン・作業フォルダを戻してから、
# claude_resume.py で Claude Code の会話を claude --resume で開き直す（2026/12/07 に作った）。
# resurrect のプロセスの復元は .tmux.conf で切っている（@resurrect-processes 'false'。Claude Code のペインに素の node が打ち込まれるため）。
# 再起動前の保存がまだ復元されていなければ、先に claude_resume.py prepare で resurrect の last をその写しに向ける（restore が元に戻す）。
$uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $uv) { $uv = Join-Path $HOME '.local/bin/uv.exe' }
$py = Join-Path $PSScriptRoot 'claude_resume.py'
& $uv run --no-project python $py prepare
$restore = Join-Path $HOME '.psmux/plugins/psmux-resurrect/scripts/restore.ps1'
& pwsh -NoProfile -ExecutionPolicy Bypass -File $restore
Start-Sleep -Seconds 2   # 新しいペインのシェルが立ち上がるのを待つ（立ち上がる前に打ち込むと、claude_resume.py がシェルと判定できない）
& $uv run --no-project python $py restore

#!/bin/sh
# claude_resume.py を uv で呼ぶ（Mac・Linux の tmux 用）。tmux-resurrect のフックから呼ぶ:
#   @resurrect-hook-post-save-all     → save（Prefix + Ctrl-s と tmux-continuum の自動保存のたび）
#   @resurrect-hook-pre-restore-all   → prepare（Prefix + Ctrl-r の復元の前。再起動前の保存が未復元なら last をその写しに向ける）
#   @resurrect-hook-post-restore-all  → restore（Prefix + Ctrl-r のあと）
PATH="$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
export PATH
[ "$1" = restore ] && sleep 2   # 新しいペインのシェルが立ち上がるのを待つ
exec uv run --no-project python "$(cd "$(dirname "$0")" && pwd)/claude_resume.py" "$1"

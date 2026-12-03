#!/bin/sh
# claude_wait_watch.py（返事待ちのウィンドウを tmux のステータスバーに出す）を起動する。Mac・Linux（WSL）の tmux 用。
#
# 呼ばれるところ: .tmux.conf の run-shell -b（起動時・設定の読み直し）と、tmux のフック（client-attached・
#   session-created・after-new-window）。止まっていても、次にウィンドウを作ったり attach したりしたときに起動し直す。
#   どこから何回呼んでもよい（動いていればすぐ終わる）。
# tmux の run-shell は tmux のサーバーの子として動くのでペインに縛られないが、念のため nohup でセッションから切り離す。
state="$HOME/.claude/state"
pidfile="$state/claude-wait-watch.pid"
py="$(cd "$(dirname "$0")" && pwd)/claude_wait_watch.py"

# 1. もう動いていれば終わる（PID ファイルの PID が生きていて、claude_wait_watch のプロセスなら）
if [ -f "$pidfile" ]; then
    old=$(cat "$pidfile" 2>/dev/null)
    case "$old" in
        ''|*[!0-9]*) ;;
        *) if kill -0 "$old" 2>/dev/null && ps -p "$old" -o command= 2>/dev/null | grep -q claude_wait_watch; then exit 0; fi ;;
    esac
fi

# 2. tmux のサーバーが動いていなければ起動しない
tmux ls >/dev/null 2>&1 || exit 0

# 3. 起動する（uv は ~/.local/bin にあることが多い）
PATH="$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
export PATH
mkdir -p "$state"
nohup uv run --no-project python "$py" </dev/null >/dev/null 2>>"$state/claude-wait-watch.log" &
exit 0

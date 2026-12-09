#!/usr/bin/env bash
# Claude Code に MCP サーバーを登録する (macOS / Linux 向け)
# 登録する一覧は同じフォルダの mcp_servers.json。os がこの OS (macos / linux) のものだけを登録する。
# scope が local のサーバーは、このスクリプトを実行したフォルダ (カレントディレクトリ) だけに登録される。
# JSON の読み取りに node を使う (scripts/install_essentials.sh で入る)。
# 使い方:
#   bash ~/dotfiles/claude_config/install_mcp.sh                  # 一覧の scope のまま登録
#   bash ~/dotfiles/claude_config/install_mcp.sh --scope user     # scope を上書き
#   bash ~/dotfiles/claude_config/install_mcp.sh --only <名前>
#   bash ~/dotfiles/claude_config/install_mcp.sh --force          # 登録済みでも消して登録し直す
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LIST="$SCRIPT_DIR/mcp_servers.json"
SCOPE="" ; ONLY="" ; FORCE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --scope) SCOPE="$2"; shift 2 ;;
    --only) ONLY="$2"; shift 2 ;;
    --force) FORCE=1; shift ;;
    *) echo "unknown option: $1" >&2; exit 1 ;;
  esac
done
case "$SCOPE" in ""|local|user) ;; *) echo "--scope は local か user" >&2; exit 1 ;; esac

case "$(uname -s)" in
  Darwin) OS=macos ;;
  Linux) OS=linux ;;
  *) echo "この OS には対応していない (Windows は install_mcp.ps1)" >&2; exit 1 ;;
esac

command -v claude >/dev/null || { echo "claude が見つからない。先に Claude Code を入れる。" >&2; exit 1; }
command -v node >/dev/null || { echo "node が見つからない。scripts/install_essentials.sh を先に実行する。" >&2; exit 1; }

# 1 行に「名前<TAB>対象OSか(1/0)<TAB>scope<TAB>command<TAB>config の JSON」を出す
entries="$(node -e '
const l = JSON.parse(require("fs").readFileSync(process.argv[1], "utf8"));
for (const [n, s] of Object.entries(l.servers)) {
  console.log([n, s.os.includes(process.argv[2]) ? 1 : 0, s.scope, s.config.command || "", JSON.stringify(s.config)].join("\t"));
}' "$LIST" "$OS")"

backed_up=0
while IFS=$'\t' read -r name target scope cmd json; do
  [ -z "$name" ] && continue
  if [ -n "$ONLY" ] && [ "$name" != "$ONLY" ]; then continue; fi
  if [ "$target" != 1 ]; then echo "[skip] $name (この OS では使わない)"; continue; fi
  sc="${SCOPE:-$scope}"
  if [ -n "$cmd" ] && ! command -v "$cmd" >/dev/null; then
    echo "[warn] $name: $cmd が見つからない。scripts/install_essentials.sh を先に実行する。スキップした。" >&2
    continue
  fi
  exists=0
  claude mcp get "$name" >/dev/null 2>&1 && exists=1
  if [ "$exists" = 1 ] && [ "$FORCE" = 0 ]; then echo "[skip] $name は登録済み (登録し直すなら --force)"; continue; fi

  # ~/.claude.json を書き換える前に、最初の 1 回だけ ~/.claude/backups に残す
  if [ "$backed_up" = 0 ] && [ -f "$HOME/.claude.json" ]; then
    mkdir -p "$HOME/.claude/backups"
    dst="$HOME/.claude/backups/claude.json.$(date +%Y%m%d-%H%M%S)"
    cp "$HOME/.claude.json" "$dst"
    echo "[backup] $dst"
    backed_up=1
  fi

  if [ "$exists" = 1 ]; then
    claude mcp remove "$name" -s "$sc" >/dev/null && echo "[remove] $name ($sc)"
  fi
  if claude mcp add-json "$name" "$json" --scope "$sc"; then
    where=""; [ "$sc" = local ] && where=" (フォルダ: $PWD)"
    echo "[add] $name ($sc)$where"
  else
    echo "[warn] $name の登録に失敗した" >&2
  fi
done <<< "$entries"

if [ "$OS" = macos ]; then
  cat <<'MSG'
[info] macOS でデスクトップを操作するなら、Claude Code の組み込みの computer use を使う (スクリプトでは ON にできない)。
       Claude Code で /mcp → computer-use を Enable → 初回にアクセシビリティと画面収録を許可する (macOS 14 以上)。
MSG
fi
echo "登録した MCP は、Claude Code を起動し直すと使える。確認: claude mcp list"

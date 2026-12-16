# dotfiles リポジトリのルール

## シェルスクリプトの実行権限

- シェルスクリプト（`*.sh`）は、すべて実行権限付き（git のモード `100755`）で記録する。
- Windows の git は `core.fileMode=false` なので、`chmod +x` は記録されず、新しく追加した `.sh` は `100644` になる。`.sh` を追加したら、コミットの前に `git update-index --chmod=+x <ファイル>` で付ける。
  - `git add` の後に実行する（インデックスにないファイルには付けられない）。
  - 確認: `git diff --cached --summary` に `mode change 100644 => 100755`（新規なら `create mode 100755`）と出る。
  - 漏れの確認と一括で付ける方法: `git ls-files -s -- '*.sh' | awk '$1=="100644"{print $4}' | xargs -r git update-index --chmod=+x`

## 必須アプリのインストーラー

- 環境構築や設定の実行に必要なアプリ（ランタイム・パッケージマネージャーなど、どの環境でも入れるもの）のインストールは、`scripts/install_essentials.sh`（Linux / macOS）と `scripts/install_essentials.ps1`（Windows）にまとめて書く。各設定のインストーラーや別のスクリプトに散らさない。
  - 今入れているもの: git（Linux / macOS は確認だけ）、nvm（Windows は nvm-windows）と Node.js の LTS、npm のグローバルパッケージ（`scripts/npm_global_packages.txt`。nvm の node に入れる）、uv、GitHub Copilot CLI（Windows は winget、Linux / macOS は npm）。
  - 新しく足すときは、`.sh` と `.ps1` の両方に書く（片方の OS でしか使わないものは、その OS のほうだけでよい）。入っていればスキップする形にして、何度実行してもよいようにする。
  - 足したら、`README.md` の構成とセットアップの説明、この一覧も更新する。

## Claude の設定（settings.json）

- `claude_config/settings.json`（`~/.claude/settings.json` の実体）は、全部の環境で共通に使う設定だけを書く。
- そのマシンだけの設定（そのマシンのパスや、特定のリポジトリの説明を含む `autoMode`、そのマシンでだけ許可するコマンドなど）が `settings.json` に入っていたら、`settings.json` から外す。
  - 移す先: 特定のリポジトリだけの設定は、そのリポジトリの `.claude/settings.local.json` に移す。`~/.claude/settings.local.json`（git の管理外）は、ホームフォルダで起動したセッションでしか読まれない（公式ドキュメントの local scope）ので、ホームで使う設定だけを置く。
  - Claude Code が自動で `settings.json` に書き足した設定も、同じように扱う。
- 全部のプロジェクトで効かせたいが一部のマシンにしかない Hook（iTerm2 の cc-status、Logi の `~/.claude/claude-desktop/hook.ps1` など）は、`settings.json` に置き、`f="$HOME/..."; [ -f "$f" ] || exit 0; ...` の形で、そのファイルがないマシンでは何もしないようにする。
- 外部のアプリ（iTerm2・Logi など）が Hook を書き足すと、`~/.claude/settings.json` のリンクが普通のファイルに置き換わることがある。気づいたら dotfiles 版と比べて上の形で取り込み、リンクを張り直す（`install_claude.ps1` / `install_claude.sh`）。
  - 移したあとの `settings.json` が HEAD と中身が同じなら（並べ替えだけなら）、`git checkout -- claude_config/settings.json` で戻す。

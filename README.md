# dotfiles

Windows / Linux / macOS で使うエディタ・シェル・ツールの設定ファイル集。

## 構成

| ディレクトリ          | 内容                                          | インストーラー                                      | 配置方法         |
| --------------------- | --------------------------------------------- | --------------------------------------------------- | ---------------- |
| `neovim_config/`      | Neovim（lazy.nvim、VSCode Neovim 対応）       | `install_nvim.ps1` / `install_nvim.sh`              | シンボリックリンク |
| `vim_config/`         | Vim（`.vimrc`）                               | `install_vim.ps1` / `install_vim.sh`                | シンボリックリンク |
| `powershell_config/`  | PowerShell 7 のプロファイル                   | `install_powershell.ps1`                            | コピー           |
| `zsh_config/`         | zsh（oh-my-zsh は初回起動時に自動インストール） | `install_zsh.sh`                                    | コピー           |
| `claude_config/`      | Claude Code（`CLAUDE.md` / `settings.json` など） | `install_claude.ps1` / `install_claude.sh`          | シンボリックリンク |
| `winterminal_config/` | Windows Terminal の `settings.json`（Store 版）  | `install_winterminal.ps1`                           | シンボリックリンク |
| `tmux_config/`        | tmux / psmux（`.tmux.conf`）                  | `install_tmux.ps1` / `install_tmux.sh`              | シンボリックリンク |
| `scripts/`            | 必須アプリ（git、nvm と Node.js の LTS、npm のグローバルパッケージ、uv、GitHub Copilot CLI）のインストール | `install_essentials.ps1` / `install_essentials.sh` | —                |
| `doc/`                | 設定のドキュメント                            | —                                                   | —                |
| `tmp/`                | 使わなくなった旧設定の置き場                  | —                                                   | —                |

## セットアップ

`~/dotfiles`（Windows は `%USERPROFILE%\dotfiles`）に clone する。

```sh
git clone https://github.com/Yutaym/dotfiles.git ~/dotfiles
```

各インストーラーは何度実行しても問題ない（済んでいる処理はスキップする）。

### Windows（PowerShell）

```powershell
pwsh ~/dotfiles/scripts/install_essentials.ps1           # 最初に実行する（git・nvm-windows・Node.js の LTS・npm のグローバルパッケージ・uv・Copilot CLI）
pwsh ~/dotfiles/powershell_config/install_powershell.ps1
pwsh ~/dotfiles/neovim_config/install_nvim.ps1
pwsh ~/dotfiles/vim_config/install_vim.ps1
pwsh ~/dotfiles/claude_config/install_claude.ps1
pwsh ~/dotfiles/claude_config/install_mcp.ps1         # MCP サーバー（mcp_servers.json）を登録。scope が local のものは実行したフォルダだけに登録される
pwsh ~/dotfiles/claude_config/install_agy.ps1         # Antigravity CLI（agy）。公式インストーラを取得して確認してから実行する。ログインは導入後に対話型の agy で行う
pwsh ~/dotfiles/winterminal_config/install_winterminal.ps1
pwsh ~/dotfiles/tmux_config/install_tmux.ps1          # psmux 用（~/.psmux.conf にリンク）
```

> シンボリックリンクを作るインストーラーは、管理者権限の PowerShell で実行する。開発者モードで一般ユーザーが作ったリンクは、Windows のバージョンによっては「信頼されていないマウントポイント」として扱われ、Claude Code や Neovim から読めない（Git Bash からは読める）。その場合は、既存のリンクを削除してから管理者権限でインストーラーを再実行する。

### Linux / macOS

```sh
bash ~/dotfiles/scripts/install_essentials.sh   # 最初に実行する（nvm・Node.js の LTS・npm のグローバルパッケージ・uv・Copilot CLI。git は確認だけ）
bash ~/dotfiles/zsh_config/install_zsh.sh
bash ~/dotfiles/neovim_config/install_nvim.sh   # Neovim 本体のインストールは Linux x86_64 のみ
bash ~/dotfiles/vim_config/install_vim.sh
bash ~/dotfiles/claude_config/install_claude.sh
bash ~/dotfiles/claude_config/install_mcp.sh          # MCP サーバー（mcp_servers.json）を登録。macOS の computer use は Claude Code の /mcp で ON にする
bash ~/dotfiles/claude_config/install_agy.sh          # Antigravity CLI（agy）。公式インストーラを取得して確認してから実行する。ログインは導入後に対話型の agy で行う
bash ~/dotfiles/tmux_config/install_tmux.sh   # ~/.config/tmux/tmux.conf にリンクし、tpm を clone する
```

### インストーラーの動作

- **シンボリックリンク方式**（Neovim / Vim / Claude Code / Windows Terminal / tmux）: リポジトリのファイルを直接参照するので、リポジトリ側の変更がすぐ反映される。リンク先に既存ファイルがある場合は警告してスキップする（Windows Terminal だけは既存の `settings.json` を `*.bak.<日時>` に退避してからリンクする）
- **コピー方式**（PowerShell / zsh）: 既存ファイルと内容が異なる場合は `*.bak.<日時>` にバックアップしてから上書きする。リポジトリを `~/dotfiles` 以外に置いた場合は、読み込み先のパスを書き換えてコピーする
- **デフォルトシェル**: PowerShell / zsh のインストーラーは、デフォルトシェルが pwsh / zsh でなければ変更手順を表示する（変更自体は手動）
- **WSLENV**: PowerShell のインストーラーは、ユーザー環境変数 `WSLENV` に `USERPROFILE/p` を追加する（WSL の zsh が VS Code のパスを求めるのに使う）
- **Claude Code**: `local-paths.md` は環境ごとに編集するため、リンクではなくコピーする（既存なら上書きしない）
- **MCP サーバー**: `claude_config/mcp_servers.json` の一覧のうち、その OS 用のものを `claude mcp add-json` で `~/.claude.json` に登録する（`~/.claude.json` 自体は共有しない）。登録済みはスキップ（`-Force` / `--force` で登録し直す）。書き換える前に `~/.claude.json` を `~/.claude/backups/` に残す。`-Scope user` / `--scope user` で全フォルダに登録。登録後は Claude Code の再起動が要る

## ドキュメント

- [Neovim 設定まとめ](doc/neovim_config.md) — オプション・キーマッピング・プラグインの一覧
- [zsh 設定まとめ](doc/zsh_config.md) — 読み込み順・oh-my-zsh プラグイン・キーバインド・エイリアス・プロンプトの一覧
- [tmux 設定まとめ](doc/tmux_config.md) — インストール・簡単な操作方法・キーバインド・見た目・プラグイン・psmux での注意点

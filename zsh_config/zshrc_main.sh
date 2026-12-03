export PATH="$HOME/.local/bin:$PATH"

# PATHの重複を自動的に除去する(pathはPATHと連動するzshの特殊配列、-Uでユニーク化)
typeset -U path

local SCRIPT_DIR=$(cd $(dirname $0) ; pwd)/
source ${SCRIPT_DIR}/zshrc_env.sh


#competition
# fpathの追加はoh-my-zsh読み込み(内部でcompinitを実行する)より前に行う必要がある
if [ -e /usr/local/share/zsh-completions ]; then
    fpath=(/usr/local/share/zsh-completions $fpath)
fi

source ${SCRIPT_DIR}/zshrc_ohmyzsh.sh

#color
autoload -Uz colors
colors

#histry
HISTFILE=~/.zsh_history
HISTSIZE=100000
SAVEHIST=100000
setopt share_history
setopt hist_ignore_dups
setopt hist_ignore_all_dups
setopt hist_ignore_space
setopt hist_reduce_blanks

### optioon
setopt print_eight_bit
setopt auto_cd
setopt no_beep
setopt nolistbeep
setopt auto_pushd
setopt pushd_ignore_dups
setopt IGNOREEOF
setopt no_flow_control

setopt extended_glob
WORDCHARS='*?_-.[]~=&;!#$%^(){}<>'
autoload -Uz select-word-style
select-word-style default
zstyle ':zle:*' word-chars "_-./;@"
zstyle ':zle:*' word-style unspecified

# nvim があれば nvim（Claude Code の Ctrl+G もこの値を使う）
if (( $+commands[nvim] )); then
  export EDITOR="nvim"
else
  export EDITOR="vim"
fi

export CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1
# claude-ollama の接続先(自宅 PC の Ollama)。環境ごとに変えたい場合は ~/.zshrc.local で上書きする
export CLAUDE_OLLAMA_URL="${CLAUDE_OLLAMA_URL:-http://yutapc:11434}"

source ${SCRIPT_DIR}/zshrc_function.sh
source ${SCRIPT_DIR}/zshrc_alias.sh
source ${SCRIPT_DIR}/zshrc_prompt.sh
source ${SCRIPT_DIR}/zshrc_completion.sh

# 環境ごとの設定(ホスト名などリポジトリに入れたくないもの)。リポジトリ管理外
[[ -f ~/.zshrc.local ]] && source ~/.zshrc.local

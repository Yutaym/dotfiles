---
name: session-observation
description: ほかの Claude Code のセッションの状況を一定の間隔で表示し続ける監視画面を開く・止める。「セッションを監視して」「監視画面を開いて」「監視を止めて」などと言われたときに使う。
effort: low
argument-hint: "[stop] [間隔の秒数]"
---

# session-observation

ほかのセッションの状況を、session-overview の表と同じ列で表示し続ける。
表示はスクリプト（`scripts/observe.py`）が行う。Claude はタイマーを使わずに、監視画面を開くだけにする（更新のたびにトークンを使わず、このセッションも塞がないため）。

## 開く

この SKILL.md と同じフォルダの `scripts/` にある起動用スクリプトを実行する。

- Windows（ネイティブ）:
  ```bash
  pwsh -NoProfile -File "<このスキルのフォルダ>/scripts/launch-observer.ps1" [-Interval 秒] [-RemoteInterval 秒] [-NoRemote] [-Vertical] [-Here]
  ```
- macOS / Linux / WSL:
  ```bash
  sh "<このスキルのフォルダ>/scripts/launch-observer.sh" [-i 秒] [-r 秒] [-n] [-v] [-H]
  ```

| 指定 | .ps1 | .sh | 意味 |
|---|---|---|---|
| このマシンの間隔 | `-Interval` | `-i` | 既定 10 秒 |
| ssh の接続先の間隔 | `-RemoteInterval` | `-r` | 既定 60 秒。ssh は 1 回に 10 秒ほどかかるので長めにする。Claude カレンダーの未確認件数（Home_Mac_1 の calendar-unread.txt）も、この間隔で読み直し、1 件以上あれば表の下の別の行に出す（見出しはペインの幅で切れるため。通常版は「📅 Claude カレンダーの未確認 N 件」、light は「📅 未確認 N 件」。2026/11/10 にユーザーが決めた） |
| ssh を読まない | `-NoRemote` | `-n` | |
| 上下に分割 | `-Vertical` | `-v` | 既定は左右（横に並べる。2026/10/22 にユーザーが決めた） |
| そのまま実行 | `-Here` | `-H` | 新しいペインやタブを開かず、そのターミナルで動かす |

- tmux / psmux の中では、呼び出し元のウィンドウを `split-window -d -h` で左右に分割する（画面は切り替えない）。場所は「セッション名:ウィンドウ番号」で指定する（psmux は `@ID` / `%ID` を取り違えることがあるため）。
- tmux の外では、新しいタブで開く（Windows Terminal、WezTerm、kitty、iTerm2、macOS のターミナル、GNOME Terminal、Konsole）。開けないターミナルでは、手で実行するコマンドを表示して終了コード 2 で終わるので、それをユーザーに伝える。
- 開いたら、どこに開いたか（スクリプトの `launched:` の行）をユーザーに伝える。
- **session-main になったときは自動で開く**（2026/11/20 にユーザーが決めた）: tmux / psmux の中で、session-main として起動したとき（自動で名前が付いた・`--name session-main`）と、起動したあとに `/rename session-main` したときに、Hook（`hooks/session-main-observer.mjs`。session-main.mjs・session-main-prompt.mjs から呼ぶ）が `launch-observer` を実行して、session-main のウィンドウを左右に分割して開く。再開・/clear・compact のとき、tmux の外のとき、監視画面がもう動いている（`observer.json` の pid が生きている）ときは開かない。

## 予定のリマインダー

2026/12/25 にユーザーが決めた。Google カレンダーの予定が近づくと、表の下に近い順に 3 件まで出す（通常版は「⏰ あと 25 分  14:00–15:00 〈予定〉（〈場所〉）」、light は「⏰ 14:00 〈予定〉」。light で残り時間を省いて件名を長く出すのは 2026/12/25 にユーザーが決めた。開始後も同じ形）。
- 開始の 30 分前から黄色で出し、10 分前から赤の太字にして、開始の 5 分後に消す。音や通知は出さない。値は `observe.py` の `REMIND_*`。
- 対象はデイリーノートと同じカレンダー（vault の `98_Scripts/vault-jobs/hosts.toml` の `[calendar]`。`exclude` のものは除く）。終日の予定は出さない。
- 5 分ごとに別のスレッドで、vault-jobs の `run.py calendar-upcoming` を実行して読む（Claude は使わない）。このマシンに読み取り専用のトークン（`~/.config/vault-jobs/gcal-token.json`）があれば Google から直接読み、なければ ssh で Home_Mac_1 に読ませる（2026/12/25 にユーザーが、直接読む方法に切り替えると決めた）。
  - 直接読むための準備（PC ごとに 1 回）と、予定が出ないときの対処は、同じフォルダの `reminder-setup.md` を読む。
- 追加・変更した予定は、最大で 5 分ほど遅れて反映される。
- 読めないときは前に読んだ予定を使い続け、15 分以上読めなければ「⏰ 予定を読めない」と出す。トークンのないマシンでは、`-NoRemote` のときと、`~/.ssh/config` に Home_Mac_1 がないときは何も出さない。
- 予定の中身はメモリだけに持つ。ファイルやログに書かない。

## 監視画面の操作

監視画面にフォーカスがあるとき、表が画面の高さに収まらなければキーでスクロールできる。描き直しは続ける。
- ↑↓（j / k）・マウスのホイール: 1 行、PgUp / PgDn（b / スペース）: 1 ページ、Home / End（g / G）: 先頭 / 最後
- **そのセッションのウィンドウに移る**（2026/10/30 にユーザーが決めた）: 行のどこかをクリックするか、No を打って Enter を押すと、そのセッションの tmux のウィンドウ（`select-window`。別の tmux セッションなら `switch-client` も）に移る。ssh の接続先のセッションは、その ssh を開いているこのマシンのウィンドウのうち、名前がセッション名と同じものに移る。名前が合うウィンドウがなければ、「場所」の欄に `ssh ?` と出し、移らない（2026/11/30 にユーザーが決めた。前は接続先へのほかの ssh ウィンドウを出していて、別のセッションのウィンドウと同じ番号に見えた）。打っている番号は 1 行目の右に出て、Backspace で消せる。場所の分からないセッション（tmux の外）では何もしない。
  - クリックは、マウスの報告（`\x1b[?1000h\x1b[?1006h`。Windows はコンソールの入力を VT にする）で受け取る。psmux ではウィンドウを移って戻ると報告が止まったので、描き直すたびに頼み直す（`keep_mouse`）。
- **表示の切り替え:** 1 行目の左端の `[light] (m)` をクリックするか、m キーか Ctrl+M を押すと（m キーは 2026/11/12 にユーザーが決めた。見出しに `(m)` だけを併記し、Ctrl+M は書かない。Ctrl+M は IME がオンで m が届かないときのために、2026/12/25 にユーザーが決めた。端末では Enter と区別できないので、番号を打っていないときの Enter でも切り替わる）、同じペインのまま、No・状態・場所の 3 列だけの小さい表示（light。描くのは `scripts/observe_light.py`）に切り替わる（light では `[通常版] (m)` で戻る。2026/11/10 に session-observation-light スキルを外し、light の表示はこの切り替えだけにした）。tmux のペインの大きさも変える（左右の分割なら light 24 列・通常版はウィンドウの半分。`resize_for`）。psmux は `resize-pane -x` の値どおりにならないので、実際の大きさを読み直して 3 回まで指定し直す。
- 収まらないときは、1 行目の右に「12〜30 行目 / 全 45 行」のように今の位置を出す。
- q・x・Ctrl+X・Ctrl+C のどれかで終わる（x と Ctrl+X は 2026/12/25 にユーザーが決めた。Ctrl+X は IME がオンのとき用）。
- キーは Windows は msvcrt、それ以外は termios で読む。

## 止める

```bash
uv run --no-project python "<このスキルのフォルダ>/scripts/observe.py" --stop
```

（`launch-observer.ps1 -Stop` / `launch-observer.sh -x` でも同じ。）どのセッションからでも止められる。監視は 0.5 秒以内に終わり、tmux のペインやタブも閉じる。監視画面の中で Ctrl+C を押しても止まる。

## 決まりごと

- **監視は同時に 1 つだけ動く。** 起動すると `~/.claude/session-observation/observer.json` に自分の印を書く。新しい監視を開くと印が書き換わり、古い監視は自分で終わる。`--stop` はこのファイルを消す。light の表示（`observe_light.py`）は `observe.py` を import して使うので、observe.py の関数名や `row` の返り値を変えたら light も確かめる。
- 表の列と、表に入れる・入れないの決まりは session-overview に合わせる。違うところ:
  - 生きているかどうかは `ListAgents` ではなく、`~/.claude/sessions/*.json` の `pid` のプロセスが動いているか（Windows では開始時刻 `procStart` も一致するか）で判断する（session-overview.py の `is_alive`）。状態（busy / shell / idle など）は同じファイルの `status` を使う。`shell` は busy と同じ扱いにする（session-overview.py の `BUSY`）。
  - 「何をしているか」は、1 行目にそのセッションの目的（何のためのセッションか）、2 行目に薄く「← 最後の依頼」を短く出す（目的は 2026/11/24 にユーザーが決めた。最後の依頼を添えるのも 2026/11/24 にユーザーが決めた）。最後の依頼が最初の依頼と同じ（依頼が 1 つだけ）なら 2 行目は出さない。引数のないコマンドと圧縮後の引き継ぎの文は最後の依頼に数えない。目的は Hook（`hooks/session-purpose.mjs`、UserPromptSubmit）が、そのセッションの最初の依頼のときだけ `~/.claude/session-observation/purpose/<sessionId>.json` に保存する。まず最初の依頼の文（別のセッションからなら本文）を入れ、裏で Haiku（設定・MCP・ツール・スキルを外した claude -p。1 回 入力 約 800・出力 約 830 トークン）が 1 行に要約して上書きする。引数のないコマンド（/clear など）は飛ばし、次の依頼を待つ。会話記録に前の依頼があるセッション（Hook を入れる前から動いていたもの）は、その依頼を目的にせず、`purpose: null`（`source: "earlier-session"`）の印だけ残す。/clear で sessionId が変わると新しい目的になる。claude -p などの自動実行では保存しない。30 日より古いファイルは消す。読むのは `session-overview.py` の `read_purpose`（`--json` の `purpose` にも入るので、ssh の接続先でも、接続先の dotfiles が新しければ同じに出る）。保存がない（Hook を入れる前の）セッションは、会話記録の最初の依頼（`first_prompt`。JSON の `firstPrompt`）で代用する。
  - 「返事待ち」は 2 種類に分ける（2026/10/22 にユーザーが決めた）。
    - **返事待ち**（赤の太字）: `sessions/*.json` の `status` が `waiting` / `requires_action`。確かな返事待ち。
    - **返事待ち?**（赤。状態の欄は `waiting?`。2026/11/30 にユーザーが決めた。前は `idle` と出していた）: idle で、最後の会話が 24 時間以内で、最後の返答の最後の行が「❓ 返事待ち: …」の行のもの（CLAUDE.md の「作業の終わり方」。末尾の「（90_Wiki: …）」の行は飛ばす）。返答の文から推し量ることはしない（2026/11/20 にユーザーが決めた。書き忘れは Stop の Hook `hooks/wiki-save-check.mjs` が止める）。
    - **本体のダイアログ**（2026/11/25 にユーザーが決めた）: Claude Code 本体のダイアログ（「Teach auto mode about your environment?」など。許可のプロンプト以外）では `status` が idle のままになる。そこで、tmux の中の idle のセッションだけ、ペインの画面（`capture-pane`）の下 25 行に「Esc to cancel」と `❯` の付いた番号の選択肢があれば、`status` を `waiting` にして確かな **返事待ち** とし、finish より優先する。最後の動きの欄には「ダイアログ: 〈見出し〉」を出す（`session-overview.py` の `dialog`・`apply_dialog`。ssh の接続先でも、接続先の `--json` が同じに判定する）。
    - ssh の接続先の返答は切り詰めて送られるので、JSON の `lastReply.tail`（切り詰めていない最後の数行）の最後の行で判断する。
  - **返事待ちの記録:** 返事待ち・返事待ち? と判定したら、`~/.claude/session-observation/waiting.log` に 1 行書く（時刻・鍵・セッション・種類・判断の材料・最後の会話の時刻・返答の最後の 80 文字。タブ区切り）。同じセッションの同じ返答は 1 回だけ。ユーザーに「返事待ちの記録を見て」「また誤判定が出た」などと言われたら、このファイルを読み、いつ・どのセッションが・どんな終わり方で返事待ちになったかを表にして伝える。誤判定なら、最後の行の書き方か、`session-overview.py` の `WAIT_LINE_RE` などの行の形（判定は session-overview と共通。`observe.py` はそれを呼ぶ）の直し方を提案する。
  - **中断**（2026/12/03 にユーザーが決めた）: 作業の途中で Esc などで中断したまま、次の依頼が来ていないセッションは、状態の欄に明るい紫（`#d787ff` = colour177。黒地とのコントラスト比 8.8:1）の太字で `interrupted` と出し、最後の動きの欄に「中断 時刻」を紫で出す。`status` は idle のままなので、会話記録の中断の印（`[Request interrupted by user…]`）で見る。判定は `session-overview.py` の `judge_interrupted`（`observe.py` はそれを呼ぶ）。中断したものは返事待ち?・finish にしない。tmux / psmux のステータスバーでは、そのウィンドウのタブを紫の背景（`#af5fd7` = colour134）に白い文字にする（2026/12/03 にユーザーが決めた。白い文字とのコントラスト比 3.9:1。`tmux_config/claude_wait_watch.py` が `@claude_intr_ids` に書き、`.tmux.conf` の `@wbg`・`@wfg`・`@nbg` で色を付ける）。
  - **並びは優先度の高い順**（2026/10/22 にユーザーが決めた。中断は 2026/12/03 に足した）: 返事待ち → 返事待ち? → 中断 → busy・shell → そのほかの状態 → idle（最近動いたものから）→ 1 時間以上動きのない idle → finish（閉じてよい）→ session-main。同じ組の中は最近動いたものから並べる。
  - **session-main**（2026/11/20 にユーザーが決めた）: 状態にかかわらず、状態の欄を白の太字で `main` と出し、いちばん下に並べる（薄くしない）。light の表示も同じ。session-main と見なすのは、名前が `session-main` のもの、またはこのマシンで session-main の Hook の印（`~/.claude/state/session-main-rules/<sessionId>.json`）があるもの（`observe.py` の `is_main`）。「最後の動き」の欄は、ほかのセッションと同じに出す。
  - **「最後の動き」の欄**（2026/11/20 にユーザーが決めた。session-overview の表と同じ内容。文は `session-overview.py` の `move_note` が最後の行の「:」以降から取る）: idle は時刻の下に「残り: 〈「⏳ 待機:」の行の文〉」（行がなければ従来どおり返答の抜粋）、finish は「完了 時刻」だけ（返答の抜粋は出さない）、返事待ち・返事待ち? は必要な返事を簡単に（「❓ 返事待ち:」の行の文。`waiting` で行がなければ「何の返事かは画面で確認」）。busy・shell・そのほかは従来どおり返答の抜粋。
  - **finish**（緑の太字。2026/11/19 にユーザーが決めた。色は 2026/11/20 にユーザーが決めて青から緑に変えた）: idle で、最後の会話が 24 時間以内で、最後の返答の最後の行が「✅ 完了: …」の行のもの。判定は `session-overview.py` の `judge_finish`（`observe.py` はそれを呼ぶ）。「⏳ 待機: …」の行や、どの行もない返答は idle のまま（2026/11/20 にユーザーが決めた）。ただし、「✅ 完了」の行の前の 4 行に、まだ追加の作業がある言い方（セッションのキル・リポジトリの同期が残っている、追加の提案、「残りは」「お知らせください」など。`PENDING_RE`）があれば、finish にせず idle にする（2026/11/20 にユーザーが決めた）。最後の動きから 1 時間以上たった finish は、idle と同じに行全体を薄くする（2026/11/20 にユーザーが決めた。1 時間は idle と同じ。並びは finish の組のまま）。`status` は idle のままで、監視画面の状態の欄だけ finish と出す。まだ続きそうなものは idle、返事待ちが要るものは今までどおり waiting / 返事待ち?。
  - **No は、session-overview・session-kill と同じ番号**（2026/10/22 にユーザーが決めた）。並びとは関係なく、セッションごとに決まっていて、終わるまで変わらない（session-overview の「No」を参照）。並びが優先度の順なので、表の No は順番どおりにはならない。
- 色: busy・shell は黄、idle は水色（cyan）、finish は緑の太字（2026/11/20 にユーザーが決めた。前は idle が緑・finish が青）、返事待ちは赤、中断は明るい紫（`#d787ff`。2026/12/03 にユーザーが決めた）、そのほかの状態は灰色（2026/12/03 に、紫を中断に使うので紫から変えた）。1 時間以上動きのない idle と finish のセッションは薄く出す（finish も薄くするのは 2026/11/20 にユーザーが決めた）。tmux の中のセッションは名前を太字にする。
- ssh の接続先は、このマシンの tmux で `@ssh_host` の付いたペイン（ssh-generate / session-ssh で開いたもの）から探し、接続先で `session-overview.py --json` を実行する。接続先の session-overview.py が古い（`--json` がない）と読めないので、接続先の dotfiles を更新してもらう。読めなかった接続先は、表には入れずに表の下に理由を 1 行出す。ただし、接続先に session-overview スキルがない（`session-overview.py` がない）ときは、セッションがないものとして扱い、理由の行も出さない（2026/11/04 にユーザーの指示で変えた）。
  - **ssh の接続先は、Remote Control につながっているセッションだけを出す**（session-overview に合わせる。2026/10/22 にユーザーが決めた）。見分けには `sessions/*.json` の `bridgeSessionId` を使う（JSON の `remoteControl`）。名前を付けずに Remote Control につないだセッションは、ListAgents では自動で付いた別の名前（例 `macbookpro-velvety-owl`）で出るので、session-overview の表と名前が合わないことがある。
  - このマシンのセッションは、Remote Control につながっているかにかかわらず全部出す。
- 材料の読み取りは session-overview の `scripts/session-overview.py` を import して使う。Claude Code の内部形式が変わって項目が取れなくなったら、session-overview.py を直す。

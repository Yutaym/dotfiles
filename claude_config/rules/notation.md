# セッション番号・ウィンドウ番号の書き方

## 共通

- `SNo<数字>` はセッション番号、`WNo<数字>` はウィンドウ番号を指す。書くときは `SNo`・`WNo` と書く。
- ユーザーの文では、大文字・小文字、数字の前の空白と `.`、全角の文字も同じものとして読む（`sno3`・`SNO3`・`SNo 3`・`SNo.3`・`ＳＮｏ３`、`wno2`・`WNO2`・`wno.2`・`ｗｎｏ２` など。WNo の読み方は 2026/11/20 にユーザーが決めた）。
- 返答では名前を添える（「SNo3（dotfiles-overview-waiting）」「WNo2（claude-vim-mode）」）。
- 番号は推測で書かない。書く前に下の方法で今の番号を確かめる。食い違うとき、指定された番号が今の一覧にないとき、少し前の話に出た番号で使い回されているかもしれないときは、作業を始める前にユーザーに確かめる。

## セッション番号（SNo）

- session-overview の表の No（`~/.claude/session-numbers.json` の値）。`ListAgents` には出ない。
- 確かめ方: session-generate で起動した直後は、`launched:` の行の `sno=SNo<番号>` を使う。それ以外（`sno=-` のときも）は `uv run --no-project python ~/.claude/skills/session-overview/scripts/session-overview.py <名前> --prompts 0` の「番号:」の行で取る。
  - 起動の順番やセッションの数から推測しない。session-main 自身も番号を持つ（2026/11/26、新しく起動したセッションを「ほかの 1 つ目」として SNo1 と書き、実際は SNo2 だった。ユーザーに指摘された）。
- SNo は起動したときに空いている一番小さい番号が振られるので、WNo とずれていく。ずれを直したいときは reset-session-number スキルで SNo を WNo にそろえ直す（2026/12/03 にユーザーが決めた。常に WNo から決める仕組みにはしない）。
- 番号はこのマシンでだけ決まっているので、ほかのマシンのセッションに送るメッセージでは、番号ではなくセッション名を書く。

## ウィンドウ番号（WNo）

- このマシンの tmux（Windows では psmux）の、今のセッションのウィンドウ番号（index）。1 から始まり、ウィンドウを閉じると番号が詰まる（`renumber-windows on`）。
- 確かめ方: `command tmux list-windows -F "#{window_index} #{window_id} #{window_name}"` の index を使う。
  - `ListAgents` の `tmux 0:@30.%254` の `@30` はウィンドウ ID で、WNo ではない（2026/11/25、`@30` を WNo30 と書き、実際は WNo7 だった。ユーザーに「実際のWindowナンバーを参照するように」と指摘された）。
- ssh 先の tmux のウィンドウは「Home_Mac_1 の WNo2」のようにマシン名を前に付ける。付いていなければこのマシンの番号として読む。

---
name: reset-session-number
description: セッション番号（SNo）を、今のウィンドウ番号（WNo）にそろえ直す。番号の表 ~/.claude/session-numbers.json を書き換え、tmux（psmux）のウィンドウにいるセッションは SNo = WNo にし、ssh 先のセッションも対応が決まれば ssh ウィンドウの WNo にする。相手のセッションには何も送らない。「SNo を WNo に合わせて」「セッション番号をそろえて」「セッション番号を振り直して」「/reset-session-number」などと言われたときに使う。
effort: low
---

# reset-session-number

SNo（session-overview・session-kill・session-observation・session-generate の番号）は、起動したときに空いている一番小さい番号が振られ、ウィンドウを閉じると詰まる WNo とずれていく。このスキルは、そのずれを一度だけ直す（2026/12/03 にユーザーが決めた。SNo を常に WNo から決める案ではなく、必要なときにそろえ直す案を選んだ）。

## 1. そろえる

まず変わる番号を見る。

```bash
uv run --no-project python "$HOME/.claude/skills/reset-session-number/scripts/reset-session-number.py" --dry-run
```

続けて、書き換える（確認は要らない。番号の表は元の状態に戻す必要のないものなので、バックアップも取らない）。

```bash
uv run --no-project python "$HOME/.claude/skills/reset-session-number/scripts/reset-session-number.py"
```

決まり（スクリプトが行う）:
- 今の tmux セッションのウィンドウにいる Claude のセッション: SNo = WNo。同じウィンドウに Claude が 2 つ以上いるときは、先に起動したものだけを WNo にし、ほかは空いている番号にする。
- ssh 先のセッション: その接続先の ssh ウィンドウ（`@ssh_host` の付いたペイン）が 1 つで、表にあるその接続先の番号も 1 つのときだけ、そのウィンドウの WNo にする。対応が決まらないときはそろえずに理由を出す。
- tmux の外・ほかの tmux セッションのセッション: 今の番号がそろえた番号とぶつからなければそのまま、ぶつかれば空いている一番小さい番号にする。
- 終わったセッションの番号は表から消す。

## 2. 報告する

- スクリプトが出した表（SNo（新）・SNo（前）・セッション・扱い）をそのまま見せる。
- 「そろえない」と出たものがあれば、その理由を短く添える。
- そろえたあとに起動したセッションや、ウィンドウを閉じたあとは、またずれることがある。そのときはもう一度このスキルを使う、と一言添える。
- 番号が変わったので、ほかのセッションへの指示では、古い番号ではなくセッション名を使う。

## 3. 決まり

- 番号の書き方は CLAUDE.md の「セッション番号の書き方」「ウィンドウ番号の書き方」に従う（`SNo3（名前）`・`WNo3（名前）`）。
- 番号はこのマシンだけのもの。ssh 先のマシンでは使わない（ssh 先の番号は ssh を開いた側のマシンで振る）。

---
name: calendar-request
description: Claude に自動で実行させたい作業を、Google カレンダーの「Claude」カレンダーに予定として登録する（Home_Mac_1 が時刻を過ぎたら claude -p で実行する）。「〜時に Claude にやらせて」「自動実行の予定を登録して」などと言われたときに使う。
argument-hint: "[依頼の内容と日時（例: 明日 9 時に 〜を調べてまとめて）]"
---

# calendar-request

「Claude」カレンダー（Claude 専用。calendarId: `d519a0caeb9dc4d069c9f581db2353d70bd2cbe986d41273fe1d41c587379d2c@group.calendar.google.com`）に、自動で実行する依頼を予定として入れる。
実行の仕組みは `~/vaults/98_Scripts/vault-jobs/vault_jobs/calendar_run.py`（説明は同じフォルダの README.md の「Claude カレンダーの自動実行」）。結果を見るのは calendar-results スキル。

ツールが読み込まれていなければ、ToolSearch で 1 回にまとめて読み込む:
`select:mcp__claude_ai_Google_Calendar__create_event,mcp__claude_ai_Google_Calendar__list_events`
コネクタのツールが `authenticate` だけ、または認証のエラーのときは止め、`/mcp` →「claude.ai Google Calendar」で認証してもらう。

## 実行のされ方（依頼を作るときの前提）

- Home_Mac_1 の cron が**毎時 5 分**に確かめ、開始の時刻を過ぎた未実行の予定を、古い順に 1 回 3 件まで実行する。予定の時刻から最大で約 1 時間遅れる。終日の予定は、その日の 0:00 が開始の時刻。
- 実行する Claude は**この会話を知らない**。ユーザーもその場にいないので、確認が必要なことはせずに結果に書いて終える。
- **実行する PC**（2026/11/17 にユーザーが決めた）: 説明欄に `■ 実行する PC: <ssh の Host 名>` を書くと、Mac が ssh でその PC の Claude に頼む。**書かなければ Mac（Home_Mac_1）で実行する**。
  - 指定できる PC は `hosts.toml` の `[calendar-run.pc.<Host 名>]` に登録したものだけ（2026/11/17 の時点では `Home_Desktop_PC_1_win` = yutapc の Windows）。未登録の PC は実行されず ❌ になる。
  - その PC に ssh でつながらないときは、予定が 🔁（待機中）になり、1 時間おきに再試行する。**予定の開始から 24 時間つながらなければ ❌（エラー）にして記録する**。つながったあとの失敗は再試行しない。
  - PC の作業フォルダは、その PC の `~/vaults`。
  - **ファイルを開く予定**（2026/11/18 にユーザーが決めた）: 説明欄に `■ 開くファイル: <絶対パス>`（何行でも）と書くと、Claude を通さず calendar-run が ssh で `Invoke-Item` を直接実行して、その PC の所定のアプリで開く。Claude の許可では Invoke-Item だけを許可できないため（裸の PowerShell を許可しないと通らない）。
    - 開けるのは、`hosts.toml` の `[calendar-run.pc.<Host 名>]` の `open_dirs` の下の、`open_exts` の拡張子のファイルだけ（2026/11/18 の時点では MSI の `C:\Users\yutay\Downloads` の `pdf`）。範囲外・`..` や `*` を含むパスは断られて ❌ になる。
    - `■ 依頼` の節がなければ、開くだけで終わる（Claude は起動しない）。あれば、開いたあとで Claude が依頼の作業をする。
    - ssh から開くので、ログイン中のデスクトップに画面が出ないことがある（その PC で Acrobat などがすでに動いていれば、そこで開く）。結果にもそう書かれる。
  - 実行中に権限で断られた操作があると、結果は ✅ ではなく ⚠️（`🆕⚠️`、要確認）になり、結果の先頭に断られた操作の一覧が出る。
- 作業フォルダは Mac の vault（`/Users/yuta/vaults`、ssh 先ならその PC の `~/vaults`）。使える操作は `~/vaults/98_Scripts/vault-jobs/hosts.toml` の `[calendar-run]` で決まる。2026/11/17 の時点では次のとおり:
  - 読む・検索（Read / Grep / Glob）、Web（WebSearch / WebFetch）、Gmail コネクタの読み取り
  - Google カレンダーの読み取り、Spark MCP の読み取り（メール。アカウントは read-only）
  - 書き込み: `write_dirs`（`30_Projects/claude-calendar/` の下）と、`write_files` に書いたファイルだけ
  - Bash は、読む・調べるだけのコマンド（`ls`・`cat`・`grep`・`find`・`git status` など。`bash_allow`）だけ使える。管理者権限が要るもの・消す／移す／上書きするもの・インストール・ssh・`git push` などは `bash_deny` で禁止（許可に書いていないものは、確認が要るので実行されない）。Windows の PC では PowerShell も読むだけのものに限る。
  - メールの送信・カレンダーへの書き込み・ほかのマシンへの接続はできない。
- 結果は、予定の説明欄（タイトルは `🆕✅` / `🆕❌` になる）と、その日のデイリーノートの「## Claude の自動実行」に自動で書かれる。

## 手順

### 1. 依頼の中身を決める

ユーザーの言葉（と、この会話の流れ）から、次を決める。足りないものだけを聞く（一度にまとめて聞く）。

- **何をするか**: 実行する Claude がそのまま作業できるよう、具体的に書く。
  - 「これ」「さっきの」などは、ファイルのパス・URL・名前に置き換える。経緯が要る作業は、経緯も書く（会話は引き継がれない）。
  - 結果をファイルにも残すなら、その場所を書く（書ける場所は上のとおり）。
- **いつ実行するか**: 日時。言われなければ「今すぐ（次の毎時 5 分の回）」として、今の時刻を開始にする。繰り返し（毎週・毎月など）は RRULE にする。
- **どの PC で実行するか**: 何も言われなければ Mac。ユーザーが PC を指定したとき（「デスクトップの Windows で」など）は、上の登録済みの PC の Host 名にする。登録にない PC を言われたら、登録する（`hosts.toml` に `[calendar-run.pc.<Host 名>]` と、Mac の ssh の鍵・設定を足す）か、Mac で実行する形に直すかをユーザーに聞く。
- **ファイルを開くだけの依頼か**: 「〜を開いて」だけの依頼は、`■ 依頼` を書かず、`■ 実行する PC: <Host 名>` と `■ 開くファイル: <絶対パス>` の 2 行だけにする（Claude を使わないので速く、許可の問題もない）。パスは Windows の絶対パス（`C:\Users\...`）で、ファイル名の全角の空白なども実際のとおりに書く。開く場所・拡張子が登録の範囲かを、`hosts.toml` の `open_dirs`・`open_exts` で確かめ、範囲外なら先にユーザーに伝える。
- **遅れたときどうするか**: 時刻に意味がある作業（「朝のうちに」など）で、遅れたら意味がないときは、説明欄に「遅れたら実行しない」と書く。

### 2. Mac 側の操作で足りるかを確かめる

- 今の許可を `~/vaults/98_Scripts/vault-jobs/hosts.toml` の `[calendar-run]`（`allowed_tools`・`write_dirs`・`write_files`）で確かめる。ファイルがなければ、上の一覧を使う。
- 足りない操作が要るとき（Bash、許可していない場所への書き込み、メールの送信、MSI だけにあるものを使うなど）は、登録する前にユーザーに伝え、次のどれにするか決めてもらう。
  - 依頼を、許可の範囲でできる形に直す（例: 「送る」→「下書きの文を結果に書く」、「〇〇を書き換える」→「書き換える案を結果に書く」）。
  - 許可を足す（`hosts.toml` を直して push する。Mac は 0:00・12:00 の run か git-sync で取り込む）。**許可を足すのはユーザーが決めたときだけ**。
  - 自動実行にしない。

### 3. 予定の形にする

- **タイトル**: 何をするかが分かる短い名前。先頭に `🆕` `✅` `❌` `⏳` を付けない（付いていると実行されない）。
- **時刻**: `startTime` に開始、`endTime` は開始の 30 分後（終日の予定なら `allDay: true`）。`timeZone` は、ユーザーがタイムゾーンを言ったときだけ付ける。
- **説明欄**: 次の形にする（使わない見出しは省く）。PC を指定するときだけ、先頭に 1 行目として `■ 実行する PC: <Host 名>` を書く。

  ```
  ■ 実行する PC: Home_Desktop_PC_1_win   ← 指定するときだけ（なければ Mac）
  ■ 開くファイル: C:\Users\yutay\Downloads\x.pdf   ← ファイルを開くときだけ（PC の指定が要る。何行でも）

  ■ 依頼
  （実行する Claude への依頼文。何を・どこまで・結果をどこに）

  ■ 経緯
  （要るときだけ。この会話で分かっていることのうち、作業に要るもの）

  ■ 結果の扱い
  （ファイルに書くならその場所。書かないなら「結果は予定とデイリーノートに書かれるだけでよい」）

  ■ 遅れたとき
  （時刻に意味があるときだけ。例: 予定より 3 時間以上遅れたら実行しない）

  （YYYY/MM/DD に calendar-request で登録した）
  ```

### 4. 確かめてもらってから登録する

- タイトル・日時（繰り返しなら、その決まり）・実行する PC・説明欄の全文・いつ実行されそうか（例: 「11/13 12:05 の回」。PC を指定したときは、PC が起動していなければ待機になり、24 時間でエラーになることも）を見せ、AskUserQuestion で「登録する / 直す」を聞く。直すと言われたら直して、もう一度見せる。
- 登録は `create_event`（calendarId は上の ID、`useDefaultReminders: false`）。

### 5. 報告する

- 登録した予定（タイトル・日時）と、実行されそうな回を 1〜2 行で伝える。
- 結果は、セッション開始時に未確認の件数として出て、`/calendar-results` で見られることを添える。
- 「今すぐ」の依頼で、次の毎時 5 分を待ちたくないと言われたときだけ、Mac で 1 回実行させる:
  `ssh -o BatchMode=yes Home_Mac_1 'cd ~/vaults/98_Scripts/vault-jobs && PATH=$HOME/.local/bin:/usr/local/bin:$PATH /usr/local/bin/uv run --quiet --script run.py calendar-run'`
  （Home_Mac_1 の上では ssh を付けずに実行する。Mac に届かなければ、次の回を待つと伝える）

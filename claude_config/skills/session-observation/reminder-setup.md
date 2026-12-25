# 予定のリマインダー: 準備と、出ないときの対処

監視画面の ⏰ の行（SKILL.md の「予定のリマインダー」）の準備と対処法。2026/12/25 にユーザーが、スキルに書くと決めた。

トークンのない PC でも、`~/.ssh/config` に Home_Mac_1 があれば ssh で読むので、準備をしなくても動く。準備をすると、その PC が Google から直接読む（Home_Mac_1 が止まっていても読める）。

## Google から直接読む準備（PC ごとに 1 回）

1. vault を同期し、uv があることを確かめる。
2. 認証ファイルを Home_Mac_1 からコピーする（中身は表示しない。git に入れない）。
   ```bash
   mkdir -p ~/.config/sync-gdrive
   scp Home_Mac_1:.config/sync-gdrive/client_secret.json ~/.config/sync-gdrive/
   ```
3. ログインの処理を動かし、ユーザーがブラウザで許可する（Claude は裏で動かして待つ）。アカウントは、デイリーノートの予定と同じ個人の Gmail。
   ```bash
   uv run --script ~/vaults/98_Scripts/vault-jobs/run.py calendar-auth --port 8791
   ```
   - 既定のポート 8766 は、Thunderbird が使っていることがある（2026/12/25 に MSI で起きた）。
   - ブラウザのない PC では `--no-browser` を付け、手元の PC から `ssh -L 8791:localhost:8791 <その PC>` でつないだうえで、表示された URL を手元のブラウザで開く。
4. `~/.config/vault-jobs/gcal-token.json` ができれば終わり。監視画面は開き直さなくてよい（次の読み直しから直接読む）。

## 出ないとき

先に、出なくて正しい場合を除く: 開始の 30 分前より前、開始から 5 分たったあと、終日の予定、出欠を「いいえ」にした予定、`hosts.toml` の `exclude` のカレンダー。直前に作った予定は、最大で 5 分ほど遅れて出る。

監視画面はエラーの理由を出さないので、手で実行して確かめる。予定の中身が出るので、Claude は件数だけを見る。

```bash
uv run --script ~/vaults/98_Scripts/vault-jobs/run.py calendar-upcoming | uv run --no-project python -c "import json,sys;print(len(json.load(sys.stdin)))"
```

| 症状・エラー | 原因 | 対処 |
|---|---|---|
| 予定が近いのに何も出ず、「予定を読めない」も出ない | トークンがなく、`~/.ssh/config` に Home_Mac_1 もない（または `-NoRemote`） | 上の準備をするか、ssh の設定を足す |
| `calendar-upcoming: RuntimeError` | トークンがない | 上の準備をする（ssh で読めていれば不要） |
| `calendar-upcoming: RefreshError` | トークンの期限切れか、許可の取り消し（未確認。Google の認証ライブラリの一般的な動き） | `calendar-auth` でログインし直す |
| `invalid choice: 'calendar-upcoming'` | その PC（ssh で読むなら Home_Mac_1）の vault が古い | vault を同期する |
| トークンのない PC で「⏰ 予定を読めない」 | Home_Mac_1 につながらない。初めての接続で、ホスト鍵が未登録のこともある | 手で `ssh Home_Mac_1` を実行して確かめる |
| ログインで `OSError`（Windows は `WinError 10048`） | ポートが使用中 | `--port` を別の番号にする |
| ログインで「OAuth クライアントのファイルがありません」 | `client_secret.json` がない | 上の 2 を行う |

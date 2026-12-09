---
name: playwright-browse
description: Playwright CLI（@playwright/cli）で、Claude in Chrome が「safety restrictions」で開けないサイト（amazon.co.jp など）のページを読む。このPCの専用プロファイルの Chrome を開く方法（A）と、自宅 Windows（Home_Desktop_PC_1_win）の Chrome に ssh のポート転送と CDP で接続する方法（B）がある。ログインはユーザーが窓で手動で行う。「Playwright で Amazon の注文履歴を取って」「Claude in Chrome で開けないサイトを読んで」「自宅の Chrome に接続して読んで」「playwright-cli で〜」などと言われたときに使う。
effort: medium
argument-hint: "[URL や取りたい情報] [local|home]"
---

# playwright-browse

Claude in Chrome が開けないサイトを、Playwright CLI で読む手順。2026/12/09 に amazon.co.jp の注文履歴（この PC・自宅 Windows の両方）と play.dlsite.com の読み取りで確かめた。経緯は 90_Wiki の `claude-apps/claude-in-chrome-amazon-site-blocked.md`。

## 決まり

- パスワード・認証コード・カード番号は、Claude が入力しない。ログインは、ユーザーが Chrome の窓で手動で行う（頼んで待つ）。
- 専用プロファイルにはログイン情報が残る。ログイン状態のファイル（`state-save` の出力など）は、作る前にユーザーに確かめる。
- 読み取った個人情報（注文履歴など）は、`WIKI_DIR/private` に保存する。
- 先に Claude in Chrome で開けるかを試すのが基本。開けないとき、またはユーザーが指定したときに、このスキルを使う。
- 大量に取得するときは、ページ間に間隔を置く（ボット検出は未確認）。購入・送信など外に出る操作はしない（読み取りだけ）。

## 0. 導入（なければ）

```bash
npm i -g @playwright/cli@latest      # Node 20 以上。0.1.25 で確認
playwright-cli --version
```

## A. このPCの Chrome で読む

```bash
cd ~/AppData/Local/Temp   # 作業フォルダ（.playwright-cli が作られる）
playwright-cli -s=amz open https://www.amazon.co.jp/ --headed --persistent --profile="C:/Users/yutay/pw-amazon-profile" --browser=chrome
```

- 窓が開いたら、ユーザーに手動ログインを頼み、「ログインした」と言われるまで待つ。
- 読む: `goto <URL>`、`eval "<JS 式>"`（結果は 2 行目以降に出る）、`snapshot`、`find "<文字>"`。
- 終わったら `playwright-cli -s=amz close`。

## B. 自宅 Windows（Home_Desktop_PC_1_win）の Chrome に接続して読む

リモートのシェルは PowerShell。`&&` や `\"` は使えず、複雑な処理は .ps1 を `scp` して `ssh <Host> 'powershell -NoProfile -File x.ps1'` で実行する。

1. 起動: ssh 経由で直接起動した Chrome は画面に出ない。ログイン中のユーザー（hitoh）の Interactive なタスクを作って起動する（`$prof` は `$env:USERPROFILE\pw-amazon-profile`）。

   ```powershell
   $prof = Join-Path $env:USERPROFILE 'pw-amazon-profile'
   $a = New-ScheduledTaskAction -Execute 'C:\Program Files\Google\Chrome\Application\chrome.exe' -Argument "--remote-debugging-port=9222 --user-data-dir=$prof https://www.amazon.co.jp/"
   $p = New-ScheduledTaskPrincipal -UserId "$env:USERNAME" -LogonType Interactive
   Register-ScheduledTask -TaskName pwcdp -Action $a -Principal $p -Force | Out-Null
   Start-ScheduledTask -TaskName pwcdp
   ```

   9222 が 127.0.0.1 で待ち受けているかを `Get-NetTCPConnection -LocalPort 9222 -State Listen` で確かめる。ポートは外に公開しない。
   Chrome 136 以降は既定のプロファイルでリモートデバッグが効かないため、必ず専用の `--user-data-dir` を付ける。
2. ポート転送と接続（この PC で）:

   ```bash
   ssh -f -N -o ExitOnForwardFailure=yes -L 19222:127.0.0.1:9222 Home_Desktop_PC_1_win
   playwright-cli -s=home attach --cdp=http://127.0.0.1:19222
   ```
3. ユーザーに、自宅 Windows の窓で手動ログインを頼む。済んだら `playwright-cli -s=home goto <URL>` と `eval` で読む。
4. 片付け（頼まれたとき、または作業の最後にユーザーに確かめてから）: `playwright-cli -s=home detach`、転送の ssh を止める、自宅 Windows の Chrome を閉じ、`Unregister-ScheduledTask -TaskName pwcdp -Confirm:$false`、必要なら専用プロファイルとスクリプトを削除。

## 読み方の例（Amazon 注文履歴）

- 一覧: `https://www.amazon.co.jp/your-orders/orders?timeFilter=year-2026`。1 ページ 10 件で、`&startIndex=10` で次の 10 件。
- 件数: `document.body.innerText.match(/(\d+)件の注文/)`。
- 注文カード: `document.querySelectorAll('.order-card')`。日付は `注文日` または `サブスクリプション課金日` の後、合計は `合計`、品名は `.yohtmlc-product-title` と `.yohtmlc-item a`（画像だけで品名が取れない注文がある）。
- ログインしていないと `…/ap/signin…` に移る。

## うまくいかないとき

- `Browser '<名前>' is not open`: 窓が閉じている。`open` か `attach` をやり直す。
- 接続できない: 転送の ssh が切れていないか、自宅 Windows の Chrome が 9222 付きで起動しているかを確かめる。
- 出力が長いときは、`eval` で必要な項目だけを JS で絞って返す。

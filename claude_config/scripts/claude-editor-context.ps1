# Ctrl+G（外部エディタ）で開くファイルの「Claude's last response」を、切り詰めのない全文に差し替える。
# Claude Code は前の返答を最後の 50 行だけ入れ、先頭に「… (earlier output truncated)」と書く（本体の固定値で、設定では変えられない）。
# そこで、エディタを開く前に、会話記録（~/.claude/projects/*/<sessionId>.jsonl）から同じ返答を読み直して全文を入れる。
# 保存時、Claude Code は「Write your reply below this line」の行より上をすべて消すので、入れた全文も送られない。
# 返答が見つからない・末尾が合わないなど、少しでも怪しいときは何もしない（元の 50 行のまま）。
function Expand-ClaudeEditorContext([string]$Path) {
    # 戻り値: 増えた行数（減ったときは負。差し替えなかったときは 0）。エディタのカーソル位置（+行番号）をずらすのに使う。
    try {
        if (-not $Path -or -not (Test-Path -LiteralPath $Path)) { return 0 }
        $text = [IO.File]::ReadAllText($Path)
        $head = "# $([char]0x2500)$([char]0x2500)$([char]0x2500) Claude's last response"
        $mark = "# $([char]0x2500)$([char]0x2500)$([char]0x2500) Write your reply below this line"
        $trunc = "# $([char]0x2026) (earlier output truncated)"
        if (-not $text.StartsWith($head)) { return 0 }
        $mi = $text.IndexOf($mark)
        if ($mi -lt 0) { return 0 }
        $block = $text.Substring(0, $mi) -split "\r?\n"
        if ($block.Count -lt 2 -or $block[1] -ne $trunc) { return 0 }   # 切り詰められていなければそのまま

        # このエディタを開いた Claude Code のセッション ID を探す（親のプロセスをたどり、~/.claude/sessions/<pid>.json を読む）
        $sdir = Join-Path $HOME '.claude\sessions'
        $sid = $null
        $p = Get-Process -Id $PID
        for ($i = 0; $i -lt 8 -and $p; $i++) {
            $f = Join-Path $sdir "$($p.Id).json"
            if (Test-Path -LiteralPath $f) { $sid = (Get-Content -LiteralPath $f -Raw | ConvertFrom-Json).sessionId; break }
            $p = $p.Parent
        }
        if (-not $sid) { return 0 }
        $log = Get-ChildItem -Path (Join-Path $HOME ".claude\projects\*\$sid.jsonl") -File -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $log) { return 0 }

        # 最後のユーザーの発言より後の、Claude の文章（text）を集める（tool_result・isMeta・サブエージェントの記録は飛ばす）
        $lines = [IO.File]::ReadAllLines($log.FullName)
        $parts = New-Object System.Collections.Generic.List[string]
        for ($i = $lines.Count - 1; $i -ge 0; $i--) {
            $e = $null
            try { $e = $lines[$i] | ConvertFrom-Json -ErrorAction Stop } catch { continue }
            if ($e.isSidechain) { continue }
            if ($e.type -eq 'assistant') {
                $c = $e.message.content
                $t = if ($c -is [string]) { $c } else { ($c | Where-Object { $_.type -eq 'text' } | ForEach-Object { $_.text }) -join "`n" }
                if ($t -and $t.Trim()) { $parts.Insert(0, $t.Trim()) }
            }
            elseif ($e.type -eq 'user') {
                if ($e.isMeta) { continue }
                $c = $e.message.content
                if ($c -isnot [string] -and @($c | Where-Object { $_.type -eq 'tool_result' }).Count -gt 0) { continue }
                break
            }
        }
        if ($parts.Count -eq 0) { return 0 }
        $full = ($parts -join "`n`n") -split "\r?\n"

        # 確かめ: Claude Code が入れた 50 行の最後の数行が、読み直した全文の最後と同じなら差し替える
        $kept = @($block[2..($block.Count - 1)] | ForEach-Object { if ($_ -eq '#') { '' } else { $_ -replace '^# ', '' } } | Where-Object { $_.Trim() })
        $tail = @($full | Where-Object { $_.Trim() })
        $n = [Math]::Min(3, $kept.Count)
        if ($n -eq 0 -or $tail.Count -lt $n) { return 0 }
        for ($k = 1; $k -le $n; $k++) { if ($kept[-$k].TrimEnd() -ne $tail[-$k].TrimEnd()) { return 0 } }

        $nl = if ($text.Contains("`r`n")) { "`r`n" } else { "`n" }
        $body = ($full | ForEach-Object { if ($_) { "# $_" } else { '#' } }) -join $nl
        $new = $block[0] + $nl + $body + $nl + $text.Substring($mi)
        [IO.File]::WriteAllText($Path, $new, (New-Object System.Text.UTF8Encoding($false)))
        return $full.Count - ($block.Count - 2)   # 切り詰めの印の行も消えるので、その分も引く
    }
    catch { return 0 }
}

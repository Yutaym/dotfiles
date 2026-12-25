"""同じマシンの Claude Code のセッションを一覧にし、要約の材料を会話記録から抜き出す。

使い方:
    uv run --no-project python session-overview.py [セッション名 ...] [--prompts N] [--chars N] [--json]

セッション名を指定しなければ、~/.claude/sessions/*.json にあるセッションをすべて出す。
各セッションについて、状態・フォルダ・場所 (tmux / terminal / other)・起動時刻・最後に動いた時刻・自動で付いたタイトル・
依頼 (ユーザーが入力したもの / 別のセッションから届いたもの) の最初と最後の N 件・最後の返答を表示する。
要約そのものは、この出力を読んだ Claude が書く。
--json を付けると、同じ材料を JSON で出す (session-observation スキルが、ssh の接続先でも読むのに使う)。
JSON には、プロセスが生きているかどうか (alive) も入る。
--waiting (-w) を付けると、生きているセッションのうち、返信が必要なもの (返事待ち・返事待ち?・本体のダイアログ) と、
判定できなかったもの (不明) だけを出す。

注意: sessions/*.json と会話の記録の形式は Claude Code の内部形式で、公式には
「バージョンによって変わる」とされている。項目が取れなくなったら、このスクリプトを直す。
"""

import argparse
import datetime
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time

CONFIG_DIR = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
SELF_ID = os.environ.get("CLAUDE_CODE_SESSION_ID", "")


def local_time(value):
    """ミリ秒のエポック時刻か ISO 形式の文字列を、ローカル時刻の文字列にする。"""
    if not value:
        return "-"
    if isinstance(value, (int, float)):
        dt = datetime.datetime.fromtimestamp(value / 1000, tz=datetime.timezone.utc)
    else:
        dt = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt.astimezone().strftime("%m/%d %H:%M")


def shorten(text, limit):
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + " …"


PEER_RE = re.compile(r'<cross-session-message[^>]*from-name="([^"]*)"[^>]*>(.*?)</cross-session-message>', re.S)
COMMAND_NAME_RE = re.compile(r"<command-name>(.*?)</command-name>", re.S)
COMMAND_ARGS_RE = re.compile(r"<command-args>(.*?)</command-args>", re.S)


def user_text(content):
    """依頼の本文を取り出す。VS Code などではテキストのリストで記録され、
    開いているファイルの情報 (<ide_opened_file> など) も混ざるので、< で始まるものは除く。"""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    texts = [c.get("text", "") for c in content if c.get("type") == "text"]
    return "\n".join(t for t in texts if not t.lstrip().startswith("<")).strip()


# 作業の途中で中断した (Esc などで止めた) ときに、Claude Code が会話記録にユーザーの文として入れる印。
# 許可の画面で止めたときは「… for tool use」が付く (2026/12/03 にこのマシンの会話記録で確かめた。interruptedMessageId の項目も付く)
INTERRUPT_RE = re.compile(r"^\[Request interrupted by user[^\]]*\]$")


def is_interrupt(entry):
    """会話記録の user の行が、中断の印か。"""
    if entry.get("type") != "user":
        return False
    return bool(INTERRUPT_RE.match(user_text(entry.get("message", {}).get("content")).strip()))


def prompt(entry):
    """依頼なら (human / peer, 読みやすくした本文) を返す。ツールの結果や自動で付く文は None。"""
    content = entry.get("message", {}).get("content")
    origin = (entry.get("origin") or {}).get("kind")
    if is_interrupt(entry):
        return None  # 中断の印は依頼ではない (read_transcript が中断として数える)
    if origin == "peer":
        m = PEER_RE.search(content if isinstance(content, str) else "")
        return ("peer", f"{m.group(1)} から: {m.group(2).strip()}") if m else ("peer", user_text(content))
    if entry.get("isMeta"):
        return None
    # 古い形式の記録には origin がない。そのときもユーザーの入力として扱う
    if origin != "human" and "origin" in entry:
        return None
    raw = content if isinstance(content, str) else ""
    name = COMMAND_NAME_RE.search(raw)
    if name and raw.lstrip().startswith("<command-"):
        args = COMMAND_ARGS_RE.search(raw)
        return ("human", f"{name.group(1).strip()} {args.group(1).strip() if args else ''}".strip())
    text = user_text(content)
    # <local-command-caveat> などの自動で付く文や、テキストのない入力は除く
    if not text or text.lstrip().startswith("<local-command") or (isinstance(content, str) and text.lstrip().startswith("<")
                                                                 and not text.lstrip().startswith("<pasted_content")):
        return None
    return ("human", text)


def load_sessions(names):
    sessions = []
    for path in glob.glob(os.path.join(CONFIG_DIR, "sessions", "*.json")):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if names and data.get("name") not in names:
            continue
        sessions.append(data)
    return sorted(sessions, key=lambda s: s.get("startedAt", 0))


def read_purpose(sid):
    """セッションの目的 (hooks/session-purpose.mjs が最初の依頼のときに保存したもの) を返す。なければ None。
    {purpose, source ("prompt" / "haiku"), from, createdAt}。session-observation の「何をしているか」に出す (2026/11/24 にユーザーが決めた)。"""
    if not sid:
        return None
    path = os.path.join(CONFIG_DIR, "session-observation", "purpose", re.sub(r"[^A-Za-z0-9_-]", "", sid) + ".json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return {k: data.get(k) for k in ("purpose", "source", "from", "createdAt")} if data.get("purpose") else None


def first_prompt(prompts):
    """目的の代わりに使う最初の依頼 ((時刻, origin, 本文))。引数のないコマンド (/clear など) と、圧縮後の引き継ぎの文は飛ばす。"""
    for p in prompts:
        text = (p[2] or "").strip()
        if text and not re.fullmatch(r"/\S+", text) and not text.startswith("This session is being continued"):
            return p
    return None


def read_transcript(path, state=None):
    """依頼・最後の返答・タイトル・最後の時刻を取り出す。
    state に辞書を渡すと、state["interrupted"] に、作業の途中で中断したまま (中断の印のあとに依頼も返答もない) なら
    その時刻、そうでなければ None を入れる (2026/12/03 にユーザーが決めた「中断」の状態。返り値の形は変えない)。"""
    prompts, last_reply, title, last_time = [], None, None, None
    interrupted = None
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            kind = entry.get("type")
            if kind == "ai-title":
                title = entry.get("aiTitle") or title
            elif kind == "custom-title":
                title = entry.get("customTitle") or title
            if kind not in ("user", "assistant"):
                continue
            last_time = entry.get("timestamp") or last_time
            content = entry.get("message", {}).get("content")
            if kind == "user":
                if is_interrupt(entry):
                    interrupted = entry.get("timestamp") or last_time
                    continue
                p = prompt(entry)
                if p:
                    prompts.append((entry.get("timestamp"),) + p)
                    interrupted = None
            elif isinstance(content, list):
                text = "\n".join(c.get("text", "") for c in content if c.get("type") == "text").strip()
                if text:
                    last_reply = (entry.get("timestamp"), text)
                    interrupted = None
    if state is not None:
        state["interrupted"] = interrupted
    return prompts, last_reply, title, last_time


SHELLS = {"pwsh", "powershell", "cmd", "bash", "zsh", "sh", "fish", "dash", "nu"}
TERMINALS = {
    "windowsterminal", "openconsole", "wezterm-gui", "wezterm", "kitty", "alacritty", "ghostty",
    "iterm2", "terminal", "gnome-terminal-server", "konsole", "xterm", "tilix", "foot",
}


def base(name):
    """プロセス名を小文字にし、パスと .exe と、ログインシェルの先頭の - (例: -zsh) を除く。"""
    name = (name or "").lower().replace("\\", "/").rsplit("/", 1)[-1].lstrip("-")
    return name[:-4] if name.endswith(".exe") else name


def process_table():
    """{PID: (名前, 親の PID, 開始時刻)} を 1 回のコマンドで取る。取れなければ空。
    開始時刻はエポック秒 (取れなければ None)。Windows は CreationDate、macOS / Linux は ps の lstart を UTC で読む。"""
    env = None
    try:
        if sys.platform == "win32":
            cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                   "Get-CimInstance Win32_Process | ForEach-Object { \"$($_.ProcessId)`t$($_.ParentProcessId)`t$($_.Name)`t$(if ($_.CreationDate) { $_.CreationDate.ToFileTimeUtc() })\" }"]
        else:
            # lstart は「Thu Oct 15 01:53:08 2026」の 5 語。sessions/*.json の procStart (macOS) と同じく UTC・英語で出させる
            cmd = ["ps", "-A", "-o", "pid=,ppid=,lstart=,comm="]
            env = dict(os.environ, TZ="UTC", LC_ALL="C")
        out = subprocess.run(cmd, capture_output=True, text=True, errors="replace", env=env).stdout
    except OSError:
        return {}
    table = {}
    for line in out.splitlines():
        if "	" in line:
            parts = line.split("	")
            if len(parts) < 3:
                continue
            pid, ppid, name = parts[0].strip(), parts[1].strip(), parts[2].strip()
            start = parse_start(parts[3].strip() if len(parts) > 3 else "")
        else:
            parts = line.split(None, 7)
            if len(parts) < 8:
                continue
            pid, ppid, name = parts[0], parts[1], parts[7].strip()
            start = parse_start(" ".join(parts[2:7]))
        if pid.isdigit() and ppid.isdigit():
            table[int(pid)] = (base(name), int(ppid), start)
    return table


FILETIME_EPOCH = 11644473600  # 1601/01/01 から 1970/01/01 までの秒数


def parse_start(value):
    """プロセスの開始時刻をエポック秒にする。Windows の FILETIME (100 ナノ秒単位の整数) と、
    macOS の procStart・ps の lstart の形式 (UTC の「Thu Oct 15 01:53:08 2026」) を読む。読めなければ None。"""
    value = " ".join(str(value or "").split())
    if value.isdigit() and len(value) >= 17:
        return int(value) / 10_000_000 - FILETIME_EPOCH
    try:
        dt = datetime.datetime.strptime(value, "%a %b %d %H:%M:%S %Y")
    except ValueError:
        return None
    return dt.replace(tzinfo=datetime.timezone.utc).timestamp()


def linux_ticks(pid):
    """Linux の /proc/<pid>/stat の starttime (起動からのクロック数)。読めなければ None。"""
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as f:
            return int(f.read().rsplit(")", 1)[1].split()[19])
    except (OSError, ValueError, IndexError):
        return None


VERSION_RE = re.compile(r"^\d+\.\d+\.\d+")


def is_alive(s, procs):
    """sessions/*.json のセッションのプロセスが今も動いているか。sessions/ には終了したセッションのファイルも残る。
    PID の使い回しで取り違えないように、プロセスの開始時刻が procStart と 2 秒以内で一致するかを見る
    (Windows は FILETIME、macOS は UTC の ctime 形式。2026/10/22 に確かめた)。
    procStart の形式が分からないときは、プロセス名が claude らしいか (claude / node / バージョン番号の名前) で判断する。"""
    pid = int(s.get("pid") or 0)
    me = procs.get(pid)
    if not me:
        return False
    proc_start = str(s.get("procStart") or "").strip()
    expected = parse_start(proc_start)
    if expected is not None and me[2] is not None:
        return abs(me[2] - expected) <= 2
    # Linux で procStart が /proc/<pid>/stat の starttime の形式なら、それと比べる (形式は未確認)
    if proc_start.isdigit():
        ticks = linux_ticks(pid)
        if ticks is not None:
            return ticks == int(proc_start)
    name = me[0]
    return "claude" in name or name == "node" or bool(VERSION_RE.match(name))


PANE_IDS = {}  # {ペインの最初のプロセスの PID: ペインの ID (%12 など)}。tmux_panes が入れる。dialog が使う


def tmux_panes():
    """{ペインの最初のプロセスの PID: 'セッション:ウィンドウ番号 ウィンドウ名'}。"""
    if not shutil.which("tmux"):
        return {}
    r = subprocess.run(["tmux", "list-panes", "-a", "-F", "#{pane_pid}	#{pane_id}	#{session_name}:#{window_index} #{window_name}"],
                       capture_output=True, text=True, errors="replace")
    panes = {}
    for line in r.stdout.splitlines():
        pid, _, rest = line.partition("	")
        pane_id, _, where = rest.partition("	")
        if pid.strip().isdigit():
            panes[int(pid)] = where
            PANE_IDS[int(pid)] = pane_id.strip()
    return panes


DIALOG_OPTION_RE = re.compile(r"^\s*(?:❯\s*)?\d+\.\s+\S")
DIALOG_CURSOR_RE = re.compile(r"^\s*❯\s*\d+\.\s+\S")


def dialog(pid, procs, status):
    """Claude Code 本体のダイアログ (「Teach auto mode about your environment?」など。許可のプロンプト以外) が出ていれば、
    その見出しを返す。なければ None。本体のダイアログでは status が idle のままなので、tmux の中の idle のセッションだけ、
    ペインの画面の下 25 行に「Esc to cancel」と番号付きの選択肢 (❯ 1. …) があるかで見る (2026/11/25 にユーザーが決めた)。"""
    if status != "idle":
        return None
    me = procs.get(pid)
    pane = PANE_IDS.get(me[1]) if me else None
    if not pane:
        return None
    try:
        r = subprocess.run(["tmux", "capture-pane", "-p", "-t", pane], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    lines = [ln.rstrip() for ln in r.stdout.splitlines()]
    while lines and not lines[-1].strip():
        lines.pop()
    lines = lines[-25:]
    end = max((i for i, ln in enumerate(lines) if "Esc to cancel" in ln), default=None)
    # 選ばれている選択肢 (❯ の付いた番号の行)。返答の中の番号付きの行と取り違えないよう、❯ の付いた行から探す
    cursor = max((i for i, ln in enumerate(lines[:end or 0]) if DIALOG_CURSOR_RE.match(ln)), default=None)
    if end is None or cursor is None:
        return None
    first_opt = cursor
    while first_opt > 0 and DIALOG_OPTION_RE.match(lines[first_opt - 1]):
        first_opt -= 1
    # 見出し: 選択肢より上で、いちばん近い区切りの線 (───) のすぐ下の、空でない行
    sep = max((i for i, ln in enumerate(lines[:first_opt]) if ln.strip().startswith("─")), default=-1)
    title = next((ln.strip() for ln in lines[sep + 1:first_opt] if ln.strip()), "")
    return title or "ダイアログ"


def apply_dialog(item, pid, procs):
    """本体のダイアログが出ていれば、item の status を waiting にし、見出しを item["dialog"] に入れる (元の status は rawStatus)。"""
    title = dialog(pid, procs, item.get("status"))
    if title:
        item.update({"rawStatus": item.get("status"), "status": "waiting", "dialog": title})
    return item


def bg_location(pid, procs, panes):
    """バックグラウンド (kind が bg) のセッションなら場所を返す。そうでなければ None。
    会話中に ← で agent view を開くと、会話は daemon の下の bg のセッションに移り、元の claude の記録に
    parkedJobId (移した先の jobId) が残る。元が tmux で動いていれば「tmux (0:2/Bg 名前)」、分からなければ「Bg」
    (ウィンドウ番号は推測しない)。"""
    sessions = load_sessions(set())
    me = next((s for s in sessions if s.get("pid") == pid), None)
    if not me or me.get("kind") != "bg":
        return None
    job = me.get("jobId")
    for s in sorted(sessions, key=lambda s: s.get("updatedAt") or 0, reverse=True):
        if job and s.get("parkedJobId") == job and s.get("kind") != "bg" and is_alive(s, procs):
            origin = location(int(s.get("pid") or 0), procs, panes)
            if origin.startswith("tmux ("):
                where, sep, window = origin[6:-1].partition(" ")
                return f"tmux ({where}/Bg{sep}{window})"
    return "Bg"


def location(pid, procs, panes):
    """claude の親プロセスから、どこで動いているか (tmux / terminal / other) を返す。バックグラウンドは bg_location。"""
    me = procs.get(pid)
    if not me:
        return "不明 (プロセスが見つからない)"
    bg = bg_location(pid, procs, panes)
    if bg:
        return bg
    parent = procs.get(me[1])
    if parent and parent[0] in SHELLS:
        if me[1] in panes:
            return f"tmux ({panes[me[1]]})"
        grand = procs.get(parent[1])
        if grand and grand[0] in TERMINALS:
            return f"terminal ({grand[0]})"
    host = parent[0] if parent else "?"
    return f"other ({host})"


NUMBERS = os.path.join(CONFIG_DIR, "session-numbers.json")
NUMBER_TTL = 7 * 86400  # この期間見かけなかった番号は捨てる (ssh の接続先を開かなくなったときなど)


def session_numbers(keys, scope=None):
    """セッションの番号 (No) を {鍵: 番号} で返す。session-overview・session-kill・session-observation で同じ番号を使う。

    番号は ~/.claude/session-numbers.json に記録し、セッションが終わるまで変えない。新しいセッションには、
    空いている一番小さい番号を振る。鍵は、このマシンのセッションは sessionId、ssh の接続先は「接続先|sessionId」。
    scope に "" (このマシン) か "接続先|" を渡すと、keys がその範囲で生きているセッションのすべてだとみなし、
    範囲の中で keys にない番号を捨てる。一部の名前だけを調べたときは scope を渡さない。"""
    try:
        with open(NUMBERS, encoding="utf-8") as f:
            entries = json.load(f)
    except (OSError, ValueError):
        entries = {}
    before = json.dumps(entries, sort_keys=True)
    now = int(datetime.datetime.now().timestamp())
    for key in list(entries):
        local = "|" not in key
        in_scope = scope is not None and (local if scope == "" else key.startswith(scope))
        if (in_scope and key not in keys) or now - entries[key].get("seen", 0) > NUMBER_TTL:
            del entries[key]
    used = {e["no"] for e in entries.values()}
    for key in keys:
        if key not in entries:
            no = 1
            while no in used:
                no += 1
            used.add(no)
            entries[key] = {"no": no, "seen": now}
        elif now - entries[key].get("seen", 0) > 3600:
            entries[key]["seen"] = now
    if json.dumps(entries, sort_keys=True) != before:
        # ほかのスクリプトと同時に書いても壊れないように、別のファイルに書いてから置き換える
        tmp = f"{NUMBERS}.{os.getpid()}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(entries, f)
            os.replace(tmp, NUMBERS)
        except OSError:
            pass
    return {key: entries[key]["no"] for key in keys}


def local_numbers(procs):
    """このマシンの生きているセッションすべてに番号を振り、{sessionId: 番号} を返す。"""
    alive = [s for s in load_sessions(set()) if is_alive(s, procs) and s.get("sessionId")]
    return session_numbers([s["sessionId"] for s in alive], scope="")


def wait_number(name, since, wait):
    """起動したばかりのセッションが登録されるのを最大 wait 秒待ち、番号を返す。取れなければ None。
    since (エポック秒) より前に起動したセッションは、同じ名前の別のものとして数えない。"""
    deadline = time.monotonic() + wait
    while True:
        found = [s for s in load_sessions({name})
                 if s.get("sessionId") and s.get("startedAt", 0) / 1000 >= since - 1]
        if found:
            number = local_numbers(process_table()).get(found[-1]["sessionId"])
            if number:
                return number
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.5)


CALENDAR_REL = ".local/state/vault-jobs/calendar-unread.txt"


def calendar_unread(use_ssh=True):
    """Claude カレンダーの自動実行の、まだ確認していない結果の件数を返す (読めなければ None)。
    hooks/calendar-unread.mjs (SessionStart) と同じ読み方: Home_Mac_1 では手元のファイル、
    ほかのマシンでは ssh で Home_Mac_1 のファイルを読む。ファイルの 1 行目が件数。"""
    local = os.path.join(os.path.expanduser("~"), CALENDAR_REL)
    text = None
    if os.path.exists(local):
        try:
            with open(local, encoding="utf-8") as f:
                text = f.read()
        except OSError:
            return None
    elif use_ssh:
        try:
            r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=2", "Home_Mac_1", f"cat ~/{CALENDAR_REL} 2>/dev/null"],
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5)
        except (OSError, subprocess.SubprocessError):
            return None
        text = r.stdout if r.returncode == 0 else None
    first = (text or "").strip().splitlines()[:1]
    return int(first[0].strip()) if first and first[0].strip().isdigit() else None


def calendar_note(n):
    """未確認が 1 件以上あるときだけ出す案内。"""
    return f"Claude カレンダーの自動実行: 未確認 {n} 件（/calendar-results）" if n else ""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("names", nargs="*", help="出すセッションの名前 (ListAgents の名前)。省略時はすべて")
    parser.add_argument("--prompts", type=int, default=2, help="最初と最後から出す依頼の件数")
    parser.add_argument("--chars", type=int, default=300, help="依頼・返答を切り詰める文字数")
    parser.add_argument("--json", action="store_true", help="材料を JSON で出す")
    parser.add_argument("-w", "--waiting", action="store_true",
                        help="返信が必要なセッション (と、判定できなかったもの) だけを出す。生きているものだけを見る")
    parser.add_argument("--no-number", action="store_true",
                        help="番号を振らない (ssh の接続先で動かすとき。番号は ssh を開いた側のマシンで振る)")
    parser.add_argument("--wait-number", type=float, metavar="秒",
                        help="名前を 1 つ指定し、そのセッションが登録されるのを待って番号だけを出す (取れなければ -)。session-generate の起動スクリプト用")
    parser.add_argument("--since", type=float, default=0, help="--wait-number で、このエポック秒より後に起動したセッションだけを見る")
    args = parser.parse_args()

    if args.wait_number is not None:
        if len(args.names) != 1:
            parser.error("--wait-number にはセッション名を 1 つだけ指定する")
        print(wait_number(args.names[0], args.since, args.wait_number) or "-")
        return

    if args.waiting and args.json:
        parser.error("--waiting と --json は一緒に使えない (--json の wait の値で選ぶ)")

    sessions = load_sessions(set(args.names))
    procs, panes = process_table(), tmux_panes()
    numbers = {} if args.no_number else local_numbers(procs)
    if args.json:
        print_json(sessions, procs, panes, args.prompts, args.chars, numbers)
        return
    if args.waiting:
        items = json_items(sessions, procs, panes, args.prompts, args.chars, numbers)
        for name in args.names:
            if not any(i["name"] == name and i["alive"] for i in items):
                print(f"## {name}\n(このマシンの生きているセッションに見つからない)\n")
        print_waiting([i for i in items if i["alive"]], "このマシン")
        return
    found = {s.get("name") for s in sessions}
    for name in args.names:
        if name not in found:
            print(f"## {name}\n(このマシンの {CONFIG_DIR}/sessions に見つからない。クラウドや別のマシンのセッションか、終了している)\n")

    for s in sessions:
        sid = s.get("sessionId", "")
        me = " (このセッション)" if sid and sid == SELF_ID else ""
        print(f"## {s.get('name')}{me}")
        print(f"番号: {numbers.get(sid, '-')} / ID: {sid}")
        print(f"状態: {s.get('status')} / 種類: {s.get('kind')} / フォルダ: {s.get('cwd')}")
        print(f"場所: {location(int(s.get('pid') or 0), procs, panes)}")
        print(f"起動: {local_time(s.get('startedAt'))} / 状態の更新: {local_time(s.get('statusUpdatedAt') or s.get('updatedAt'))}")

        transcripts = glob.glob(os.path.join(CONFIG_DIR, "projects", "*", f"{sid}.jsonl"))
        if not transcripts:
            print("会話記録: なし (起動直後、または記録の保存がオフの子セッション)\n")
            continue
        tstate = {}
        prompts, last_reply, title, last_time = read_transcript(transcripts[0], tstate)
        print(f"タイトル: {title or '-'} / 最後の会話: {local_time(last_time)} / 依頼の数: {len(prompts)}")

        n = args.prompts
        picked = prompts if len(prompts) <= n * 2 else prompts[:n] + [None] + prompts[-n:]
        for p in picked:
            if p is None:
                print(f"  … (間の {len(prompts) - n * 2} 件は省略)")
                continue
            ts, origin, text = p
            who = "ユーザー" if origin == "human" else "別セッション"
            print(f"  [{local_time(ts)} {who}] {shorten(text, args.chars)}")
        if last_reply:
            print(f"  最後の返答 [{local_time(last_reply[0])}] {shorten(last_reply[1], args.chars * 2)}")
        item = {"status": s.get("status"), "lastTime": last_time, "statusUpdatedAt": s.get("statusUpdatedAt") or s.get("updatedAt"),
                "lastReply": {"time": last_reply[0], "text": last_reply[1]} if last_reply else None,
                "interrupted": tstate.get("interrupted")}
        apply_dialog(item, int(s.get("pid") or 0), procs)
        if item.get("dialog"):
            print(f"ダイアログ: {item['dialog']} (status は {item['rawStatus']} だが、本体のダイアログが出ているので返事待ちとする)")
        intr = judge_interrupted(item)
        if intr:
            print(f"中断: {local_time(item['interrupted'])} に作業の途中で中断したまま (status は idle。最後の返答は中断より前のもの)")
        w = judge_waiting(item)
        print(f"判定: {wait_label(item)}" + (f"（{w[1]}）" if w else "") + " ← 表の「最後の動き」の返事待ちは、この判定に従う")
        fin = judge_finish(item)
        main_mark = is_main({"name": s.get("name"), "sessionId": sid})
        print(f"状態の表示: {'main' if main_mark else 'interrupted' if intr else 'finish' if fin else item['status']}"
              + (f"（{fin}）" if fin and not main_mark else "")
              + " ← 表の「状態」は、この値に従う (finish = 作業が終わって閉じてよい。interrupted = 作業の途中で中断した。main = session-main)")
        note = move_note(item)
        print(f"最後の動きの文: {note or '-'} ← 表の「最後の動き」に添える文 (idle = 残っている作業、返事待ち = 必要な返事。finish は添えない)")
        print()
    note = calendar_note(calendar_unread())
    if note:
        print(f"## Claude カレンダー\n{note}")


def to_epoch(value):
    """ミリ秒のエポック時刻か ISO 形式の文字列を、秒のエポック時刻にする。"""
    if not value:
        return None
    if isinstance(value, (int, float)):
        return value / 1000
    try:
        return datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


# 返事待ち・finish の判定は、session-overview (この出力の「判定:」「状態の表示:」行) と session-observation の監視画面 (observe.py) の
# 両方がこの関数を使う。基準を変えるときはここだけを直す。
# 判定は、返答の最後の行 (CLAUDE.md の「作業の終わり方」の行) だけで行う。返答の文から推し量る処理 (QUESTION_RE・FINISH_RE など) は
# 2026/11/20 にユーザーが決めて消した (Claude が最後の行で状態を書き、書き忘れは Stop の Hook (hooks/wiki-save-check.mjs) が止める)。
#   「✅ 完了: …」→ finish / 「❓ 返事待ち: …」→ 返事待ち? / 「⏳ 待機: …」・行なし → idle
#   例外: 「✅ 完了」の行の前の 4 行に、まだ追加の作業がある言い方 (セッションのキル・リポジトリの同期・追加の提案・残っていること。PENDING_RE) が
#   あれば finish にせず idle にする (2026/11/20 にユーザーが決めた。子セッションがまだ起動したままで「閉じてよければ…お知らせください」と聞いたのに finish と出た)
# 太字などの飾りも許す
DONE_LINE_RE = re.compile(r"^[*_\s]*✅\s*完了[:：]")
WAIT_LINE_RE = re.compile(r"^[*_\s]*❓\s*返事待ち[:：]")
IDLE_LINE_RE = re.compile(r"^[*_\s]*⏳\s*待機[:：]")
PENDING_RE = re.compile(
    # 起動したままのセッション・次の手を聞く言い方
    r"まだ(?:起動した|動いた|開いた|残った)まま|まだ(?:動いて|残って|起動して)(?:い)?(?:ます|いる)"
    r"|(?:閉じ|止め|終了し|キルし|消し|進め|続け|直し)て(?:も)?(?:よければ|よろしければ|良ければ|いいなら|よいなら)"
    r"|(?:お知らせ|ご連絡|ご指示|ご判断)(?:を)?(?:ください|下さい)|知らせてください|教えてください|しましょうか|しますか"
    # 残っている作業 (セッションのキル・リポジトリの同期など)。「記録は残っている」のような文は入れない
    r"|(?:後片付け|片付け|残りの作業|キル|終了|同期|push|pull|コミット|commit)[^。]{0,12}(?:が|は)?(?:まだ)?(?:残って|していません|してません|していない|まだです)"
    r"|残っていること|残っている作業|残りは|未(?:同期|push|コミット|対応|完了)"
    # 追加の提案
    r"|提案(?:します|です|があります|として|[:：])|ご提案|おすすめします"
)
# 返答の末尾に Hook が足させる「（90_Wiki: 保存なし）」のような行は、判定から除く
HOOK_MARK_RE = re.compile(r"^[(（]90_Wiki[:：].*[)）]$")
WAITING = {"waiting", "requires_action"}
# 作業中の状態。shell は Claude Code がシェルのコマンドを動かしている間の状態で、本体も busy と同じ「作業中」として出す (2026/10/26 に claude.exe 2.1.310 で確認)
BUSY = {"busy", "shell"}


def last_line(item):
    """idle で、24 時間以内の最後の返答があれば、その最後の行 (Hook の印の行を除く) を返す。なければ None。"""
    lines = last_lines(item)
    return lines[-1] if lines else None


def last_lines(item):
    """last_line と同じ条件で、最後の返答の空でない行 (Hook の印の行を除く) のリストを返す。なければ []。"""
    last = item.get("lastTime") or item.get("statusUpdatedAt")
    if item.get("status") != "idle" or time.time() - (to_epoch(last) or 0) >= 86400:
        return []
    return reply_lines(item)


def reply_lines(item):
    """最後の返答の空でない行 (Hook の印の行を除く) のリスト。状態や時刻は問わない。返答がなければ []。"""
    reply = item.get("lastReply")
    if not reply:
        return []
    # ssh の接続先の返答は切り詰めてあるので、切り詰めていない最後の部分 (tail) で判断する
    tail = reply.get("tail") or tail_for_judging(reply.get("text") or "")
    lines = [ln.strip() for ln in tail.splitlines() if ln.strip()]
    while lines and HOOK_MARK_RE.match(lines[-1]):
        lines.pop()
    return lines


MARK_PREFIX_RE = re.compile(r"^[*_\s]*[✅❓⏳]\s*[^:：]*[:：]\s*")


def move_note(item):
    """表の「最後の動き」に添える、最後の行の「:」以降の文 (2026/11/20 にユーザーが決めた)。なければ None。
    返事待ち (状態が waiting でも、idle で「❓ 返事待ち:」の行で終わるものでも) は、必要な返事の文 (❓ の行)。
    finish は添えない (「完了」だけ)。idle は、残っている作業の文 (⏳ の行)。busy・shell などは添えない。"""
    status = item.get("status")
    if item.get("dialog"):
        return f"ダイアログ: {item['dialog']}"
    if status in WAITING:
        lines = reply_lines(item)      # waiting は確かな返事待ち。idle の 24 時間の条件は付けない
        regex = WAIT_LINE_RE
    elif status == "idle":
        # 中断したものは、最後の返答が中断より前のものなので、その行の文を添えない
        if judge_finish(item) or judge_interrupted(item):
            return None
        lines = last_lines(item)
        regex = WAIT_LINE_RE if judge_waiting(item) else IDLE_LINE_RE
    else:
        return None
    if not lines or not regex.match(lines[-1]):
        return None
    return MARK_PREFIX_RE.sub("", lines[-1], count=1).strip() or None


MAIN_MARK_DIR = os.path.join(os.path.expanduser("~"), ".claude", "state", "session-main-rules")


def is_main(item, local=True):
    """session-main (振り分け役) か。名前が session-main か、このマシン (local) なら session-main の Hook が
    決まりを読み込ませた印 (~/.claude/state/session-main-rules/<sessionId>.json) があるもの (2026/11/20 にユーザーが決めた)。"""
    if item.get("name") == "session-main":
        return True
    sid = item.get("sessionId")
    return bool(local and sid and os.path.isfile(os.path.join(MAIN_MARK_DIR, f"{sid}.json")))


def judge_waiting(item):
    """返事待ちかどうかを (種類, 判断の材料) で返す。返事待ちでなければ None。
    種類は "状態" (sessions/*.json の status が waiting / requires_action。確か) か
    "推定" (idle で、24 時間以内の最後の返答が「❓ 返事待ち:」の行で終わる)。
    item は status・lastTime・statusUpdatedAt・lastReply ({time, text, tail}) を持つ辞書 (--json の 1 要素と同じ形)。"""
    status = item.get("status")
    if item.get("dialog"):
        return "状態", f"本体のダイアログ: {item['dialog']}"
    if status in WAITING:
        return "状態", f"status={status}"
    if judge_interrupted(item):
        return None  # 中断したものは、中断より前の返答の「❓」の行で返事待ちにしない
    line = last_line(item)
    if line and WAIT_LINE_RE.match(line):
        return "推定", "「❓ 返事待ち」の行で終わる"
    return None


def wait_label(item):
    """judge_waiting の結果を「返事待ち」「返事待ち?」「なし」にする。"""
    w = judge_waiting(item)
    return "なし" if not w else "返事待ち" if w[0] == "状態" else "返事待ち?"


def judge_finish(item):
    """finish (閉じてよい) かどうかを、判断の材料の文字列で返す。finish でなければ None。
    idle で、24 時間以内の最後の返答が「✅ 完了:」の行で終わるもの。item は judge_waiting と同じ辞書。
    本体のダイアログが出ているもの (item["dialog"]) は返事待ちなので、finish にしない。"""
    if item.get("dialog") or judge_interrupted(item):
        return None
    lines = last_lines(item)
    if not lines or not DONE_LINE_RE.match(lines[-1]):
        return None
    # ✅ の行の前の 4 行に、残りの作業や次の手を聞く言い方があれば idle のまま (2026/11/20 にユーザーが決めた)
    if any(PENDING_RE.search(ln) for ln in lines[-5:-1]):
        return None
    return "「✅ 完了」の行で終わる"


def judge_interrupted(item):
    """作業の途中で中断した (Esc などで止めた) まま、次の依頼が来ていないか (2026/12/03 にユーザーが決めた新しい状態「中断」)。
    status は idle のままなので、会話記録の中断の印 (read_transcript が item["interrupted"] に入れる時刻) で見る。
    本体のダイアログが出ているもの・idle 以外 (作業を再開したものなど) は中断にしない。
    中断したものは、返事待ち? (judge_waiting) にも finish (judge_finish) にもしない (最後の返答が中断より前のものなので)。"""
    return bool(item.get("interrupted")) and item.get("status") == "idle" and not item.get("dialog")


def display_state(item):
    """状態の欄に出す値。idle で中断したものは "interrupted"、finish と判定されたものは "finish"、それ以外は status のまま。"""
    return "interrupted" if judge_interrupted(item) else "finish" if judge_finish(item) else item.get("status")


def tail_for_judging(text, n=5):
    """返事待ちの判断に使う、返答の最後の n 行 (改行は残す)。末尾の「※ 〜」で始まる補足の行は、質問ではないので除く
    (2026/10/26 に、質問のあとに補足が付いた返答が「完了」と出た)。"""
    lines = text.rstrip().splitlines()
    while lines and (not lines[-1].strip() or lines[-1].lstrip().startswith("※")):
        lines.pop()
    lines = [ln for ln in lines if ln.strip()]

    def clip(ln):
        # 長い行は後ろの 160 字を残す。ただし「✅ 完了:」などの行は、行の形で判定し「:」以降の文も使うので、前の 160 字を残す
        ln = " ".join(ln.split())
        if len(ln) <= 160:
            return ln
        return ln[:160] if re.match(r"^[*_\s]*[✅❓⏳]\s*(?:完了|返事待ち|待機)[:：]", ln) else ln[-160:]
    return "\n".join(clip(ln) for ln in lines[-n:])


def waiting_kind(item):
    """--waiting で出すか。「返事待ち」「返事待ち?」(judge_waiting のとおり) か「不明」、出さないものは None。
    不明は、会話記録がなく、状態からも作業中・返事待ちと言えないもの (2026/12/25 にユーザーが、表に「不明」の行として入れると決めた)。"""
    label = wait_label(item)
    if label != "なし":
        return label
    return "不明" if not item.get("transcript") and item.get("status") not in BUSY else None


def print_waiting(items, where, prefix=""):
    """返信が必要なもの → 不明の順 (同じ中は番号の順) に、表を書くための材料を出す。最後に件数を出す。
    items は --json の要素と同じ形。ssh の接続先の分は remote-overview.py が、このマシンの番号を入れて呼ぶ。"""
    order = {"返事待ち": 0, "返事待ち?": 0, "不明": 1}
    picked = [(k, i) for k, i in ((waiting_kind(i), i) for i in items) if k]
    picked.sort(key=lambda p: (order[p[0]], p[1].get("number") or 9999))
    for kind, i in picked:
        if prefix:
            print(prefix)
        print(f"## {i.get('name')}{' (このセッション)' if i.get('self') else ''}")
        print(f"番号: {i.get('number') or '-'} / ID: {i.get('sessionId')}")
        print(f"判定: {kind}")
        print(f"状態: {i.get('status')} / フォルダ: {i.get('cwd')}")
        print(f"場所: {i.get('location')}")
        if not i.get("transcript"):
            print(f"起動: {local_time(i.get('startedAt'))} / 会話記録: なし")
        else:
            print(f"タイトル: {i.get('title') or '-'} / 最後の会話: {local_time(i.get('lastTime'))}")
            for p in i.get("prompts") or []:
                print(f"  [{local_time(p['time'])} {'ユーザー' if p['origin'] == 'human' else '別セッション'}] {p['text']}")
            reply = i.get("lastReply")
            if reply:
                print(f"  最後の返答 [{local_time(reply['time'])}] {reply['text']}")
                print("  返答の末尾:\n" + "\n".join("    " + ln for ln in (reply.get("tail") or "").splitlines()))
        print(f"最後の動きの文: {move_note(i) or '-'}\n")
    unknown = sum(k == "不明" for k, _ in picked)
    print(f"# 集計 ({where}): 返信が必要 {len(picked) - unknown} 件 / 不明 {unknown} 件 / 調べたセッション {len(items)} 件")


def print_json(sessions, procs, panes, n, chars, numbers):
    print(json.dumps(json_items(sessions, procs, panes, n, chars, numbers), ensure_ascii=False))


def json_items(sessions, procs, panes, n, chars, numbers):
    """セッションごとの材料 (--json で出す配列) を作る。時刻はミリ秒のエポック時刻か ISO 形式のまま。
    lastReply.tail は、返答の最後の 3 行 (※ の補足行を除く。1 行 100 文字まで)。返事待ちかどうかを、返答の終わり方で判断するのに使う。"""
    out = []
    for s in sessions:
        sid = s.get("sessionId", "")
        item = {
            "name": s.get("name"), "sessionId": sid, "number": numbers.get(sid), "self": bool(sid and sid == SELF_ID),
            "status": s.get("status"), "kind": s.get("kind"), "cwd": s.get("cwd"),
            "alive": is_alive(s, procs), "location": location(int(s.get("pid") or 0), procs, panes),
            # Remote Control につながっているセッションには bridgeSessionId がある (2026/10/22 に、ListAgents の
            # Remote Control の行と数が合うことを確かめた。ListAgents の名前は自動で付いた別の名前のことがある)
            "remoteControl": bool(s.get("bridgeSessionId")),
            "startedAt": s.get("startedAt"), "statusUpdatedAt": s.get("statusUpdatedAt") or s.get("updatedAt"),
            "transcript": False, "title": None, "lastTime": None, "promptCount": 0, "prompts": [], "lastReply": None,
            "purpose": read_purpose(sid), "firstPrompt": None,
        }
        transcripts = glob.glob(os.path.join(CONFIG_DIR, "projects", "*", f"{sid}.jsonl"))
        if transcripts:
            tstate = {}
            prompts, last_reply, title, last_time = read_transcript(transcripts[0], tstate)
            picked = prompts if len(prompts) <= n * 2 else prompts[:n] + prompts[-n:]
            item.update({
                "transcript": True, "title": title, "lastTime": last_time, "promptCount": len(prompts),
                "interrupted": tstate.get("interrupted"),
                "firstPrompt": (lambda f: {"time": f[0], "origin": f[1], "text": shorten(f[2], chars)} if f else None)(first_prompt(prompts)),
                "prompts": [{"time": ts, "origin": o, "text": shorten(t, chars)} for ts, o, t in picked],
                "lastReply": {"time": last_reply[0], "text": shorten(last_reply[1], chars * 2),
                              "tail": tail_for_judging(last_reply[1])} if last_reply else None,
            })
        apply_dialog(item, int(s.get("pid") or 0), procs)
        item["wait"] = wait_label(item)
        item["finish"] = bool(judge_finish(item))
        item["interruptedNow"] = judge_interrupted(item)  # 中断 (作業の途中で中断したまま)。interrupted はその時刻
        item["note"] = move_note(item)
        out.append(item)
    return out


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()

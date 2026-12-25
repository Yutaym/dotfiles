"""ほかの Claude Code のセッションの状況を、一定の間隔で画面を描き直して表示し続ける。

使い方:
    uv run --no-project --with rich python observe.py [--interval 秒] [--remote-interval 秒] [--no-remote]
    uv run --no-project python observe.py --stop     # 動いている監視を止める (ほかのセッションからも使える)

- このマシンのセッションは --interval (既定 10 秒) ごと、ssh の接続先のセッションは --remote-interval
  (既定 60 秒) ごとに読み直す。ssh は重いので、別のスレッドで読み、表示は止めない。
- 材料は session-overview スキルの session-overview.py から取る (このマシンは import して直接呼び、
  ssh の接続先では session-overview.py --json を実行する)。表に入れる・入れないの決まりも session-overview に合わせる。
- 監視は同時に 1 つだけ動かす。起動すると ~/.claude/session-observation/observer.json に自分の印を書き、
  毎回の更新でその印が自分のものかを確かめる。新しい監視が起動して印が書き換わったとき、
  または --stop で印のファイルが消されたときに終了する (tmux のペインやタブも一緒に閉じる)。
"""

import argparse
import datetime
import glob
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid

# session-overview のスクリプトを import するときに、そのフォルダに __pycache__ を作らない
sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
OVERVIEW_DIR = os.path.join(HERE, "..", "..", "session-overview", "scripts")
CONFIG_DIR = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
STATE_DIR = os.path.join(CONFIG_DIR, "session-observation")
LOCK = os.path.join(STATE_DIR, "observer.json")
REMOTE_SCRIPT = "~/.claude/skills/session-overview/scripts/session-overview.py"


def load_module(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(OVERVIEW_DIR, filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------- 同時に 1 つだけ動かすための印 ----------

def read_lock():
    try:
        with open(LOCK, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def take_lock():
    os.makedirs(STATE_DIR, exist_ok=True)
    token = uuid.uuid4().hex
    with open(LOCK, "w", encoding="utf-8") as f:
        json.dump({"token": token, "pid": os.getpid(), "startedAt": int(time.time() * 1000)}, f)
    return token


def still_owner(token):
    lock = read_lock()
    return bool(lock) and lock.get("token") == token


def stop():
    lock = read_lock()
    try:
        os.remove(LOCK)
    except OSError:
        pass
    if lock:
        print(f"停止を指示した (pid {lock.get('pid')})。次の更新のときに終了する。")
    else:
        print("動いている監視はない。")


# ---------- 材料を集める ----------

class Local:
    """このマシンのセッションを読む。会話記録は、更新時刻と大きさが変わったときだけ読み直す。"""

    def __init__(self, overview):
        self.ov = overview
        self.cache = {}

    def transcript(self, sid):
        paths = glob.glob(os.path.join(self.ov.CONFIG_DIR, "projects", "*", f"{sid}.jsonl"))
        if not paths:
            return None
        try:
            st = os.stat(paths[0])
        except OSError:
            return None
        key = (st.st_mtime, st.st_size)
        hit = self.cache.get(paths[0])
        if not hit or hit[0] != key:
            state = {}  # 中断したままかどうか (state["interrupted"]) も、同じ読み取りで取る
            hit = (key, self.ov.read_transcript(paths[0], state), state)
            self.cache[paths[0]] = hit
        return hit[1], hit[2]

    def collect(self):
        sessions = self.ov.load_sessions(set())
        procs, panes = self.ov.process_table(), self.ov.tmux_panes()
        alive = [s for s in sessions if self.ov.is_alive(s, procs)]
        # No は session-overview・session-kill と同じ番号の表 (~/.claude/session-numbers.json) から取る
        numbers = self.ov.session_numbers([s.get("sessionId", "") for s in alive], scope="")
        out = []
        for s in alive:
            item = {
                "name": s.get("name"), "sessionId": s.get("sessionId"), "number": numbers.get(s.get("sessionId", "")),
                "status": s.get("status"), "cwd": s.get("cwd"),
                "location": self.ov.location(int(s.get("pid") or 0), procs, panes),
                "startedAt": s.get("startedAt"), "statusUpdatedAt": s.get("statusUpdatedAt") or s.get("updatedAt"),
                "transcript": False, "title": None, "lastTime": None, "prompts": [], "lastReply": None,
                "purpose": self.ov.read_purpose(s.get("sessionId", "")), "firstPrompt": None,
            }
            # Claude Code 本体のダイアログが出ていれば返事待ちにする (status は idle のままなので画面で見る)
            self.ov.apply_dialog(item, int(s.get("pid") or 0), procs)
            t = self.transcript(s.get("sessionId", ""))
            if t:
                (prompts, last_reply, title, last_time), state = t
                item.update({
                    "transcript": True, "title": title, "lastTime": last_time, "interrupted": state.get("interrupted"),
                    "prompts": [{"time": ts, "origin": o, "text": text} for ts, o, text in prompts[-3:]],
                    "firstPrompt": (lambda f: {"time": f[0], "origin": f[1], "text": f[2]} if f else None)(self.ov.first_prompt(prompts)),
                    "lastReply": {"time": last_reply[0], "text": last_reply[1]} if last_reply else None,
                })
            out.append(item)
        return out


class Remote(threading.Thread):
    """ssh で開いたウィンドウの接続先で session-overview.py --json を動かし、結果を持っておく。"""

    def __init__(self, remote_overview, interval):
        super().__init__(daemon=True)
        self.ro = remote_overview
        self.interval = interval
        self.shells = {}
        self.lock = threading.Lock()
        self.result = {}  # 接続先: {"windows": [...], "sessions": [...] または None, "error": str}
        self.updated = None
        self.wake = threading.Event()

    def fetch(self, host):
        if host not in self.shells:
            self.shells[host] = self.ro.remote_shell(host)
        # 番号は接続先では振らず、このマシンの番号の表で振る (render)
        args = "--json --prompts 1 --chars 200 --no-number"
        if self.shells[host] == "pwsh":
            remote = f"$env:PYTHONIOENCODING = 'utf-8'; uv run --no-project python $HOME/{REMOTE_SCRIPT[2:]} {args}"
        else:
            remote = 'exec "$SHELL" -lic "uv run --no-project python ' + f'{REMOTE_SCRIPT} {args}"'
        try:
            res = subprocess.run(
                ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", host, remote],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
            )
        except (OSError, subprocess.SubprocessError) as e:
            return None, str(e)
        # ログインシェルが余計な行を出すことがあるので、最後の [ で始まる行を JSON として読む
        for line in reversed(res.stdout.splitlines()):
            if line.startswith("["):
                try:
                    return json.loads(line), None
                except ValueError:
                    break
        # 接続先にスキルがない (session-overview.py がない) ときは、セッションなしとして扱い、表にもエラーにも出さない
        if self.ro.skill_missing(res.stderr):
            return [], None
        reason = (res.stderr.strip().splitlines() or [f"終了コード {res.returncode}"])[-1]
        return None, re.sub(r"\x1b\[[0-9;]*m", "", reason)[:80]

    def run(self):
        while True:
            hosts = self.ro.ssh_hosts()
            result = {}
            for host, windows in hosts.items():
                sessions, err = self.fetch(host)
                result[host] = {"windows": windows, "sessions": sessions, "error": err}
            with self.lock:
                self.result = result
                self.updated = time.time()
            self.wake.wait(self.interval)
            self.wake.clear()

    def snapshot(self):
        with self.lock:
            return dict(self.result), self.updated


class Calendar(threading.Thread):
    """Claude カレンダーの自動実行の未確認の件数を、ssh の接続先と同じ間隔 (--remote-interval) で読み直す
    (2026/11/10 にユーザーが決めた)。--no-remote のときは、ssh は使わず手元のファイル (Home_Mac_1) だけ読む。"""

    def __init__(self, overview, interval, use_ssh):
        super().__init__(daemon=True)
        self.ov, self.interval, self.use_ssh = overview, interval, use_ssh
        self.count = None

    def run(self):
        while True:
            # 件数は overview モジュールに持たせる。light 版は observe.py を別のコピーとして読み込むので、
            # observe.py の中に持つと、通常版から切り替えたときに件数が渡らない (2026/11/10 に起きた)
            self.ov.CALENDAR_COUNT = self.ov.calendar_unread(self.use_ssh)
            time.sleep(self.interval)


def calendar_count(overview):
    return getattr(overview, "CALENDAR_COUNT", None)


# ---------- 予定のリマインダー (2026/12/25 にユーザーが決めた) ----------

REMIND_INTERVAL = 300   # 予定を読み直す間隔 (秒)
REMIND_LEAD = 30 * 60   # 開始の何秒前から出すか
REMIND_URGENT = 10 * 60  # 開始の何秒前から強調するか
REMIND_AFTER = 5 * 60   # 開始の何秒後に消すか
REMIND_STALE = 15 * 60  # これより長く読めなければ、その旨を出す
REMIND_MAX = 3          # 出す件数
REMIND_HOST = "Home_Mac_1"
REMIND_TOKEN = os.path.join(os.path.expanduser("~"), ".config", "vault-jobs", "gcal-token.json")
REMIND_SCRIPT = os.path.join(os.path.expanduser("~"), "vaults", "98_Scripts", "vault-jobs", "run.py")
REMIND_COMMAND = ("cd ~/vaults/98_Scripts/vault-jobs && PATH=$HOME/.local/bin:/usr/local/bin:/opt/homebrew/bin:$PATH "
                  "uv run --quiet --script run.py calendar-upcoming")


class Reminder(threading.Thread):
    """Google カレンダーの近い予定を、vault-jobs の calendar-upcoming で読む。Claude は使わない。
    このマシンに Google のトークンがあれば直接読み、なければ ssh で Home_Mac_1 に読ませる (2026/12/25 にユーザーが決めた)。
    別のスレッドで読むので、遅くても失敗しても描き直しは止まらない。失敗したときは前に読んだ予定を使い続ける。
    予定の中身はメモリだけに持ち、ファイルやログには書かない。"""

    def __init__(self, overview, use_ssh):
        super().__init__(daemon=True)
        self.ov, self.use_ssh = overview, use_ssh

    def command(self):
        """予定を読むコマンド。読む手段のないマシンでは None。"""
        if os.path.exists(REMIND_TOKEN) and os.path.exists(REMIND_SCRIPT):
            uv = shutil.which("uv") or os.path.join(os.path.expanduser("~"), ".local", "bin", "uv")
            return [uv, "run", "--quiet", "--script", REMIND_SCRIPT, "calendar-upcoming"]
        if not self.use_ssh:
            return None
        # ~/.ssh/config に Home_Mac_1 がないマシンでは、ホスト名が置き換わらずにそのまま返る
        res = subprocess.run(["ssh", "-G", REMIND_HOST], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=10)
        if f"hostname {REMIND_HOST.lower()}" in res.stdout.lower().splitlines():
            return None
        return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", REMIND_HOST, REMIND_COMMAND]

    def fetch(self, command):
        res = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=60)
        if res.returncode:
            raise RuntimeError("calendar-upcoming failed")
        line = next(x for x in reversed(res.stdout.splitlines()) if x.startswith("["))
        clean = lambda v: "".join(c for c in str(v or "") if c.isprintable())  # noqa: E731  端末の制御文字を除く
        return [{"start": float(e["start"]), "end": float(e["end"]), "title": clean(e["title"]), "location": clean(e.get("location"))}
                for e in json.loads(line)]

    def run(self):
        # light 版にも渡るよう、件数 (CALENDAR_COUNT) と同じく overview モジュールに持たせる: (予定, 最後に読めた時刻)
        self.ov.REMINDERS = ([], time.time())
        while True:
            wait = REMIND_INTERVAL
            try:
                # 読み方は毎回決め直す (監視画面を開いたままログインしても、次の回から直接読む)
                command = self.command()
                self.ov.REMINDERS = (self.fetch(command) if command else [], time.time())
            except Exception:  # noqa: BLE001  何が起きても監視画面は続け、早めに読み直す
                wait = 60
            time.sleep(wait)


def reminder_lines(overview, light=False, now=None):
    """リマインダーの行 [(文, 色)]。残り時間は描くたびに計算する。"""
    state = getattr(overview, "REMINDERS", None)
    if not state:
        return []
    events, fetched = state
    now = now or time.time()
    clock = lambda t: datetime.datetime.fromtimestamp(t).strftime("%H:%M")  # noqa: E731
    out = []
    for e in sorted(events, key=lambda e: e["start"]):
        left = e["start"] - now
        if not -REMIND_AFTER < left <= REMIND_LEAD:
            continue
        minutes = int(-left // 60) if left <= 0 else int(-(-left // 60))  # 開始前は切り上げ
        if light:
            # 幅が狭いので、残り時間も「開始」も出さずに件名を長く出す (2026/12/25 にユーザーが決めた)
            text = f"⏰ {clock(e['start'])} {e['title']}"
        else:
            when = f"あと {minutes} 分" if left > 0 else f"開始 {minutes} 分" if minutes else "開始"
            place_text = f"（{e['location']}）" if e["location"] else ""
            text = f"⏰ {when}  {clock(e['start'])}–{clock(e['end'])} {e['title']}{place_text}"
        out.append((text, "bold red" if left <= REMIND_URGENT else "bold yellow"))
    out = out[:REMIND_MAX]
    if now - fetched > REMIND_STALE:
        out.append(("⏰ 予定を読めない" if light else f"⏰ 予定を読めない（最後に読めたのは {clock(fetched)}）", "red"))
    return out


# ---------- 表を作る ----------

def to_epoch(value):
    if not value:
        return None
    if isinstance(value, (int, float)):
        return value / 1000
    try:
        return datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def hm(value):
    t = to_epoch(value)
    return datetime.datetime.fromtimestamp(t).strftime("%H:%M") if t else "-"


def ago(value):
    t = to_epoch(value)
    if not t:
        return ""
    sec = max(0, int(time.time() - t))
    if sec < 60:
        return f"{sec}秒前"
    if sec < 3600:
        return f"{sec // 60}分前"
    if sec < 86400:
        return f"{sec // 3600}時間前"
    return f"{sec // 86400}日前"


def one_line(text, limit):
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[:limit] + "…"


CONTINUED = "This session is being continued"
# 返事待ち・finish の判定 (judge_waiting / judge_finish。返答の最後の行だけで決める) は session-overview.py に置いてある。
# session-overview の表と同じ基準にするため、ここでは持たずにそれを呼ぶ。基準を変えるときは session-overview.py を直す。
_OVERVIEW = None
# 中断 (interrupted) の文字の色。黒地で見やすい明るい紫 (#d787ff = 256 色の colour177。黒地とのコントラスト比 8.8:1。2026/12/03 にユーザーが決めた)
INTERRUPT_COLOR = "#d787ff"


def judge_waiting(item):
    global _OVERVIEW
    if _OVERVIEW is None:
        _OVERVIEW = load_module("session_overview", "session-overview.py")
    return _OVERVIEW.judge_waiting(item)


def judge_finish(item):
    """finish (作業が終わって閉じてよい) かどうかの判定。基準は session-overview.py の judge_finish (返答の最後の行が「✅ 完了:」の行か)。"""
    judge_waiting(item)  # _OVERVIEW を読み込む
    return _OVERVIEW.judge_finish(item)


WAIT_LOG = os.path.join(STATE_DIR, "waiting.log")


class WaitLog:
    """返事待ちと判定したものを ~/.claude/session-observation/waiting.log に 1 行ずつ書く。
    同じセッションの同じ返答 (または同じ状態) は 1 回だけ書く。あとで誤判定を調べるため。"""

    def __init__(self):
        self.seen = set()
        try:
            with open(WAIT_LOG, encoding="utf-8") as f:
                for line in f.readlines()[-500:]:
                    self.seen.add(line.split("\t")[1] if "\t" in line else "")
        except OSError:
            pass

    def write(self, item, host, kind, reason):
        reply = item.get("lastReply") or {}
        mark = reply.get("time") if kind == "推定" else item.get("statusUpdatedAt")
        sig = f"{host or ''}|{item.get('sessionId')}|{kind}|{mark}"
        if sig in self.seen:
            return
        self.seen.add(sig)
        tail = reply.get("tail") or " ".join((reply.get("text") or "").split())[-80:]
        where = f"{host}:{item.get('name')}" if host else item.get("name")
        line = "\t".join([datetime.datetime.now().strftime("%Y/%m/%d %H:%M:%S"), sig, where, kind, reason,
                          f"最後の会話 {hm(item.get('lastTime'))}", tail[-80:].replace("\t", " ")])
        try:
            os.makedirs(STATE_DIR, exist_ok=True)
            with open(WAIT_LOG, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass
PLACE_RE = re.compile(r"^tmux \((\S+)")
# バックグラウンドのセッション (session-overview.py の bg_location): 「tmux (0:2/Bg 名前)」か「Bg」
BG_RE = re.compile(r"^(?:tmux \([^ )]+/Bg\b|Bg$)")


def bg_mark(item, where):
    """移る先 (「0:2」か None) に、バックグラウンドなら「/Bg」を付けて返す (表の「場所」に出す形)。"""
    if not BG_RE.match(item.get("location") or ""):
        return where
    return f"{where}/Bg" if where else "Bg"


def place(item, host=None, windows=None):
    folder = re.split(r"[\\/]", (item.get("cwd") or "").rstrip("\\/"))[-1] or "-"
    if host:
        # 名前が合うウィンドウがなければ「ssh ?」と出す。接続先へのほかの ssh ウィンドウは示さない
        # (別のセッションのウィンドウを指してしまうため。2026/11/30 にユーザーが決めた)
        named = [w for w in windows or [] if w.split(" ", 1)[-1] == item.get("name")]
        wins = ", ".join(w.split(" ", 1)[0] for w in named) or "?"
        return f"{host}:{folder} / ssh {bg_mark(item, wins)}"
    loc = item.get("location") or "不明"
    m = PLACE_RE.match(loc)
    if m:
        return f"{folder} / tmux {m.group(1)}"
    if loc == "Bg":
        return f"{folder} / Bg"
    if loc.startswith("terminal"):
        return f"{folder} / terminal"
    if loc.startswith("other (code)"):
        return f"{folder} / その他（VS Code）"
    if loc.startswith("other ("):
        return f"{folder} / その他（{loc[7:].rstrip(')')}）"
    return f"{folder} / 不明"


def is_main(item, host=None):
    """session-main (振り分け役) か。判定は session-overview.py の is_main (session-overview の表と同じ基準にするため。
    2026/11/20 にユーザーが決めた。context-clear-notice と同じ見分け方)。"""
    return _OVERVIEW.is_main(item, host is None)


def move_note(item):
    """「最後の動き」に添える文 (idle = 残っている作業、返事待ち = 必要な返事)。判定は session-overview.py の move_note。"""
    return _OVERVIEW.move_note(item)


def row(item, host=None, windows=None):
    """(並べ替えの鍵, 返事待ちの判定, No, セッション, 状態, 場所, 何をしているか, 最後の動き, 色) を返す。
    並びは優先度の高い順: 返事待ち (状態が waiting / requires_action のもの) → 返事待ち? (最後の返答が質問で終わるもの)
    → 中断 (作業の途中で中断したまま。紫) → busy → そのほかの状態 → idle (最近動いたものから) → 1 時間以上動きのない idle → finish (閉じてよい。緑)。同じ組の中は最近動いたものから。"""
    from rich.text import Text

    status = item.get("status") or "?"
    in_tmux = host is None and (item.get("location") or "").startswith("tmux")
    name = Text(item.get("name") or "-", style="bold" if in_tmux else "")

    # 「何をしているか」は、1 行目にそのセッションの目的、2 行目に薄く「← 最後の依頼」を短く出す
    # (目的は 2026/11/24 にユーザーが決めた。最後の依頼を添えるのも 2026/11/24 にユーザーが決めた)。
    # 目的は hooks/session-purpose.mjs が最初の依頼のときに保存したもの (Haiku の 1 行要約。できるまでは最初の依頼の文)。
    # 保存がない (Hook を入れる前の) セッションは、会話記録の最初の依頼 (別のセッションからなら本文) で代用する。
    def body(p):
        text = (p or {}).get("text") or ""
        if p and p.get("origin") == "peer":
            text = text.partition(" から:")[2].strip() or text
        return text
    first = item.get("firstPrompt")
    doing = Text(one_line((item.get("purpose") or {}).get("purpose") or body(first) or "-", 30))
    # 最後の依頼 (圧縮後の引き継ぎの文と、引数のないコマンドは除く)。最初の依頼と同じ (依頼が 1 つだけ) なら出さない
    prompts = [p for p in item.get("prompts") or []
               if not (p.get("text") or "").startswith(CONTINUED) and not re.fullmatch(r"/\S+", (p.get("text") or "").strip())]
    last_p = prompts[-1] if prompts else None
    if last_p and body(last_p) and body(last_p) != body(first):
        doing.append("\n← " + one_line(body(last_p), 26), style="dim")

    reply = item.get("lastReply")
    last = item.get("lastTime") or item.get("statusUpdatedAt")
    waiting = judge_waiting(item)
    group = 3
    if waiting and waiting[0] == "状態":
        group, state, style = 0, status, "bold red"
        move = Text(f"返事待ち（{ago(item.get('statusUpdatedAt'))}から）", style="bold red")
        # 必要な返事を簡単に添える (返答の「❓ 返事待ち:」の行の文。なければ何の返事かは分からないので、そう出す。2026/11/20 にユーザーが決めた)
        note = move_note(item)
        move.append("\n" + one_line(note, 28) if note else "\n何の返事かは画面で確認", style="red")
    elif status in _OVERVIEW.BUSY:
        group, state, style = 1, status, "bold yellow"
        move = Text(f"作業中（{ago(item.get('statusUpdatedAt'))}から）", style="yellow")
    elif status != "idle":
        # そのほかの状態は灰色 (紫は中断に使う。2026/12/03)
        group, state, style = 2, status, "bold bright_black"
        move = Text(f"{status}（{ago(item.get('statusUpdatedAt'))}から）", style="bright_black")
    elif not item.get("transcript"):
        state, style = "idle", "cyan"
        move = Text("記録なし", style="dim")
    # 作業の途中で中断した (Esc などで止めた) ままのものは、新しい状態「中断」(interrupted) として紫の文字で出す
    # (2026/12/03 にユーザーが決めた。色は黒地で見やすい明るい紫 #d787ff = colour177)。並びは返事待ち? の次。
    # status は idle のままで、最後の返答は中断より前のものなので、返事待ち?・finish・「残り」の判定はしない (session-overview.py の judge_interrupted)
    elif _OVERVIEW.judge_interrupted(item):
        group, state, style = 0.7, "interrupted", f"bold {INTERRUPT_COLOR}"
        at = item.get("interrupted") or last
        move = Text(f"中断 {hm(at)}（{ago(at)}）", style=INTERRUPT_COLOR)
    # 返答の終わり方からの推定は、確かな返事待ち (状態) と分けて「返事待ち?」として、太字にしない
    elif waiting:
        # 状態の欄は idle ではなく waiting? と出す (status は idle のまま。2026/11/30 にユーザーが決めた)
        group, state, style = 0.5, "waiting?", "red"
        move = Text(f"返事待ち? {hm(last)}（{ago(last)}）", style="red")
        note = move_note(item)
        if note:
            move.append("\n" + one_line(note, 28), style="red")
    # 完了の報告で終わっていて、閉じてよいと推定したものは finish (緑の太字)。いちばん下に並べ、薄くしない。
    # 「最後の動き」は「完了」だけ (返答の抜粋は添えない。2026/11/20 にユーザーが決めた)
    elif judge_finish(item):
        group, state, style = 5, "finish", "bold green"
        move = Text(f"完了 {hm(last)}（{ago(last)}）", style="green")
    else:
        state, style = "idle", "cyan"
        move = Text(f"最後の返答 {hm(last)}（{ago(last)}）", style="cyan")
        # idle は、残っている作業 (返答の「⏳ 待機:」の行の文) を添える。行がなければ従来どおり返答の抜粋 (2026/11/20 にユーザーが決めた)
        note = move_note(item)
        if note:
            move.append("\n残り: " + one_line(note, 24), style="cyan")
        elif reply:
            move.append("\n" + one_line(reply.get("text"), 28), style="dim")
    # 作業中・そのほかの状態は、返答の抜粋を添える
    if reply and group in (1, 2):
        move.append("\n" + one_line(reply.get("text"), 28), style="dim")

    # 1 時間以上動きのない idle のセッションは、全体を薄くする。finish も同じ (2026/11/20 にユーザーが決めた。並びは finish の組のまま)
    t = to_epoch(last)
    stale = status == "idle" and t and time.time() - t > 3600
    if stale and group == 3:
        group = 4
    # session-main は、状態にかかわらず状態の欄を白の「main」にし、いちばん下に並べる。薄くしない (2026/11/20 にユーザーが決めた)
    if is_main(item, host):
        group, state, style, stale = 9, "main", "bold white", False
    key = (group, -(t or 0))
    no = str(item.get("number") or "-")
    return key, waiting, no, name, Text(state, style=style), place(item, host, windows), doing, move, "dim" if stale else ""


def render(console, view, local, remote_result, remote_updated, args, overview, wait_log):
    """画面全体を作る。表は画面に収まる分だけを、view["offset"] 行目から切り出す (キーでスクロールする)。"""
    from io import StringIO

    from rich.console import Console, Group
    from rich.table import Table
    from rich.text import Text

    table = Table(expand=True, show_lines=True, header_style="bold cyan")
    for col, kw in [("No", {"justify": "right", "width": 3}), ("セッション", {"ratio": 2, "min_width": 20}), ("状態", {"width": 6}),
                    ("場所", {"ratio": 3}), ("何をしているか", {"ratio": 4}), ("最後の動き", {"ratio": 4})]:
        table.add_column(col, overflow="fold", **kw)

    rows = []
    counts = {}
    notes = []
    for item in local:
        rows.append((row(item), item, None, target(item)))
        counts[item.get("status")] = counts.get(item.get("status"), 0) + 1
    for host, r in sorted(remote_result.items()):
        if r["sessions"] is None:
            notes.append(f"{host}: 読めなかった（{r['error']}）。表には入れていない")
            continue
        # ssh の接続先は、Remote Control につながっているものだけを出す (session-overview に合わせる)
        if r["sessions"] and not any("remoteControl" in item for item in r["sessions"]):
            notes.append(f"{host}: 接続先の session-overview.py が古く、Remote Control につながっているか分からない。表には入れていない")
            continue
        shown_items = [item for item in r["sessions"] if item.get("alive") and item.get("remoteControl")]
        # 番号は、このマシンの番号の表で「接続先|sessionId」を鍵にして振る (session-overview の remote-overview.py と同じ)
        keys = [f"{host}|{item.get('sessionId')}" for item in shown_items]
        numbers = overview.session_numbers(keys, scope=f"{host}|")
        for item, key in zip(shown_items, keys):
            item = dict(item, number=numbers.get(key))
            rows.append((row(item, host, r["windows"]), item, host, target(item, host, r["windows"])))
            counts[item.get("status")] = counts.get(item.get("status"), 0) + 1
    # 並びは優先度の高い順。No は並びとは関係なく、セッションごとに決まった番号 (session-overview と同じ)
    rows.sort(key=lambda r: r[0][0])
    for (_, waiting, *cells, style), item, host, _where in rows:
        if waiting:
            wait_log.write(item, host, *waiting)
        table.add_row(*cells, style=style)

    # 表を今の画面の幅で描いて行に分け、画面に収まる分だけを切り出す
    width, height = console.size
    buf = StringIO()
    Console(file=buf, width=width, force_terminal=True, color_system=console.color_system or "standard",
            legacy_windows=False).print(table)
    lines = buf.getvalue().rstrip("\n").split("\n")
    cal = calendar_count(overview)
    reminders = reminder_lines(overview)
    body = max(3, height - 2 - len(notes) - len(reminders) - (1 if cal else 0))
    view["page"] = body
    view["offset"] = max(0, min(view["offset"], len(lines) - body))
    view["targets"] = line_targets(lines, [r[3] for r in rows])
    view["numbers"] = {r[0][2]: r[3] for r in rows}
    shown = lines[view["offset"]:view["offset"] + body]
    position = ""
    if len(lines) > body:
        first = view["offset"] + 1
        position = f"  {first}〜{first + len(shown) - 1} 行目 / 全 {len(lines)} 行"

    now = datetime.datetime.now().strftime("%H:%M:%S")
    summary = "  ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda kv: str(kv[0])))
    if args.no_remote:
        remote_info = "ssh: 読まない"
    elif remote_updated:
        remote_info = f"ssh: {args.remote_interval:g}秒ごと（最終 {datetime.datetime.fromtimestamp(remote_updated):%H:%M:%S}）"
    else:
        remote_info = "ssh: 読み込み中…"
    header = Text.assemble(
        (SWITCH_TEXT["full"], "bold reverse"), " ", ("session-observation", "bold"), f"  更新 {now}  このマシン: {args.interval:g}秒ごと  {remote_info}  ",
        (summary, "cyan"), (position, "bold magenta"), (typed_info(view), "bold reverse"), no_wrap=True, overflow="ellipsis",
    )
    footer = Text("クリック / 番号+Enter: そのウィンドウへ  スクロール: ↑↓ ホイール PgUp/PgDn Home/End (j/k)  止める: q / x / Ctrl+X / Ctrl+C",
                  style="dim", no_wrap=True, overflow="ellipsis")
    parts = [header, Text.from_ansi("\n".join(shown))]
    parts += [Text("・" + n, style="red", no_wrap=True, overflow="ellipsis") for n in notes]
    parts += [Text(text, style=style, no_wrap=True, overflow="ellipsis") for text, style in reminders]
    # 見出しはペインの幅で切れるので、カレンダーの未確認は見出しではなく、表の下の別の行に出す (2026/11/10)
    if cal:
        parts.append(Text(f"📅 Claude カレンダーの未確認 {cal} 件（/calendar-results）", style="bold yellow", no_wrap=True, overflow="ellipsis"))
    parts.append(footer)
    return Group(*parts)


# ---------- キー入力 ----------

# Windows の msvcrt.getwch が返す、矢印などの 2 文字目 (1 文字目は \x00 か \xe0)
SCAN_CODES = {"H": "up", "P": "down", "I": "pgup", "Q": "pgdn", "G": "home", "O": "end"}
# 端末のエスケープシーケンス (Esc の後ろ)
ESCAPES = {
    "[A": "up", "[B": "down", "[5~": "pgup", "[6~": "pgdn",
    "[H": "home", "[1~": "home", "OH": "home", "[F": "end", "[4~": "end", "OF": "end",
}
# IME がオンで m や x が届かないときのために、Ctrl+M (切り替え) と Ctrl+X (終了) でも動くようにする (2026/12/25 にユーザーが決めた)。
# Ctrl+M は端末では Enter と同じ文字で届くので、切り替えは handle_key の enter で行う (番号を打っていないとき)
LETTERS = {"k": "up", "j": "down", " ": "pgdn", "b": "pgup", "g": "home", "G": "end", "q": "quit", "\x03": "quit",
           "x": "quit", "\x18": "quit",
           "m": "switch", "\r": "enter", "\n": "enter", "\x08": "backspace", "\x7f": "backspace",
           **{d: ("digit", d) for d in "0123456789"}}


class Keys(threading.Thread):
    """監視画面にフォーカスがあるときのキーを読み、self.queue に up / down / pgup / pgdn / home / end / quit を積む。
    Windows は msvcrt、それ以外は termios で端末を 1 文字ずつ読めるようにする。"""

    def __init__(self):
        super().__init__(daemon=True)
        self.queue = []
        self.event = threading.Event()
        self.restore = None
        self.vt_input = None  # Windows: コンソールの入力を VT に設定し直す

    def push(self, key):
        if key:
            self.queue.append(key)
            self.event.set()

    def run(self):
        try:
            if sys.platform == "win32":
                self.run_windows()
            else:
                self.run_posix()
        except Exception:  # キーが読めない環境 (端末でないなど) では、スクロールなしで表示だけ続ける
            pass

    def run_windows(self):
        import ctypes
        import msvcrt

        # マウスの報告をキーと同じく msvcrt で読めるように、コンソールの入力を VT にする
        # (ENABLE_VIRTUAL_TERMINAL_INPUT 0x200)。クイック編集 (0x40) は、クリックが選択に取られないように外す (0x80 はその変更に要る)
        k32 = ctypes.windll.kernel32
        handle = k32.GetStdHandle(-10)
        mode = ctypes.c_uint32()
        if k32.GetConsoleMode(handle, ctypes.byref(mode)):
            old = mode.value
            self.vt_input = lambda: k32.SetConsoleMode(handle, (old | 0x200 | 0x80) & ~0x40)
            self.vt_input()
            self.restore = lambda: k32.SetConsoleMode(handle, old)

        while True:
            ch = msvcrt.getwch()
            if ch in ("\x00", "\xe0"):
                self.push(SCAN_CODES.get(msvcrt.getwch()))
            elif ch == "\x1b":
                self.push(self.escape(msvcrt.getwch))
            else:
                self.push(LETTERS.get(ch))

    def run_posix(self):
        import select
        import termios
        import tty

        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        self.restore = lambda: termios.tcsetattr(fd, termios.TCSADRAIN, old)
        tty.setcbreak(fd)

        def read1():
            return os.read(fd, 1).decode("utf-8", "replace")

        while True:
            ch = read1()
            if ch == "\x1b":
                # Esc だけが押されたときに待ち続けないように、続きが来るかを少しだけ待つ
                if select.select([fd], [], [], 0.05)[0]:
                    self.push(self.escape(read1))
            else:
                self.push(LETTERS.get(ch))

    @staticmethod
    def escape(read1):
        """Esc の後ろを読み、ESCAPES のどれかに当たればその名前を返す。マウスの報告なら mouse の結果を返す。
        当たらなければ None。"""
        seq = read1()
        while seq == "[<" or any(k.startswith(seq) for k in ESCAPES):
            if seq == "[<":
                return Keys.mouse(read1)
            if seq in ESCAPES:
                return ESCAPES[seq]
            seq += read1()
        return None

    @staticmethod
    def mouse(read1):
        """SGR 形式のマウスの報告 (ボタン;列;行 M か m) を読む。左ボタンを押したときは ("click", (行, 列))、
        ホイールは up / down を返す。離したとき (m) とマウスの移動 (35 など) は None (移動は大量に届くので捨てる)。
        離したときの位置は、上にステータスバーがあると psmux でずれることがあるので使わない。"""
        seq = ""
        while not seq.endswith(("M", "m")) and len(seq) < 20:
            seq += read1()
        try:
            button, col, row = (int(v) for v in seq[:-1].split(";"))
        except ValueError:
            return None
        if seq.endswith("m"):
            return None
        return {0: ("click", (row, col)), 64: "up", 65: "down"}.get(button)


def scroll(view, key):
    page = max(1, view.get("page", 10) - 1)
    step = {"up": -1, "down": 1, "pgup": -page, "pgdn": page}.get(key)
    if step:
        view["offset"] = max(0, view["offset"] + step)
    elif key == "home":
        view["offset"] = 0
    elif key == "end":
        view["offset"] = 10 ** 9  # render で最後のページに切り詰める


# ---------- クリックでそのセッションのウィンドウに移る ----------

# マウスの報告を頼む (1000: クリック、1006: SGR 形式)。psmux 3.4.0 でも届くことを 2026/10/30 に確かめた
MOUSE_ON = "\x1b[?1000h\x1b[?1006h"
MOUSE_OFF = "\x1b[?1000l\x1b[?1006l"
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def target(item, host=None, windows=None):
    """移る先の tmux の「セッション名:ウィンドウ番号」。tmux の外のセッションなど、分からないときは None。
    ssh の接続先のセッションは、その ssh を開いているこのマシンのウィンドウのうち、名前がセッション名と同じもの
    (なければ None。2026/11/30 にユーザーが決めた)。"""
    if host:
        named = [w for w in windows or [] if w.split(" ", 1)[-1] == item.get("name")]
        wins = [w.split(" ", 1)[0] for w in named]
        return wins[0] if wins else None
    m = PLACE_RE.match(item.get("location") or "")
    return m.group(1).removesuffix("/Bg") if m else None


def line_targets(lines, targets, boxed=True):
    """描いた表の行ごとに、その行が属するセッションの移る先を返す (見出しや罫線は None)。
    boxed: 罫線付きの表 (observe.py)。罫線は ┡ / ├ で区切られ、区切りの後ろが次のセッション。
    boxed でない表 (light) は、見出しの 1 行の後ろに 1 セッション 1 行で並ぶ。"""
    if not boxed:
        return [None] + list(targets) + [None] * max(0, len(lines) - 1 - len(targets))
    out, seg = [], 0
    for line in lines:
        head = ANSI_RE.sub("", line)[:1]
        if head in ("┡", "├"):
            seg += 1
            out.append(None)
        elif head in ("┏", "└", "") or seg == 0 or seg > len(targets):
            out.append(None)
        else:
            out.append(targets[seg - 1])
    return out


def click(view, row):
    """画面の row 行目 (1 始まり) をクリックしたら、その行のセッションのウィンドウに移る。
    画面の 1 行目は見出しで、表は 2 行目から view["offset"] 行目以降を出している (render)。"""
    targets = view.get("targets") or []
    i = view["offset"] + row - 2
    jump(targets[i] if 0 <= row - 2 < view.get("page", 0) and 0 <= i < len(targets) else None)


def handle_key(view, key):
    """Keys が積んだものを 1 つ処理する (quit は呼び出し元で扱う)。
    クリック: その行のウィンドウへ。数字を打って Enter: その No のウィンドウへ (打っている番号は view["typed"])。
    数字を打っていないときの Enter (Ctrl+M も同じ文字で届く): 通常版と light の切り替え。
    Backspace で 1 文字消す。そのほかはスクロール。"""
    if isinstance(key, tuple):
        kind, value = key
        if kind == "click":
            row, col = value
            # 見出しの左端の切り替えの文字 (SWITCH_TEXT) を押したら、通常版と light を切り替える (main が行う)
            if row == 1 and col <= view.get("switch_width", 0):
                view["switch"] = True
            else:
                click(view, row)
        elif kind == "digit":
            view["typed"] = (view.get("typed", "") + value)[-4:]
    elif key == "switch":
        view["switch"] = True  # m キー: クリックと同じく、通常版と light を切り替える (main が行う)
    elif key == "enter":
        typed = view.pop("typed", "")
        if typed:
            jump((view.get("numbers") or {}).get(typed))
        else:
            view["switch"] = True
    elif key == "backspace":
        view["typed"] = view.get("typed", "")[:-1]
    else:
        scroll(view, key)


# 見出しの左端に出す、もう一方の表示に切り替える文字 (今の表示 → 出す文字)。2026/10/30 にユーザーが決めた
SWITCH_TEXT = {"full": "[light] (m)", "light": "[通常版] (m)"}
LIGHT = os.path.join(HERE, "observe_light.py")


def load_light_render():
    spec = importlib.util.spec_from_file_location("observe_light", LIGHT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.render


def resize_for(mode):
    """切り替えた表示に合わせて、tmux のペインの大きさを変える。左右に分けたペインは幅
    (light 24 列・通常版はウィンドウの半分)、上下に分けたペインは高さ (light 12 行・通常版は半分) を変える。
    psmux 3.4.0 は resize-pane -x の値どおりにならない (-x 24 で 33 列、-x 17 で 24 列になった。2026/10/30) ので、
    実際の大きさを読み直し、指定を比例で直して 3 回まで繰り返す。大きさは display-message -t ではなく
    list-panes -a から自分のペインの行を探して読む (psmux の display-message は今見ているペインを返すことがあるため)。"""
    pane = os.environ.get("TMUX_PANE")
    if not pane or not os.environ.get("TMUX"):
        return

    def sizes():
        res = subprocess.run(["tmux", "list-panes", "-a", "-F",
                              "#{pane_id} #{pane_width} #{pane_height} #{window_width} #{window_height}"],
                             capture_output=True, text=True)
        for line in res.stdout.splitlines():
            parts = line.split()
            if len(parts) == 5 and parts[0] == pane:
                return [int(v) for v in parts[1:]]
        return None

    now = sizes()
    if not now:
        return
    pw, ph, ww, wh = now
    if pw < ww:
        flag, index, goal = "-x", 0, 24 if mode == "light" else ww // 2
    elif ph + 2 < wh:  # 窓の高さはステータスバーの分だけペインより大きいので、少し余裕を見る
        flag, index, goal = "-y", 1, 12 if mode == "light" else wh // 2
    else:
        return
    ask = goal
    for _ in range(3):
        subprocess.run(["tmux", "resize-pane", "-t", pane, flag, str(ask)], capture_output=True)
        time.sleep(0.3)
        now = sizes()
        if not now or abs(now[index] - goal) <= 1:
            return
        ask = max(1, round(ask * goal / max(1, now[index])))


def typed_info(view):
    """打っている途中の番号を見出しに出す文字。"""
    return f" No {view['typed']}_ " if view.get("typed") else ""


def jump(where):
    """tmux の「セッション名:ウィンドウ番号」に移る。where が None (tmux の外のセッションなど) なら何もしない。"""
    if not where or not os.environ.get("TMUX"):
        return
    run = lambda *a: subprocess.run(["tmux", *a], capture_output=True, text=True)  # noqa: E731
    run("select-window", "-t", where)
    session = where.rsplit(":", 1)[0]
    current = run("display-message", "-p", "#{session_name}").stdout.strip()
    if current and current != session:
        run("switch-client", "-t", session)


def keep_mouse(console, keys):
    """マウスの報告を頼み直す。psmux では、クリックで別のウィンドウに移って戻ると 2 回目からクリックが届かなく
    なった (2026/10/30) ので、描き直すたびに頼み直し、Windows はコンソールの入力の設定もし直す。"""
    console.file.write(MOUSE_ON)
    console.file.flush()
    if keys.vt_input:
        keys.vt_input()


def main(mode="full", light_render=None):
    """mode: 始めの表示 (full / light)。light_render: observe_light.py から呼ぶときの light の render。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--interval", type=float, default=10, help="このマシンのセッションを読み直す間隔 (秒)")
    parser.add_argument("--remote-interval", type=float, default=60, help="ssh の接続先を読み直す間隔 (秒)")
    parser.add_argument("--no-remote", action="store_true", help="ssh の接続先を読まない")
    parser.add_argument("--stop", action="store_true", help="動いている監視を止める")
    args = parser.parse_args()

    if args.stop:
        stop()
        return

    from rich.console import Console
    from rich.live import Live

    # macOS の iTerm2 は、プロファイルの配色で 16 色の黄・水色などが淡く、ふつうの文字と見分けにくい (2026/11/24)。
    # Mac だけ、色の名前を配色に左右されない 256 色の番号に置き換える (Windows は変えない)。
    # rich.console を読み込んだときに既定のテーマが色の名前を読んで覚えているので、覚えた結果を消し、テーマの同じ名前のスタイルも作り直す
    if sys.platform == "darwin":
        import rich.color
        import rich.style
        import rich.themes
        mac_colors = dict(red=196, yellow=220, green=41, cyan=45, magenta=170, white=231)
        rich.color.ANSI_COLOR_NAMES.update(mac_colors)
        rich.color.Color.parse.cache_clear()
        rich.style.Style.parse.cache_clear()
        rich.themes.DEFAULT.styles.update({name: rich.style.Style(color=name) for name in mac_colors})

    overview = load_module("session_overview", "session-overview.py")
    local = Local(overview)
    remote = None
    if not args.no_remote:
        remote = Remote(load_module("remote_overview", "remote-overview.py"), args.remote_interval)
        remote.start()

    Calendar(overview, args.remote_interval, not args.no_remote).start()
    Reminder(overview, not args.no_remote).start()

    token = take_lock()
    console = Console()
    keys = Keys()
    keys.start()
    view = {"offset": 0}
    renderers = {"full": render, "light": light_render}
    wait_log = WaitLog()
    try:
        with Live(console=console, screen=True, auto_refresh=False) as live:
            data, next_collect = [], 0.0
            while still_owner(token):
                if time.time() >= next_collect:
                    data = local.collect()
                    next_collect = time.time() + args.interval
                result, updated = remote.snapshot() if remote else ({}, None)
                if renderers[mode] is None:
                    renderers[mode] = load_light_render()
                from rich.cells import cell_len
                view["switch_width"] = cell_len(SWITCH_TEXT[mode])
                live.update(renderers[mode](console, view, data, result, updated, args, overview, wait_log), refresh=True)
                keep_mouse(console, keys)
                # キーが押されたらすぐ描き直す。止める指示にもすぐ気づけるように、0.5 秒より長くは待たない
                keys.event.wait(max(0.05, min(0.5, next_collect - time.time())))
                keys.event.clear()
                while keys.queue:
                    key = keys.queue.pop(0)
                    if key == "quit":
                        raise KeyboardInterrupt
                    handle_key(view, key)
                    if view.pop("switch", False):
                        mode = "light" if mode == "full" else "full"
                        view["offset"] = 0
                        resize_for(mode)
    except KeyboardInterrupt:
        pass
    finally:
        console.file.write(MOUSE_OFF)
        console.file.flush()
        if keys.restore:
            keys.restore()
        if still_owner(token):
            try:
                os.remove(LOCK)
            except OSError:
                pass


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()

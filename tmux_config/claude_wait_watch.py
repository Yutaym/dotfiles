"""返事待ちの Claude Code のセッションがあるウィンドウを、tmux / psmux のユーザーオプションに書き続ける。

起動用のスクリプト（Windows: claude_wait_watch.ps1、Mac・Linux: claude_wait_watch.sh）から起動し、tmux のサーバーが止まるまで動く。
同時に 1 つだけ動く（ロックファイル）。動いている PID を ~/.claude/state/claude-wait-watch.pid に書き、起動用のスクリプトはそれを見て
すでに動いていればすぐ終わる。起動・終了の理由・例外を ~/.claude/state/claude-wait-watch.log に残す。
psmux では、ペインの中から起動したプロセスはそのウィンドウを閉じると一緒に終わるので、ps1 は WMI でペインの外に起動する（2026-12-03 に確認）。

判定は session-overview スキルの judge_waiting をそのまま使う（session-overview の表・session-observation の監視画面と同じ）:
  - sessions/*.json の status が waiting / requires_action（ツールの許可などで止まっている）
  - idle で、24 時間以内の最後の返答の最後の行が「❓ 返事待ち: …」

書き出すオプション（値が変わったときだけ書く）:
  @claude_wait_ids   " 0:3 0:6 "   … 照らし合わせ用（window-status-format でタブを赤くする）
  @claude_wait       "❓ 3·6 "      … 表示用（status-right の先頭。0 件なら空）
  @claude_intr_ids   " 0:9 "        … 作業の途中で中断したまま（session-overview の judge_interrupted）のセッションがあるウィンドウ。
                                      window-status-format でタブの文字を紫にする（2026/12/03 にユーザーが決めた）
60 秒ごとに claude_resume.py の save も呼ぶ（再起動のあとに Prefix + Ctrl-r で claude --resume するための記録）。
メニュー（Prefix + ?）用に ~/.claude/state/claude-wait-menu.conf も書く（source-file で読む）。
"""
import atexit
import datetime
import importlib.util
import os
import subprocess
import sys
import time
import traceback

INTERVAL = 5          # 調べる間隔（秒）
PROCS_TTL = 60        # プロセス一覧を取り直す間隔（秒）。Windows は 1 回 1 秒ほどかかるため
QUIT_AFTER = 3        # tmux のサーバーに続けてつながらなかったら終わる回数
RESUME_SAVE = 60      # claude_resume.py の save（再起動のあとの claude --resume 用の記録）を呼ぶ間隔（秒）

HOME = os.path.expanduser("~")
SKILL = os.path.join(HOME, ".claude", "skills", "session-overview", "scripts", "session-overview.py")
STATE_DIR = os.path.join(HOME, ".claude", "state")
LOCK = os.path.join(STATE_DIR, "claude-wait-watch.lock")
MENU = os.path.join(STATE_DIR, "claude-wait-menu.conf")
PIDFILE = os.path.join(STATE_DIR, "claude-wait-watch.pid")
LOG = os.path.join(STATE_DIR, "claude-wait-watch.log")
LOG_MAX = 256 * 1024  # これより大きくなったら、起動のときに後ろ半分だけ残す


def log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} [{os.getpid()}] {msg}\n")
    except OSError:
        pass


def trim_log():
    try:
        if os.path.getsize(LOG) > LOG_MAX:
            with open(LOG, encoding="utf-8", errors="replace") as f:
                data = f.read()[-LOG_MAX // 2:]
            with open(LOG, "w", encoding="utf-8") as f:
                f.write(data)
    except OSError:
        pass


def load_overview():
    spec = importlib.util.spec_from_file_location("session_overview", SKILL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def lock():
    """ロックを取る。ほかに動いていれば None。ファイルは開いたまま持ち続ける。"""
    os.makedirs(STATE_DIR, exist_ok=True)
    f = open(LOCK, "a+")
    try:
        if sys.platform == "win32":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def tmux(*args):
    return subprocess.run(["tmux", *args], capture_output=True, text=True, encoding="utf-8", errors="replace")


class Transcripts:
    """会話記録の最後の返答を、ファイルが変わったときだけ読み直す。"""

    def __init__(self, ov):
        self.ov, self.cache = ov, {}

    def get(self, sid):
        import glob
        paths = glob.glob(os.path.join(self.ov.CONFIG_DIR, "projects", "*", f"{sid}.jsonl"))
        if not paths:
            return None, None, None
        path = paths[0]
        try:
            st = os.stat(path)
        except OSError:
            return None, None, None
        key = (st.st_mtime_ns, st.st_size)
        hit = self.cache.get(path)
        if not hit or hit[0] != key:
            state = {}
            _, last_reply, _, last_time = self.ov.read_transcript(path, state)
            hit = (key, last_reply, last_time, state.get("interrupted"))
            self.cache[path] = hit
        return hit[1], hit[2], hit[3]


def waiting_windows(ov, procs, panes, transcripts, interrupted=None):
    """返事待ちのセッションがある tmux のウィンドウを [(セッション:番号, ウィンドウ名)] で返す（番号順）。
    interrupted に辞書を渡すと、作業の途中で中断したままのセッションがあるウィンドウを {セッション:番号: ウィンドウ名} で入れる。"""
    found = {}
    for s in ov.load_sessions(set()):
        if not ov.is_alive(s, procs):
            continue
        pid = int(s.get("pid") or 0)
        me = procs.get(pid)
        if not me or me[1] not in panes:
            continue  # tmux の外のセッション
        where = panes[me[1]]  # "セッション:番号 ウィンドウ名"
        target, _, wname = where.partition(" ")
        item = {"status": s.get("status"), "statusUpdatedAt": s.get("statusUpdatedAt") or s.get("updatedAt"),
                "lastTime": None, "lastReply": None, "interrupted": None}
        if item["status"] == "idle":
            last_reply, last_time, item["interrupted"] = transcripts.get(s.get("sessionId", ""))
            item["lastTime"] = last_time
            if last_reply:
                item["lastReply"] = {"time": last_reply[0], "text": last_reply[1],
                                     "tail": ov.tail_for_judging(last_reply[1])}
        if ov.judge_waiting(item):
            found[target] = wname
        elif interrupted is not None and ov.judge_interrupted(item):
            interrupted[target] = wname
    def order(t):
        sess, _, idx = t.rpartition(":")
        return (sess, int(idx) if idx.isdigit() else 0)
    return [(t, found[t]) for t in sorted(found, key=order)]


def label(windows):
    if not windows:
        return ""
    sessions = {t.rpartition(":")[0] for t, _ in windows}
    names = [t.rpartition(":")[2] if len(sessions) == 1 else t for t, _ in windows]
    # 色と三角は .tmux.conf の @wait_seg で付ける（psmux は三角あり、tmux は四角）
    return "❓ " + "·".join(names)


def menu_conf(windows):
    if not windows:
        return "display-message '返事待ちのウィンドウはありません'\n"
    q = lambda s: "'" + s.replace("'", "") + "'"
    items = []
    for i, (t, wname) in enumerate(windows):
        key = str(i + 1) if i < 9 else ""
        items.append(f"{q(t + ' ' + wname)} {q(key)} {q('select-window -t ' + t)}")
    return "display-menu -T '❓ 返事待ち' " + " ".join(items) + "\n"


def write_pid():
    with open(PIDFILE, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))


def remove_pid():
    try:
        with open(PIDFILE, encoding="utf-8") as f:
            if f.read().strip() == str(os.getpid()):
                os.remove(PIDFILE)
    except OSError:
        pass


def main():
    held = lock()
    if not held:
        return  # ほかに動いている
    trim_log()
    write_pid()
    atexit.register(remove_pid)
    atexit.register(lambda: log("exit"))
    if sys.platform == "win32":
        import signal
        for name in ("SIGINT", "SIGBREAK"):  # Ctrl+C などのコンソールのイベントで止まらないようにする
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), signal.SIG_IGN)
    log(f"start (python {sys.version.split()[0]}, TMUX={'set' if os.environ.get('TMUX') else 'unset'})")
    try:
        loop()
    except BaseException as e:
        log("crash: " + "".join(traceback.format_exception(type(e), e, e.__traceback__)).rstrip())
        raise


def load_resume():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "claude_resume.py")
    spec = importlib.util.spec_from_file_location("claude_resume", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def loop():
    ov = load_overview()
    resume, resume_at = load_resume(), 0.0
    transcripts = Transcripts(ov)
    procs, procs_at = {}, 0.0
    last = (None, None, None)
    misses = 0
    while True:
        try:
            alive = tmux("display", "-p", "ok").returncode == 0
        except Exception as e:
            log(f"tmux display failed: {e!r}")
            alive = False
        if not alive:
            misses += 1
            if misses >= QUIT_AFTER:
                log(f"quit: tmux server not reachable {QUIT_AFTER} times in a row")
                return
            time.sleep(INTERVAL)
            continue
        misses = 0
        try:
            panes = ov.tmux_panes()
            pids = [int(s.get("pid") or 0) for s in ov.load_sessions(set())]
            if time.time() - procs_at >= PROCS_TTL or any(p and p not in procs for p in pids):
                procs, procs_at = ov.process_table(), time.time()
            intr = {}
            windows = waiting_windows(ov, procs, panes, transcripts, intr)
            ids = " " + " ".join(t for t, _ in windows) + " " if windows else ""
            text = label(windows)
            intr_ids = " " + " ".join(sorted(intr)) + " " if intr else ""
            if (ids, text, intr_ids) != last:
                tmux("set", "-g", "@claude_wait_ids", ids)
                tmux("set", "-g", "@claude_wait", text)
                tmux("set", "-g", "@claude_intr_ids", intr_ids)
                last = (ids, text, intr_ids)
            conf = menu_conf(windows)
            try:
                with open(MENU, encoding="utf-8") as f:
                    same = f.read() == conf
            except OSError:
                same = False
            if not same:
                with open(MENU, "w", encoding="utf-8", newline="\n") as f:
                    f.write(conf)
            if time.time() - resume_at >= RESUME_SAVE:
                resume_at = time.time()
                if resume.save(alive=set(procs)):
                    log("claude-resume: saved")
        except Exception as e:  # 1 回の失敗で止まらない
            log("error: " + "".join(traceback.format_exception(type(e), e, e.__traceback__)).rstrip())
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()

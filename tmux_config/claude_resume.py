"""tmux / psmux のペインで動いている Claude Code のセッションを記録し、再起動のあとに同じペインで claude --resume で開き直す。

ウィンドウ・ペイン・作業フォルダの保存と復元は psmux-resurrect / tmux-resurrect が行う。このスクリプトは Claude Code の会話だけを受け持つ
（resurrect はペインのコマンドを「node」「claude」としか保存しないので、会話は戻らない）。2026/12/07 に作った。

使い方（uv run --no-project python claude_resume.py <save|restore>）:
  save     ~/.claude/sessions/*.json（動いている Claude Code が書く。tmux 欄が "0:@2.%6" のようにペインを指す）を読み、
           ペインの場所（セッション名:ウィンドウ番号.ペイン番号）・ウィンドウ名・会話 ID・セッション名・作業フォルダ・
           --model / --effort / --remote-control を ~/.claude/state/claude-resume.json に書く。
           Claude Code のセッションが 1 つもないときは書かない（再起動の直後に、前の記録を空で上書きしないため）。
           中身が変わったときだけ書き、前の記録を claude-resume.prev.json に残す。
           claude_wait_watch.py が 60 秒ごとに呼ぶ（psmux-continuum は resurrect の保存しか呼ばないため）。
  restore  記録の各セッションについて、同じ場所のペインがシェル（pwsh・bash など）のままで、ウィンドウ名か作業フォルダが記録と
           合うときだけ、そのペインに「cd <作業フォルダ>; claude --resume <ID> -n <名前> ...」を打ち込んで実行する。
           その会話がもう動いているとき・ペインで別のものが動いているときは何もしない。
           打ち込む前に、claude --version が通るまで待つ（3 秒おき、最長 120 秒。npm 版の自動更新中に claude.exe が
           ない時間があり、復元と重なると全部失敗するため。2026-12-18 に足した）。
           resurrect の復元のあとに呼ぶ（psmux: resurrect_restore.ps1、tmux: @resurrect-hook-post-restore-all）。
           再起動前の記録（下の preboot）がまだ復元されていなければ、そちらを使い、使ったら「復元済み」にする。
  prepare  再起動前の resurrect の保存がまだ復元されていなければ、resurrect の last をその写しに向ける（復元の前に呼ぶ。
           psmux: resurrect_restore.ps1、tmux: @resurrect-hook-pre-restore-all）。restore が last を元に戻す。
  dismiss  再起動前の記録を復元せずに「復元済み」にし、ステータスバーの知らせを消す。
  status   再起動前の記録の状態を表示する。

再起動前の記録を取っておく（preboot。2026/12/07 にユーザーが決めた）:
  再起動のあとに作業を始めると、resurrect の自動保存（15 分ごと）で last が、save（60 秒ごと）で claude-resume.json と
  .prev.json が、再起動後の状態で上書きされ、Prefix + Ctrl-r で再起動前に戻せなくなる（2026-12-07 に起きた）。
  そこで save・prepare・restore のたびに、tmux / psmux のサーバーの起動時刻（いちばん古いセッションの作成時刻）を調べ、
  前と変わっていたら（再起動・サーバーの終了のあと）、その時刻より前に書かれた記録を ~/.claude/state/preboot/ に写す
  （起動ごとに 1 回。claude-resume.json か .prev.json のうち起動前のもの、resurrect の保存のうち起動前で最新のもの）。
  写したものがまだ復元されていなければ、ステータスバーに「未復元」の帯を出す（@restore_pending。.tmux.conf の @restore_seg）。

psmux の注意: -t の「セッション名:ウィンドウ番号.ペイン番号」はずれたり can't find pane になったりする（90_Wiki の
psmux-pane-target-index）。キーを送るペインは、復元のときに list-panes で調べ直した %ペインID で指す。ウィンドウは「セッション名:番号」で指す。
"""
import glob
import json
import os
import shlex
import shutil
import subprocess
import sys
import time

HOME = os.path.expanduser("~")
CONFIG_DIR = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(HOME, ".claude")
STATE_DIR = os.path.join(HOME, ".claude", "state")
RECORD = os.environ.get("CLAUDE_RESUME_RECORD") or os.path.join(STATE_DIR, "claude-resume.json")  # 試験用に差し替えられる
PREV = os.path.join(STATE_DIR, "claude-resume.prev.json")
PREBOOT_DIR = os.path.join(STATE_DIR, "preboot")
PREBOOT_INFO = os.path.join(PREBOOT_DIR, "info.json")
PENDING_TEXT = "⚠ 未復元 Prefix+C-r"
SHELLS = {"pwsh", "powershell", "cmd", "bash", "zsh", "sh", "fish", "dash", "ksh", "-bash", "-zsh", "-sh"}
FLAG_CACHE = {}  # {pid: [フラグ]}（コマンドラインを取るのは Windows では遅いので、PID ごとに 1 回だけ）


def tmux(*args):
    return subprocess.run(["tmux", *args], capture_output=True, text=True, encoding="utf-8", errors="replace")


def panes():
    """{pane_id: {target, session, window, pane, window_name, command, path}}"""
    fmt = "\t".join(["#{pane_id}", "#{session_name}", "#{window_index}", "#{pane_index}",
                     "#{window_name}", "#{pane_current_command}", "#{pane_current_path}"])
    out = {}
    for line in tmux("list-panes", "-a", "-F", fmt).stdout.splitlines():
        p = line.split("\t")
        if len(p) < 7:
            continue
        out[p[0]] = {"id": p[0], "target": f"{p[1]}:{p[2]}.{p[3]}", "session": p[1], "window": p[2], "pane": p[3],
                     "window_name": p[4], "command": p[5], "path": p[6]}
    return out


def pid_alive(pid):
    if pid <= 0:
        return False
    if sys.platform == "win32":
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"], capture_output=True, text=True, errors="replace")
        return f'"{pid}"' in r.stdout
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def cmdline(pid):
    try:
        if sys.platform == "win32":
            r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                                f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine"],
                               capture_output=True, text=True, errors="replace")
            return r.stdout.strip()
        return subprocess.run(["ps", "-p", str(pid), "-o", "args="], capture_output=True, text=True, errors="replace").stdout.strip()
    except OSError:
        return ""


def flags(pid):
    """起動したときの --model / --effort / --remote-control を引き継ぐ（-n・--resume は記録から付け直す）。"""
    if pid in FLAG_CACHE:
        return FLAG_CACHE[pid]
    try:
        words = shlex.split(cmdline(pid), posix=(sys.platform != "win32"))
    except ValueError:
        words = []
    words = [w.strip('"') for w in words]
    out = []
    for i, w in enumerate(words):
        if w in ("--model", "--effort") and i + 1 < len(words):
            out += [w, words[i + 1]]
        elif w.startswith(("--model=", "--effort=")):
            out.append(w)
        elif w == "--remote-control":
            out.append(w)
    FLAG_CACHE[pid] = out
    return out


def live_sessions(alive=None):
    """動いている Claude Code（tmux の中の対話のもの）の sessions/*.json。alive: 生きている PID の集合（なければ 1 つずつ調べる）。"""
    out = []
    for path in glob.glob(os.path.join(CONFIG_DIR, "sessions", "*.json")):
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        pid = int(d.get("pid") or 0)
        if not d.get("sessionId") or not d.get("tmux") or d.get("kind", "interactive") != "interactive":
            continue
        if not (pid in alive if alive is not None else pid_alive(pid)):
            continue
        out.append(d)
    return out


# ---- 再起動前の記録（preboot） ----

def server_started():
    """tmux / psmux のサーバーの起動時刻（いちばん古いセッションの作成時刻、UNIX 秒）。取れなければ None。"""
    vals = []
    for line in tmux("list-sessions", "-F", "#{session_created}").stdout.split():
        try:
            vals.append(int(line))
        except ValueError:
            pass
    return min(vals) if vals else None


def resurrect_dir():
    d = tmux("show-options", "-gqv", "@resurrect-dir").stdout.strip()
    if d:
        return os.path.expanduser(d.replace("$HOME", HOME))
    if sys.platform == "win32":
        return os.path.join(HOME, ".psmux", "resurrect")
    old = os.path.join(HOME, ".tmux", "resurrect")
    if os.path.isdir(old):
        return old
    return os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local", "share"), "tmux", "resurrect")


def resurrect_files(d):
    pat = "psmux_resurrect_*.json" if sys.platform == "win32" else "tmux_resurrect_*.txt"
    return glob.glob(os.path.join(d, pat))


def read_last(d):
    """resurrect の last が指すファイル（psmux: パスを書いたテキスト、tmux: シンボリックリンク）。"""
    last = os.path.join(d, "last")
    try:
        if sys.platform == "win32":
            with open(last, encoding="utf-8-sig") as f:
                return f.read().strip()
        t = os.readlink(last)
        return t if os.path.isabs(t) else os.path.join(d, t)
    except OSError:
        return None


def write_last(d, target):
    last = os.path.join(d, "last")
    if sys.platform == "win32":
        with open(last, "w", encoding="utf-8") as f:
            f.write(target)
        return
    tmp = last + ".tmp"
    if os.path.lexists(tmp):
        os.remove(tmp)
    os.symlink(target, tmp)
    os.replace(tmp, last)


def load_info():
    try:
        with open(PREBOOT_INFO, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def write_info(info):
    os.makedirs(PREBOOT_DIR, exist_ok=True)
    tmp = PREBOOT_INFO + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(info, f, ensure_ascii=False, indent=1)
    os.replace(tmp, PREBOOT_INFO)


def snapshot():
    """サーバーが起動し直していたら、起動より前の記録を preboot に写す（起動ごとに 1 回）。info を返す。"""
    start = server_started()
    info = load_info()
    if start is None or (info and abs(info.get("server_started", 0) - start) < 60):
        return info
    new = {"server_started": start, "created": time.strftime("%Y-%m-%d %H:%M:%S"), "restored": False,
           "claude": None, "resurrect": None, "last_before": None}
    os.makedirs(PREBOOT_DIR, exist_ok=True)
    for src in (RECORD, PREV):  # RECORD が起動後に書かれていれば、.prev.json が起動前のものかもしれない
        if os.path.exists(src) and os.path.getmtime(src) < start:
            dst = os.path.join(PREBOOT_DIR, "claude-resume.json")
            shutil.copy2(src, dst)
            new["claude"] = dst
            break
    d = resurrect_dir()
    old = [f for f in resurrect_files(d) if os.path.getmtime(f) < start]
    if old:
        src = max(old, key=os.path.getmtime)
        for f in glob.glob(os.path.join(PREBOOT_DIR, "*_resurrect_*")):
            os.remove(f)
        dst = os.path.join(PREBOOT_DIR, os.path.basename(src))
        shutil.copy2(src, dst)
        new["resurrect"] = dst
    if not (new["claude"] or new["resurrect"]):
        new["restored"] = True  # 戻すものがない
    write_info(new)
    return new


def pending(info):
    return bool(info and not info.get("restored") and (info.get("claude") or info.get("resurrect")))


def mark(info):
    """ステータスバーの「未復元」の帯（@restore_pending）を出す・消す。"""
    if pending(info):
        tmux("set", "-g", "@restore_pending", PENDING_TEXT)
    else:
        tmux("set", "-gu", "@restore_pending")


def prepare():
    info = snapshot()
    if not pending(info) or not info.get("resurrect") or not os.path.exists(info["resurrect"]):
        return
    d = resurrect_dir()
    cur = read_last(d)
    if cur and not same_path(cur, info["resurrect"]):
        info["last_before"] = cur
        write_info(info)
    write_last(d, info["resurrect"])
    print(f"claude-resume: resurrect の last を再起動前の保存（{os.path.basename(info['resurrect'])}）に向けた")


def finish(info):
    """復元済みにし、prepare で向けた last を元に戻す。"""
    if not info:
        return
    if info.get("last_before") and os.path.exists(info["last_before"]):
        d = resurrect_dir()
        if same_path(read_last(d) or "", info.get("resurrect") or ""):
            write_last(d, info["last_before"])
    info["restored"] = True
    info["restoredAt"] = time.strftime("%Y-%m-%d %H:%M:%S")
    write_info(info)
    mark(info)


def status():
    info = snapshot()
    print(json.dumps(info, ensure_ascii=False, indent=1) if info else "preboot: 記録なし")
    print("未復元" if pending(info) else "未復元のものはない")


def save(alive=None):
    mark(snapshot())  # 上書きする前に、再起動前の記録を取っておく
    sessions = live_sessions(alive)
    if not sessions:
        return False
    pmap = panes()
    entries = []
    for d in sessions:
        pane_id = d["tmux"].rpartition(".")[2]  # "0:@2.%6" → "%6"
        p = pmap.get(pane_id)
        if not p:
            continue
        entries.append({"target": p["target"], "session": p["session"], "window": p["window"], "pane": p["pane"],
                        "window_name": p["window_name"], "sessionId": d["sessionId"], "name": d.get("name") or "",
                        "cwd": d.get("cwd") or p["path"], "flags": flags(int(d.get("pid") or 0))})
    if not entries:
        return False
    entries.sort(key=lambda e: (e["session"], int(e["window"]) if e["window"].isdigit() else 0,
                                int(e["pane"]) if e["pane"].isdigit() else 0))
    try:
        with open(RECORD, encoding="utf-8") as f:
            old = json.load(f)
        if old.get("entries") == entries:
            return False
    except (OSError, ValueError):
        old = None
    os.makedirs(STATE_DIR, exist_ok=True)
    if old is not None:
        os.replace(RECORD, PREV)
    tmp = RECORD + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"savedAt": time.strftime("%Y-%m-%d %H:%M:%S"), "entries": entries}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, RECORD)
    return True


def quote(s):
    return "'" + s.replace("'", "''") + "'" if sys.platform == "win32" else shlex.quote(s)


def same_path(a, b):
    n = lambda s: os.path.normcase(os.path.normpath(s or "")).rstrip("\\/")
    return n(a) == n(b)


def claude_ready():
    """claude が実際に起動できるか（claude --version が通るか）。"""
    exe = shutil.which("claude")  # 更新中は npm の shim ごと消えることもあるので、毎回探し直す
    if not exe:
        return False
    try:
        return subprocess.run([exe, "--version"], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def wait_claude(timeout=120, interval=3):
    """claude が起動できるようになるまで待つ。起動できれば True。
    npm 版の claude は、自動更新のあいだ bin/claude.exe がない時間がある（2026-12-18 に約 27 秒。復元と重なり
    claude --resume が「claude.exe は認識されません」で全部失敗した。90_Wiki の psmux-plugins-installed）。"""
    end = time.time() + timeout
    shown = False
    while not claude_ready():
        if time.time() >= end:
            return False
        if not shown:
            tmux("display-message", "claude-resume: claude を起動できません（更新中？）。起動できるまで待ちます")
            print("claude-resume: claude を起動できないので待つ", flush=True)
            shown = True
        time.sleep(interval)
    return True


def eligible(e, p, running):
    """そのペインに claude --resume を打ち込んでよいか。"""
    cmd = (p or {}).get("command", "").lower().removesuffix(".exe")
    return bool(e["sessionId"] not in running and p and cmd in SHELLS and (
        p["window_name"] == e["window_name"] or same_path(p["path"], e["cwd"])))


def restore():
    info = snapshot()
    use_preboot = pending(info) and info.get("claude") and os.path.exists(info["claude"])
    src = info["claude"] if use_preboot else RECORD
    try:
        with open(src, encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        if pending(info):
            finish(info)
        tmux("display-message", "claude-resume: 記録がありません")
        return
    entries = rec.get("entries", [])
    running = {d["sessionId"] for d in live_sessions()}
    by_target = {p["target"]: p for p in panes().values()}
    ready = True
    if any(eligible(e, by_target.get(e["target"]), running) for e in entries):
        ready = wait_claude()
        running = {d["sessionId"] for d in live_sessions()}  # 待つあいだに変わったかもしれないので調べ直す
        by_target = {p["target"]: p for p in panes().values()}
    done, skipped = [], []
    for e in entries:
        label = e.get("name") or e["sessionId"][:8]
        p = by_target.get(e["target"])
        if not eligible(e, p, running):
            skipped.append(label)
            continue
        args = ["claude", "--resume", e["sessionId"]] + (["-n", e["name"]] if e.get("name") else []) + e.get("flags", [])
        line = f"cd {quote(e['cwd'])}; " + " ".join(quote(a) if any(c in a for c in " '\"$;&|") else a for a in args)
        tmux("send-keys", "-t", p["id"], "-l", line)
        tmux("send-keys", "-t", p["id"], "Enter")
        if e.get("window_name") and p["window_name"] != e["window_name"]:
            tmux("rename-window", "-t", f"{e['session']}:{e['window']}", e["window_name"])
        done.append(label)
        time.sleep(0.3)
    if pending(info):
        finish(info)
    msg = ("claude-resume（再起動前の記録）: " if use_preboot else "claude-resume: ") + f"{len(done)} 件を再開" + (f"（{', '.join(done)}）" if done else "")
    if skipped:
        msg += f"、{len(skipped)} 件は対象外"
    if not ready:
        msg += "（claude を 120 秒待っても起動できなかった。起動できるようになったら打ち直す）"
    tmux("display-message", msg)
    print(msg)


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    if what == "save":
        print("saved" if save() else "unchanged")
    elif what == "restore":
        restore()
    elif what == "prepare":
        prepare()
    elif what == "dismiss":
        finish(snapshot())
        print("preboot: 復元済みにした")
    elif what == "status":
        status()
    else:
        print(__doc__)
        sys.exit(2)

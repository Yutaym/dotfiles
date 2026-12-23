"""セッション番号 (SNo) を、今のウィンドウ番号 (WNo) にそろえ直す。

使い方:
    uv run --no-project python reset-session-number.py [--dry-run]

番号の表 ~/.claude/session-numbers.json (session-overview スキルの session_numbers が使うもの) を書き換える。
- このマシンの tmux (psmux) の、今の tmux セッションのウィンドウにいる Claude のセッション: SNo = WNo。
  同じウィンドウに Claude が 2 つ以上いるときは、先に起動したものだけを WNo にする。
- ssh 先のセッション (鍵が「接続先|sessionId」): その接続先の ssh ウィンドウ (@ssh_host の付いたペイン) が 1 つだけで、
  表にあるその接続先の番号も 1 つだけのときに限り、そのウィンドウの WNo にする。
- それ以外 (tmux の外・ほかの tmux セッション・そろえられなかったもの): 今の番号がそろえた番号とぶつからなければそのまま、
  ぶつかれば空いている一番小さい番号に振り直す。
- 終わったセッションの番号は表から消す (session_numbers と同じ)。
このあと新しく起動したセッションには、今までどおり空いている一番小さい番号が振られる (WNo とずれることがある)。
"""

import argparse
import datetime
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys

# バックグラウンドの「tmux (0:2/Bg 名前)」は、元のウィンドウの番号を使わせないので一致させない
LOC_RE = re.compile(r"^tmux \(([^:]+):(\d+)(?: (.*))?\)$")


def load_module(name, path):
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def overview_dir():
    return os.path.join(os.path.expanduser("~"), ".claude", "skills", "session-overview", "scripts")


def tmux_session():
    """今の tmux セッションの名前。tmux の外なら None。"""
    if not os.environ.get("TMUX") or not shutil.which("tmux"):
        return None
    r = subprocess.run(["tmux", "display-message", "-p", "#{session_name}"],
                       capture_output=True, text=True, errors="replace")
    return r.stdout.strip() or None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="書き換えずに、変わる番号だけを出す")
    args = parser.parse_args()

    ov = load_module("session_overview", os.path.join(overview_dir(), "session-overview.py"))
    remote = load_module("remote_overview", os.path.join(overview_dir(), "remote-overview.py"))

    try:
        with open(ov.NUMBERS, encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        old = {}

    procs, panes = ov.process_table(), ov.tmux_panes()
    current = tmux_session()
    alive = [s for s in ov.load_sessions(set()) if ov.is_alive(s, procs) and s.get("sessionId")]
    alive.sort(key=lambda s: s.get("startedAt", 0))

    now = int(datetime.datetime.now().timestamp())
    target = {}   # {鍵: そろえた番号}
    label = {}    # {鍵: 表示名}
    notes = []
    for s in alive:
        sid = s["sessionId"]
        label[sid] = s.get("name") or sid
        m = LOC_RE.match(ov.location(int(s.get("pid") or 0), procs, panes))
        if not m or m.group(1) != current:
            continue
        wno = int(m.group(2))
        if wno in target.values():
            notes.append(f"{label[sid]}: WNo{wno} にはほかの Claude が先にいるので、空いている番号にする")
            continue
        target[sid] = wno

    # ssh 先: 接続先ごとの ssh ウィンドウと、表にある番号が 1 対 1 のときだけそろえる
    remote_keys = {}
    for key in old:
        if "|" in key and now - old[key].get("seen", 0) <= ov.NUMBER_TTL:
            remote_keys.setdefault(key.split("|", 1)[0], []).append(key)
    for host, windows in remote.ssh_hosts().items():
        keys = remote_keys.get(host, [])
        mine = [w for w in windows if w.split(":", 1)[0] == current]
        if len(mine) == 1 and len(keys) == 1:
            wno = int(mine[0].split(":", 1)[1].split(" ", 1)[0])
            if wno in target.values():
                notes.append(f"{host} のセッション: WNo{wno} にはほかの Claude がいるので、そろえない")
                continue
            target[keys[0]] = wno
            label[keys[0]] = f"{host} のセッション ({mine[0].split(' ', 1)[-1]})"
        elif keys:
            notes.append(f"{host}: ssh ウィンドウ {len(mine)} 個・表の番号 {len(keys)} 個で対応が決まらないので、そろえない")
    for host, keys in remote_keys.items():
        for key in keys:
            label.setdefault(key, f"{host} のセッション ({key.split('|', 1)[1][:8]})")

    # 残り: 生きているこのマシンのセッションと、ssh 先の番号 (生死は分からないので残す。古いものは TTL で消える)
    rest = [s["sessionId"] for s in alive if s["sessionId"] not in target]
    rest += [k for k in old if "|" in k and k not in target and now - old[k].get("seen", 0) <= ov.NUMBER_TTL]
    new = {k: {"no": n, "seen": now} for k, n in target.items()}
    used = set(target.values())
    for key in rest:
        no = old.get(key, {}).get("no")
        if no is None or no in used:
            no = 1
            while no in used:
                no += 1
        used.add(no)
        new[key] = {"no": no, "seen": old.get(key, {}).get("seen", now) if key in old else now}

    rows = []
    for key in sorted(new, key=lambda k: new[k]["no"]):
        before = old.get(key, {}).get("no")
        after = new[key]["no"]
        mark = "" if before == after else " ←変更"
        how = "WNo にそろえた" if key in target else "そろえられない (tmux の外など)"
        rows.append(f"| {after} | {before if before is not None else '-'} | {label.get(key, key)} | {how}{mark} |")
    print("| SNo (新) | SNo (前) | セッション | 扱い |")
    print("|---|---|---|---|")
    print("\n".join(rows))
    dropped = [k for k in old if k not in new]
    if dropped:
        print(f"\n表から消した番号 (終わったセッション): {', '.join(str(old[k]['no']) for k in dropped)}")
    for n in notes:
        print(f"- {n}")

    if args.dry_run:
        print("\n(--dry-run: 書き換えていない)")
        return
    tmp = f"{ov.NUMBERS}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(new, f)
    os.replace(tmp, ov.NUMBERS)
    print(f"\n書き換えた: {ov.NUMBERS}")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()

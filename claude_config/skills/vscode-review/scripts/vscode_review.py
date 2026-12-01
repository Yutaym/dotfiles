"""プロジェクトの .claude/settings.local.json に「編集のときは必ず承認を求める」ask ルールを足す・消す。

使い方:
  uv run --no-project python vscode_review.py on|off|status [--dir <プロジェクトのフォルダ>]

- on: permissions.ask に Edit(**) と Write(**) を足す（auto モードのままでも編集のたびに承認を求め、
  /ide でつないだ VS Code に差分が開く）。
- off: このスクリプトが足す 2 つだけを消す。ほかのルールは残す。空になった ask・permissions は消す。
- status: 今の状態と、このフォルダを開いている VS Code（~/.claude/ide/*.lock）があるかを表示する。
- 書き換える前に、元のファイルを ~/.claude/backups/vscode-review/ に控える。
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

RULES = ["Edit(**)", "Write(**)"]
HOME = Path.home()
BACKUP_DIR = HOME / ".claude" / "backups" / "vscode-review"
IDE_DIR = HOME / ".claude" / "ide"


def settings_path(project: Path) -> Path:
    return project / ".claude" / "settings.local.json"


def load(path: Path) -> dict:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise SystemExit(f"error: {path} の中身が JSON のオブジェクトではない")
    return data


def backup(path: Path, project: Path) -> Path | None:
    if not path.exists():
        return None
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dst = BACKUP_DIR / f"{project.name}-settings.local.json.{stamp}"
    shutil.copy2(path, dst)
    return dst


def save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def is_on(data: dict) -> bool:
    ask = data.get("permissions", {}).get("ask", [])
    return all(r in ask for r in RULES)


def ide_windows(project: Path) -> list[str]:
    """このフォルダを含むワークスペースを開いている IDE の lock ファイルを探す。"""
    found = []
    proj = str(project.resolve()).lower().replace("/", "\\")
    for lock in sorted(IDE_DIR.glob("*.lock")):
        try:
            j = json.loads(lock.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for ws in j.get("workspaceFolders", []):
            w = str(ws).lower().replace("/", "\\").rstrip("\\")
            if proj == w or proj.startswith(w + "\\"):
                found.append(f"{lock.name}（{j.get('ideName', '?')}: {ws}）")
    return found


def git_warning(project: Path, path: Path) -> str | None:
    """git のリポジトリで settings.local.json が無視されていなければ注意を返す。"""
    try:
        inside = subprocess.run(
            ["git", "-C", str(project), "rev-parse", "--is-inside-work-tree"],
            capture_output=True, text=True,
        )
        if inside.returncode != 0:
            return None
        ignored = subprocess.run(
            ["git", "-C", str(project), "check-ignore", "-q", str(path)],
            capture_output=True, text=True,
        )
    except FileNotFoundError:
        return None
    if ignored.returncode != 0:
        return "note: .claude/settings.local.json は git で無視されていない（コミットしないよう注意。.gitignore に足すかはユーザーに確かめる）"
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["on", "off", "status"])
    ap.add_argument("--dir", default=".", help="プロジェクトのフォルダ（既定: 今のフォルダ）")
    a = ap.parse_args()

    project = Path(a.dir).resolve()
    path = settings_path(project)
    data = load(path)

    if a.action == "status":
        print(f"project: {project}")
        print(f"settings: {path}{'' if path.exists() else '（なし）'}")
        print(f"review: {'on' if is_on(data) else 'off'}")
    elif a.action == "on":
        if is_on(data):
            print(f"review: on（変更なし） {path}")
        else:
            b = backup(path, project)
            perms = data.setdefault("permissions", {})
            ask = perms.setdefault("ask", [])
            for r in RULES:
                if r not in ask:
                    ask.append(r)
            save(path, data)
            print(f"review: on（{', '.join(RULES)} を ask に足した） {path}")
            if b:
                print(f"backup: {b}")
    else:  # off
        if not any(r in data.get("permissions", {}).get("ask", []) for r in RULES):
            print(f"review: off（変更なし） {path}")
        else:
            b = backup(path, project)
            perms = data["permissions"]
            perms["ask"] = [r for r in perms["ask"] if r not in RULES]
            if not perms["ask"]:
                del perms["ask"]
            if not perms:
                del data["permissions"]
            save(path, data)
            print(f"review: off（{', '.join(RULES)} を ask から消した） {path}")
            if b:
                print(f"backup: {b}")

    wins = ide_windows(project)
    if wins:
        print("ide: このフォルダを開いている IDE あり → " + " / ".join(wins))
    else:
        print("ide: このフォルダを開いている IDE なし（VS Code でこのフォルダか親フォルダを開き、/ide でつなぐ）")
    if path.exists():
        w = git_warning(project, path)
        if w:
            print(w)
    return 0


if __name__ == "__main__":
    sys.exit(main())

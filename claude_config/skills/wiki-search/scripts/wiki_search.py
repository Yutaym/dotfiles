#!/usr/bin/env python3
"""90_Wiki（WIKI_DIR）と vault のノートをまとめて探し、候補を点数順に短く返す（wiki-search スキルの道具）。

探すもの（--scope all のとき）:
  - 90_Wiki の各ファイル: ファイル名・frontmatter（type・tags）・最初の見出し・フォルダの INDEX.md の説明・本文
  - private/: 候補には出すが、本文の抜き出しは出さない（中身は必要なときにファイルを開く）
  - vault-notes/（vault のノートの目次、自動生成）: 1 行 1 ノートの行
  - vault の 90_Wiki 以外のノート: ファイル名・本文
外すもの: .git/ .obsidian/ .trash/ .sync-*（同期の管理ファイル）

使い方:
  uv run --no-project python wiki_search.py <語> [<語> ...] [--type T] [--folder F] [--scope wiki|vault|all] [--limit N] [--any]
  語をすべて含むものを先に、一部だけ含むものを後ろに出す。--any で点数だけの順にする。
  全角半角・大文字小文字・空白・ハイフン・語尾の長音の違いは無視し、同義語の表（90_Wiki/vault/search-synonyms.md）の語も探す。
  WIKI_DIR / VAULT_DIR の環境変数があればそれを使う（既定 ~/vaults/90_Wiki、~/vaults）。
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import unicodedata
from pathlib import Path

SKIP_DIRS = {".git", ".obsidian", ".trash", "node_modules"}
W = {"name": 6, "tags": 5, "title": 4, "index": 3, "type": 2, "body": 1}
SYNONYMS = "vault/search-synonyms.md"  # 同義語の表（90_Wiki の中。1 行 1 組、`,` 区切り）
BODY_CAP = 5  # 本文の一致は 1 語あたりこの回数まで数える


def expand(p: str) -> Path:
    return Path(os.path.expanduser(p)).resolve()


def read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def frontmatter(text: str) -> tuple[dict, str]:
    """(frontmatter の辞書, 本文) を返す。tags は文字列のリスト。"""
    fm: dict = {}
    m = re.match(r"\A---\r?\n(.*?)\r?\n---\r?\n", text, re.S)
    if not m:
        return fm, text
    body = text[m.end():]
    key = None
    for line in m.group(1).splitlines():
        kv = re.match(r"^([A-Za-z_]+):\s*(.*)$", line)
        if kv:
            key, val = kv.group(1), kv.group(2).strip()
            if val.startswith("[") and val.endswith("]"):
                fm[key] = [v.strip().strip("'\"") for v in val[1:-1].split(",") if v.strip()]
            elif val:
                fm[key] = val.strip("'\"")
            else:
                fm[key] = []
        elif key and re.match(r"^\s*-\s+", line) and isinstance(fm.get(key), list):
            fm[key].append(re.sub(r"^\s*-\s+", "", line).strip())
    return fm, body


def title_of(body: str) -> str:
    m = re.search(r"^#\s+(.+)$", body, re.M)
    return m.group(1).strip() if m else ""


def index_descs(folder: Path) -> dict[str, str]:
    """フォルダの INDEX.md から {ファイル名: 説明} を作る。"""
    out: dict[str, str] = {}
    for line in read(folder / "INDEX.md").splitlines():
        m = re.match(r"^\s*-\s+(?:`([^`]+\.md)`|\[([^\]]+\.md)\]\([^)]*\))\s*[—-]+\s*(.*)$", line)
        if m:
            out[Path(m.group(1) or m.group(2)).name] = m.group(3).strip()
    return out


def walk_md(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".sync-")]
        for f in filenames:
            if f.endswith(".md") and not f.startswith(".sync-"):
                yield Path(dirpath) / f


SMALL_KANA = str.maketrans("ァィゥェォッャュョヮ", "アイウエオツヤユヨワ")
_LONG = re.compile(r"(?<=[ァ-ヺ])ー(?![ァ-ヺー])")   # 語尾の長音（プリンター → プリンタ）
_SEP = re.compile(r"[\s\-_‐–]+")
_CHUNK = re.compile(r"[a-z0-9.+/#]+|[ァ-ヺー]+|[一-龥々]+[ぁ-ん]?")


def low(s: str) -> str:
    """全角半角・大文字小文字・語尾の長音・小書きのカナをそろえる。"""
    return _LONG.sub("", unicodedata.normalize("NFKC", s).lower()).translate(SMALL_KANA)


def norm(s: str) -> str:
    """low に加えて、空白・ハイフン・アンダースコアを除く。"""
    return _SEP.sub("", low(s))


def load_synonyms(wiki: Path) -> list[list[str]]:
    groups = []
    for line in read(wiki / SYNONYMS).splitlines():
        if line.startswith("- ") and "," in line:
            g = [norm(x) for x in line[2:].split(",")]
            groups.append([x for x in g if x])
    return groups


class Term:
    """探す語 1 つ。そのまま（重み 1）→ 同義語（0.8）→ 文字の種類で分けた語がすべてある（0.4）の順に見る。"""

    def __init__(self, raw: str, groups: list[list[str]]):
        self.raw = raw
        n = norm(raw)
        self.main = n
        syn: list[str] = []
        for g in groups:
            if n in g:
                syn += g
        for g in groups:  # 語の一部が同義語のとき（クロームリモートデスクトップ → chrome…）
            for x in g:
                if len(x) >= 3 and x != n and x in n:
                    syn += [n.replace(x, y) for y in g if y != x and x not in y]
        self.syn = [x for x in dict.fromkeys(syn) if x != n]
        parts = [c for c in _CHUNK.findall(low(raw)) if len(c) >= 2]
        self.parts: list[list[str]] = []
        for c in parts:
            if c != n or re.search(r"[ぁ-ん]$", c):
                alts = [c] + [y for g in groups if c in g for y in g]
                self.parts.append(alts)
        self.weak = bool(self.parts)

    def _count(self, hay: tuple[str, str], x: str) -> float:
        """短い英数字の語は、別の単語の途中（time の ime など）だけなら 0.2 回と数える。"""
        text, squeezed = hay
        c = squeezed.count(x)
        if c and len(x) <= 4 and x.isascii() and x.isalnum():
            b = len(re.findall(r"(?<![a-z0-9])" + re.escape(x), text))
            return b if b else 0.2
        return c

    def score(self, fields: dict[str, tuple[str, str]]) -> float:
        def one(x: str) -> float:
            s = 0.0
            for k, v in fields.items():
                c = self._count(v, x)
                if c:
                    s += W[k] * (min(c, BODY_CAP) if k == "body" else min(c, 1))
            return s
        best = one(self.main)
        if self.syn:
            best = max(best, 0.8 * max(one(x) for x in self.syn))
        if not best and self.weak:
            each = [max(one(x) for x in alts) for alts in self.parts]
            if all(each):
                best = 0.4 * sum(each) / len(each)
        return best


def score_fields(terms, fields: dict[str, str]) -> tuple[float, int]:
    """(点数, 一致した語の数) を返す。"""
    f = {k: (low(v), norm(v)) for k, v in fields.items()}
    got = [t.score(f) for t in terms]
    return sum(got), sum(1 for s in got if s)


def snippet(body: str, terms) -> str:
    words = [w for t in terms for w in [t.main, *t.syn]]
    for line in body.splitlines():
        n = norm(line)
        if any(w in n for w in words) and not line.startswith("#"):
            s = re.sub(r"\s+", " ", line).strip(" -*")
            return s[:110] + ("…" if len(s) > 110 else "")
    return ""


def main() -> int:
    ap = argparse.ArgumentParser(description="90_Wiki と vault のノートを探す")
    ap.add_argument("terms", nargs="+")
    ap.add_argument("--type", help="research / troubleshooting / setup / rule / record")
    ap.add_argument("--folder", help="90_Wiki のフォルダ名（例: claude-code）")
    ap.add_argument("--scope", choices=["wiki", "vault", "all"], default="all")
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--any", action="store_true", help="どれかの語を含めば候補にする（既定はすべて含む）")
    a = ap.parse_args()

    wiki = expand(os.environ.get("WIKI_DIR", "~/vaults/90_Wiki"))
    vault = expand(os.environ.get("VAULT_DIR", "~/vaults"))
    if not wiki.is_dir():
        print(f"WIKI_DIR がありません: {wiki}", file=sys.stderr)
        return 2
    groups = load_synonyms(wiki)
    terms = [Term(t, groups) for t in a.terms]
    results = []  # (点数, 種類, 表示パス, 補足, 抜き出し, 一致した語の数)

    if a.scope in ("wiki", "all"):
        descs_cache: dict[Path, dict[str, str]] = {}
        for p in walk_md(wiki):
            rel = p.relative_to(wiki).as_posix()
            top = rel.split("/", 1)[0]
            if p.name == "INDEX.md" or top == "vault-notes" or rel == SYNONYMS:
                continue
            if a.folder and top != a.folder:
                continue
            text = read(p)
            fm, body = frontmatter(text)
            ftype = fm.get("type", "") if isinstance(fm.get("type"), str) else ""
            if a.type and ftype != a.type:
                continue
            descs = descs_cache.setdefault(p.parent, index_descs(p.parent))
            is_private = top == "private"
            fields = {
                "name": p.stem,
                "tags": " ".join(fm.get("tags", []) if isinstance(fm.get("tags"), list) else []),
                "title": title_of(body),
                "index": descs.get(p.name, ""),
                "type": ftype,
                "body": body,
            }
            sc, hit = score_fields(terms, fields)
            if not sc:
                continue
            info = " ".join(x for x in [f"[{ftype}]" if ftype else "", fm.get("updated", "") if isinstance(fm.get("updated"), str) else ""] if x)
            desc = descs.get(p.name) or title_of(body)
            snip = "" if is_private else snippet(body, terms)
            results.append((sc, "wiki" + ("(private)" if is_private else ""), f"90_Wiki/{rel}", f"{info} {desc}".strip(), snip, hit))

        # vault-notes（vault のノートの目次）の行
        vn = wiki / "vault-notes"
        if vn.is_dir() and not a.folder and not a.type:
            for p in walk_md(vn):
                if p.name == "INDEX.md":
                    continue
                for line in read(p).splitlines():
                    m = re.match(r"^\s*-\s+\[\[([^\]]+)\]\]\s*(.*)$", line)
                    if not m:
                        continue
                    sc, hits = score_fields(terms, {"index": line})
                    if hits:
                        results.append((sc, "vault-notes", f"[[{m.group(1)}]]", m.group(2).strip(" —-")[:110], f"目次: 90_Wiki/{p.relative_to(wiki).as_posix()}", hits))

    if a.scope in ("vault", "all") and not a.folder and not a.type:
        for p in walk_md(vault):
            try:
                p.relative_to(wiki)
                continue  # 90_Wiki は上で探した
            except ValueError:
                pass
            text = read(p)
            fm, body = frontmatter(text)
            fields = {
                "name": p.stem,
                "tags": " ".join(fm.get("tags", []) if isinstance(fm.get("tags"), list) else []),
                "title": title_of(body),
                "body": body,
            }
            sc, hit = score_fields(terms, fields)
            if sc:
                rel = p.relative_to(vault).as_posix()
                results.append((sc, "vault", rel, title_of(body)[:80], snippet(body, terms), hit))

    # すべての語に当たったものを先に、一部の語だけに当たったものを後ろに出す（--any は点数だけで並べる）
    results.sort(key=lambda r: (0 if a.any else -r[5], -r[0], r[2]))

    # vault-notes と vault 本体で同じノートが二重に出たら、vault 本体のほうだけ残す
    seen_vault = {Path(r[2]).stem for r in results if r[1] == "vault"}
    results = [r for r in results if not (r[1] == "vault-notes" and r[2][2:-2] in seen_vault)]

    if not results:
        print("見つかりませんでした。語を減らす・言い換える・--any を付ける・--scope を広げる、を試す。")
        return 1
    full = sum(1 for r in results if r[5] == len(terms))
    shown = results[: a.limit]
    print(f"{len(results)} 件中 {len(shown)} 件（すべての語に当たったもの {full} 件が先。語: {' '.join(a.terms)}）")
    for sc, kind, path, info, snip, hit in shown:
        part = "" if hit == len(terms) else f"（{hit}/{len(terms)} 語）"
        print(f"- {max(1, round(sc)):>3} {kind:<13} {path}  {part}{info}")
        if snip:
            print(f"        {snip}")
    if len(results) > len(shown):
        print(f"（残り {len(results) - len(shown)} 件。--limit で増やすか、--type / --folder / --scope で絞る）")
    return 0


if __name__ == "__main__":
    sys.exit(main())

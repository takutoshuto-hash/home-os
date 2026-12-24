"""エンジンの版 00720da（6つの家の本番と D の実演で使った版）を、このフォルダに同梱する・確かめる。

  python engine/bundle.py make    # git の履歴から取り出して engine/00720da/ に置く（作る人だけ。履歴が要る）
  python engine/bundle.py check   # 同梱した中身が、MANIFEST.txt の git の blob 番号と1バイトも違わないか（履歴は要らない）
                                  # git の履歴があれば、git の 00720da の中身とも1つずつ比べる

置くもの（git の中の場所のまま）:
  homeos/homeos/*.py・*.json            仮想の家とエンジン
  homeos/explore/__init__.py・six_homes.py  6つの家と D の選び方
  homeos/out/six_homes/決めた習慣.json       6つの家の習慣
  research/data/jma_tokyo_hourly_2024_2026_official.csv  暦を作る天気（気象庁の観測）
道具（homeos_live・six/six_fabric.py・notebook/build.py）は、ここがあれば git ではなくここを読む。
"""
import hashlib
import subprocess
import sys
from pathlib import Path

ENGINE = "00720daea52b1ec9ba2696c5a451cd41910cf740"
HERE = Path(__file__).resolve().parent
DIR = HERE / ENGINE[:7]
MANIFEST = DIR / "MANIFEST.txt"
FC = HERE.parents[1]                     # fabric-contest（git の中の homeos/・research/ の親）
EXTRA = ["homeos/explore/__init__.py", "homeos/explore/six_homes.py", "homeos/out/six_homes/決めた習慣.json",
         "research/data/jma_tokyo_hourly_2024_2026_official.csv"]


def git(*a, raw=False):
    r = subprocess.run(["git", *a], cwd=FC, capture_output=True, check=True)
    return r.stdout if raw else r.stdout.decode("utf-8")


def names_in_git():
    names = [n for n in git("ls-tree", "-z", "--name-only", ENGINE, "homeos/homeos/").split("\0") if n.endswith((".py", ".json"))]
    return names + EXTRA


def blob_id(b: bytes) -> str:
    """git の blob 番号（git hash-object と同じ）。git が無くても計算できる。"""
    return hashlib.sha1(b"blob %d\0" % len(b) + b).hexdigest()


def make():
    lines = [f"# engine {ENGINE}", "# git の blob 番号  バイト数  場所"]
    for n in names_in_git():
        b = git("show", f"{ENGINE}:./{n}", raw=True)
        p = DIR / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b)
        lines.append(f"{blob_id(b)}  {len(b)}  {n}")
    MANIFEST.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(len(lines) - 2, "ファイル →", DIR)


def files():
    """MANIFEST の並び（場所 → blob 番号）。"""
    out = {}
    for l in MANIFEST.read_text(encoding="utf-8").splitlines():
        if l and not l.startswith("#"):
            bid, size, name = l.split("  ", 2)
            out[name] = bid
    return out


def check() -> int:
    m, bad = files(), 0
    for n, bid in m.items():
        p = DIR / n
        if not p.exists() or blob_id(p.read_bytes()) != bid:
            print("違う:", n)
            bad += 1
    print(f"MANIFEST と同じ {len(m) - bad}/{len(m)}")
    try:
        tree = {n: git("rev-parse", f"{ENGINE}:./{n}").strip() for n in names_in_git()}
    except Exception:
        print("git の履歴が無いので、MANIFEST とだけ比べた")
        return bad
    same = sum(1 for n, b in tree.items() if m.get(n) == b and (DIR / n).exists() and (DIR / n).read_bytes() == git("show", f"{ENGINE}:./{n}", raw=True))
    extra = sorted(set(m) - set(tree))
    print(f"git の {ENGINE[:7]} と1バイトまで同じ {same}/{len(tree)}" + (f"、git に無いもの {extra}" if extra else ""))
    return bad + (len(tree) - same) + len(extra)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1] == "make":
        make()
    sys.exit(1 if check() else 0)

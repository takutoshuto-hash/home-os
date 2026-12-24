"""本番の1回目と2回目を並べる（計画の8章「2回目」）。2回目が主な数字。どちらも消さない。

  python -m homeos.two_runs            → out/four_homes_1回目と2回目.md
"""
from __future__ import annotations

import csv
import json

from .compare_easy import OUT
from .four_homes import EVENT, HOMES, ITEM
from .knowledge_runs import verdict
from .propose import NAME, PLAN

PAIRS = (("習慣（会議だけ − 今までどおり）", "meeting", "usual"), ("約束（会議＋約束 − 会議だけ）", "promise", "meeting"), ("**リアルタイム（Home OS − 会議＋約束）**", "homeos", "promise"), ("全部（Home OS − 今までどおり）", "homeos", "usual"))


def load(path) -> dict:
    G = {}
    with open(path, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            G.setdefault((r["policy"], r["home"]), {})[r["calendar"], r["seed"], r["week"]] = r
    return G


def stat(G, p, a, b) -> dict:
    w, D = PLAN["policies"][p]["width"], {k: float(G[p, a][k][p]) - float(G[p, b][k][p]) for k in G[p, a]}
    Y = [[v for k, v in D.items() if k[:2] == y] for y in sorted({k[:2] for k in D})]
    Y = [sum(v) / len(v) for v in Y]
    return {"mean": sum(D.values()) / len(D), "years": f"{sum(y < 0 for y in Y)}/{len(Y)}", "good": sum(v < -w - 1e-9 for v in D.values()), "bad": sum(v > w + 1e-9 for v in D.values()), "line": verdict(Y, w)}


def md(A, B, pa, pb) -> str:
    L = ["# 4つの家: 本番の1回目と2回目", "",
         "**2回目が主な数字。** 1回目の結果が良くなかったあとに、発熱・パパとママの「遅くなる」の連絡が、夕食が惣菜か簡単な料理の日に場面にならない間違いを見つけた。直して、同じ条件でもう1回だけ回した。直すと Home OS に有利に動くかもしれないと、回す前に書いた（[計画の8章](../homeos/計画_設定と評価_2026-12-16.md)）。",
         "くわしい表: 2回目は [four_homes.md](four_homes.md)、1回目は [four_homes_1回目.md](four_homes_1回目.md)。", "",
         "## 方針の目標の差（1週間あたり。マイナスが良い）", "",
         "| 方針 | 比べたもの | 1回目 | 2回目 | 5章の線 1回目 | 5章の線 2回目 | 良い向きの年 1回目→2回目 | 良い週／悪い週 1回目 | 良い週／悪い週 2回目 |", "|---|---|--:|--:|---|---|---|--:|--:|"]
    both = []
    for p, ja in NAME.items():
        d, u = (2, "日") if p == "enjoy_food" else (0, "円" if p == "save_money" else "分")
        for name, a, b in PAIRS:
            x, y = stat(A, p, a, b), stat(B, p, a, b)
            L.append(f"| {ja} | {name} | {x['mean']:+,.{d}f}{u} | {y['mean']:+,.{d}f}{u} | {x['line']} | {y['line']} | {x['years']}→{y['years']} | {x['good']}／{x['bad']} | {y['good']}／{y['bad']} |")
            both += [ja] if (a, b) == ("homeos", "promise") and x["line"] == y["line"] == "良くなる" else []
    L += ["", f"リアルタイムの効き目が、1回目も2回目も「良くなる」だった方針: {'、'.join(both) or 'なし'}。両方でそろわないものは「良くなった」と言い切らない。", "",
          "## 約束の家と Home OS の、ほかの数字（1週間あたり）", "", "| 方針 | 家 | 回 | " + " | ".join(n + (f"（{u}）" if u else "") for _, n, u, _ in ITEM) + " |", "|---|---|---|" + "--:|" * len(ITEM)]
    for p, ja in NAME.items():
        for home in ("usual", "meeting", "promise", "homeos"):
            for no, G in ((1, A), (2, B)):
                g = G[p, home].values()
                L.append(f"| {ja} | {HOMES[home]} | {no}回目 | " + " | ".join(f"{sum(float(r[k]) for r in g) / len(g):,.{d}f}" for k, _, _, d in ITEM) + " |")
    L += ["", "「子どもと過ごす時間」のほかは、小さいほど良い。", "", "## 約束の違い", "", "決め方は同じ。場面が増えたので決め直した。", "", "| 方針 | きっかけ | 1回目 | 2回目 |", "|---|---|---|---|"]
    n = 0
    for p, ja in NAME.items():
        for e in EVENT:
            x, y = pa[p].get(e, {}).get("label", "—"), pb[p].get(e, {}).get("label", "—")
            if x != y:
                n += 1
                L.append(f"| {ja} | {EVENT[e]} | {x} | {y} |")
    return "\n".join(L + ([] if n else ["| 違いなし | | | |"]) + [""])


def main():
    P = [json.loads((OUT / f).read_text(encoding="utf-8"))["promises"] for f in ("promises_1回目.json", "promises.json")]
    t = md(load(OUT / "four_homes_1回目.csv"), load(OUT / "four_homes.csv"), *P)
    (OUT / "four_homes_1回目と2回目.md").write_text(t, encoding="utf-8")
    print(t)


if __name__ == "__main__":
    main()

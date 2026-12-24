"""家族が勧めを断ると、得はどれだけ残るか。従う割合を変えて1年を回す。

  python -m homeos.compare_accept      → out/compare_accept.md・out/compare_accept.csv
"""
from __future__ import annotations

import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .config import load_household
from .decision import at_rate, no_extra_work
from .world import World
from .year import day_table, run, summarize, write_csv

OUT = Path(__file__).resolve().parents[1] / "out"
HH_JA = {"family": "ファミリー", "single": "独身", "elderly": "老夫婦"}
SEEDS = (1, 2, 3)
WHO = [("提案なし", None), ("0%（全部断る）", 0.0), ("30%", 0.3), ("50%", 0.5), ("70%", 0.7), ("100%（いつも受ける）", 1.0),
       ("家事が増える勧めだけ断る", "work")]
COLS = ["household", "accept", "seed", "draw", "scenes", "recommended_change", "accepted_change", "score_day", "elec_yen_month",
        "food_yen_month", "chore_min_day", "shopping_min_day", "loss_g_person_day"]


def one(a):
    hh, name, p, seed, draw = a
    cfg = load_household(hh)
    w = World.generate(cfg, seed=seed)
    acc = None if p is None else no_extra_work if p == "work" else at_rate(p, seed * 10 + draw)
    h, log = run(cfg, w, "baseline" if p is None else "homeos", 365, daily=p is not None, new_scenes=hh == "single" and p is not None, accept=acc)
    s = summarize(cfg, day_table(cfg, w, h.day_rows, log, "x"))
    ch = [e for e in log if e.get("recommended", "keep") != "keep"]
    return {"household": hh, "accept": name, "seed": seed, "draw": draw, "scenes": len(log), "recommended_change": len(ch),
            "accepted_change": sum(e["accepted"] for e in ch), **{k: s[k] for k in COLS[7:]}}


def main():
    jobs = [(hh, n, p, s, d) for hh in HH_JA for n, p in WHO for s in SEEDS for d in (range(3) if p in (0.3, 0.5, 0.7) else (0,))]
    with ProcessPoolExecutor(min(8, os.cpu_count() or 1)) as ex:
        rows = list(ex.map(one, jobs))
    write_csv(OUT / "compare_accept.csv", rows, COLS)
    md = ["# 家族が勧めを断ると、得はどれだけ残るか", "",
          "今までの比較は、家族がいつも勧めに従う前提だった。ここでは、勧めを受ける割合を変えて1年を回した（homeos/decision.py）。"
          "断ったら今の段取りのまま続け、同じ日に次の変化（新しい予報など）が来たら、また計算する。天気はダミー。"
          "暦の種は1〜3、30〜70%は、どの勧めを断るかの乱数も3通り（計9回の平均）。数字はすべて仮想の家のシミュレーション。", ""]
    for hh, ja in HH_JA.items():
        def mean(n, k):
            v = [r[k] for r in rows if r["household"] == hh and r["accept"] == n]
            return sum(v) / len(v)

        def lohi(n):
            v = [r["score_day"] - next(q["score_day"] for q in rows if q["household"] == hh and q["accept"] == "提案なし" and q["seed"] == r["seed"])
                 for r in rows if r["household"] == hh and r["accept"] == n]
            return f"{min(v):+.0f}〜{max(v):+.0f}"
        b, full = mean("提案なし", "score_day"), mean("100%（いつも受ける）", "score_day")
        md += [f"## {ja}", "", "| 受ける割合 | 変える勧め（年） | 受けた（年） | 点数の差（日） | 幅 | 残った得 | 食費の差（月） | 電気代の差（月） | 家事の差（日） | 食品ロスの差 |",
               "|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|"]
        for n, p in WHO[1:]:
            d = lambda k: mean(n, k) - mean("提案なし", k)      # noqa: E731
            md.append(f"| {n} | {mean(n, 'recommended_change'):.0f}件 | {mean(n, 'accepted_change'):.0f}件 | {d('score_day'):+.0f} | {lohi(n)} | "
                      f"{(b - mean(n, 'score_day')) / (b - full):.0%} | {d('food_yen_month'):+,.0f}円 | {d('elec_yen_month'):+,.0f}円 | "
                      f"{d('chore_min_day'):+.1f}分 | {d('loss_g_person_day'):+.1f}g |")
        md.append("")
    note = OUT.parent / "homeos" / "compare_accept_notes.md"
    if note.exists():
        md += [note.read_text(encoding="utf-8").strip()]
    (OUT / "compare_accept.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()

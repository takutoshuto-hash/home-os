"""月末の着地見込みが当たったか。月の初め・10日・20日の朝の見込みと、実際の月末の値を比べる。

  python -m homeos.compare_landing      → out/compare_landing.md・out/landing_forecasts.csv（見込みの行）・out/landing_accuracy.csv
"""
from __future__ import annotations

import argparse
import json
import os
import tempfile
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .config import load_household
from .house import days_in_month
from .landing import COLS, METRICS, _loss, landing
from .real_weather import load_real, real_world
from .world import World
from .year import run, write_csv

OUT = Path(__file__).resolve().parents[1] / "out"
CHECK = (1, 10, 20)
CAL_JA = {"dummy": "ダミーの天気", "2025": "実データ 2025年", "2026": "実データ 2026年"}
HH_JA = {"family": "ファミリー", "single": "独身", "elderly": "老夫婦"}
JOBS = ([("family", "dummy", s) for s in (1, 2, 3)] + [("family", y, s) for y in ("2025", "2026") for s in (1, 2, 3)]
        + [(hh, c, 1) for hh in ("single", "elderly") for c in ("dummy", "2025", "2026")])


def one(job):
    """1年を、勧めに従う家（homeos）と今までどおりの家（baseline）で回し、3回の朝に見込みを出す。"""
    hh, cal, seed, mode = job
    cfg = load_household(hh) if cal == "dummy" else load_real(hh)
    w = World.generate(cfg, seed=seed) if cal == "dummy" else real_world(cfg, cal, seed)
    rows = []

    def morning(h):
        if h.wd.date.day in CHECK and h.wd.date.replace(day=1) >= w.day(0).date:
            rows.extend(landing(h, follow=mode == "homeos"))
    h, _ = run(cfg, w, mode, 365, daily=mode == "homeos", new_scenes=hh == "single", on_morning=morning)
    act = defaultdict(lambda: {"food_yen": 0.0, "elec_yen": 0.0, "loss": 0.0, "n": 0})
    for r in h.day_rows:
        a = act[r["date"][:7]]
        a["food_yen"] += r["food_yen"]
        a["elec_yen"] += r["elec_yen"]
        a["loss"] += _loss(r)
        a["n"] += 1
    out = []
    for r in rows:
        a = act[r["month"]]
        dim = days_in_month(w.day(r["day"]).date)
        if a["n"] != dim:
            continue                                        # 年の端の、途中までの月
        v = a["loss"] / dim / cfg.ideal.persons if r["metric"] == "loss_g_person_day" else a[r["metric"]]
        out.append({"calendar": cal, "seed": seed, "house": mode, **r, "actual": round(v, 1)})
    return job, out


def stats(rs, who):
    e = [r[f"{who}_mid"] - r["actual"] for r in rs]
    naive = [r["so_far"] / (int(r["date"][8:]) - 1 + 0.2) * days(r) - r["actual"] if r["metric"] != "loss_g_person_day" else r["so_far"] - r["actual"]
             for r in rs if int(r["date"][8:]) > 1]
    n = len(rs)
    return {"n": n, "bias": sum(e) / n, "mae": sum(map(abs, e)) / n,
            "cover": sum(r[f"{who}_low"] <= r["actual"] <= r[f"{who}_high"] for r in rs) / n,
            "naive": sum(map(abs, naive)) / len(naive) if naive else None,
            "reach": sum((r[f"{who}_mid"] > r["ideal"]) == (r["actual"] > r["ideal"]) for r in rs) / n,
            "actual": sum(r["actual"] for r in rs) / n}


def days(r):
    return r["days_left"] + int(r["date"][8:]) - 1


def md_of(rows):
    md = ["# 月末の着地見込みは当たったか", "",
          "毎朝、今日から月末までの「ありえる残りの月」を10通り作り、今までどおりの動き方と、勧めに従う動き方で走らせて、月末の値を見込む（homeos/landing.py）。"
          "ここでは、月の初め・10日・20日の朝に出した見込みを、その家の実際の月末の値と比べた。数字はすべて仮想の家のシミュレーション。", "",
          "- 誤差 ＝ 見込みのまん中 − 実際。「ずれの大きさ」は誤差の絶対値の平均、「かたより」は誤差の平均（＋は高く見込みすぎ）。",
          "- 「幅に入った割合」は、見込みの幅（10通りの下から1割〜上から1割）に実際の値が入った割合。うまくできていれば約8割。",
          "- 「単純な日割り」は、今月これまでの1日平均を月末まで伸ばしたもの（比べる相手）。",
          "- 「届く・届かないが当たった」は、理想を超えるか超えないかが実際と同じだった割合。",
          "- ダミーの天気では、見込みに使う「天気と予定の出やすさ」が暦の作り方と同じなので、当たりやすい。実データの年は、天気だけはその有利さがない。", ""]
    real = lambda r: r["calendar"] != "dummy"      # noqa: E731
    for title, house, hh, f in (
            ("ファミリー・勧めに従う家（実データの天気 2025年・2026年、予定の種3つ）", "homeos", "family", real),
            ("ファミリー・勧めに従う家（ダミーの天気、種3つ）", "homeos", "family", lambda r: not real(r)),
            ("ファミリー・今までどおりの家（実データの天気）", "baseline", "family", real),
            ("独身・勧めに従う家（ダミー1年＋実データ2年）", "homeos", "single", lambda r: True),
            ("老夫婦・勧めに従う家（ダミー1年＋実データ2年）", "homeos", "elderly", lambda r: True)):
        who = "homeos" if house == "homeos" else "keep"
        md += [f"## {title}", "", "| 項目 | 見込んだ日 | 月数 | ずれの大きさ | かたより | 幅に入った割合 | 単純な日割りのずれ | 届く・届かないが当たった |",
               "|---|---|--:|--:|--:|--:|--:|--:|"]
        for m, (ja, unit) in METRICS.items():
            for d in CHECK:
                rs = [r for r in rows if r["house"] == house and r["household"] == hh and f(r) and r["metric"] == m and int(r["date"][8:]) == d]
                s = stats(rs, who)
                u = "g" if m == "loss_g_person_day" else "円"
                fm = ".1f" if u == "g" else ",.0f"
                md.append(f"| {ja} | {d}日 | {s['n']} | {s['mae']:{fm}}{u} | {s['bias']:+{fm}}{u} | {s['cover']:.0%} | "
                          f"{'' if s['naive'] is None else format(s['naive'], fm) + u} | {s['reach']:.0%} |")
        md.append("")
    md += ["## 勧めに従うと、着地はどれだけ動くか（月の初めの見込み。月の平均）", "",
           "| 家族 | 項目 | 理想 | このまま | 勧めに従う | 差 | このままで届く月 | 従えば届く月 | 届かない月 |", "|---|---|--:|--:|--:|--:|--:|--:|--:|"]
    for hh in HH_JA:
        for m, (ja, unit) in METRICS.items():
            rs = [r for r in rows if r["house"] == "homeos" and r["household"] == hh and r["metric"] == m and int(r["date"][8:]) == 1]
            a = lambda k: sum(r[k] for r in rs) / len(rs)      # noqa: E731
            fm = ".1f" if m == "loss_g_person_day" else ",.0f"
            c = lambda s: f"{sum(r['status'] == s for r in rs) / len(rs):.0%}"      # noqa: E731
            md.append(f"| {HH_JA[hh]} | {ja} | {a('ideal'):{fm}} | {a('keep_mid'):{fm}} | {a('homeos_mid'):{fm}} | {a('diff_mid'):+{fm}} | "
                      f"{c('届く')} | {c('勧めに従えば届く')} | {c('届かない')} |")
    sec = [r["compute_s"] for r in rows if r["house"] == "homeos" and r["metric"] == "food_yen"]
    md += ["", f"1回の計算: 平均{sum(sec) / len(sec):.1f}秒、最長{max(sec):.1f}秒（PCで8つ同時に回したとき）。", "",
           "## 文の見本（ファミリー、実データ 2026年、種1）", ""]
    for r in rows:
        if (r["household"], r["calendar"], r["seed"], r["house"]) == ("family", "2026", 1, "homeos") and r["date"] in ("2026-02-01", "2026-06-10", "2026-09-20"):
            md.append(f"- {r['date']} {r['message']}（実際の月末: {r['actual']:,.0f}）")
    return md


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--table-only", action="store_true")
    a = ap.parse_args(argv)
    cache = Path(tempfile.gettempdir()) / "homeos_landing.json"
    if a.table_only:
        rows = json.loads(cache.read_text(encoding="utf-8"))
    else:
        rows = []
        with ProcessPoolExecutor(min(8, os.cpu_count() or 1)) as ex:
            for job, r in ex.map(one, [(*j, m) for j in JOBS for m in ("homeos", "baseline")]):
                rows += r
                print(job, len(r), flush=True)
        cache.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    write_csv(OUT / "landing_forecasts.csv", rows, ["calendar", "seed", "house"] + COLS + ["actual"])
    md = md_of(rows)
    note = OUT.parent / "homeos" / "compare_landing_notes.md"
    if note.exists():
        md += ["", note.read_text(encoding="utf-8").strip()]
    (OUT / "compare_landing.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()

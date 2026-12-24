"""知識の表のもと: 今の暮らしから習慣を1つだけ変えた家の1年（計画_設定と評価_2026-12-16.md の5章・6章）。

  python -m homeos.knowledge_runs                      → out/knowledge_runs.csv（24通り × 2つの暦 × 種1〜5 ＝ 240行）
  python -m homeos.knowledge_runs --seeds 11 12 --out x.csv     開発用

列は lifestyles.csv と同じ＋ habit・value・weather・seed・kid_min_day・after21_min_day ＋ 4つの方針の目標（TARGETS。月〜土の1週間あたり。
提案を選ぶとき・週を比べるときと同じ数え方 ＝ compare_easy.weekly）。
"""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .compare_easy import DAYS, OUT, weekly
from .house import House, score_of
from .lifestyles import COLS, USUAL, apply_style, style_of
from .propose import NAME, PLAN
from .real_weather import load_real, real_world
from .year import day_table, summarize

P = json.loads((Path(__file__).parent / "plan_1216.json").read_text(encoding="utf-8"))["knowledge"]
TARGETS = {"family_time": "kid_short_min_week", "enjoy_food": "no_relaxed_cook_week", "save_money": "money_yen_week", "easy_evening": "after21_min_week"}
EXTRA = ["habit", "value", "weather", "kid_min_day", "after21_min_day", *TARGETS.values()]


def habits():
    return [("usual", "")] + [(k, v) for k, vs in P["one_change"].items() for v in vs]


def one(job) -> dict:
    habit, value, cal, seed = job
    t0 = time.perf_counter()
    st = style_of({} if habit == "usual" else {habit: value})
    cfg = apply_style(load_real("family"), st)
    cfg["ideal"]["elec_month_yen_baseline"] = 3700
    w = real_world(cfg, cal, seed)
    h = House(cfg, w)
    h.track = True
    h.run_until(DAYS, 0)
    r, rows = summarize(cfg, day_table(cfg, w, h.day_rows, [], "none")), h.day_rows
    work = [x["eve"] for x in rows if x["eve"]["workday"]]
    wk = weekly(h)
    row = {"style_id": "usual" if habit == "usual" else "one_habit", "who": "none", "calendar": cal, "seed": seed, "accept": "", **st, **{k: r[k] for k in COLS if k in r},
           "pref_yen_day": round(sum(x["pref_yen"] for x in rows) / len(rows), 1), "score_day": round(sum(score_of(cfg, x) for x in rows) / len(rows), 1),
           "ideal_food": r["food_yen_month"] <= cfg.ideal.food_month_yen, "ideal_elec": r["elec_yen_month"] <= 3700 * (1 - cfg.ideal.elec_cut),
           "ideal_loss": r["loss_g_person_day"] <= cfg.ideal.loss_g_person_day,
           "habit": habit, "value": value, "weather": cal, "kid_min_day": round(sum(e["kid_min"] for e in work) / len(work), 2),
           "after21_min_day": round(sum(e["after21"] for e in work) / len(work), 2), **{c: wk[p] for p, c in TARGETS.items()}}
    return {**row, "compute_s": round(time.perf_counter() - t0, 2)}


def verdict(diffs, small, agree=0.9) -> str:
    """5章の線。小さいほど良い数字の差（変えた家 − 今までどおり）から。"""
    d = sum(diffs) / len(diffs)
    if abs(d) <= small:
        return "ほとんど変わらない"
    if sum(x * d > 0 for x in diffs) / len(diffs) < agree - 1e-9:
        return "はっきりしない"
    return "良くなる" if d < 0 else "悪くなる"


def pick_habit(rows, policy) -> dict:
    """会議で選ぶ習慣（計画の6章の決まり）。rows は knowledge_runs.csv の行。→ {"habit", "value", "why", "table"}。"""
    f = lambda r, c: float(r[c])                          # noqa: E731
    base = {(r["weather"], str(r["seed"])): r for r in rows if r["habit"] == "usual"}
    g, T = {}, []
    for r in rows:
        if r["habit"] != "usual":
            g.setdefault((r["habit"], str(r["value"])), []).append(r)
    col, width = TARGETS[policy], PLAN["policies"][policy]["width"]
    for (h, v), rs in g.items():
        d = [f(r, col) - f(base[r["weather"], str(r["seed"])], col) for r in rs]
        m = [f(r, TARGETS["save_money"]) - f(base[r["weather"], str(r["seed"])], TARGETS["save_money"]) for r in rs]
        T.append({"habit": h, "value": v, "diff": sum(d) / len(d), "same": sum(x < 0 for x in d), "n": len(d), "verdict": verdict(d, width), "yen": sum(m) / len(m), "yen_worst": max(m)})
    ok = [t for t in T if t["verdict"] == "良くなる" and t["yen"] <= PLAN["extra_week_yen"]]
    best = min(ok, key=lambda t: (t["diff"], t["yen"])) if ok else None
    return {"policy": policy, "habit": best["habit"] if best else None, "value": best["value"] if best else None, "table": T}


def style_for(pick) -> dict:
    """pick_habit の答え → 暮らし方の設定（値の型を、もとの選び方にそろえる）。"""
    if not pick["habit"]:
        return dict(USUAL)
    v = next(x for x in P["one_change"][pick["habit"]] if str(x) == str(pick["value"]))
    return {**USUAL, pick["habit"]: v}


def info(path, **more):
    """結果のとなりに、使ったコードの番号と値を残す。"""
    here = Path(__file__).parent
    git = lambda *a: subprocess.run(["git", *a], capture_output=True, text=True, encoding="utf-8", cwd=here).stdout.strip()      # noqa: E731
    Path(path).write_text(json.dumps({"commit": git("rev-parse", "--short", "HEAD"), "changed_files": git("status", "--porcelain", "-uno", "--", "*.py", "*.json").splitlines(),
                                      "finished": time.strftime("%Y-%m-%d %H:%M"), **more, "plan_1216": json.loads((here / "plan_1216.json").read_text(encoding="utf-8"))}, ensure_ascii=False, indent=1), encoding="utf-8")


def read(path):
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, nargs="+", default=P["seeds"])
    ap.add_argument("--out", default=str(OUT / "knowledge_runs.csv"))
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    assert not set(a.seeds) & {901, 902, 903, 904, 905}
    jobs = [(h, v, c, s) for h, v in habits() for c in P["calendars"] for s in a.seeds]
    with ProcessPoolExecutor(a.workers) as ex:
        rows = list(ex.map(one, jobs, chunksize=4))
    cols = [*COLS, *EXTRA]
    with open(a.out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, cols)
        w.writeheader()
        w.writerows({c: r[c] for c in cols} for r in rows)
    info(Path(a.out).with_name(Path(a.out).stem + "_info.json"), rows=len(rows), seeds=a.seeds, calendars=P["calendars"])
    print(len(rows), "行")
    for p in NAME:
        x = pick_habit(read(a.out), p)
        print(NAME[p], "→", x["habit"], x["value"])


if __name__ == "__main__":
    main()

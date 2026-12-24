"""台帳を広げた分のまとめ（計画の8章「台帳を広げる」）。事実だけを出し、どれが良いかは決めない。

  python -m homeos.outcomes_wide run A|B    条件ちがいの台帳を、決めた4年で順に回す（できているものは飛ばす）
  python -m homeos.outcomes_wide split      → out/outcomes/d_split.csv   選んだ年と別の年
  python -m homeos.outcomes_wide cells      → out/outcomes_wide/cells.csv 全部の条件の、場面 × 目標の数
"""
from __future__ import annotations

import argparse
import datetime as dt
import itertools
import subprocess
import sys
from pathlib import Path
from statistics import mean, median

from .compare_easy import OUT
from .outcomes import DEV, GOAL, WD, write
from .outcomes_table import EPS, IX, WIDTH, Grid, load, pick
from .propose import TOL, parse

WIDE, YEARS, QUIET = OUT / "outcomes_wide", (("2025", 11), ("2025", 13), ("2026", 12), ("2026", 14)), 8
BROKEN = IX["broken"]


def by_plan(x, g, lim):
    """連絡や予報の時点で見えることだけで計算: 台帳にある見込み（未来10通り）がいちばん良い行動。「今のまま」の線とお金の上限は使わない。"""
    return min((k for k, (_, e) in x.acts.items() if not (lim and e[BROKEN] > TOL + EPS)), key=lambda k: (round(x.acts[k][1][IX[g]], 6), len(parse(k)), k))


class Ev:
    """1つの場面の種類。場面ごとの、一番の差・計算で選んだ行動の差と、いつも同じ行動の差を引けるようにしておく。"""

    def __init__(self, X):
        self.X, self.G = X, Grid(X)
        self.ids = {y: [i for i, x in enumerate(X) if x.year == y] for y in self.G.years}
        self.tot = {(g, y): self.G.total(g, i) for g in (*GOAL, "broken") for y, i in self.ids.items()}
        self.best, self.see = {}, {}
        for g in GOAL:
            for lim in (0, 1):
                self.best[g, lim] = [min([0.0] + [r[IX[g]] for r, _ in x.acts.values() if not (lim and r[BROKEN] > EPS)]) for x in X]
                self.see[g, lim] = [x.acts[by_plan(x, g, lim)][0] for x in X]

    def fixed(self, g, lim, ys):
        """ys の年で平均がいちばん良い1つの行動。"""
        s = lambda k: [sum(v) for v in zip(*(self.tot[k, y] for y in ys))]      # noqa: E731
        return pick(s(g), s("broken"), sum(len(self.ids[y]) for y in ys), lim)

    def row(self, g, lim, folds):
        """folds: [(選ぶ年, 測る年)]。測る年の場面で、いつも同じ行動と、その場の計算を比べる。"""
        w, at, M = WIDTH[g], [], self.G.M
        for tr, te in folds:
            if sum(len(self.ids.get(y, ())) for y in tr) >= 8:
                a = self.fixed(g, lim, [y for y in tr if y in self.ids])
                at += [(i, a) for y in te for i in self.ids.get(y, ())]
        if not at:
            return None
        same, see, best = [M[g][i][a] for i, a in at], [self.see[g, lim][i] for i, _ in at], [self.best[g, lim][i] for i, _ in at]
        s = [r[IX[g]] for r in see]
        ys = {self.X[i].year for i, _ in at}
        d = lambda y: mean(b - a for a, b, (i, _) in zip(same, s, at) if self.X[i].year == y)      # noqa: E731
        return {"scenes": len(at), "any_better": mean(b < -w - EPS for b in best), "best_mean": mean(best), "best_median": median(best), "same_near": mean(a <= b + w + EPS for a, b in zip(same, best)), "same_mean": mean(same),
                "same_broken": mean(M["broken"][i][a] for i, a in at), "see_near": mean(a <= b + w + EPS for a, b in zip(s, best)), "see_mean": mean(s), "see_broken": mean(r[BROKEN] for r in see),
                "gain": mean(s) - mean(same), "years_better": sum(d(y) < -1e-6 for y in ys), "years": len(ys), "actions": "|".join(dict.fromkeys(self.G.keys[a] for _, a in at))}


def apart(years, pool=None):
    """選ぶ年は、測る年と、種も暦も違う年だけ。"""
    return [([z for z in pool or years if z[0] != y[0] and z[1] != y[1]], [y]) for y in years]


def combos():
    """10年のうち、暦ごとに違う種2つずつの4年の組（30通り）。年を取り替えただけで、どれだけ動くかの目安。"""
    S = [str(s) for s in DEV]
    return [[("2025", s) for s in a] + [("2026", s) for s in b] for a in itertools.combinations(S, 2) for b in itertools.combinations([s for s in S if s not in a], 2)]


def thin(X):
    """普通の平日を、A・B と同じだけ（日の番号が QUIET で割り切れる日だけ）に減らす。"""
    from .variants import real_weather
    no = lambda x: (dt.date.fromisoformat(x.s["date"]) - real_weather.PERIODS[x.s["calendar"]]).days      # noqa: E731
    return [x for x in X if not x.s["event"].startswith("quiet") or no(x) % QUIET == 0]


def weekdays(name, D):
    """普通の平日（朝と前の夜）を、曜日で分けた数。帰宅のくせと夕食の予定を変えた家を見るため。"""
    out, X = [], [x for ev in ("quiet_morning", "quiet_evening") for x in D[ev]]
    for d in WD[:5]:
        Y = [x for x in X if x.s["target_weekday"] == d]
        E = Ev(Y)
        for g in GOAL:
            b = E.best[g, 1]
            out.append({"cond": name, "weekday": d, "goal": g, "scenes": len(Y), "any_better": mean(v < -WIDTH[g] - EPS for v in b), "best_mean": mean(b)})
    return out


def split():
    D, D24, out = load(OUT / "outcomes"), OUT / "outcomes_2024", []
    new = load(D24) if (D24 / "scenes.csv").exists() else {}
    S, know = [str(s) for s in DEV], {}
    f = OUT / "outcomes" / "m3_scenes.csv"
    import csv
    for r in csv.DictReader(open(f, encoding="utf-8-sig")):
        know[r["goal"], int(r["limit"]), r["scene"]] = float(r["see"])
    for ev, X in D.items():
        E = Ev(X + new.get(ev, []))
        old = [(c, s) for c in ("2025", "2026") for s in S]
        sides = [(a, [s for s in S if s not in a]) for n in (2, 3) for a in itertools.combinations(S, n)]
        on = lambda seeds: [(c, s) for c in ("2025", "2026") for s in seeds]      # noqa: E731
        cal = lambda c: [(c, s) for s in S]      # noqa: E731
        plans = {"同じ10年で選んで測る": [(old, old)], "種で半分: 11〜13→14・15": [(on(S[:3]), on(S[3:]))], "種で半分: 14・15→11〜13": [(on(S[3:]), on(S[:3]))],
                 "天気の年で半分: 2025→2026": [(cal("2025"), cal("2026"))], "天気の年で半分: 2026→2025": [(cal("2026"), cal("2025"))], "種も天気の年も別": apart(old)}
        if new.get(ev):
            plans["2025・2026→2024"] = [(old, cal("2024"))]
            plans["2025・2026→2024（種も別）"] = apart(cal("2024"), old)
        for g in GOAL:
            for lim in (0, 1):
                for name, folds in plans.items():
                    r = E.row(g, lim, folds)
                    if r:
                        test = {y for _, te in folds for y in te}
                        k30 = [know.get((g, lim, x.s["scene"])) for x in X if x.year in test]
                        out.append({"event": ev, "goal": g, "limit": lim, "split": name, **r, "see30_mean": mean(k30) if k30 and None not in k30 else ""})
                R = [r for a, b in sides if (r := E.row(g, lim, [(on(a), on(b))]))]
                for nm, fn in (("種の分け方20通り: いちばん小さい", min), ("種の分け方20通り: いちばん大きい", max)):
                    out.append({"event": ev, "goal": g, "limit": lim, "split": nm, **{k: fn(r[k] for r in R) for k in ("any_better", "best_mean", "same_near", "same_mean", "see_near", "see_mean", "gain")}} if R else {"event": ev, "goal": g, "limit": lim, "split": nm})
    write(OUT / "outcomes" / "d_split.csv", out)
    print(len(out), "行")


def dirs():
    from .variants import A, B
    L = [("家族10年", OUT / "outcomes"), ("家族2024年", OUT / "outcomes_2024"), ("独身10年", OUT / "outcomes_single"), ("base", OUT / "outcomes_A" / "base")]
    return L + [(n, OUT / "outcomes_A" / n) for n in A] + [(n, OUT / "outcomes_B" / n) for n in B]


def cells():
    WIDE.mkdir(exist_ok=True)
    out, span, big, wk = [], [], None, []
    for name, d in dirs():
        if not (d / "info.json").exists():
            print("まだない:", name)
            continue
        D = load(d)
        big = D if name == "家族10年" else big
        if name in ("base", "A1_fixed", "A2_quick0", "A2_quick2"):
            wk += weekdays(name, D)
        for ev, X in D.items():
            pool = None
            if name == "家族2024年":
                pool = sorted({x.year for x in big[ev]})
            E = Ev(X + (big[ev] if pool else []))
            T = Ev(thin(X)) if name == "家族10年" else None      # 年を取り替えた幅は、A・B と同じ数の場面で出す
            mine = sorted({x.year for x in X})
            for g in GOAL:
                if name == "独身10年" and g == "kid_short":
                    continue
                for lim in (0, 1):
                    r = E.row(g, lim, apart(mine, pool))
                    if r is None:                     # 場面が少なく、別の年で選べない
                        b = E.best[g, lim][:len(X)]
                        r = {"scenes": len(X), "any_better": mean(v < -WIDTH[g] - EPS for v in b), "best_mean": mean(b), "best_median": median(b)}
                    out.append({"cond": name, "event": ev, "goal": g, "limit": lim, "all_scenes": len(X), **r})
                    if name == "家族10年":
                        R = [q for c in combos() if (q := T.row(g, lim, apart(c)))]
                        if R:
                            span.append({"event": ev, "goal": g, "limit": lim, "combos": len(R), **{f"{k}_{s}": fn(q[k] for q in R) for k in ("any_better", "best_mean", "same_near", "gain") for s, fn in (("min", min), ("max", max))}})
        print(name, flush=True)
    write(WIDE / "cells.csv", out)
    write(WIDE / "span.csv", span)
    write(WIDE / "weekday.csv", wk)


def run(group, jobs):
    from .variants import A, B
    for n in (["base", *A] if group == "A" else B):
        d = OUT / f"outcomes_{group}" / n
        if (d / "info.json").exists():
            continue
        cmd = [sys.executable, "-B", "-m", "homeos.outcomes", "run", "--variant", n, "--quiet", str(QUIET), "--jobs", str(jobs), "--out", str(d), "--years", *(f"{c}-{s}" for c, s in YEARS)]
        print(n, flush=True)
        subprocess.run(cmd, check=True)
        subprocess.run([sys.executable, "-B", "-m", "homeos.outcomes_table", "--dir", str(d)], check=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["run", "split", "cells"])
    ap.add_argument("group", nargs="?", choices=["A", "B"])
    ap.add_argument("--jobs", type=int, default=12)
    a = ap.parse_args()
    run(a.group, a.jobs) if a.what == "run" else split() if a.what == "split" else cells()


if __name__ == "__main__":
    main()

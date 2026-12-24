"""台帳をさらに広げた分（F〜K）のまとめ（計画の8章「台帳をさらに広げる」）。事実だけを出し、どれが良いかは決めない。

  python -m homeos.outcomes_next follow      → out/outcomes_I/follow.csv       従う割合を変えて続けた家（I）
  python -m homeos.outcomes_next J|K|H|F|G   → out/outcomes_◯/*.csv
"""
from __future__ import annotations

import argparse
import csv
import gzip
import itertools
import re
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from statistics import mean, median

from .compare_easy import CALS, OUT
from .outcomes import DEV, GOAL, write
from .outcomes_table import EPS, WIDTH
from .outcomes_wide import YEARS
from .propose import TOL

LOSS = 100                                              # 食品ロスの幅（g）[推測]。計画に、回す前に書いた
FOUR = ("any_better", "best_mean", "same_near", "gain")


# ---------------------------------------------------------------- 読む
class Sc:
    __slots__ = ("s", "acts", "parts", "year", "day")


def load(d, cols):
    """種類 → 場面のならび。acts: 行動 → (実際の差 {列: 数}, 見込みの差)。「途中まで外干し」の時刻は名前から外す。"""
    with open(d / "scenes.csv", encoding="utf-8-sig") as f:
        S = {r["scene"]: r for r in csv.DictReader(f)}
    out, cols = {}, (*cols, "broken")
    for p in sorted(d.glob("rows*.csv.gz")):
        with gzip.open(p, "rt", encoding="utf-8-sig", newline="") as f:
            rd = csv.reader(f)
            h = {c: i for i, c in enumerate(next(rd))}
            a, b = [(c, h["d_week_" + c]) for c in cols], [(c, h["d_exp_" + c]) for c in cols]
            for r in rd:
                x = out.get(r[0])
                if x is None:
                    x = out[r[0]] = Sc()
                    x.s, x.acts, x.parts = S[r[0]], {}, set()
                    x.year, x.day = (x.s["calendar"], x.s["seed"]), (x.s["calendar"], x.s["seed"], x.s["event"], x.s["date"])
                k = re.sub(r"until\d+", "until", r[h["action"]].removeprefix("next+"))
                x.acts[k] = ({c: float(r[i]) for c, i in a}, {c: float(r[i]) for c, i in b})
                x.parts |= set() if k == "keep" else set(k.split("+"))
    by = defaultdict(list)
    for x in out.values():
        by[x.s["event"]].append(x)
    return dict(by)


def n_of(k):
    return 0 if k == "keep" else k.count("+") + 1


def see(x, g, lim, exp=None):
    """見込みがいちばん良い行動。exp: ほかの台帳の同じ場面の見込みを使うとき。"""
    A = exp or x.acts
    return min((k for k, (_, e) in A.items() if not (lim and e["broken"] > TOL + EPS)), key=lambda k: (round(A[k][1][g], 6), n_of(k), k))


class Ev:
    """1つの場面の種類。outcomes_wide.Ev と同じ決まりを、行動の分野と目標を決めうちにしないで書いたもの。"""

    def __init__(self, X, goals):
        self.X, self.W, self.ids = X, goals, defaultdict(list)
        for i, x in enumerate(X):
            self.ids[x.year].append(i)
        P = defaultdict(set)
        for x in X:
            for q in x.parts:
                P[q.split(":", 1)[0]].add(q)
        self.order = [p for p in ("laundry", "shop", "dinner", "chores", "early", "food", "act") if p in P]
        C = [tuple(v for v in vs if v) for vs in itertools.product(*[[None, *sorted(P[p])] for p in self.order])]
        C.sort(key=lambda c: (len(c), "+".join(c) or "keep"))
        self.keys = C
        eff = [[x.acts["+".join(q for q in c if q in x.parts) or "keep"][0] for c in C] for x in X]
        self.tot = {(g, y): [sum(eff[i][j][g] for i in ids) for j in range(len(C))] for g in (*goals, "broken") for y, ids in self.ids.items()}

    def val(self, i, c, g):
        x = self.X[i]
        return x.acts["+".join(q for q in c if q in x.parts) or "keep"][0][g]

    def fixed(self, g, lim, ys):
        ys = [y for y in ys if y in self.ids]
        n = sum(len(self.ids[y]) for y in ys)
        if n < 8:
            return None
        s = lambda k: [sum(v) for v in zip(*(self.tot[k, y] for y in ys))]      # noqa: E731
        t, b, j = s(g), s("broken"), 0
        for i, v in enumerate(t):
            if v < t[j] - 1e-6 and not (lim and b[i] > TOL * n + EPS):
                j = i
        return self.keys[j]

    def best(self, g, lim):
        return [min([0.0] + [r[g] for r, _ in x.acts.values() if not (lim and r["broken"] > EPS)]) for x in self.X]

    def four(self, g, lim, other=None):
        """横並びの4つの数。other: いつも同じ行動を選ぶ、別の台帳（元の家）。"""
        w, B, at = self.W[g], self.best(g, lim), []
        ys = {y: [z for z in (other or self).ids if z[0] != y[0] and z[1] != y[1]] for y in self.ids}
        for y, ids in self.ids.items():
            c = (other or self).fixed(g, lim, ys[y])
            at += [(i, c) for i in ids] if c is not None else []
        o = {"scenes": len(self.X), "actions": mean(len(x.acts) for x in self.X), "any_better": mean(v < -w - EPS for v in B), "best_mean": mean(B), "best_median": median(B)}
        if at:
            a, s = [self.val(i, c, g) for i, c in at], [self.X[i].acts[see(self.X[i], g, lim)][0][g] for i, _ in at]
            o.update(measured=len(at), same_near=mean(v <= B[i] + w + EPS for v, (i, _) in zip(a, at)), same_mean=mean(a), same_broken=mean(self.val(i, c, "broken") for i, c in at), see_near=mean(v <= B[i] + w + EPS for v, (i, _) in zip(s, at)),
                     see_mean=mean(s), gain=mean(s) - mean(a), same_actions="|".join(dict.fromkeys("+".join(c) or "keep" for _, c in at)))
        return o


def moved(k, w, a, b):
    return None if a is None or b is None else abs(a - b) >= (0.1 if k in ("any_better", "same_near") else w / 2) - 1e-9


# ---------------------------------------------------------------- J 分かる早さ
def j():
    base, out, pair = load(OUT / "outcomes", GOAL), [], []
    for n, evs in (("base", ("late", "late_mama", "fever")), ("J_call_early", ("late", "late_mama")), ("J_call_late", ("late", "late_mama")), ("J_fever_early", ("fever",)), ("J_fever_late", ("fever",))):
        D = base if n == "base" else load(OUT / "outcomes_J" / n, GOAL)
        for ev in evs:
            E = Ev(D[ev], WIDTH)
            B = {x.day: x for x in base[ev]}
            both = [(B[x.day], x) for x in D[ev] if x.day in B]
            for g in GOAL:
                for lim in (0, 1):
                    out.append({"cond": n, "event": ev, "goal": g, "limit": lim, **E.four(g, lim)})
                    if n != "base":
                        bst = lambda x: min([0.0] + [r[g] for r, _ in x.acts.values() if not (lim and r["broken"] > EPS)])      # noqa: B023, E731
                        s = lambda x: x.acts[see(x, g, lim)][0][g]      # noqa: B023, E731
                        pair.append({"cond": n, "event": ev, "goal": g, "limit": lim, "scenes_base": len(B), "scenes": len(D[ev]), "both": len(both), "actions_base": mean(len(a.acts) for a, _ in both), "actions": mean(len(b.acts) for _, b in both),
                                     "best_base": mean(bst(a) for a, _ in both), "best": mean(bst(b) for _, b in both), "see_base": mean(s(a) for a, _ in both), "see": mean(s(b) for _, b in both),
                                     "better": mean(bst(b) < bst(a) - WIDTH[g] / 2 - EPS for a, b in both), "worse": mean(bst(b) > bst(a) + WIDTH[g] / 2 + EPS for a, b in both)})
    write(OUT / "outcomes_J" / "cells.csv", out)
    write(OUT / "outcomes_J" / "pairs.csv", pair)


# ---------------------------------------------------------------- K ほかの家族
def k():
    from .outcomes_others import GOALS
    for kind, goals in GOALS.items():
        D, out, act = load(OUT / "outcomes_K" / kind, (*goals, *(c for c in ("loss_g", "time") if c not in goals))), [], []
        for ev, X in D.items():
            E = Ev(X, goals)
            for g in goals:
                for lim in (0, 1):
                    out.append({"event": ev, "goal": g, "limit": lim, **E.four(g, lim)})
            for q in sorted({q for x in X for q in x.parts}):
                R = [x.acts[q][0] for x in X if q in x.acts]
                if R:
                    act.append({"event": ev, "action": q, "scenes": len(R), **{c: mean(r[c] for r in R) for c in (*goals, "loss_g", "time", "broken")}})
        write(OUT / "outcomes_K" / kind / "cells.csv", out)
        write(OUT / "outcomes_K" / kind / "actions.csv", act)


# ---------------------------------------------------------------- H 行動を足す
def h():
    W = {**WIDTH, "loss_g": LOSS}
    C = (*GOAL, "loss_g", "time")
    D0, D1, out, act = load(OUT / "outcomes_A" / "base", C), load(OUT / "outcomes_H" / "H_add4", C), [], []
    new = lambda k: "food:" in k or "laundry:until" in k      # noqa: E731
    chk = Counter()
    for ev, X in D1.items():
        B = {x.day: x for x in D0.get(ev, [])}
        for x in X:
            if x.day not in B:
                chk["増えた場面"] += 1
                continue
            old = {k for k in x.acts if not new(k)}
            chk["元の組み合わせ"] += len(old)
            chk["元にあって無いもの"] += len(set(B[x.day].acts) - old)
            chk["足した行動が入った行"] += len(x.acts) - len(old)          # 0 なら、行動が足されていない（前に一度あった）
            chk["途中まで外干しの行"] += sum("laundry:until" in k for k in x.acts)
            chk["違う数"] += sum(x.acts[k] != B[x.day].acts.get(k) for k in old)
        Y = [x for x in X if x.day in B]
        E0, E1 = Ev(D0[ev], W), Ev(Y, W)
        for g in W:
            for lim in (0, 1):
                a, b = E0.four(g, lim), E1.four(g, lim)
                o = {"event": ev, "goal": g, "limit": lim, **{k + s: r.get(k) for k in ("scenes", "actions", *FOUR, "same_mean", "see_mean") for s, r in (("_0", a), ("_1", b))}}
                z = [(min([0.0] + [r[g] for k, (r, _) in x.acts.items() if not new(k) and not (lim and r["broken"] > EPS)]), min([0.0] + [r[g] for k, (r, _) in x.acts.items() if not (lim and r["broken"] > EPS)])) for x in Y]
                out.append({**o, "wider": mean(q < p - W[g] - EPS for p, q in z), "same_actions_1": b.get("same_actions")})
                # 目標の一番良い行動を選んだとき、食品ロスがどれだけ変わるか
                for s, f in (("_0", lambda k: not new(k)), ("_1", lambda k: True)):
                    L = []
                    for x in Y:
                        A = {k: r for k, (r, _) in x.acts.items() if f(k) and not (lim and r["broken"] > EPS)}
                        L.append(A[min(A, key=lambda k: (round(A[k][g], 6), n_of(k), k))]["loss_g"])
                    out[-1]["loss_at_best" + s] = mean(L)
        for q in ("food:aware", "food:freeze", "food:both", "food:first", "laundry:until", "laundry:dryer"):
            R = [x.acts[q][0] for x in Y if q in x.acts]
            if R:
                act.append({"event": ev, "action": q, "scenes": len(Y), "available": len(R), **{c: mean(r[c] for r in R) for c in (*C, "broken")}, **{"better_" + g: mean(r[g] < -w - EPS for r in R) for g, w in W.items()}, **{"worse_" + g: mean(r[g] > w + EPS for r in R) for g, w in W.items()}})
    # 「お金」の中身: 食費と電気で払った額の差と、期間の終わりに残った在庫の値段の差
    M = load(OUT / "outcomes_H" / "H_add4", ("yen", "food", "elec"))
    money = []
    for q in ("food:aware", "food:freeze", "food:both"):
        R = [x.acts[q][0] for X in M.values() for x in X if q in x.acts]
        money.append({"action": q, "scenes": len(R), **{c: mean(r[c] for r in R) for c in ("yen", "food", "elec")}, "stock_left": mean(r["yen"] - r["food"] - r["elec"] for r in R)})
    write(OUT / "outcomes_H" / "money.csv", money)
    print(dict(chk))
    assert chk["足した行動が入った行"] and chk["途中まで外干しの行"], "行動が足されていない"
    write(OUT / "outcomes_H" / "cells.csv", out)
    write(OUT / "outcomes_H" / "actions.csv", act)
    write(OUT / "outcomes_H" / "check.csv", [dict(chk)])


# ---------------------------------------------------------------- F 思い込みのずれ
def f():
    from .variants import F
    D0, out, gap, chk = load(OUT / "outcomes_A" / "base", GOAL), [], [], Counter()
    E0 = {ev: Ev(X, WIDTH) for ev, X in D0.items()}
    for n in F:
        t = n[2:]
        DT, DF = load(OUT / f"outcomes_{t[0]}" / t, GOAL), load(OUT / "outcomes_F" / n, GOAL)
        for ev, X in DT.items():
            E, old = Ev(X, WIDTH), {x.day: x for x in DF[ev]}
            for x in X:
                y = old[x.day]
                chk["行"] += len(x.acts)
                chk["見込みが違う行"] += sum(x.acts[k][1] != y.acts[k][1] for k in x.acts if k in y.acts)          # 0 なら、思い込みがずれていない
                chk["実際が違う行"] += sum(x.acts[k][0] != y.acts[k][0] for k in x.acts) + (set(x.acts) != set(y.acts))
            for g, w in WIDTH.items():
                for lim in (0, 1):
                    a, b = E.four(g, lim), E.four(g, lim, E0[ev])
                    if "same_mean" not in a or "same_mean" not in b:
                        continue
                    K = [(x, see(x, g, lim), see(x, g, lim, old[x.day].acts)) for x in X]
                    c1, c0 = [x.acts[k1][0][g] for x, k1, _ in K], [x.acts[k0][0][g] for x, _, k0 in K]
                    B = E.best(g, lim)
                    out.append({"cond": n, "event": ev, "goal": g, "limit": lim, "scenes": len(X), "best_mean": mean(B), "same_known": a["same_mean"], "same_old": b["same_mean"], "calc_known": mean(c1), "calc_old": mean(c0),
                                "same_loss": b["same_mean"] - a["same_mean"], "calc_loss": mean(c0) - mean(c1), "gain_known": mean(c1) - a["same_mean"], "gain_old": mean(c0) - b["same_mean"], "near_same_old": b["same_near"], "near_calc_old": mean(v <= m + w + EPS for v, m in zip(c0, B)),
                                "changed": mean(k1 != k0 for _, k1, k0 in K), "broken_same_old": b["same_broken"], "broken_same_known": a["same_broken"], "broken_calc_old": mean(x.acts[k0][0]["broken"] for x, _, k0 in K), "broken_calc_known": mean(x.acts[k1][0]["broken"] for x, k1, _ in K),
                                "say_old": mean(old[x.day].acts[k0][1][g] for x, _, k0 in K), "say_known": mean(x.acts[k1][1][g] for x, k1, _ in K), "same_actions_old": b["same_actions"], "same_actions_known": a["same_actions"]})
                r1 = [r[g] - e[g] for x in X for k, (r, e) in x.acts.items() if k != "keep"]
                r0 = [r[g] - e[g] for x in DF[ev] for k, (r, e) in x.acts.items() if k != "keep"]
                gap.append({"cond": n, "event": ev, "goal": g, "bias_known": mean(r1), "bias_old": mean(r0), "abs_known": mean(map(abs, r1)), "abs_old": mean(map(abs, r0))})
        print(n, dict(chk), flush=True)
    write(OUT / "outcomes_F" / "cells.csv", out)
    write(OUT / "outcomes_F" / "gap.csv", gap)
    write(OUT / "outcomes_F" / "check.csv", [dict(chk)])


# ---------------------------------------------------------------- G 同時のずれ
def g1(n):
    D, D0 = load(OUT / "outcomes_G" / n, GOAL), load(OUT / "outcomes_A" / "base", GOAL)
    out = []
    for ev, X in D.items():
        E, E0 = Ev(X, WIDTH), Ev(D0[ev], WIDTH)
        for g in GOAL:
            for lim in (0, 1):
                o = E.four(g, lim, E0)
                out.append({"cond": n, "event": ev, "goal": g, "limit": lim, **E.four(g, lim), "same_old": o.get("same_mean"), "near_old": o.get("same_near"), "broken_old": o.get("same_broken")})
    return out


def g():
    from .variants import G, RANGE, lots
    with ProcessPoolExecutor(8) as ex:
        write(OUT / "outcomes_G" / "cells.csv", [r for R in ex.map(g1, G) for r in R])
    write(OUT / "outcomes_G" / "lots.csv", [{"cond": n, **v} for n, v in zip(G, lots())] + [{"cond": "下", **{k: v[0] for k, v in RANGE.items()}}, {"cond": "上", **{k: v[1] for k, v in RANGE.items()}}])


# ---------------------------------------------------------------- I 従う割合
NO = {"家事を後ろへ": ("chores:night", "chores:tomorrow"), "惣菜・簡単な料理": ("dinner:quick", "dinner:simple")}


def follow():
    from .outcomes_more import COLS, keep_jobs, keep_year, rd
    H = {k: v for k, v in keep_jobs(rd("t3_fixed.csv")).items()}
    ten, WAYS = [(c, s) for c in CALS for s in DEV], {"100%": [{}], "70%": [{"follow": (0.7, q)} for q in (1, 2, 3)], "40%": [{"follow": (0.4, q)} for q in (1, 2, 3)], **{"断る: " + n: [{"refuse": v}] for n, v in NO.items()}}
    J = [("usual", (), "", 0, {"acts": {}}, y) for y in ten]
    for k, a in H.items():
        J += [("eight" if k[0] == "eight" else "one", k, w, i, {"acts": a, **o}, y) for w, os in WAYS.items() for i, o in enumerate(os) for y in ten]
    for g_ in GOAL:
        J += [("calc", (g_,), w, i, {"acts": {}, "calc": g_, **o}, y) for w, os in WAYS.items() for i, o in enumerate(os[:1]) for y in YEARS]
    jobs = [{"cal": y[0], "seed": y[1], **j_} for *_, j_, y in J]
    with ProcessPoolExecutor(12) as ex:
        n = len(J) - sum(x[0] == "calc" for x in J)
        R = list(ex.map(keep_year, jobs[:n], chunksize=20))
        print("いつも同じ", n, flush=True)
        R += list(ex.map(keep_year, jobs[n:]))
    base = {x[5]: r for x, r in zip(J, R) if x[0] == "usual"}
    out = []
    for (kind, key, way, i, _, y), r in zip(J, R):
        if kind == "usual":
            continue
        b = base[y]
        o = {"kind": kind, "event": key[0] if kind == "one" else "", "goal": key[1] if kind == "eight" else key[0] if kind == "calc" else "", "limit": key[2] if kind == "eight" else "1" if kind == "calc" else "", "action": key[1] if kind == "one" else "",
             "way": way, "lot": i, "calendar": y[0], "seed": y[1], "weeks": len(r["weeks"]), "scenes": r["n"].get("場面", 0), "not_followed": r["n"].get("従わない", 0), "applied": r["n"].get("入れた", 0)}
        for c in (*COLS, "v_dinner", "v_late", "v_stop", "v_food", "v_easy"):
            o["d_" + c] = sum(w[c] for w in r["weeks"]) - sum(w[c] for w in b["weeks"])
            o["usual_" + c] = sum(w[c] for w in b["weeks"])
        o["d_yen"] -= r["stock"] - b["stock"]
        out.append(o)
    (OUT / "outcomes_I").mkdir(exist_ok=True)
    write(OUT / "outcomes_I" / "follow.csv", out)
    print(len(out), "行")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["follow", "J", "K", "H", "F", "G"])
    a = ap.parse_args().what
    {"follow": follow, "J": j, "K": k, "H": h, "F": f, "G": g}[a]()


if __name__ == "__main__":
    main()

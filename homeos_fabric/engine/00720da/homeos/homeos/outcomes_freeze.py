"""冷凍を続けた家（H2）と、お金を「払った分」と「在庫の分」に分けた表（計画の8章「冷凍と在庫の数え方を足す」）。

  python -m homeos.outcomes_freeze year    → out/outcomes_H/freeze_year.csv
  python -m homeos.outcomes_freeze paid    → out/outcomes_wide/paid_*.csv
"""
from __future__ import annotations

import argparse
import itertools
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from statistics import mean

from . import outcomes_more, variants
from .compare_easy import CALS, OUT
from .house import House
from .outcomes import DEV, write
from .outcomes_next import EPS, Ev, load, n_of
from .propose import action_of

WAYS = {"今までどおり": "", "冷凍": "freeze", "在庫を見る": "aware", "両方": "both"}


class Count(House):
    """冷凍した量・使った量・捨てた量と、捨てた食材の値段を数える家（動きは変えない）。"""

    def _ice(self):
        return sum(l.g for l in self.inv if l.frozen)

    def _add(self, k, v):
        self.met[k] = self.met.get(k, 0) + v

    def _consume(self, need, allow_short=0.0, prio=()):
        a = self._ice()
        r = super()._consume(need, allow_short, prio)
        self._add("ice_used", a - self._ice())
        return r

    def _end_day(self):
        for l in self.inv:
            if l.true <= self.d:                             # House._end_day で捨てるものと同じ条件
                self._add("lost_yen_" + ("ice" if l.frozen else "leftover" if l.cat == "leftover" else "fresh"), l.g * l.ppg)
                if l.frozen:
                    self._add("ice_lost", l.g)
        super()._end_day()


def stock(h):
    f = lambda z: (sum(l.g for l in h.inv if l.frozen == z), sum(l.g * l.ppg for l in h.inv if l.frozen == z))      # noqa: E731
    return f(False), f(True)


def year(job):
    """outcomes_more.keep_year と同じ歩き方で、H で足した食材の行動を、10種類の場面のたびに入れる。"""
    cal, seed, way = job
    variants.make("base", cal, seed)
    v = WAYS[way]
    if v:
        variants._add4({})
    got, snap, homes, real, walk = Counter(), {}, [], outcomes_more.House, outcomes_more.walk

    class Home(Count):
        def _start_day(self):
            snap[self.d] = stock(self)
            super()._start_day()

    def go(h):
        homes.append(h)
        a, b = outcomes_more.span(h.world)
        for sc, ev in walk(h):
            nxt = bool(sc.context.get("next"))
            if v and a <= h.d + nxt < b:
                got["場面"] += 1
                action_of(("next+" if nxt else "") + "food:" + v).apply(h)
            yield sc, ev

    outcomes_more.House, outcomes_more.walk = Home, go
    real_freeze = variants.freeze

    def frz(h, i, frac):
        got["冷凍g"] += next((l.g for l in h.inv if l.id == i), 0)
        got["冷凍回"] += 1
        real_freeze(h, i, frac)
    variants.freeze = frz
    try:
        r = outcomes_more.keep_year({"cal": cal, "seed": seed, "acts": {}})
    finally:
        outcomes_more.House, outcomes_more.walk, variants.freeze = real, walk, real_freeze
        variants.make("base", cal, seed)
    h = homes[0]
    a, b = outcomes_more.span(h.world)
    s0, s1, R = snap[a], snap[b], h.day_rows[a:b]
    S = lambda k: sum(x.get(k, 0) for x in R)      # noqa: E731
    return {"way": way, "calendar": cal, "seed": seed, "weeks": len(r["weeks"]), "scenes": got["場面"], **{k: sum(w[k] for w in r["weeks"]) for k in ("food", "elec", "time", "loss_g", "kid_short", "no_handmade", "after21", "broken", "v_food")},
            "stock0_fresh": s0[0][1], "stock0_ice": s0[1][1], "stock1_fresh": s1[0][1], "stock1_ice": s1[1][1], "stock1_ice_g": s1[1][0], "lost_yen_fresh": S("lost_yen_fresh"), "lost_yen_ice": S("lost_yen_ice"), "lost_yen_leftover": S("lost_yen_leftover"),
            "ice_in": got["冷凍g"], "ice_n": got["冷凍回"], "ice_used": S("ice_used"), "ice_lost": S("ice_lost"), "ice_peak": max(snap[d][1][0] for d in range(a, b + 1)), "shortage_g": S("shortage_g"), "simple_quick": sum(x["dinner"] in ("simple", "quick") for x in R)}


def years():
    jobs = [(c, s, w) for w in WAYS for c in CALS for s in DEV]
    with ProcessPoolExecutor(4) as ex:
        R = list(ex.map(year, jobs))
    write(OUT / "outcomes_H" / "freeze_year.csv", R)
    for r in R:
        assert abs(r["ice_in"] - r["ice_used"] - r["ice_lost"] - r["stock1_ice_g"]) < 5, r
    n = len(CALS) * len(DEV)
    for w in WAYS:
        X = [r for r in R if r["way"] == w]
        print(w, {k: round(sum(r[k] / r["weeks"] for r in X) / n, 2) for k in X[0] if k not in ("way", "calendar", "seed", "weeks") and not k.startswith("stock") and k != "ice_peak"}, {k: round(mean(r[k] for r in X)) for k in ("stock0_fresh", "stock1_fresh", "stock1_ice", "stock1_ice_g", "ice_peak")})


# ---------------------------------------------------------------- 払った分と在庫の分
def paid():
    W = {"yen": 100, "paid": 100}
    act, pairs, cells = [], [], []
    for name, d in (("家族10年", OUT / "outcomes"), ("base（4年）", OUT / "outcomes_A" / "base"), ("行動を足した（4年）", OUT / "outcomes_H" / "H_add4")):
        for ev, X in load(d, ("yen", "food", "elec")).items():
            for x in X:
                for r, e in x.acts.values():
                    r["paid"], e["paid"] = r["food"] + r["elec"], e["food"] + e["elec"]
            M = {}
            for q in sorted({q for x in X for q in x.parts}):
                R = [x.acts[q][0] for x in X if q in x.acts]
                if R:
                    y, p = mean(r["yen"] for r in R), mean(r["paid"] for r in R)
                    act.append({"ledger": name, "event": ev, "action": q, "scenes": len(R), "yen": y, "paid": p, "stock": y - p, "flip": int(y * p < 0 and min(abs(y), abs(p)) >= 50)})
            for p, q in itertools.combinations(sorted({q for x in X for q in x.parts}), 2):      # 同じ場面で両方選べるときだけ比べる
                R = [(x.acts[p][0], x.acts[q][0]) for x in X if p in x.acts and q in x.acts]
                if len(R) >= 20:
                    a, b = mean(r["yen"] - s["yen"] for r, s in R), mean(r["paid"] - s["paid"] for r, s in R)
                    pairs.append({"ledger": name, "event": ev, "a": p, "b": q, "scenes": len(R), "yen_a_minus_b": a, "paid_a_minus_b": b, "flip": int(a * b < 0 and min(abs(a), abs(b)) >= 100)})
            E = Ev(X, W)
            for lim in (0, 1):
                y, p = E.four("yen", lim), E.four("paid", lim)
                z, same = [], []
                for x in X:
                    A = {k: r for k, (r, _) in x.acts.items() if not (lim and r["broken"] > EPS)}
                    by = {g: min(A, key=lambda k: (round(A[k][g], 6), n_of(k), k)) for g in W}      # noqa: B023
                    z.append(A[by["yen"]]["paid"] - A[by["paid"]]["paid"])
                    same.append((A[by["yen"]]["paid"], A[by["paid"]]["yen"]))
                cells.append({"ledger": name, "event": ev, "limit": lim, "scenes": len(X), "any_better_yen": y["any_better"], "any_better_paid": p["any_better"], "best_yen": y["best_mean"], "best_paid": p["best_mean"], "gain_yen": y.get("gain"), "gain_paid": p.get("gain"),
                              "near": mean(v <= 100 + EPS for v in z), "paid_of_yen_best": mean(a for a, _ in same), "yen_of_paid_best": mean(b for _, b in same), "same_yen": y.get("same_mean"), "same_paid": p.get("same_mean"), "same_actions_yen": y.get("same_actions"), "same_actions_paid": p.get("same_actions")})
    for n, v in (("actions", act), ("pairs", pairs), ("cells", cells)):
        write(OUT / "outcomes_wide" / f"paid_{n}.csv", v)
    for n in dict.fromkeys(r["ledger"] for r in act):
        c = defaultdict(int)
        for r in act:
            c["行動の向きが逆"] += r["ledger"] == n and r["flip"]
            c["行動"] += r["ledger"] == n
        for r in pairs:
            c["順番が入れ替わる組"] += r["ledger"] == n and r["flip"]
            c["組"] += r["ledger"] == n
        print(n, dict(c))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["year", "paid"])
    {"year": years, "paid": paid}[ap.parse_args().what]()


if __name__ == "__main__":
    main()

"""続けた家をいろいろな条件で回す（計画の8章「台帳をもう一度広げる」の L・N・O）。事実だけを出し、どれが良いかは決めない。

  python -m homeos.outcomes_year busy    → out/outcomes_L/busy.csv      忙しさの順位と、場面ごとの従う割合のもと
  python -m homeos.outcomes_year L       → out/outcomes_L/years.csv     断り方に偏りがある家
  python -m homeos.outcomes_year N       → out/outcomes_N/years.csv     家の違いごとに続けた家（先に run_next N で台帳を作る）
  python -m homeos.outcomes_year O       → out/outcomes_O/years.csv     足した行動を続けた家
"""
from __future__ import annotations

import argparse
import bisect
import csv
import hashlib
import itertools
import pickle
import random
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from types import SimpleNamespace

from . import propose, variants
from .compare_easy import CALS, DAYS, OUT, WARM
from .four_homes import event_of
from .house import House, late_night
from .outcomes import COLS, DEV, GOAL, _r, expected, write
from .outcomes_more import EIGHT, span, walk
from .outcomes_next import EPS, Ev, load, see
from .outcomes_table import WIDTH
from .propose import KID, PLAN, TOL, Table, action_of, key_of, parse, try_all
from .real_weather import load_real, real_world
from .scenes import Watcher

TEN = [(c, s) for c in CALS for s in DEV]
V = ("v_dinner", "v_late", "v_stop", "v_food", "v_easy")
CACHE = OUT / "_cache_year"
SLOPE = 0.3                                              # いちばん余裕のある日と忙しい日の、従う割合の平均からの開き [推測]
NO = {"家事を後ろへ": ("chores:night", "chores:tomorrow"), "惣菜・簡単な料理": ("dinner:quick", "dinner:simple")}


# ---------------------------------------------------------------- 家族を1年
def weeks_of(h, a, b):
    """週ごとの数（outcomes_more.keep_year と同じ数え方。土日の夜だけ足した）。"""
    keep, W = PLAN["keep"], []
    for d in range(a, b, 7):
        R = h.day_rows[d:d + 7]
        days = [r for r in R if r["eve"]["weekday"] != 6]
        work = [r for r in days if r["eve"]["workday"]]
        e, off = [r["eve"] for r in work], [r["eve"] for r in R if not r["eve"]["workday"]]
        late, easy = sum(late_night(h.world.day(r["day"]), r["eve"]) for r in work), sum(r["dinner"] in ("simple", "quick") for r in work)
        S = lambda k: sum(r[k] for r in R)      # noqa: B023, E731
        w = {"kid_short": sum(max(0, KID - x["kid_min"]) for x in e), "no_handmade": sum(not (r["dinner"] in ("handmade", "stock") and r["eve"]["dinner_at"] is not None and r["eve"]["dinner_at"] <= 1170) for r in work),
             "yen": S("elec_yen") + S("food_yen"), "after21": sum(x["after21"] for x in e), "elec": S("elec_yen"), "food": S("food_yen"), "time": S("chore_min") + S("shopping_min"), "loss_g": S("loss_direct_g") + S("loss_leftover_g"), "wet": S("wet"),
             "v_dinner": sum((x["dinner_at"] or 0) > keep["dinner_by"] for x in e), "v_late": max(0, late - keep["late_days"]), "v_stop": sum(x["end"] > keep["stop_at"] for x in e),
             "v_food": int(sum(r["food_yen"] for r in days) > keep["food_week"]), "v_easy": max(0, easy - keep["easy_dinners"]),
             "shortage_g": S("shortage_g"), "shop_days": sum(r["shopping_min"] > 0 for r in R), "off_after21": sum(x["after21"] for x in off), "off_kid_min": sum(x["kid_min"] for x in off)}
        w["broken"] = sum(w[k] for k in V)
        W.append(w)
    return W


def plan_now(h, sc, g):
    """outcomes_more.plan_now と同じ決まり。行動の差し替えが届くように、propose を通して呼ぶ。"""
    nxt = bool(sc.context.get("next"))
    tb = Table(h, PLAN["futures"], 0, PLAN["keep"], nxt)
    try_all(tb, (propose.choices_next if nxt else propose.choices)(h))
    e = {k: expected(r) for k, r in tb.rows.items()}
    e0 = e["keep"]
    d = {k: {c: _r(v[c] - e0[c]) for c in (g, "broken")} for k, v in e.items()}
    return min((k for k, v in d.items() if not v["broken"] > TOL + EPS), key=lambda k: (round(d[k][g], 6), len(parse(k)), k.removeprefix("next+")))


def family(job) -> dict:
    """acts: 場面の種類 → 行動。calc: 目標。rate: {(日, 種類): 従う割合}（なければ p）。lot: くじの番号。refuse: 従わない部分。every: 10種類の場面のたびに入れる部分。"""
    cal, seed = job["cal"], job["seed"]
    cfg, world = variants.make(job.get("var", "base"), cal, seed)
    h = House(cfg, world)
    h.track = True
    a, b = span(world)
    log, acts, rate, early = [], job.get("acts") or {}, job.get("rate"), []
    for sc, ev in walk(h):
        nxt = bool(sc.context.get("next"))
        t = h.d + nxt
        if not a <= t < b:
            continue
        ch = lambda: {k: [x for x, _ in v] for k, v in (propose.choices_next if nxt else propose.choices)(h).items()}      # noqa: B023, E731
        if job.get("every"):
            k, v = job["every"].split(":")
            if v in ch().get(k, ()):
                action_of(("next+" if nxt else "") + job["every"]).apply(h)
                log.append((t, ev, 1, job["every"]))
                early += [t] if k == "early" else []
            continue
        if ev not in EIGHT or not (job.get("calc") or ev in acts):
            continue
        p = rate[h.d, ev] if rate is not None else job.get("p", 1)
        if random.Random(f"{cal}-{seed}-{h.d}-{ev}-{job.get('lot', 0)}").random() >= p:
            log.append((h.d, ev, 0, ""))
            continue
        if job.get("calc"):
            key = plan_now(h, sc, job["calc"])
        else:
            c = ch()
            key = key_of({k: v for k, v in parse(acts[ev]).items() if v in c[k]}, nxt)
        if job.get("refuse"):
            key = key_of({k: v for k, v in parse(key).items() if f"{k}:{v}" not in job["refuse"]}, key.startswith("next+"))
        log.append((h.d, ev, 1, key))
        if key != "keep":
            action_of(key).apply(h)
    h.run_until(DAYS + 1, 0)
    W = weeks_of(h, a, b)
    variants.make("base", cal, seed)
    return {"weeks": W, "log": log, "a": world.day(a).date.isoformat(), "b": world.day(b - 1).date.isoformat(), "stock": h.stock_yen[b] - h.stock_yen[a], "early": len(set(early))}


def total(r, b, cols):
    """今までどおりとの差（1年の合計）。お金は、残った食材の分を引く（台帳と同じ）。"""
    o = {"d_" + c: sum(w[c] for w in r["weeks"]) - sum(w[c] for w in b["weeks"]) for c in cols}
    o["d_paid"] = o["d_food"] + o["d_elec"]
    o["d_yen"] -= r["stock"] - b["stock"]
    return {"weeks": len(r["weeks"]), **o, **{"usual_" + c: sum(w[c] for w in b["weeks"]) for c in cols}}


CF = (*COLS, *V, "shortage_g", "shop_days", "off_after21", "off_kid_min")


# ---------------------------------------------------------------- いつも同じ行動（測る年と、種も天気の年も違う年で選ぶ）
def others(y):
    return [(c, str(s)) for c, s in TEN if c != y[0] and s != y[1]]


def same_acts(D, goals, skip=()):
    """(目標, 年) → {場面の種類: 行動}。場面が8より少なければ、その種類では何もしない。"""
    out = defaultdict(dict)
    for ev, X in D.items():
        if ev in skip:
            continue
        E = Ev(X, goals)
        for g in goals:
            for y in TEN:
                c = E.fixed(g, 1, others(y))
                if c:
                    out[g, y][ev] = "+".join(c)
    return out


def sums(D, r, y, g, acts=None):
    """同じ期間の場面について、台帳の差を足したもの。acts がなければ、台帳の見込みで選んだ行動。"""
    o = Counter()
    for ev, X in D.items():
        for x in X:
            if x.year != (y[0], str(y[1])) or not r["a"] <= x.s["target_date"] <= r["b"] or acts is not None and ev not in acts:
                continue
            k = see(x, g, 1) if acts is None else "+".join(q for q in acts[ev].split("+") if q in x.parts) or "keep"
            o["sum_n"] += 1
            for c, v in x.acts[k][0].items():
                o["sum_" + c] += v
    return o


# ---------------------------------------------------------------- L 忙しさ
def usual(y):
    """今までどおりの家の、仕事のある日ごとの帰宅と夜の家事、8種類の場面の日。"""
    cfg, world = variants.make("base", *y)
    h = House(cfg, world)
    h.track = True
    a, b = span(world)
    S = [(h.d, h.d + bool(sc.context.get("next")), ev) for sc, ev in walk(h) if ev in EIGHT]
    h.run_until(DAYS + 1, 0)
    D = {r["day"]: (world.day(r["day"]).wife_return + world.day(r["day"]).husband_return, r["eve"]["after21"]) for r in h.day_rows if a <= r["day"] < b and r["eve"]["workday"]}
    return y, D, [(d, t, ev) for d, t, ev in S if a <= t < b]


def busy():
    with ProcessPoolExecutor(10) as ex:
        R = list(ex.map(usual, TEN))
    rows, A = [], {(y, d): v for y, D, _ in R for d, v in D.items()}
    srt = [sorted(v[i] for v in A.values()) for i in (0, 1)]
    rank = lambda i, v: (bisect.bisect_left(srt[i], v) + bisect.bisect_right(srt[i], v)) / 2 / len(srt[i])      # noqa: E731
    score = {k: (rank(0, v[0]) + rank(1, v[1])) / 2 for k, v in A.items()}
    z = sorted(score[y, t] for y, _, S in R for _, t, _ in S if (y, t) in score)
    place = lambda s: (bisect.bisect_left(z, s) + bisect.bisect_right(z, s)) / 2 / len(z)      # noqa: E731
    for (y, d), s in sorted(score.items()):
        rows.append({"calendar": y[0], "seed": y[1], "day": d, "return_sum": A[y, d][0], "after21": A[y, d][1], "score": f"{s:.6f}", "place": f"{place(s):.6f}"})
    (OUT / "outcomes_L").mkdir(exist_ok=True)
    write(OUT / "outcomes_L" / "busy.csv", rows)
    sc = Counter((ev, "土日" if (y, t) not in score else "") for y, _, S in R for _, t, ev in S)
    print(len(rows), "日", len(z), "場面（仕事のある日）", dict(sc), "順位の平均", round(sum(place(v) for v in z) / len(z), 4))


class Rate(dict):
    """(日, 種類) → 従う割合。前の日に決める種類は、次の日の忙しさで決める。"""

    def __init__(self, P, p, sign):
        super().__init__()
        self.P, self.p, self.sign = P, p, sign

    def __missing__(self, k):
        d, ev = k
        s = self.P.get(d + ev.endswith("tomorrow"))
        return self.p if s is None else self.p + self.sign * SLOPE * (1 - 2 * s)


def places():
    P = defaultdict(dict)
    with open(OUT / "outcomes_L" / "busy.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            P[r["calendar"], int(r["seed"])][int(r["day"])] = float(r["place"])
    return P


def pool(jobs, n=14, chunk=1):
    """1年ごとの結果を _cache に残し、止まっても続きから回せるようにする（コードを変えたら消すこと）。"""
    CACHE.mkdir(exist_ok=True)
    t0, out = time.time(), []
    with ProcessPoolExecutor(n) as ex:
        for i, r in enumerate(ex.map(run1, jobs, chunksize=chunk), 1):
            out.append(r)
            if i % 100 == 0 or i == len(jobs):
                print(i, "/", len(jobs), round(time.time() - t0), "秒", flush=True)
    return out


def run1(job):
    f = CACHE / (hashlib.sha1(repr(sorted((k, (v.p, v.sign) if k == "rate" else v) for k, v in job.items())).encode()).hexdigest() + ".pkl")
    if f.exists():
        return pickle.loads(f.read_bytes())
    r = other(job) if job.get("kind") else family(job)
    f.write_bytes(pickle.dumps(r))
    return r


def L():
    P, D = places(), load(OUT / "outcomes", GOAL)
    A = same_acts({e: D[e] for e in EIGHT}, WIDTH)
    ways = [("100%", 0, {})]
    for p in (0.7, 0.4):
        for q in range(1, 6):
            ways += [(f"どの日も同じ {p:.0%}", q, {"p": p, "lot": q}), (f"忙しい日ほど断る {p:.0%}", q, {"tilt": (p, 1), "lot": q}), (f"余裕のある日ほど断る {p:.0%}", q, {"tilt": (p, -1), "lot": q})]
    ways += [("断る: " + n, 0, {"refuse": v}) for n, v in NO.items()]
    J = [("usual", "", "", 0, y, {}) for y in TEN]
    for kind in ("same", "calc"):
        J += [(kind, g, w, q, y, {**o, **({"calc": g} if kind == "calc" else {"acts": A[g, y]})}) for g in GOAL for w, q, o in ways for y in TEN]
    jobs = []
    for *_, y, o in J:
        o = dict(o)
        if "tilt" in o:
            o["rate"] = Rate(P[y], *o.pop("tilt"))
        jobs.append({"cal": y[0], "seed": y[1], **o})
    save(J, jobs, OUT / "outcomes_L", {"same": A}, D, ("way", "lot"))


def save(J, jobs, out, acts, D, names):
    """J: (勧め方, 目標, 名前1, 名前2, 年, 中身)。1行＝1年。"""
    out.mkdir(exist_ok=True)
    first = [i for i, j in enumerate(jobs) if not j.get("calc")]
    last = [i for i, j in enumerate(jobs) if j.get("calc")]
    R = dict(zip(first, pool([jobs[i] for i in first], chunk=10)))
    R.update(zip(last, pool([jobs[i] for i in last])))
    base, rows, logs = {}, [], []
    for i, (kind, g, n1, n2, y, _) in enumerate(J):
        if kind == "usual":
            base[n1 if names[0] == "cond" else "", y] = R[i]
    for i, (kind, g, n1, n2, y, o) in enumerate(J):
        if kind == "usual":
            continue
        r, b = R[i], base[n1 if names[0] == "cond" else "", y]
        c = Counter((ev, f) for _, ev, f, _ in r["log"])
        x = {"kind": kind, "goal": g, names[0]: n1, names[1]: n2, "calendar": y[0], "seed": y[1], "scenes": len(r["log"]), "followed": sum(f for _, _, f, _ in r["log"]), "applied": sum(bool(k) and k != "keep" for *_, k in r["log"]), **total(r, b, r.get("cols", CF))}
        if D is not None and n1 in ("100%",) or names[0] == "cond" and D is not None:
            x.update(sums(D[n1] if names[0] == "cond" else {e: D[e] for e in EIGHT}, b, y, g, o.get("acts") if kind == "same" else None))
        rows.append(x)
        logs += [{"kind": kind, "goal": g, names[0]: n1, names[1]: n2, "calendar": y[0], "seed": y[1], "event": ev, "scenes": c[ev, 0] + c[ev, 1], "followed": c[ev, 1]} for ev in dict.fromkeys(e for e, _ in c)]
    write(out / "years.csv", rows)
    write(out / "followed.csv", logs)
    write(out / "same_actions.csv", [{"cond": n, "goal": g, "calendar": y[0], "seed": y[1], "event": ev, "action": k} for n, A in acts.items() for (g, y), M in A.items() for ev, k in M.items()])
    print(len(rows), "行 →", out / "years.csv")


# ---------------------------------------------------------------- N 独身・老夫婦の1年
def other(job) -> dict:
    """outcomes_others.live と同じ歩き方で、場面のたびに行動を入れ続ける。"""
    from . import outcomes_others as oo
    kind, cal, seed = job["kind"], job["cal"], job["seed"]
    variants.make("base", cal, seed)                      # 差し替えを元に戻しておく
    cfg = load_real(kind)
    if kind == "elderly":
        cfg["chores"]["dinner_simple"] = oo.SIMPLE_ELDERLY
    h = oo.Home(cfg, real_world(cfg, cal, seed))
    h.track, h.cook_choice = True, kind == "single"
    a, b = span(h.world)
    w, log, stock, acts = Watcher(cfg, daily=False, changed=True), [], {}, job.get("acts") or {}
    while h.d < DAYS:
        h.step()
        if h.m == 0:
            stock[h.d] = sum(l.g * l.ppg for l in h.inv)
        o_, h.obs = h.obs, []
        if h.d < WARM:
            w.detect(h, o_)
            continue
        for sc in [s for s in w.detect(h, o_) if s.kind in oo.KINDS]:
            nxt, ev = bool(sc.context.get("next")), event_of(sc)
            if not a <= h.d + nxt < b or not (job.get("calc") or ev in acts):
                continue
            if sc.kind in ("drink", "cook", "guests"):
                A = {"keep" if x.key == "keep" else "act:" + x.key: x.apply for x in sc.actions}
            else:
                ch = oo.old_choices(h, nxt) if kind == "elderly" else {k: [v for v, _ in vs] for k, vs in (propose.choices_next if nxt else propose.choices)(h).items()}
                keys = [key_of({k: v for k, v in zip(propose.PARTS, vs) if v}, nxt) for vs in itertools.product(*[[None] + ch[k] for k in propose.PARTS])]
                A = {k: oo.old(k) if kind == "elderly" else action_of(k).apply for k in keys}
            if len(A) < 2:
                continue
            if job.get("calc"):
                tb = Table(h, PLAN["futures"], 0, PLAN["keep"], nxt)
                past = [r for r in h.day_rows[-7:] if tb.first == h.d and h.d - h.wd.weekday <= r["day"] < h.d and r["eve"]["weekday"] != 6]
                E = {}
                for k, fn in A.items():
                    ms = []
                    for fw in tb.fws:
                        x = h.clone(fw, dt=5)
                        propose._blind_lots(x, h.d)
                        fn(x)
                        x._presence()
                        propose.fly(x, (tb.sun, 0), 15)
                        ms.append(oo.measure(x, kind, tb.first, past))
                    E[k] = {c: sum(m[c] for m in ms) / len(ms) for c in (job["calc"], "broken")}
                d = {k: {c: _r(v[c] - E["keep"][c]) for c in v} for k, v in E.items()}
                key = min((k for k, v in d.items() if not v["broken"] > TOL + EPS), key=lambda k: (round(d[k][job["calc"]], 6), 0 if k == "keep" else k.count("+") + (not nxt), k.removeprefix("next+")))
            else:
                parts = {q for k in A if k != "keep" for q in k.removeprefix("next+").split("+")}
                c = "+".join(q for q in acts[ev].split("+") if q in parts)
                key = ("next+" if nxt else "") + c if c else "keep"
            log.append((h.d, ev, 1, key))
            if key != "keep":
                A[key](h)
                h._presence()
    h.run_until(DAYS + 1, 0)
    W = [oo.measure(SimpleNamespace(day_rows=h.day_rows[d:d + 7], inv=[]), kind, d, []) for d in range(a, b, 7)]
    return {"weeks": W, "cols": tuple(W[0]), "log": log, "a": h.world.day(a).date.isoformat(), "b": h.world.day(b - 1).date.isoformat(), "stock": stock[b] - stock[a]}


def N():
    from .outcomes_others import GOALS
    D, A, J, G_ = {}, {}, [], {}
    for n in variants.A:
        D[n], G_[n] = load(OUT / "outcomes_N" / n, (*COLS[:-1],)), WIDTH
    for k in GOALS:
        X = load(OUT / "outcomes_K" / k, (*GOALS[k], *(c for c in ("food", "elec") if c not in GOALS[k])))
        D[k], G_[k] = {e: v for e, v in X.items() if not e.startswith("quiet")}, GOALS[k]
    for n, goals in G_.items():
        A[n] = same_acts(D[n], goals)
        J += [("usual", "", n, "", y, {}) for y in TEN]
        J += [(kind, g, n, "", y, {"calc": g} if kind == "calc" else {"acts": A[n][g, y]}) for kind in ("same", "calc") for g in goals for y in TEN]
    jobs = [{"cal": y[0], "seed": y[1], **({"kind": n} if n in GOALS else {"var": n}), **o} for _, _, n, _, y, o in J]
    save(J, jobs, OUT / "outcomes_N", A, D, ("cond", "way"))


# ---------------------------------------------------------------- O 足した行動を続けた家
def O():      # noqa: E743
    J = [("usual", "", "", 0, y, {"var": "O_add5"}) for y in TEN] + [("every", "", q, 0, y, {"var": "O_add5", "every": q}) for q in variants.FIVE for y in TEN]
    jobs = [{"cal": y[0], "seed": y[1], **o} for *_, y, o in J]
    R = pool(jobs, chunk=2)
    base, rows = {j[4]: r for j, r in zip(J, R) if j[0] == "usual"}, []
    for (kind, _, q, _, y, _), r in zip(J, R):
        if kind != "usual":
            rows.append({"action": q, "calendar": y[0], "seed": y[1], "applied": len(r["log"]), "days": len({t for t, *_ in r["log"]}), "early_days": r["early"], "stock": r["stock"] - base[y]["stock"], **total(r, base[y], CF)})
    (OUT / "outcomes_O").mkdir(exist_ok=True)
    write(OUT / "outcomes_O" / "years.csv", rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["busy", "L", "N", "O"])
    {"busy": busy, "L": L, "N": N, "O": O}[ap.parse_args().what]()


if __name__ == "__main__":
    main()

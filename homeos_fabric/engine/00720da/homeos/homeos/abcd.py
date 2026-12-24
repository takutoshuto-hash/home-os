"""A〜D の比べ方（計画の8章「A〜D の比べ方」、14章の「1. 集める」）。事実だけを出す。

A 今までどおり／B 過程ごとに別々に良くする／C 家全体で時間とお金を見て決める／D C ＋ 出来事のたびに計算し直す。
物差しは、家全体の人の時間（家事＋買い物）・払ったお金（食費＋電気）・捨てた食材。

  python -m homeos.abcd run   → out/outcomes_ABCD/years.csv・choices.csv・ABCD.md
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import pickle
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

from . import propose, variants
from .compare_easy import DAYS, OUT
from .house import House
from .outcomes import _r, expected
from .outcomes_more import EIGHT, span, walk
from .outcomes_next import EPS
from .paths import FAM, FOLDS, MAXN, TOP, agg, jid, job_of, ledgers, levers, make_p, name, pool, promises_of, weeks, write, years_of
from .propose import PLAN, TOL, Table, action_of, key_of, parse, try_all

DIR, CACHE = OUT / "outcomes_ABCD", OUT / "_cache_ABCD"
VER = "D1"
PRICES = (500, 1000, 2000)                                 # 1時間の値段（円）
DOMAIN = {"買い物": (("shop", "look", "sale", "freeze", "oshop"), "food"), "洗濯": (("dry",), "elec"), "料理": (("handmade", "late_cook"), "food")}
EXTRA = {("shop", "bulk"), ("shop", "none"), ("shop", "net17"), ("chores", "sat")}
WID = {"time": 15, "paid": 100, "loss_g": 100}


def obj(x, price):
    return x["food"] + x["elec"] + price * x["time"] / 60


# ---------------------------------------------------------------- 1年（D はその場で計算し直す）
def plan_d(h, sc, price):
    """エンジンがもともと持つ行動の中から、未来10通りの見込みで「お金＋値段×時間」がいちばん小さいもの（守る条件を破るものは除く。outcomes_year.plan_now と同じ決まり）。"""
    nxt = bool(sc.context.get("next"))
    ch = (propose.choices_next if nxt else propose.choices)(h)
    ch = {k: [] if k == "early" else [(v, j) for v, j in vs if (k, v) not in EXTRA] for k, vs in ch.items()}
    tb = Table(h, PLAN["futures"], 0, PLAN["keep"], nxt)
    try_all(tb, ch)
    e = {k: expected(r) for k, r in tb.rows.items()}
    e0 = e["keep"]
    ok = [k for k, v in e.items() if not _r(v["broken"] - e0["broken"]) > TOL + EPS]
    return min(ok, key=lambda k: (round(obj(e[k], price) - obj(e0, price), 6), len(parse(k)), k.removeprefix("next+")))


def life(job) -> dict:
    cal, seed = job["cal"], job["seed"]
    cfg, world = make_p(job.get("var", "base"), cal, seed, job.get("habit"))
    h = House(cfg, world)
    h.track = True
    a, b = span(world)
    acts, o, calc, n = job.get("acts") or {}, job.get("o") or (), job.get("calc"), 0
    for sc, ev in walk(h):
        nxt = bool(sc.context.get("next"))
        t = h.d + nxt
        if not a <= t < b or not (o or ev in EIGHT and (calc or ev in acts)):
            continue
        c = {k: [x for x, _ in v] for k, v in (propose.choices_next if nxt else propose.choices)(h).items()}
        parts = {}
        if ev in EIGHT and calc:
            parts = parse(plan_d(h, sc, calc))
        elif ev in EIGHT and ev in acts:
            parts = {k: v for k, v in parse(acts[ev]).items() if v in c[k]}
        for q in o:
            k, v = q.split(":")
            if k not in parts and v in c.get(k, ()):
                parts[k] = v
        if parts:
            action_of(key_of(parts, nxt)).apply(h)
            n += 1
    h.run_until(DAYS + 1, 0)
    W = weeks(h, a, b)
    for w, d in zip(W, range(a, b, 7)):
        w["shop_min"] = sum(r["shopping_min"] for r in h.day_rows[d:d + 7])
    variants.make("base", cal, seed)
    S = Counter()
    for w in W:
        S.update(w)
    return {"sum": dict(S), "n": len(W), "stock": h.stock_yen[b] - h.stock_yen[a], "early": 0, "applied": n}


def run1(job):
    f = CACHE / (hashlib.sha1(repr((VER, sorted((k, repr(v)) for k, v in job.items()))).encode()).hexdigest() + ".pkl")
    if f.exists():
        return pickle.loads(f.read_bytes())
    r = life(job)
    f.write_bytes(pickle.dumps(r))
    return r


def pool2(jobs, n=15):
    CACHE.mkdir(exist_ok=True)
    (CACHE / ".gitignore").write_text("*\n")
    t0, R = time.time(), {}
    todo = list({jid(j): j for j in jobs}.values())
    todo.sort(key=lambda j: -bool(j.get("calc")))                       # 重いものを先に
    with ProcessPoolExecutor(n) as ex:
        for i, (j, r) in enumerate(zip(todo, ex.map(run1, todo)), 1):
            R[jid(j)] = r
            if i % 50 == 0 or i == len(todo):
                print("ABCD", i, "/", len(todo), round(time.time() - t0), "秒", flush=True)
    return R


# ---------------------------------------------------------------- 決める（決める年だけ）
def decide():
    D = ledgers()
    PR = {(v, f): promises_of(D[v], FOLDS[f][0]) for v in FAM for f in FOLDS}
    LV = {(v, f): [l for l in levers(v, PR[v, f]) if l[0] != "early"] for v in FAM for f in FOLDS}
    J = [job_of(v, y, c, PR[v, f]) for v in FAM for f in FOLDS for y in years_of(FOLDS[f][0]) for c in [(), *[(l,) for l in LV[v, f]]]]
    R = pool(J)
    A = lambda v, f, c: agg([R[jid(job_of(v, y, c, PR[v, f]))] for y in years_of(FOLDS[f][0])])      # noqa: E731
    B, cand = {}, {}
    for v in FAM:
        for f in FOLDS:
            u = A(v, f, ())
            d1 = {l: {k: x - u[k] for k, x in A(v, f, (l,)).items() if k in u} for l in LV[v, f]}
            pick = []
            for dom, (keys, m) in DOMAIN.items():
                for k in keys:
                    opts = [l for l in LV[v, f] if l[0] == k]
                    best = min(opts, key=lambda l: (round(d1[l][m], 6), name((l,)))) if opts else None
                    if best and d1[best][m] < -1e-9:
                        pick.append(best)
            B[v, f] = tuple(pick)
            C = []
            for n in range(0, MAXN + 1):
                for c in itertools.combinations(LV[v, f], n):
                    if len({k for k, _ in c}) == n:
                        C.append((c, {k: u[k] + sum(d1[l][k] for l in c) for k in u}))
            for p in PRICES:
                C.sort(key=lambda x: (round(obj(x[1], p), 6), len(x[0]), name(x[0])))
                cand[v, f, p] = [c for c, _ in C[:TOP]]
    R.update(pool([job_of(v, y, c, PR[v, f]) for (v, f, _), X in cand.items() for c in X for y in years_of(FOLDS[f][0])]))
    Cpick = {k: min(X, key=lambda c: (round(obj(A(k[0], k[1], c), k[2]), 6), len(c), name(c))) for k, X in cand.items()}
    return PR, B, Cpick


def run():
    DIR.mkdir(exist_ok=True)
    PR, B, C = decide()
    rows, J = [], []
    plan = {}
    for v in FAM:
        for f, (sel, ver) in FOLDS.items():
            for p in PRICES:
                c = C[v, f, p]
                d = tuple(l for l in c if l[0] != "prom")
                plan[v, f, p] = {"A": job_of(v, ("", 0), (), PR[v, f]), "B": job_of(v, ("", 0), B[v, f], PR[v, f]), "C": job_of(v, ("", 0), c, PR[v, f]),
                                 "D": {**job_of(v, ("", 0), d, PR[v, f]), "calc": p}}
                rows.append({"house": v, "fold": f, "price": p, "B": name(B[v, f]), "C": name(c), "D": name(d) + " ＋ その場で計算し直す"})
    write(DIR / "choices.csv", rows)
    for (v, f, p), K in plan.items():
        for y in years_of(FOLDS[f][1]):
            J += [{**j, "cal": y[0], "seed": y[1]} for j in K.values()]
    R = pool2(J)
    out = []
    for (v, f, p), K in plan.items():
        res = {k: agg([R[jid({**j, "cal": y[0], "seed": y[1]})] for y in years_of(FOLDS[f][1])]) for k, j in K.items()}
        for k, x in res.items():
            out.append({"house": v, "fold": f, "price": p, "kind": k, **{c: round(x[c], 3) for c in ("time", "shop_min", "paid", "food", "elec", "loss_g", "kid_avg", "after21", "off_chore", "off_after21", "broken", "no_handmade") if c in x},
                        "applied": round(sum(R[jid({**K[k], "cal": y[0], "seed": y[1]})]["applied"] for y in years_of(FOLDS[f][1])) / 5, 1)})
    write(DIR / "years.csv", out)
    from .abcd_md import main as md
    md()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["run", "check"])
    a = ap.parse_args()
    if a.what == "run":
        run()
    else:
        check()


def check():
    """D の計算が届くか、1年だけ（値段1,000円、よくある家族）。B・C と同じ作りの life が paths.life と同じか。"""
    from .paths import life as plife
    j = {"var": "base", "cal": "2025", "seed": 11}
    a, b = life(j), plife(j)
    print("今までどおり: abcd と paths が同じ", all(abs(a["sum"].get(k, 0) - sum(w[k] for w in b["weeks"])) < 1e-6 for k in b["weeks"][0]))
    t = time.time()
    d = life({**j, "calc": 1000})
    print("D 1年", round(time.time() - t), "秒", "入れた場面", d["applied"], {k: round((d["sum"][k] - a["sum"][k]) / a["n"], 1) for k in ("time", "food", "elec", "loss_g")})


if __name__ == "__main__":
    main()

"""P: 目標から逆に道を出す（計画の8章「Home OS を良くするための検証 P・Q・R」）。事実だけを出し、どれが良いかは決めない。

習慣（lifestyles の8つ）・約束（場面の種類ごとのいつも同じ行動）・O の行動5つを組み合わせた家を1年続けて回し、数の目標に届く道を探す。
選ぶ年（F1＝2025の暦、F2＝2026の暦）で見込みを作って道を選び、もう一方の暦の5年で確かめる。

  python -m homeos.paths check     確かめ（回す前の3つ）
  python -m homeos.paths run       → out/outcomes_P/runs.csv・paths.csv・singles.csv・P.md
  python -m homeos.paths md        P.md だけ作り直す
"""
from __future__ import annotations

import argparse
import json
import csv
import hashlib
import itertools
import pickle
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from . import outcomes, propose, variants
from .compare_easy import DAYS, OUT
from .config import _wrap
from .house import House
from .lifestyles import CHOICES, LOOK, QUICK_ORDER, SHOP, USUAL
from .outcomes import DEV, GOAL
from .outcomes_more import EIGHT, span, walk
from .outcomes_next import Ev, load
from .outcomes_year import other, sums, weeks_of
from .propose import action_of, key_of, parse

DIR, CACHE = OUT / "outcomes_P", OUT / "_cache_P"
VER = "P2"                                               # P2: 土日の家事に、前の日から回ってきた分を足した                                               # 計算を変えたら上げる（_cache_P の古い結果を使わないように）
FAM = ["base", *variants.A]
KINDS = ("single", "elderly")
FOLDS = {"F1": ("2025", "2026"), "F2": ("2026", "2025")}  # (選ぶ暦, 確かめる暦)
HB = ("freeze", "sale", "late_cook", "dry", "battery")
CONF = json.loads((Path(__file__).parent / "paths_targets.json").read_text(encoding="utf-8"))      # 目標は設定で渡す（数の名前を道具に書き込まない）
MODES = CONF["modes"]
MAXN, TOP = 4, 30
WK = ("kid_short", "no_handmade", "yen", "after21", "elec", "food", "time", "loss_g", "wet", "v_dinner", "v_late", "v_stop", "v_food", "v_easy", "shortage_g", "shop_days", "off_after21", "off_kid_min", "broken", "kid_sum", "workdays", "after21_days", "off_chore")
SHOWN = ("kid_avg", "no_handmade", "food", "after21_days", "paid", "time", "off_after21", "elec", "after21", "off_chore", "off_kid_min", "loss_g", "broken", "shop_days", "shortage_g", "stock", "early")


# ---------------------------------------------------------------- 家を作る・1年続ける
def handmade_of(cfg):
    return sum(x == "handmade" for x in cfg["weekly"]["dinner"])


def make_p(var, cal, seed, habit=None):
    """A の家に O の5つを選べるようにし、習慣を1つずつ書き換える（ほかは家のまま）。"""
    cfg, w = variants.make(var, cal, seed)
    variants._add5(cfg)
    if var == "A3_small":                                 # 保育園くらい: 洗濯物の取り込みは頼めない（variants._kid_until と同じ）
        g = propose.choices

        def ch(h):
            o = g(h)
            o["laundry"] = [a for a in o["laundry"] if a[0] != "kid"]
            return o
        outcomes.choices = propose.choices = ch
    habit = habit or {}
    for k, v in habit.items():
        if k == "shop":
            cfg["weekly"]["shop_days"] = SHOP[v]
        elif k == "handmade":
            quick = QUICK_ORDER[:max(0, 6 - v)]
            cfg["weekly"]["dinner"] = ["out" if d == 5 else "quick" if d in quick else "handmade" for d in range(7)]
        elif k == "look":
            cfg["food"]["shop_visibility"] = LOOK[v]
    if "box" in habit or any(k in habit for k in HB):     # box: 習慣の箱だけを今までどおりの値で入れる（確かめ用）
        cfg["habits"] = _wrap({k: habit.get(k, USUAL[k]) for k in HB})
    return cfg, w


def weeks(h, a, b):
    W = weeks_of(h, a, b)
    for w, d in zip(W, range(a, b, 7)):
        R = h.day_rows[d:d + 7]
        e = [r["eve"] for r in R if r["eve"]["workday"] and r["eve"]["weekday"] != 6]
        w.update(kid_sum=sum(x["kid_min"] for x in e), workdays=len(e), after21_days=sum(x["after21"] > 0 for x in e), off_chore=sum(r["chore_min"] for r in R if not r["eve"]["workday"]) + sum(b - a for r in R if not r["eve"]["workday"] for a, b, _, w in r["eve"]["blocks"] if w == "carry"))
    return W


def life(job) -> dict:
    """habit: {習慣: 値}。acts: {場面の種類: 行動}（8種類の場面だけ）。o: O の行動（10種類の場面のたび）。約束を先に入れ、O は空いている分野にだけ。"""
    cal, seed = job["cal"], job["seed"]
    cfg, world = make_p(job.get("var", "base"), cal, seed, job.get("habit"))
    h = House(cfg, world)
    h.track = True
    a, b = span(world)
    acts, o, log = job.get("acts") or {}, job.get("o") or (), []
    for sc, ev in walk(h):
        nxt = bool(sc.context.get("next"))
        t = h.d + nxt
        if not a <= t < b or not (o or ev in EIGHT and ev in acts):
            continue
        c = {k: [x for x, _ in v] for k, v in (propose.choices_next if nxt else propose.choices)(h).items()}
        parts = {k: v for k, v in parse(acts[ev]).items() if v in c[k]} if ev in EIGHT and ev in acts else {}
        for q in o:
            k, v = q.split(":")
            if k not in parts and v in c.get(k, ()):
                parts[k] = v
        if not parts:
            continue
        key = key_of(parts, nxt)
        log.append((t, ev, key))
        action_of(key).apply(h)
    h.run_until(DAYS + 1, 0)
    W = weeks(h, a, b)
    variants.make("base", cal, seed)
    return {"weeks": W, "log": log, "a": world.day(a).date.isoformat(), "b": world.day(b - 1).date.isoformat(), "stock": h.stock_yen[b] - h.stock_yen[a],
            "early": len({t for t, _, k in log if "early:" in k})}


def run_p(job):
    f = CACHE / (hashlib.sha1(repr((VER, sorted((k, repr(v)) for k, v in job.items()))).encode()).hexdigest() + ".pkl")
    if f.exists():
        return pickle.loads(f.read_bytes())
    if job.get("kind"):
        r = other(job)
        r["early"] = 0
    else:
        r = life(job)
    r = {"sum": dict(sum((Counter(w) for w in r["weeks"]), Counter())), "n": len(r["weeks"]), **{k: r[k] for k in ("a", "b", "stock", "early")}, "applied": len(r["log"])}
    f.write_bytes(pickle.dumps(r))
    return r


def pool(jobs, n=15):
    CACHE.mkdir(exist_ok=True)
    (CACHE / ".gitignore").write_text("*\n")
    todo = list({repr(sorted((k, repr(v)) for k, v in j.items())): j for j in jobs}.values())
    t0, R = time.time(), {}
    with ProcessPoolExecutor(n) as ex:
        for i, (j, r) in enumerate(zip(todo, ex.map(run_p, todo, chunksize=4)), 1):
            R[jid(j)] = r
            if i % 500 == 0 or i == len(todo):
                print(i, "/", len(todo), round(time.time() - t0), "秒", flush=True)
    return R


def jid(j):
    return repr(sorted((k, repr(v)) for k, v in j.items()))


# ---------------------------------------------------------------- 年の数をまとめる
def agg(rs):
    """何年かの結果 → 1週間あたりの数（子どもとの時間は仕事のある日1日あたり）。"""
    S, n = Counter(), sum(r["n"] for r in rs)
    for r in rs:
        S.update(r["sum"])
    keys = set(S) | (set(WK) if "workdays" in S else set())   # Counter の足し算で、合計が0の数は消えている（どれも0以上なので0）
    o = {k: S[k] / n for k in keys}
    if "workdays" in S:
        o["kid_avg"] = S["kid_sum"] / S["workdays"]
    o["paid"] = o.get("food", 0) + o.get("elec", 0)
    o["stock"] = sum(r["stock"] for r in rs) / n
    o["early"] = sum(r["early"] for r in rs) / n
    return o


def goal_of(t, u):
    return t["value"] + (u[t["col"]] if t.get("relative") else 0)


def short(v, mode, u):
    """届かない分を幅で割って足したもの。u: 比べる今までどおり（relative の目標だけが使う）。"""
    s = 0.0
    for t in MODES[mode]["targets"]:
        x = goal_of(t, u)
        s += max(0.0, (x - v[t["col"]]) if t["op"] == ">=" else (v[t["col"]] - x)) / t["width"]
    return s


def costs(mode):
    m = MODES[mode]
    C = {**CONF["cost"], **{k: tuple(v) for k, v in m.get("cost_add", {}).items()}}
    own = {t["col"] for t in m["targets"]} | set(m.get("cost_drop", ()))
    return {c: v for c, v in C.items() if c not in own}


def cost(v, u, mode):
    return sum(max(0.0, sg * (v[c] - u[c])) / w for c, (w, sg) in costs(mode).items() if c in v)


def reached(v, mode, u):
    return short(v, mode, u) <= 1e-9


# ---------------------------------------------------------------- P
def years_of(cal):
    return [(cal, s) for s in DEV]


def levers(var, promises):
    """(分野, 値) の一覧。習慣・約束・O。"""
    L, hm = [], handmade_of(variants.make(var, "2025", 11)[0])
    for k, vs in CHOICES.items():
        for v in vs:
            if v != (hm if k == "handmade" else USUAL[k]):
                L.append((k, v))
    L += [("prom", g) for g in promises]
    L += [("oshop", "shop:bulk"), ("oshop", "shop:none"), ("oshop", "shop:net17"), ("early", "early:papa"), ("sat", "chores:sat")]
    return L


def job_of(var, y, combo, promises):
    j = {"var": var, "cal": y[0], "seed": y[1]}
    hab = {k: v for k, v in combo if k in CHOICES}
    if hab:
        j["habit"] = hab
    pr = [v for k, v in combo if k == "prom"]
    if pr and promises[pr[0]]:
        j["acts"] = promises[pr[0]]
    o = tuple(v for k, v in combo if k in ("oshop", "early", "sat"))
    if o:
        j["o"] = o
    return j


def name(combo):
    return " ＋ ".join(f"{k}={v}" for k, v in combo) or "今までどおり"


def ledgers():
    D = {"base": {e: v for e, v in load(OUT / "outcomes", GOAL).items() if e in EIGHT}}
    for n in variants.A:
        D[n] = load(OUT / "outcomes_N" / n, GOAL)
    return D


def promises_of(D, cal):
    """選ぶ暦の5年で、目標ごとに場面の種類ごとのいつも同じ行動（L・N と同じ選び方）。"""
    out = {g: {} for g in GOAL}
    for ev, X in D.items():
        E = Ev(X, {g: 1 for g in GOAL})
        for g in GOAL:
            c = E.fixed(g, 1, [(cal, str(s)) for s in DEV])
            if c:
                out[g][ev] = "+".join(c)
    return out


def run():
    DIR.mkdir(exist_ok=True)
    D = ledgers()
    PR = {(v, f): promises_of(D[v], FOLDS[f][0]) for v in FAM for f in FOLDS}
    LV = {(v, f): levers(v, PR[v, f]) for v in FAM for f in FOLDS}
    # 1. 今までどおりと、1つだけ入れた家（選ぶ年）
    J = []
    for v in FAM:
        for f, (sel, _) in FOLDS.items():
            for y in years_of(sel):
                J += [job_of(v, y, (), PR[v, f])] + [job_of(v, y, (l,), PR[v, f]) for l in LV[v, f]]
            for y in years_of(FOLDS[f][1]):
                J.append(job_of(v, y, (), PR[v, f]))
    R = pool(J)
    A = lambda v, f, ys, combo: agg([R[jid(job_of(v, y, combo, PR[v, f]))] for y in ys])      # noqa: E731
    # 2. 見込み（足し算）で並べ、上位を選ぶ年で実際に回す
    cand, singles = {}, []
    for v in FAM:
        for f, (sel, ver) in FOLDS.items():
            ys = years_of(sel)
            u = A(v, f, ys, ())
            d1 = {l: {c: x - u[c] for c, x in A(v, f, ys, (l,)).items() if c in u} for l in LV[v, f]}
            for l in LV[v, f]:
                singles.append({"house": v, "fold": f, "lever": name((l,)), **{c: round(u[c] + d1[l][c], 3) for c in SHOWN if c in u}})
            for papa in ("あり", "なし"):
                ls = [l for l in LV[v, f] if not (papa == "なし" and l[0] == "early")]
                C = []
                for n in range(0, MAXN + 1):
                    for combo in itertools.combinations(ls, n):
                        if len({k for k, _ in combo}) < n:
                            continue
                        C.append((combo, {c: u[c] + sum(d1[l][c] for l in combo) for c in u}))
                for mode in MODES:
                    C.sort(key=lambda x: (round(short(x[1], mode, u), 6), round(cost(x[1], u, mode), 6), len(x[0]), name(x[0])))
                    cand[v, f, papa, mode] = C[:TOP]
    J = [job_of(v, y, combo, PR[v, f]) for (v, f, _, _), C in cand.items() for combo, _ in C for y in years_of(FOLDS[f][0])]
    R.update(pool(J))
    # 3. 2つの道を確かめる年で回す
    picks = {}
    for (v, f, papa, mode), C in cand.items():
        sel, ver = FOLDS[f]
        u = A(v, f, years_of(sel), ())
        act = [(combo, pred, A(v, f, years_of(sel), combo)) for combo, pred in C]
        best = min(act, key=lambda x: (round(short(x[2], mode, u), 6), round(cost(x[2], u, mode), 6), len(x[0]), name(x[0])))
        picks[v, f, papa, mode] = {"見込みで選んだ道": act[0], "実際で選んだ道": best}
    J = [job_of(v, y, p[0], PR[v, f]) for (v, f, _, _), P in picks.items() for p in P.values() for y in years_of(FOLDS[f][1])]
    R.update(pool(J))
    rows = []
    for (v, f, papa, mode), P in picks.items():
        sel, ver = FOLDS[f]
        us, uv = A(v, f, years_of(sel), ()), A(v, f, years_of(ver), ())
        for how, (combo, pred, act) in P.items():
            vv = A(v, f, years_of(ver), combo)
            yr = [agg([R[jid(job_of(v, y, combo, PR[v, f]))]]) for y in years_of(ver)]
            r = {"house": v, "fold": f, "papa": papa, "mode": mode, "how": how, "path": name(combo), "n": len(combo), "rank_actual": [c for c, _ in cand[v, f, papa, mode]].index(combo) + 1,
                 "short_pred": round(short(pred, mode, us), 3), "short_sel": round(short(act, mode, us), 3), "short_ver": round(short(vv, mode, uv), 3),
                 "cost_pred": round(cost(pred, us, mode), 3), "cost_sel": round(cost(act, us, mode), 3), "cost_ver": round(cost(vv, uv, mode), 3),
                 "reach_ver_years": sum(reached(x, mode, agg([R[jid(job_of(v, y, (), PR[v, f]))]])) for x, y in zip(yr, years_of(ver)))}
            for nm, x in (("usual_sel", us), ("pred", pred), ("sel", act), ("usual_ver", uv), ("ver", vv)):
                r.update({f"{nm}_{c}": round(x[c], 3) for c in SHOWN if c in x})
            rows.append(r)
    write(DIR / "singles.csv", singles)
    write(DIR / "paths.csv", rows)
    write(DIR / "promises.csv", [{"house": v, "fold": f, "goal": g, "event": ev, "action": k} for (v, f), P in PR.items() for g, M in P.items() for ev, k in M.items()])
    ledger_check(D, PR, R)
    others_run()


def ledger_check(D, PR, R):
    """約束1つだけの家: 台帳の足し算と、続けた実際（N と同じ比べ方）。"""
    rows = []
    for (v, f), P in PR.items():
        for g, acts in P.items():
            for y in years_of(FOLDS[f][0]):
                u, r = R[jid(job_of(v, y, (), PR[v, f]))], R[jid(job_of(v, y, (("prom", g),), PR[v, f]))]
                s = sums(D[v], u, y, g, acts)
                rows.append({"house": v, "fold": f, "goal": g, "calendar": y[0], "seed": y[1], "weeks": r["n"], "real": round(r["sum"][g] - u["sum"][g] - (r["stock"] - u["stock"] if g == "yen" else 0), 2), "ledger_sum": round(s["sum_" + g], 2), "scenes": s["sum_n"]})
    write(DIR / "ledger_sum.csv", rows)


def others_run():
    """独身・老夫婦: 約束だけ。目標ごとに、選ぶ年でいちばん良い組を選び、確かめる年で回す。"""
    from .outcomes_others import GOALS
    rows, J, PR = [], [], {}
    for k in KINDS:
        X = load(OUT / "outcomes_K" / k, (*GOALS[k], *(c for c in ("food", "elec") if c not in GOALS[k])))
        X = {e: v for e, v in X.items() if not e.startswith("quiet")}
        for f, (sel, ver) in FOLDS.items():
            P = {g: {} for g in GOALS[k]}
            for ev, xs in X.items():
                E = Ev(xs, GOALS[k])
                for g in GOALS[k]:
                    c = E.fixed(g, 1, [(sel, str(s)) for s in DEV])
                    if c:
                        P[g][ev] = "+".join(c)
            PR[k, f] = P
            for y in (*years_of(sel), *years_of(ver)):
                J += [{"kind": k, "cal": y[0], "seed": y[1]}] + [{"kind": k, "cal": y[0], "seed": y[1], "acts": a} for a in P.values() if a]
    R = pool(J)
    for (k, f), P in PR.items():
        sel, ver = FOLDS[f]
        G = GOALS[k]
        A = lambda ys, a: agg([R[jid({"kind": k, "cal": y[0], "seed": y[1], **({"acts": a} if a else {})})] for y in ys])      # noqa: E731
        us, uv = A(years_of(sel), None), A(years_of(ver), None)
        for g in G:
            opts = [(p, A(years_of(sel), P[p])) for p in P if P[p]]
            if not opts:
                continue
            c = lambda x: sum(max(0.0, x[o] - us[o]) / G[o] for o in G if o != g)      # noqa: E731, B023
            p, best = min(opts, key=lambda x: (round(x[1][g], 6), round(c(x[1]), 6), x[0]))
            vv = A(years_of(ver), P[p])
            rows.append({"house": k, "fold": f, "goal": g, "width": G[g], "promise_of": p, "usual_sel": round(us[g], 3), "sel": round(best[g], 3), "usual_ver": round(uv[g], 3), "ver": round(vv[g], 3),
                         "cost_sel": round(c(best), 3), "cost_ver": round(sum(max(0.0, vv[o] - uv[o]) / G[o] for o in G if o != g), 3),
                         **{f"dver_{o}": round(vv[o] - uv[o], 3) for o in G}, "dver_paid": round(vv["paid"] - uv["paid"], 1)})
    write(DIR / "others.csv", rows)


def write(p, rows):
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open(p, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, keys)
        w.writeheader()
        w.writerows(rows)


# ---------------------------------------------------------------- 確かめ（回す前）
def check():
    from .outcomes_year import family
    y = ("2025", 11)
    a = life({"cal": y[0], "seed": y[1]})
    b = life({"cal": y[0], "seed": y[1], "habit": {"box": 1}})
    c = family({"cal": y[0], "seed": y[1]})
    k = ("kid_short", "no_handmade", "yen", "after21", "food", "elec", "loss_g", "broken", "shop_days", "off_after21", "off_kid_min")
    S = lambda r: [sum(w[x] for w in r["weeks"]) for x in k]      # noqa: E731
    print("① 箱なし・箱あり・family:", S(a) == S(b), S(a) == S(c), [round(x, 1) for x in S(a)])
    for q in variants.FIVE:
        p = life({"cal": y[0], "seed": y[1], "o": (q,)})
        o = family({"cal": y[0], "seed": y[1], "var": "O_add5", "every": q})
        print("② O", q, S(p) == S(o), len(p["log"]), len(o["log"]), p["early"], o["early"])
    D = ledgers()
    P = promises_of(D["A1_big"], "2025")
    for g in GOAL:
        p = life({"var": "A1_big", "cal": y[0], "seed": y[1], "acts": P[g]})
        o = family({"var": "A1_big", "cal": y[0], "seed": y[1], "acts": P[g]})
        print("③ 約束", g, S(p) == S(o), len(p["log"]), sum(k_ != "keep" for *_, k_ in o["log"]))
    for hb in ({"shop": 7}, {"handmade": 3}, {"dry": "dryer"}, {"look": "count"}):
        p = life({"cal": y[0], "seed": y[1], "habit": hb})
        print("習慣が届くか", hb, [round(x - z, 1) for x, z in zip(S(p), S(a))])


def md():
    from .paths_md import main as m
    m()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["check", "run", "md", "others"])
    {"check": check, "run": run, "md": md, "others": others_run}[ap.parse_args().what]()


if __name__ == "__main__":
    main()

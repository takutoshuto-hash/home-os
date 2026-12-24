"""台帳（outcomes.py）の続き: 同じ行動を続けた家、普通の平日の中身、帰宅の連絡の中身（計画の8章「台帳の続き」）。開発用の種だけ。

  python -m homeos.outcomes_more keep     → out/outcomes/m1_keep.csv     いつも同じ行動を1年続けた家
  python -m homeos.outcomes_more days     → out/outcomes/m2_*.csv        普通の平日
  python -m homeos.outcomes_more calls    → out/outcomes/m3_*.csv        帰宅の連絡（未来30通りで試し直す）
  python -m homeos.outcomes_more table    → out/outcomes/more.md
"""
from __future__ import annotations

import argparse
import copy
import csv
import random
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from operator import add
from pathlib import Path
from statistics import mean, median

from .compare_easy import CALS, DAYS, OUT, WARM
from .four_homes import event_of
from .house import House, late_night
from .outcomes import COLS, DEV, EXP, GOAL, WD, _r, expected, quiet, write
from .outcomes_table import EPS, EVJ, IX, JA, WIDTH, Grid, cuts, feats, load, pick
from .propose import KID, KINDS, PARTS, PLAN, TOL, Table, _fever, action_of, choices, choices_next, key_of, parse, try_all
from .real_weather import load_real, real_world
from .scenes import Scene, Watcher

DIR = OUT / "outcomes"
CALLS, EIGHT = ("late", "late_mama"), [e for e in EVJ if not e.startswith("quiet")]


def rd(name):
    with open(DIR / name, encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def walk(h):
    """outcomes.live と同じ順で、場面を1つずつ出す。"""
    w, changed = Watcher(h.cfg, daily=False, changed=True), set()
    h.stock_yen = {}                                     # 日のはじめに冷蔵庫にある食材（円）
    while h.d < DAYS:
        h.step()
        if h.m == 0:
            h.stock_yen[h.d] = sum(l.g * l.ppg for l in h.inv)
        o_, h.obs = h.obs, []
        if h.d < WARM:
            w.detect(h, o_)
            continue
        found = [s for s in w.detect(h, o_) if s.kind in KINDS]
        changed |= {s.context["day"] for s in found if s.kind == "forecast_change"}
        q = next((q for q in (quiet(h, o, any(s.kind == "forecast_change" for s in found) or h.d in changed) for o in o_) if q), None)
        if h.m == 1265 and h.world.day(h.d + 1).weekday < 5 and h.d + 1 not in changed and not _fever(h):
            q = Scene("quiet_evening", h.d, 1260, {"next": True})
        for sc in found + ([q] if q else []):
            yield sc, sc.kind if sc is q else event_of(sc)


# ---------------------------------------------------------------- 1 続けた家
def span(world):
    """最初の月曜（14日以降）から、最後の日曜の次の日まで。"""
    a = next(d for d in range(WARM, WARM + 7) if world.day(d).weekday == 0)
    return a, a + (DAYS - a) // 7 * 7


def fit(h, sc, key):
    nxt = bool(sc.context.get("next"))
    ch = (choices_next if nxt else choices)(h)
    return key_of({k: v for k, v in parse(key).items() if v in [a for a, _ in ch[k]]}, nxt)


def plan_now(h, sc, g):
    """場面の時点で見えることだけで計算して選ぶ（outcomes_wide.by_plan と同じ決まり。守る条件あり）。"""
    nxt = bool(sc.context.get("next"))
    tb = Table(h, PLAN["futures"], 0, PLAN["keep"], nxt)
    try_all(tb, (choices_next if nxt else choices)(h))
    e = {k: expected(r) for k, r in tb.rows.items()}
    e0 = e["keep"]
    d = {k: {c: _r(v[c] - e0[c]) for c in (g, "broken")} for k, v in e.items()}
    return min((k for k, v in d.items() if not v["broken"] > TOL + EPS), key=lambda k: (round(d[k][g], 6), len(parse(k)), k.removeprefix("next+")))


def keep_year(job) -> dict:
    """acts: 場面の種類 → 行動。only: (日, 種類) があれば、その1場面だけに入れる。
    calc: 目標があれば、8種類の場面のたびに、見えることだけで計算した行動を入れる（守る条件あり）。refuse: 従わない部分。follow: (従う割合, くじの番号)。"""
    cfg = load_real("family")
    h = House(cfg, real_world(cfg, job["cal"], job["seed"]))
    h.track = True
    a, b = span(h.world)
    n = Counter()
    for sc, ev in walk(h):
        t = h.d + bool(sc.context.get("next"))
        if (ev in job["acts"] or job.get("calc") and ev in EIGHT) and a <= t < b and job.get("only") in (None, (h.d, ev)):
            n["場面"] += 1
            if random.Random(f"{job['cal']}-{job['seed']}-{h.d}-{ev}-{job.get('follow', (1, 0))[1]}").random() >= job.get("follow", (1, 0))[0]:
                n["従わない"] += 1
                continue
            key = plan_now(h, sc, job["calc"]) if job.get("calc") else fit(h, sc, job["acts"][ev])
            if job.get("refuse"):
                key = key_of({k: v for k, v in parse(key).items() if f"{k}:{v}" not in job["refuse"]}, key.startswith("next+"))
            n["入れた"] += key != "keep"
            if key != "keep":
                action_of(key).apply(h)
    h.run_until(DAYS + 1, 0)
    keep, W = PLAN["keep"], []
    for d in range(a, b, 7):
        R = h.day_rows[d:d + 7]
        days = [r for r in R if r["eve"]["weekday"] != 6]
        work = [r for r in days if r["eve"]["workday"]]
        e = [r["eve"] for r in work]
        late, easy = sum(late_night(h.world.day(r["day"]), r["eve"]) for r in work), sum(r["dinner"] in ("simple", "quick") for r in work)
        W.append({"kid_short": sum(max(0, KID - x["kid_min"]) for x in e), "no_handmade": sum(not (r["dinner"] in ("handmade", "stock") and r["eve"]["dinner_at"] is not None and r["eve"]["dinner_at"] <= 1170) for r in work),
                  "yen": sum(r["elec_yen"] + r["food_yen"] for r in R), "after21": sum(x["after21"] for x in e), "elec": sum(r["elec_yen"] for r in R), "food": sum(r["food_yen"] for r in R),
                  "time": sum(r["chore_min"] + r["shopping_min"] for r in R), "loss_g": sum(r["loss_direct_g"] + r["loss_leftover_g"] for r in R), "wet": sum(r["wet"] for r in R),
                  "v_dinner": sum((x["dinner_at"] or 0) > keep["dinner_by"] for x in e), "v_late": max(0, late - keep["late_days"]), "v_stop": sum(x["end"] > keep["stop_at"] for x in e),
                  "v_food": int(sum(r["food_yen"] for r in days) > keep["food_week"]), "v_easy": max(0, easy - keep["easy_dinners"])})
        W[-1]["broken"] = sum(W[-1][k] for k in ("v_dinner", "v_late", "v_stop", "v_food", "v_easy"))
    return {"weeks": W, "n": dict(n), "from": h.world.day(a).date.isoformat(), "to": h.world.day(b - 1).date.isoformat(), "stock": h.stock_yen[b] - h.stock_yen[a]}


def keep_jobs(FX):
    """まとめの3の「いつも同じ行動」→ 続ける家。名前 → {場面の種類: 行動}。"""
    H = {}
    for r in FX:
        if r["fixed"] != "keep":
            H.setdefault((r["event"], r["fixed"]), {r["event"]: r["fixed"]})
    for g in GOAL:
        for lim in "01":
            H["eight", g, lim] = {r["event"]: r["fixed"] for r in FX if (r["goal"], r["limit"]) == (g, lim) and r["event"] in EIGHT and r["fixed"] != "keep"}
    return H


def run_keep():
    FX = rd("t3_fixed.csv")
    H = keep_jobs(FX)
    years = [(c, s) for c in CALS for s in DEV]
    jobs = [((), y, {"cal": y[0], "seed": y[1], "acts": {}}) for y in years] + [(k, y, {"cal": y[0], "seed": y[1], "acts": a}) for k, a in H.items() for y in years]
    D = load(DIR)
    # 確かめ: 1場面だけ入れた家 ＝ 台帳の行
    chk = []
    for ev in ("late_mama", "quiet_evening", "rain_today", "fever"):
        x = [x for x in D[ev] if x.year == ("2026", "12")][3]
        key = max(x.acts, key=lambda k: abs(x.acts[k][0][IX["yen"]]))
        chk.append((x, ev, key))
    with ProcessPoolExecutor(8) as ex:
        out = list(ex.map(keep_year, [j for _, _, j in jobs], chunksize=2))
        base = {y: r for (k, y, _), r in zip(jobs, out) if k == ()}
        w0 = real_world(load_real("family"), "2026", 12)
        day = {w0.day(d).date.isoformat(): d for d in range(DAYS)}
        one = list(ex.map(keep_year, [{"cal": "2026", "seed": 12, "acts": {ev: key}, "only": (day[x.s["date"]], ev)} for x, ev, key in chk]))
    for (x, ev, key), r in zip(chk, one):
        i = (day[x.s["target_date"]] - span(w0)[0]) // 7
        got = {c: round(r["weeks"][i][c] - base["2026", 12]["weeks"][i][c], 2) for c in ("kid_short", "no_handmade", "after21", "broken", "time", "elec", "food")}
        led = {c: round(x.acts[key][0][IX[c]], 2) for c in got}
        print("確かめ", ev, x.s["date"], key, "同じ" if all(abs(got[c] - led[c]) < 0.06 for c in got) else ("違う", got, led), r["n"], flush=True)
    rows = []
    for (k, y, j), r in zip(jobs, out):
        if k == ():
            continue
        b = base[y]
        sg = defaultdict(float)                          # 1回だけの差の足し合わせ
        for ev, key in j["acts"].items():
            for x in D[ev]:
                if x.year == (y[0], str(y[1])) and r["from"] <= x.s["target_date"] <= r["to"]:
                    eff = key_of({p: v for p, v in parse(key).items() if v in x.parts[p]})
                    sg["n"] += 1
                    for c in COLS:
                        sg[c] += x.acts[eff][0][IX[c]]
        o = {"kind": "eight" if k[0] == "eight" else "one", "event": "" if k[0] == "eight" else k[0], "goal": k[1] if k[0] == "eight" else "", "limit": k[2] if k[0] == "eight" else "",
             "action": "" if k[0] == "eight" else k[1], "calendar": y[0], "seed": y[1], "weeks": len(r["weeks"]), "scenes": r["n"].get("場面", 0), "applied": r["n"].get("入れた", 0), "scenes_usual": int(sg["n"]),
             "stock": r["stock"] - b["stock"]}
        for c in (*COLS, "v_dinner", "v_late", "v_stop", "v_food", "v_easy"):
            o["real_" + c] = sum(w[c] for w in r["weeks"]) - sum(w[c] for w in b["weeks"])
            o["usual_" + c] = sum(w[c] for w in b["weeks"])
            if c in COLS:
                o["sum_" + c] = sg[c]
        o["real_yen"] -= o["stock"]                      # 残った食材の分を引く（台帳と同じ）
        rows.append(o)
    write(DIR / "m1_keep.csv", rows)
    print(len(H), "通りの続けた家 ×", len(years), "年")


# ---------------------------------------------------------------- 2 普通の平日
def extra(job):
    """台帳にない様子: その週のそれまでの買い物の回数と、いつもの帰宅（それまでの平日20日の中央値）。"""
    cal, seed = job
    cfg = load_real("family")
    h = House(cfg, real_world(cfg, cal, seed))
    h.track, out = True, {}
    for sc, ev in walk(h):
        if not ev.startswith("quiet"):
            continue
        mon = h.d - h.wd.weekday
        shops = sum(r["grocery_yen"] > 0 for r in h.day_rows[mon:h.d]) + (h.met["grocery_yen"] > 0)
        if sc.context.get("next") and h.wd.weekday == 6:
            shops = 0                                    # 日曜の夜に決める月曜は、新しい週
        past = [h.world.day(d) for d in range(h.d) if h.world.day(d).workday][-20:]
        out[ev, h.wd.date.isoformat()] = {"see_week_shops": shops, **{f"see_usual_{n}": round(median(getattr(t, w + "_return") for t in past)) for n, w in (("mama", "wife"), ("papa", "husband"))}}
    return (cal, str(seed)), out


def bins(c, v):
    """表の区切り。"""
    if v == "":
        return "—"
    if c.startswith("see_usual"):
        m = int(float(v))
        a = m // 15 * 15
        return f"{a // 60}:{a % 60:02d}〜"
    if c.endswith("_return"):
        m = int(v[:2]) * 60 + int(v[3:])
        e = (960, 1080, 1140, 1170, 1200, 1260, 1320, 1500)
        return next(f"{a // 60}:{a % 60:02d}〜" for a, b in zip((0, *e), e) if m < b) if m >= 960 else "16:00より前"
    if c.endswith("_delay"):
        m = int(v)
        return "いつもより早い" if m < 0 else next(f"+{a}〜{b - 1}分" for a, b in zip((0, 60, 120, 180, 240), (60, 120, 180, 240, 600)) if m < b)
    if c == "time":
        m = int(v[:2]) * 60 + int(v[3:])
        a = m // 15 * 15
        return f"{a // 60}:{a % 60:02d}〜"
    if c == "see_fridge_dinners":
        return next(t for lim, t in ((0.5, "0〜0.5食"), (1, "0.5〜1食"), (2, "1〜2食"), (99, "2食〜")) if float(v) < lim)
    return {"handmade": "手作り", "quick": "惣菜", "simple": "簡単な料理", "out": "外食", "stock": "手作り（あるもので）", "none": "なし"}.get(v, str(v))


def best_of(x, g, lim):
    """場面ごとの一番の差と、その行動（同点なら、変える分野が少ない・お金が少ない順）。"""
    A = {k: r for k, (r, _) in x.acts.items() if not (lim and r[IX["broken"]] > EPS)}
    m = min(r[IX[g]] for r in A.values())
    return m, min((k for k, r in A.items() if r[IX[g]] <= m + 1e-6), key=lambda k: (len(parse(k)), A[k][IX["yen"]], k))


def group_table(X, cols, lims=(1, 0)):
    out = []
    G = Grid(X)
    for g, w in WIDTH.items():
        for lim in lims:
            B = [best_of(x, g, lim) for x in X]
            a0 = pick(G.total(g, range(len(X))), G.total("broken", range(len(X))), len(X), lim)
            for c in cols:
                grp = defaultdict(list)
                for i, x in enumerate(X):
                    grp[bins(c, x.s[c])].append(i)
                for v, ids in grp.items():
                    a = pick(G.total(g, ids), G.total("broken", ids), len(ids), lim)
                    out.append({"goal": g, "limit": lim, "column": c, "value": v, "scenes": len(ids), "any_better": mean(B[i][0] < -w - EPS for i in ids), "best_mean": mean(B[i][0] for i in ids), "best_median": median(B[i][0] for i in ids),
                                "same_for_all": G.keys[a0], "same_mean": mean(G.M[g][i][a0] for i in ids), "here": G.keys[a], "here_mean": mean(G.M[g][i][a] for i in ids), "here_broken": mean(G.M["broken"][i][a] for i in ids),
                                "here_near": mean(G.M[g][i][a] <= B[i][0] + w + EPS for i in ids)})
    return out


def single_parts(X, by):
    """1つだけ変えて良くなる場面の割合（by の値ごと）。"""
    out = []
    for g, w in WIDTH.items():
        for v in sorted({x.s[by] for x in X}, key=WD.find):
            Y = [x for x in X if x.s[by] == v]
            for pv in JA:
                R = [x.acts[pv][0] for x in Y if pv in x.acts]
                if R:
                    out.append({"goal": g, "weekday": v, "part": pv, "scenes": len(Y), "available": len(R), "better": sum(r[IX[g]] < -w - EPS for r in R) / len(Y), "better_keep": sum(r[IX[g]] < -w - EPS and r[IX["broken"]] <= EPS for r in R) / len(Y),
                                "worse": sum(r[IX[g]] > w + EPS for r in R) / len(Y), "mean": mean(r[IX[g]] for r in R)})
    return out


def ladder(X, wk):
    """選び方を細かくしたときの平均の差。㋐〜㋓は、種も暦も違う4年で選び、残した年で測る。"""
    G, F, out = Grid(X), feats(X), []
    Y = {y: [i for i, x in enumerate(X) if x.year == y] for y in G.years}
    F = {c: v for c, v in F.items() if c not in ("weekday", "target_weekday", "days_to_week_end")}
    P = {c: (k, cuts(k, v), v) for c, (k, v) in F.items()}
    for g in GOAL:
        # (曜日, 列, 区切り, 年) ごとの合計
        S = {}
        tot = {m: defaultdict(lambda: None) for m in (g, "broken")}
        cnt = Counter()

        def put(key, i):
            cnt[key] += 1
            for m in tot:
                v = tot[m][key]
                tot[m][key] = list(G.M[m][i]) if v is None else list(map(add, v, G.M[m][i]))
        part = {c: [ct.index(a) if k == "cat" else sum(a >= b for b in ct) for a in v] for c, (k, ct, v) in P.items()}
        for i, x in enumerate(X):
            put((x.s[wk], None, 0, x.year), i)
            for c in P:
                put((x.s[wk], c, part[c][i], x.year), i)
        zero = [0.0] * len(G.keys)
        days = sorted({x.s[wk] for x in X}, key=WD.find)

        def vec(m, keys):
            vs = [tot[m][k] for k in keys if tot[m].get(k) is not None]
            return [sum(v) for v in zip(*vs)] if vs else zero

        def choose1(keys, lim):
            n = sum(cnt[k] for k in keys)
            v = vec(g, keys)
            a = pick(v, vec("broken", keys), n, lim)
            return a, v[a], n
        for lim in (1, 0):
            sums, brk, names = Counter(), Counter(), Counter()
            for y in G.years:
                tr = [z for z in G.years if z[0] != y[0] and z[1] != y[1]]
                a, _, _ = choose1([(d, None, 0, z) for d in days for z in tr], lim)
                rule = {"same": lambda i, a=a: a}
                wd = {d: choose1([(d, None, 0, z) for z in tr], lim)[0] for d in days}
                rule["weekday"] = lambda i, wd=wd: wd[X[i].s[wk]]
                for name, cols in (("see", [c for c in P if not c.startswith("real_")]), ("real", list(P))):
                    R = {}
                    for d in days:
                        best = None
                        for c in cols:
                            k, ct, _ = P[c]
                            ks = range(len(ct) + (k == "num"))
                            for j in range(len(ct)):
                                side = [q for q in ks if (q == j if k == "cat" else q > j)]
                                a1, v1, n1 = choose1([(d, c, q, z) for q in side for z in tr], lim)
                                a2, v2, n2 = choose1([(d, c, q, z) for q in ks if q not in side for z in tr], lim)
                                if min(n1, n2) < max(4, 0.1 * (n1 + n2)):
                                    continue
                                if best is None or v1 + v2 < best[0] - 1e-6:
                                    best = (v1 + v2, c, set(side), a1, a2)
                        R[d] = best
                        names[name, d, best[1] if best else ""] += 1
                    rule[name] = lambda i, R=R, wd=wd: wd[X[i].s[wk]] if R[X[i].s[wk]] is None else R[X[i].s[wk]][3 if part[R[X[i].s[wk]][1]][i] in R[X[i].s[wk]][2] else 4]
                for name, fn in rule.items():
                    for i in Y[y]:
                        a = fn(i)
                        sums[name] += G.M[g][i][a]
                        brk[name] += G.M["broken"][i][a]
            for x in X:
                k = min((k for k, (_, e) in x.acts.items() if not (lim and e[IX["broken"]] > TOL + EPS)), key=lambda k: (round(x.acts[k][1][IX[g]], 6), len(parse(k)), k))
                sums["engine"] += x.acts[k][0][IX[g]]
                brk["engine"] += x.acts[k][0][IX["broken"]]
                m, b = best_of(x, g, lim)
                sums["best"] += m
                brk["best"] += x.acts[b][0][IX["broken"]]
            n = len(X)
            out.append({"goal": g, "limit": lim, "scenes": n, **{k: sums[k] / n for k in ("same", "weekday", "see", "real", "engine", "best")}, **{"broken_" + k: brk[k] / n for k in ("same", "weekday", "see", "real", "engine", "best")},
                        **{f"columns_{k}": "、".join(f"{c}({m})" for (q, c), m in Counter({(q, c): sum(v for (a, _, b), v in names.items() if (a, b) == (q, c)) for q, _, c in names}).most_common(40) if q == k)[:200] for k in ("see", "real")}})
    return out


def _days(ev):
    X = load(DIR)[ev]
    ex = dict(map(extra, sorted({(x.year[0], int(x.year[1])) for x in X})))
    for x in X:
        x.s.update({k: str(v) for k, v in ex[x.year][ev, x.s["date"]].items()})
    wk = "target_weekday"
    cols = [wk, "see_dinner_plan", "see_fridge_dinners", "see_week_shops", "see_yday_dinner", "see_usual_mama", "see_usual_papa", "real_mama_return", "real_papa_return"]
    W, best = [], Counter()
    for g, w in WIDTH.items():                           # 曜日 × その日の本当の帰宅（ママ）・冷蔵庫
        for c in ("real_mama_return", "real_papa_return", "see_fridge_dinners"):
            grp = defaultdict(list)
            for x in X:
                grp[x.s[wk], bins(c, x.s[c])].append(best_of(x, g, 1)[0])
            W += [{"goal": g, "weekday": d, "column": c, "value": v, "scenes": len(b), "any_better": mean(m < -w - EPS for m in b), "best_mean": mean(b)} for (d, v), b in grp.items()]
        for x in X:
            m, k = best_of(x, g, 1)
            if m < -w - EPS:
                best[g, x.s[wk], k] += 1
    out = {"group": group_table(X, cols), "cross": W, "parts": single_parts(X, wk), "best": [{"goal": g, "weekday": d, "action": k, "n": n} for (g, d, k), n in best.most_common()], "ladder": ladder(X, wk)}
    return {k: [{"event": ev, **r} for r in v] for k, v in out.items()}


def run_days():
    with ProcessPoolExecutor(2) as ex:
        R = list(ex.map(_days, ("quiet_morning", "quiet_evening")))
    for k in R[0]:
        write(DIR / f"m2_{k}.csv", R[0][k] + R[1][k])


# ---------------------------------------------------------------- 3 帰宅の連絡
KNOW = {"see": (), "other": ("other",), "own": ("own",), "both": ("other", "own")}


def calls_year(job):
    """連絡の場面ごとに、知っていることを変えて未来30通りで試す。返すのは、行動ごとの見込みの差。"""
    cal, seed, n = job
    cfg = load_real("family")
    h = House(cfg, real_world(cfg, cal, seed))
    h.track, out = True, {}
    for sc, ev in walk(h):
        if ev not in CALLS:
            continue
        keys = [key_of({k: v for k, v in zip(PARTS, vs) if v}) for vs in product_of(choices(h))]
        tb, t = Table(h, n, 777, PLAN["keep"]), h.wd
        fws = tb.fws
        who = {"own": "husband" if ev == "late" else "wife", "other": "wife" if ev == "late" else "husband"}
        for kn, ws in KNOW.items():
            tb.rows, tb.fws = {}, []
            for fw in fws:
                fw = copy.copy(fw)
                d = fw.day(h.d).copy()
                for w in ws:
                    setattr(d, who[w] + "_return", getattr(t, who[w] + "_return"))
                    if who[w] == "husband":
                        d.husband_eats_out = t.husband_eats_out
                fw.days = {**fw.days, h.d: d}
                tb.fws.append(fw)
            for k in keys:
                tb.get(parse(k))
            b = tb.rows["keep"]
            out[h.wd.date.isoformat(), ev, kn] = {k: {c: sum(a[EXP[c]] for a in r["raw"]) / n - sum(a[EXP[c]] for a in b["raw"]) / n for c in (*GOAL, "broken")} for k, r in tb.rows.items()}
    return (cal, str(seed)), out


def product_of(ch):
    import itertools
    return itertools.product(*[[None] + [v for v, _ in ch[k]] for k in PARTS])


def run_calls(n):
    D = load(DIR)
    with ProcessPoolExecutor(8) as ex:
        R = dict(ex.map(calls_year, [(c, s, n) for c in CALS for s in DEV]))
    G, L, P = [], [], []
    for ev in CALLS:
        X = D[ev]
        G += [{"event": ev, **r} for r in group_table(X, ["time", "weekday", "see_dinner_plan", "see_shop_plan", "real_papa_delay" if ev == "late" else "real_mama_delay", "real_mama_return" if ev == "late" else "real_papa_return"])]
        for g in GOAL:
            for lim in (1, 0):
                o, sc = {"event": ev, "goal": g, "limit": lim, "scenes": len(X)}, []
                for x in X:
                    b, bk = best_of(x, g, lim)
                    r = {"event": ev, "goal": g, "limit": lim, "scene": x.s["scene"], "best": b, "best_action": bk}
                    for kn in KNOW:
                        e = R[x.year][x.s["date"], ev, kn]
                        assert set(e) == set(x.acts)
                        k = min((k for k, v in e.items() if not (lim and v["broken"] > TOL + EPS)), key=lambda k: (round(e[k][g], 6), len(parse(k)), k))
                        r.update({kn: x.acts[k][0][IX[g]], kn + "_broken": x.acts[k][0][IX["broken"]], kn + "_action": k})
                    sc.append(r)
                for kn in (*KNOW, "best"):
                    o[kn] = mean(r[kn] for r in sc)
                for kn in KNOW:
                    o[kn + "_broken"] = mean(r[kn + "_broken"] for r in sc)
                    o[kn + "_changed"] = mean(r[kn + "_action"] != r["see_action"] for r in sc)
                    o[kn + "_years"] = sum(mean(r[kn] for r, x in zip(sc, X) if x.year == y) < mean(r["see"] for r, x in zip(sc, X) if x.year == y) - 1e-6 for y in {x.year for x in X})
                L.append(o)
                P += sc
    write(DIR / "m3_group.csv", G)
    write(DIR / "m3_know.csv", L)
    write(DIR / "m3_scenes.csv", P)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["keep", "days", "calls", "table"])
    ap.add_argument("--futures", type=int, default=30)
    a = ap.parse_args()
    if a.what == "table":
        from .outcomes_more_table import main as t
        return t()
    {"keep": run_keep, "days": run_days, "calls": lambda: run_calls(a.futures)}[a.what]()


if __name__ == "__main__":
    main()

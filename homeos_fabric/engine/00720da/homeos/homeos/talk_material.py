"""本人と発表の形を話し合う材料（計画の8章「本人と発表の形を話し合う材料」。作り方は作る前に書いた）。良い悪いは決めない。

  python -m homeos.talk_material one      → out/話し合いの材料/scenes_by_policy.csv・examples.json   材料1（台帳から。例の場面の文だけ計算し直す）
  python -m homeos.talk_material week     → out/話し合いの材料/week.json・years.csv                 材料2（同じ週を方針だけ変えて。10年の平均も）
  python -m homeos.talk_material md       → out/話し合いの材料/話し合いの材料.md
"""
from __future__ import annotations

import csv
import gzip
import json
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta
from statistics import median

from .compare_easy import CALS, DAYS, OUT, WARM
from .four_homes import event_of
from .house import late_night
from .propose import KID
from .outcomes import DEV, write
from .outcomes_more import span, walk
from .outcomes_table import JA
from .propose import KINDS, NAME, PLAN, recommend_by_policy
from .real_weather import load_real, real_world
from .house import House
from .scenes import Watcher
from .world import hm

DIR = OUT / "話し合いの材料"
YEARS = [(c, str(s)) for c in CALS for s in DEV]
GROUP = {"雨の予報に変わった": ("rain_tomorrow", "rain_today"), "子どもの発熱": ("fever",), "帰りが遅くなる連絡": ("late", "late_mama")}
SUB = {"rain_tomorrow": "明日が雨に（前日17時）", "rain_today": "今日が雨に（当日5時）", "fever": "発熱", "late": "パパの連絡", "late_mama": "ママの連絡"}
OF = {"family_time": "kid_short", "enjoy_food": "no_handmade", "save_money": "yen", "easy_evening": "after21"}
MEAS = ("kid_short", "no_handmade", "yen", "after21", "paid")
MJ = {"kid_short": "子どもとの時間の不足（分）", "no_handmade": "手作りでない日（日）", "yen": "お金（円。残った食材を引く）", "after21": "夜の家事（分）", "paid": "払ったお金（円。食費＋電気）"}


def ja(key):
    k = key.removeprefix("next+")
    return "今のまま" if k == "keep" else "＋".join(JA[q] for q in k.split("+"))


# ---------------------------------------------------------------- 材料1
def ledger():
    """場面 → 様子と、方針ごとの (行動, 実際の差)。"""
    d = OUT / "outcomes"
    with open(d / "scenes.csv", encoding="utf-8-sig") as f:
        S = {r["scene"]: r for r in csv.DictReader(f) if r["event"] in SUB}
    P = defaultdict(dict)
    for c, s in YEARS:
        with gzip.open(d / f"rows-{c}-{s}.csv.gz", "rt", encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if r["scene"] in S:
                    for p in NAME:
                        if r["pick_" + p] == "1":
                            v = {m: float(r["d_week_" + m]) for m in MEAS[:4]}
                            v["paid"] = float(r["d_week_food"]) + float(r["d_week_elec"])
                            P[r["scene"]][p] = (r["action"], v)
    assert all(len(v) == 4 for v in P.values()) and len(P) == len(S)
    return S, P


def q(v, x):
    """下から x の位置（並べた値の、いちばん近い順位）。"""
    v = sorted(v)
    return v[min(len(v) - 1, max(0, round(x * (len(v) - 1))))]


def one():
    S, P = ledger()
    rows, pick = [], []
    for g, evs in GROUP.items():
        for sub in (None, *evs):
            ids = sorted(s for s in S if S[s]["event"] in ((sub,) if sub else evs))
            for p in NAME:
                ch = [s for s in ids if P[s][p][0] != "keep"]
                o = {"group": g, "event": sub or "全部", "policy": p, "scenes": len(ids), "keep_share": 1 - len(ch) / len(ids), "changed": len(ch)}
                for m in MEAS:
                    v = [P[s][p][1][m] for s in ch]
                    o.update({m + "_p10": q(v, .1), m + "_med": median(v), m + "_p90": q(v, .9), m + "_worse": sum(x > 1e-9 for x in v)} if v else {})
                o["other_worse"] = sum(any(P[s][p][1][m] > 1e-9 for m in MEAS[:4] if m != OF[p]) for s in ch)
                top = Counter(P[s][p][0].removeprefix("next+") for s in ch).most_common()
                top.sort(key=lambda x: (-x[1], x[0]))
                o.update({f"top{i + 1}": f"{ja(k)}（{n}）" for i, (k, n) in enumerate(top[:3])})
                rows.append(o)
                if sub is None:                          # (d) 例の場面: 目標の実際の差で並べた、まん中（偶数なら小さいほう）
                    X = sorted(ch or ids, key=lambda s: (P[s][p][1][OF[p]], s))
                    pick.append((g, p, X[(len(X) - 1) // 2], bool(ch)))
    write(DIR / "scenes_by_policy.csv", rows)
    jobs = [{"group": g, "policy": p, "scene": s, "from_changed": c, **{k: S[s][k] for k in ("calendar", "seed", "date", "time", "event", "target_date")}, "ledger_key": P[s][p][0], "actual": P[s][p][1]} for g, p, s, c in pick]
    with ProcessPoolExecutor(12) as ex:
        out = list(ex.map(text_of, jobs))
    bad = [o["scene"] for o in out if o["chosen"] != o["ledger_key"]]
    print("例の場面", len(out), "台帳と選んだ行動が違う", bad)
    (DIR / "examples.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")


def text_of(j):
    cfg = load_real("family")
    h = House(cfg, real_world(cfg, j["calendar"], int(j["seed"])))
    h.track = True
    for sc, ev in walk(h):
        if (h.wd.date.isoformat(), hm(sc.minute), ev) == (j["date"], j["time"], j["event"]):
            r = recommend_by_policy(h, sc, {"priority": j["policy"]}, others=False)
            return {**j, "chosen": r["chosen"], "five": r["five"], "reason": r["reason"], "confirmed": r["confirmed"], "message": r["message"]}
    raise LookupError(j)


# ---------------------------------------------------------------- 材料2
def pick_week():
    """暦の出来事だけで選ぶ（台帳の場面の一覧。家は動かさない）。"""
    with open(OUT / "outcomes" / "scenes.csv", encoding="utf-8-sig") as f:
        S = [r for r in csv.DictReader(f) if r["event"] in SUB]
    start = {"2025": date(2025, 1, 1), "2026": date(2025, 12, 11)}
    weeks = []
    for c, s in YEARS:
        a = start[c] + timedelta(WARM)
        while a.weekday():
            a += timedelta(1)
        while (a + timedelta(6) - start[c]).days < DAYS:
            E = [r for r in S if (r["calendar"], r["seed"]) == (c, s) and a.isoformat() <= r["target_date"] <= (a + timedelta(4)).isoformat()]
            kinds = {g for g, evs in GROUP.items() if any(r["event"] in evs for r in E)}
            weeks.append({"calendar": c, "seed": s, "monday": a.isoformat(), "day": (a - start[c]).days, "kinds": sorted(kinds), "events": sorted((r["target_date"], r["date"], r["time"], r["event"]) for r in E)})
            a += timedelta(7)
    best = max(len(w["kinds"]) for w in weeks)
    w = next(w for w in weeks if len(w["kinds"]) == best)
    return {**w, "rule": "計画の8章。月〜金に3つがそろう最初の週（なければ多くそろう最初の週）", "weeks_seen": len(weeks), "weeks_with_3": sum(len(x["kinds"]) == 3 for x in weeks), "position": weeks.index(w) + 1}


def life(job):
    """policy が None なら今までどおり。window=(a, b): その日の段取りを決める場面だけ勧めを入れる。なければ1年ずっと。"""
    cal, seed, p, win = job["calendar"], int(job["seed"]), job["policy"], job.get("window")
    cfg = load_real("family")
    h = House(cfg, real_world(cfg, cal, seed))
    h.track, w, log, stock = True, Watcher(cfg, daily=False, changed=True), [], {}
    while h.d < DAYS:
        h.step()
        if h.m == 0:
            stock[h.d] = sum(l.g * l.ppg for l in h.inv)
        obs, h.obs = h.obs, []
        for sc in w.detect(h, obs) if obs else []:
            if sc.kind not in KINDS or h.d < WARM or p is None:
                continue
            t = h.d + bool(sc.context.get("next"))
            if win and not win[0] <= t <= win[1]:
                continue
            r = recommend_by_policy(h, sc, {"priority": p}, others=False)
            if win:
                log.append({"day": h.d, "date": h.wd.date.isoformat(), "target": h.world.day(t).date.isoformat(), "time": hm(h.m), "event": event_of(sc), "key": r["chosen"], "do": r["five"]["do"], "five": r["five"]})
            if r["chosen"] != "keep":
                from .propose import action_of
                action_of(r["chosen"], yen=r["d_yen"]).apply(h)
    h.run_until(DAYS + 1, 0)
    a, b = span(h.world)
    weeks = [{"monday": h.world.day(d).date.isoformat(), **week(h, d, stock)} for d in range(a, b, 7)]
    out = {"weeks": weeks, "log": log}
    if win:
        out["days"] = [{"date": h.world.day(r["day"]).date.isoformat(), "dinner": r["dinner"], "dinner_at": r["eve"]["dinner_at"], "end": r["eve"]["end"], "kid_min": r["eve"]["kid_min"], "after21": r["eve"]["after21"],
                        "wet": r["wet"], "food_yen": round(r["food_yen"]), "elec_yen": round(r["elec_yen"]), "time_min": r["chore_min"] + r["shopping_min"]} for r in h.day_rows[win[0] + 1:win[0] + 7]]      # 月〜土（win[0] は日曜）
    return out


def week(h, d, stock):
    """月〜土の6日。数え方は台帳の続けた家と同じ（4つの目標と、払ったお金）。お金は、土曜の終わりに残った食材の増えた分を引く。"""
    keep, R = PLAN["keep"], h.day_rows[d:d + 6]
    work = [r for r in R if r["eve"]["workday"]]
    e = [r["eve"] for r in work]
    late, easy = sum(late_night(h.world.day(r["day"]), r["eve"]) for r in work), sum(r["dinner"] in ("simple", "quick") for r in work)
    paid = sum(r["food_yen"] + r["elec_yen"] for r in R)
    v = {"v_dinner": sum((x["dinner_at"] or 0) > keep["dinner_by"] for x in e), "v_late": max(0, late - keep["late_days"]), "v_stop": sum(x["end"] > keep["stop_at"] for x in e),
         "v_food": int(sum(r["food_yen"] for r in R) > keep["food_week"]), "v_easy": max(0, easy - keep["easy_dinners"])}
    return {"kid_short": sum(max(0, KID - x["kid_min"]) for x in e), "no_handmade": sum(not (r["dinner"] in ("handmade", "stock") and r["eve"]["dinner_at"] is not None and r["eve"]["dinner_at"] <= 1170) for r in work),
            "yen": paid - (stock[d + 6] - stock[d]), "after21": sum(x["after21"] for x in e), "paid": paid, "time": sum(r["chore_min"] + r["shopping_min"] for r in R), "broken": sum(v.values())}


def week_all():
    W = pick_week()
    print("週", W["calendar"], W["seed"], W["monday"], W["kinds"], W["position"], "/", W["weeks_seen"], "3つそろう週", W["weeks_with_3"], flush=True)
    win = (W["day"] - 1, W["day"] + 5)                    # 日曜に月曜の分を決める場面から、土曜まで
    ex_jobs = [{"calendar": W["calendar"], "seed": W["seed"], "policy": p, "window": win} for p in (None, *NAME)]
    yr_jobs = [{"calendar": c, "seed": s, "policy": p} for c, s in YEARS for p in (None, *NAME)]
    only = "--example" in sys.argv                       # 例の週だけ作り直す（10年の表は前のまま）
    with ProcessPoolExecutor(14) as ex:
        E = list(ex.map(life, ex_jobs))
        Y = [] if only else list(ex.map(life, yr_jobs))
    i = next(k for k, x in enumerate(E[0]["weeks"]) if x["monday"] == W["monday"])
    same = [all(abs(x["weeks"][j][m] - E[0]["weeks"][j][m]) < 1e-6 for j in range(i) for m in MEAS) for x in E]
    W["before_same"] = same                              # 週より前は、4つとも今までどおりと同じはず
    W["homes"] = [{"policy": j["policy"] or "usual", "week": x["weeks"][i], "log": x["log"], "days": x["days"]} for j, x in zip(ex_jobs, E)]
    (DIR / "week.json").write_text(json.dumps(W, ensure_ascii=False, indent=1), encoding="utf-8")
    if only:
        print("週より前が同じ", same)
        return
    rows, base = [], {(j["calendar"], j["seed"]): y for j, y in zip(yr_jobs, Y) if j["policy"] is None}
    for j, y in zip(yr_jobs, Y):
        if j["policy"]:
            b = base[j["calendar"], j["seed"]]
            rows.append({"policy": j["policy"], "calendar": j["calendar"], "seed": j["seed"], "weeks": len(y["weeks"]), **{"d_" + m: sum(x[m] for x in y["weeks"]) - sum(x[m] for x in b["weeks"]) for m in (*MEAS, "time", "broken")},
                         **{"usual_" + m: sum(x[m] for x in b["weeks"]) for m in (*MEAS, "time", "broken")}})
    write(DIR / "years.csv", rows)
    print("週より前が同じ", same)


# ---------------------------------------------------------------- 3 方針で勧めが分かれる割合（台帳だけ。暮らしは計算し直さない）
ALL = {**SUB, "gone_tomorrow": "明日の雨が消えた（前日17時）", "gone_today": "今日の雨が消えた（当日5時）", "rain": "予報にない雨", "quiet_morning": "普通の平日の朝（5時）", "quiet_evening": "普通の平日の前の夜（21時）"}
PAIRS = [(a, b) for i, a in enumerate(NAME) for b in list(NAME)[i + 1:]]


def split():
    d = OUT / "outcomes"
    with open(d / "scenes.csv", encoding="utf-8-sig") as f:
        S = {r["scene"]: r for r in csv.DictReader(f)}
    V = {}
    for c, s in YEARS:
        with gzip.open(d / f"rows-{c}-{s}.csv.gz", "rt", encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if any(r["pick_" + p] == "1" for p in NAME):
                    V[r["scene"], r["action"]] = {**{m: float(r["d_week_" + m]) for m in MEAS[:4]}, "paid": float(r["d_week_food"]) + float(r["d_week_elec"])}
    kinds, pairs, eff = [], [], []
    for e in (*ALL, "全部"):
        X = [x for x in S.values() if e in (x["event"], "全部")]
        k = Counter(min(len({x["pick_" + p] for p in NAME}), 4) for x in X)
        allkeep = sum(all(x["pick_" + p] == "keep" for p in NAME) for x in X)
        kinds.append({"event": e, "scenes": len(X), "all_keep": allkeep / len(X), "same_act": (k[1] - allkeep) / len(X), **{f"n{i}": k[i] / len(X) for i in (2, 3, 4)}})
        pairs.append({"event": e, "scenes": len(X), **{f"{a}|{b}": sum(x["pick_" + a] != x["pick_" + b] for x in X) / len(X) for a, b in PAIRS}})
        Y = [x for x in X if len({x["pick_" + p] for p in NAME}) > 1]
        for p in NAME:
            o = {"event": e, "policy": p, "split": len(Y)}
            for m in MEAS:
                v = [V[x["scene"], x["pick_" + p]][m] for x in Y]
                o.update({m + "_p10": q(v, .1), m + "_med": median(v), m + "_p90": q(v, .9)} if v else {})
            eff.append(o)
    write(DIR / "split_kinds.csv", kinds)
    write(DIR / "split_pairs.csv", pairs)
    write(DIR / "split_effects.csv", eff)
    # 週ごと（月〜土の段取りを決める場面）
    start = {"2025": date(2025, 1, 1), "2026": date(2025, 12, 11)}
    wk = []
    for c, s in YEARS:
        a = start[c] + timedelta(WARM)
        while a.weekday():
            a += timedelta(1)
        while (a + timedelta(6) - start[c]).days < DAYS:
            X = [x for x in S.values() if (x["calendar"], x["seed"]) == (c, s) and a.isoformat() <= x["target_date"] <= (a + timedelta(5)).isoformat()]
            wk.append({"calendar": c, "seed": s, "monday": a.isoformat(), "scenes": len(X), "split": sum(len({x["pick_" + p] for p in NAME}) > 1 for x in X),
                       "split_events": sum(len({x["pick_" + p] for p in NAME}) > 1 for x in X if x["event"] in SUB or x["event"] in ALL and not x["event"].startswith("quiet"))})
            a += timedelta(7)
    write(DIR / "split_weeks.csv", wk)
    # 本番の4つの家で決めた習慣と約束（読むだけ）
    from .lifestyles import JA as LJ
    from .knowledge_runs import style_for
    W = json.loads((OUT / "week_shown.json").read_text(encoding="utf-8"))
    pr = json.loads((OUT / "promises.json").read_text(encoding="utf-8"))["promises"]
    hab = {p: (f"{LJ[h['habit']][0]}を{LJ[h['habit']][1](style_for(h)[h['habit']])}にする" if h["habit"] else "なし") for p, h in W["habits"].items()}
    (DIR / "split_meeting.json").write_text(json.dumps({"habits": hab, "promises": {e: {p: {"key": pr[p][e]["key"], "label": pr[p][e]["label"]} for p in NAME} for e in pr["family_time"]}}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(len(S), "場面", len(wk), "週")


if __name__ == "__main__":
    DIR.mkdir(exist_ok=True)
    {"one": one, "week": week_all, "split": split, "md": lambda: __import__("homeos.talk_material_md", fromlist=["main"]).main()}[sys.argv[1]]()

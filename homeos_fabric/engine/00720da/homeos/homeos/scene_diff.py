"""本番の2回目を、場面ごとに分けて見る（計画の8章「場面ごとに分けて調べる」）。値・線・種・選び方は変えない。同じ条件で1年を動かし直し、記録だけ増やす。

  python -m homeos.scene_diff record                        → out/scene_diff.csv（1行＝1場面）・scene_diff_days.csv（食を楽しむの平日）・scene_diff_chores.csv（習慣の家事）
  python -m homeos.scene_diff table                         → out/scene_diff.md
  python -m homeos.scene_diff record --seeds 11 --dev DIR   動くかの確かめ（開発用の種）
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from statistics import median

from . import propose
from .compare_easy import CALS, DAYS, OUT, WARM, week_row
from .four_homes import W, by_promise, event_of
from .house import House
from .knowledge_runs import pick_habit, read, style_for
from .lifestyles import USUAL, apply_style
from .propose import KID, KINDS, NAME, PLAN, TOL, action_of, better, next_sunday, recommend_by_policy
from .real_weather import load_real, real_world
from .scenes import Watcher
from .world import DAY_AHEAD, hm, latest_forecast, said

EV = {"rain_tomorrow": "予報が変わった: 明日が雨に（前日17時）", "rain_today": "予報が変わった: 今日が雨に（当日5時）", "gone_tomorrow": "予報が変わった: 明日の雨が消えた（前日17時）",
      "gone_today": "予報が変わった: 今日の雨が消えた（当日5時）", "fever": "発熱", "late": "パパの連絡", "late_mama": "ママの連絡", "rain": "予報にない雨（外に干している日）"}
MADE, UNIT = ("handmade", "stock"), {"family_time": "分", "enjoy_food": "日", "save_money": "円", "easy_evening": "分"}
WIN = {"day": "その日", "next": "翌日まで", "week": "土曜まで"}
CLASS = {"keep": "守る条件を先に見たため、見込みで目標がもっと良い約束の行動を選ばなかった", "yen": "使えるお金（週1,000円）を超える見込みで、約束の行動を選べなかった",
         "stay": "「今のまま」の線で、約束の行動に変えてよい理由がないとされた", "width": "見込みで約束のほうが少し良かったが、幅の中なので同じとみなした",
         "later": "見込みでは同じか Home OS が上。その日は同じか勝ちで、翌日からあとで負けた", "off": "見込みでは同じか Home OS が上。その日から負けた（見込みと実際がずれた）", "unknown": "分からない"}
BAND = ("17時より前", "17〜21時", "21時より後")
WD = "月火水木金土日"


# ---------------------------------------------------------------- 記録
def goals(rows, stock) -> dict:
    """propose.Table と同じ数え方。お金は、期間の終わりに残った食材の分を引く。"""
    work = [r for r in rows if r["eve"]["workday"]]
    pay = sum(r["food_yen"] + r["elec_yen"] for r in rows)
    return {"family_time": sum(max(0, KID - r["eve"]["kid_min"]) for r in work),
            "enjoy_food": sum(miss(r) for r in work), "save_money": pay - stock, "easy_evening": sum(r["eve"]["after21"] for r in work),
            "pay": pay, "time": sum(r["chore_min"] + r["shopping_min"] for r in rows)}


def miss(r) -> bool:
    return not (r["dinner"] in MADE and r["eve"]["dinner_at"] is not None and r["eve"]["dinner_at"] <= 1170)


def branch(h, key, target, sun) -> dict:
    """いまの家の写しに行動を1つ入れ、本当の天気・帰宅で暮らす。そのあとの提案は入れない。"""
    x = h.clone(h.world, dt=5, noise=True)
    x.rng.setstate(h.rng.getstate())
    action_of(key).apply(x)
    out = {}
    for k, end in (("day", target + 1), ("next", target + 2), ("week", max(sun, target + 2))):
        x.run_until(end, 0)
        out[k] = goals(x.day_rows, sum(l.g * l.ppg for l in x.inv))
    out["first"] = x.day_rows[0]
    return out


def why_not(tb, left, what, r, p) -> str | None:
    """約束の行動のほうが、選ぶときの見込みで目標が良かったのに選ばなかった理由。見込みが同じか Home OS が上なら None。choose() と同じ順に見る。"""
    base, ok_ = tb.rows["keep"], PLAN["stay_unless"]["others_ok"]
    if p[what] >= r[what] - 1e-9:
        return None
    if p is not base:
        if p["yen"] > base["yen"] + max(0.0, left) + 1e-9:
            return "yen"
        if not better(p, base, what, ok_):
            return "keep" if p["broken"] > base["broken"] + TOL + 1e-9 else "stay"
    ok = [x for x in tb.rows.values() if x is base or (x["yen"] <= base["yen"] + max(0.0, left) + 1e-9 and better(x, base, what, ok_))]
    if p["broken"] > min(x["broken"] for x in ok) + TOL + 1e-9:
        return "keep"
    return "width" if r[what] - p[what] <= PLAN["policies"][what]["width"] + 1e-9 else "unknown"


def facts(h, sc, tb, target) -> dict:
    """見込みと実際のちがい。その日（前日17時の場面は明日）だけ。"""
    t = h.world.day(target)
    fc = t.fc[DAY_AHEAD] if target > h.d else latest_forecast(h.wd, h.m)
    o = {"rain_fc": int(said(fc)["rain"]), "rain_real": int(any(t.rain[8:18]))}
    for who in ("wife", "husband"):
        v, real = [getattr(f.day(target), who + "_return") for f in tb.fws], getattr(t, who + "_return")
        o[who + "_off"] = "" if real is None or None in v else round(real - median(v))
    later = [h.world.day(i).fever for i in range(h.d, tb.sun)]
    known = h.wd.fever and (h.wd.fever["first"] is False or h.wd.fever["call"] <= h.m)
    o["fever_after"] = int(any(f for i, f in enumerate(later) if f and not (i == 0 and known)))
    return o


def live(job) -> dict:
    """four_homes.live と同じ1年。場面と1日ごとの記録を残す。"""
    home, policy = job["home"], job["policy"]
    cfg = load_real("family")
    apply_style(cfg, USUAL if home == "usual" else job["style"])
    h = House(cfg, real_world(cfg, job["calendar"], job["seed"]))
    h.track, w = True, Watcher(cfg, daily=False, changed=True)
    pol, S, shops, box = {"priority": policy, "extra_yen": PLAN["extra_week_yen"], "keep": {}}, [], [], {}
    real_try, real_shop = propose.try_all, h._shop

    def try_all(tb, ch):
        real_try(tb, ch)
        box["tb"] = tb

    def shop(who, visibility, via_netsuper=False):
        m, n = h.m, h.met["shopping_min"]
        real_shop(who, visibility, via_netsuper)
        if not via_netsuper:
            shops.append((h.d, m, h.met["shopping_min"] - n))
    propose.try_all, h._shop = try_all, shop
    try:
        while h.d < DAYS:
            h.step()
            obs, h.obs = h.obs, []
            for sc in w.detect(h, obs) if obs else []:
                if sc.kind not in KINDS or h.d < WARM:
                    continue
                key, yen, target = None, 0, h.d + bool(sc.context.get("next"))
                row = {"policy": policy, "calendar": job["calendar"], "seed": job["seed"], "d": h.d, "date": h.wd.date.isoformat(), "time": hm(h.m), "event": event_of(sc), "target": target,
                       "target_date": h.world.day(target).date.isoformat(), "workday": int(h.world.day(target).workday), "weekday": WD[h.world.day(target).weekday]}
                if home == "promise":
                    key, yen = by_promise(h, sc, job["promises"])
                elif home == "homeos":
                    r = recommend_by_policy(h, sc, pol, others=False)
                    key, yen, tb = r["chosen"], r["d_yen"], box["tb"]
                    pk = by_promise(h, sc, job["promises"])[0] or "keep"
                    R, P = tb.rows[key], tb.rows[pk]
                    row.update(home_key=key, promise_here=pk, same_here=int(key == pk), reason=r["reason"] or "", why_not=why_not(tb, pol["extra_yen"] - tb.used["extra"], policy, R, P) or "",
                               exp_goal=round(R[policy] - P[policy], 2), exp_broken=round(R["broken"] - P["broken"], 2), exp_yen=round(R["yen"] - P["yen"]), **facts(h, sc, tb, target))
                    if key != pk:
                        sun = next_sunday(h, bool(sc.context.get("next")))
                        a, b = branch(h, key, target, sun), branch(h, pk, target, sun)
                        row.update({f"{k}_{g}": round(a[k][g] - b[k][g], 2) for k in WIN for g in a[k]})
                        row["_first"] = {k: a["first"][k] for k in ("food_yen", "elec_yen", "chore_min")}
                row["key"] = key or "keep"
                S.append(row)
                if key and key != "keep":
                    action_of(key, yen=yen).apply(h)
    finally:
        propose.try_all = real_try
    rows = h.day_rows
    # 写しの確かめ: その日のうちにあとの場面がなければ、写しの1日目は本当の家のその日と同じはず
    chk = Counter()
    for i, s in enumerate(S):
        f = s.pop("_first", None)
        if f and not any(x["d"] == s["d"] for x in S[i + 1:]):
            chk["同じ" if all(abs(rows[s["d"]][k] - v) < 1e-6 for k, v in f.items()) else "違う"] += 1
    start = next(d for d in range(WARM, WARM + 7) if rows[d]["eve"]["weekday"] == 0)
    M = list(range(start, DAYS - 5, 7))
    weeks = [{"home": home, "policy": policy, "calendar": job["calendar"], "seed": job["seed"], "week": d, **week_row(h, rows[d:d + 6])} for d in M]
    days = {r["day"]: {"date": r["date"], "week": d, "dinner": r["dinner"], "dinner_at": r["eve"]["dinner_at"], "miss": int(miss(r)), "workday": int(r["eve"]["workday"]), **{k: round(r["eve"][k], 1) for k in ("kid_min", "after21")},
                       "pay": round(r["food_yen"] + r["elec_yen"], 1), "time": round(r["chore_min"] + r["shopping_min"], 1)} for d in M for r in rows[d:d + 6]}
    return {"job": {k: job[k] for k in ("home", "policy", "calendar", "seed")}, "scenes": S, "weeks": weeks, "days": days, "check": dict(chk),
            "chores": chores(rows, shops, M) if home in ("usual", "meeting") else None}


def chores(rows, shops, mondays) -> dict:
    """家事と買い物の分を、曜日・時間帯・種類に分ける。17時からの家事は evening.timeline の割り振り、買い物は出た時刻。残りは17時より前に入れる。"""
    C, last = Counter(), mondays[-1]
    at = defaultdict(list)
    for d, m, g in shops:
        at[d].append((m, g))

    def cut(a, b):
        for band, lo, hi in zip(BAND, (0, 1020, 1260), (1020, 1260, 9999)):
            x = min(b, hi) - max(a, lo)
            if x > 0:
                yield band, x
    for r in rows:
        if not mondays[0] <= r["day"] <= last + 6:
            continue
        wd, n, eve = WD[r["eve"]["weekday"]], 0.0, 0.0
        for m, g in at[r["day"]]:
            n += g
            for band, x in cut(m, m + g):
                C[f"{wd}|{band}|買い物"] += x
        if r["shopping_min"] - n > 1e-6:
            C[f"{wd}|時刻の記録なし|コンビニへの買い足し"] += r["shopping_min"] - n
        for a, b, _, what in r["eve"]["blocks"]:
            eve += b - a
            for band, x in cut(a, b):
                C[f"{wd}|{band}|{EVE_JA[what]}"] += x
        C[f"{wd}|17時より前|家事（朝・昼）"] += r["chore_min"] - eve
    return dict(C)


EVE_JA = {"cook": "夕食を作る", "cleanup": "夕食の片付け", "fold": "洗濯物をたたむ", "tidy": "掃除・雑事", "tidy_night": "掃除・雑事", "wet": "洗濯のやり直し", "freeze": "下ごしらえ・冷凍", "carry": "前の日から回した家事"}


def write(path, rows):
    cols = list(dict.fromkeys(k for r in rows for k in r))
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, cols, restval="")
        w.writeheader()
        w.writerows(rows)


def record(a):
    out = Path(a.dev) if a.dev else OUT
    know, prom = read(OUT / "knowledge_runs.csv"), json.loads((OUT / "promises.json").read_text(encoding="utf-8"))["promises"]
    jobs = [{"home": x, "policy": p, "calendar": c, "seed": s, "style": style_for(pick_habit(know, p)), "promises": prom[p]}
            for x in ("homeos", "promise", "meeting", "usual") for p in NAME for c, s in ([tuple(o) for o in W["order"]] if not a.dev else [(c, s) for c in CALS for s in a.seeds])]
    L = []
    with ProcessPoolExecutor(8) as ex:
        for i, r in enumerate(ex.map(live, jobs), 1):
            L.append(r)
            print(i, "/", len(jobs), *r["job"].values(), r["check"], flush=True)
    k_ = lambda j: (j["policy"], j["calendar"], j["seed"])          # noqa: E731
    by = {(r["job"]["home"], *k_(r["job"])): r for r in L}
    if not a.dev:                                                    # 2回目の記録と同じ家か
        with open(OUT / "four_homes.csv", encoding="utf-8-sig") as f:
            kept = {(r["home"], r["policy"], r["calendar"], int(r["seed"]), int(r["week"])): r for r in csv.DictReader(f)}
        bad = sum(abs(float(kept[x["home"], x["policy"], x["calendar"], x["seed"], x["week"]][k]) - x[k]) > 1e-6 for r in L for x in r["weeks"] for k in list(NAME) + ["time_min", "shopping_min", "broken", "easy"])
        print("2回目の週の数と違う所:", bad, "／週", sum(len(r["weeks"]) for r in L), flush=True)
        assert not bad and len(kept) == sum(len(r["weeks"]) for r in L)
    S, D = [], []
    for (home, p, c, s), r in by.items():
        if home != "homeos":
            continue
        q = by["promise", p, c, s]
        other = {(x["d"], x["time"], x["event"]): x for x in q["scenes"]}
        for x in r["scenes"]:
            y = other.pop((x["d"], x["time"], x["event"]), None)
            x["promise_key"] = y["key"] if y else ""
            x["same_two"] = int(y["key"] == x["key"]) if y else ""
            t = x["target"]
            if t in r["days"] and t in q["days"]:                    # 2つの家の、実際のその日の差
                u, v = r["days"][t], q["days"][t]
                w_ = u["workday"]
                x.update(real_family_time=w_ * (max(0, KID - u["kid_min"]) - max(0, KID - v["kid_min"])), real_enjoy_food=w_ * (u["miss"] - v["miss"]), real_save_money=round(u["pay"] - v["pay"], 1),
                         real_easy_evening=w_ * (u["after21"] - v["after21"]), real_time=round(u["time"] - v["time"], 1))
            S.append(x)
        S += [{**x, "key": "", "promise_key": x["key"], "same_two": "", "only_promise": 1} for x in other.values()]
        if p == "enjoy_food":
            for d, u in r["days"].items():
                if not u["workday"]:
                    continue
                v, g = q["days"][d], {}
                for n, z in (("homeos", r), ("promise", q)):
                    last = [x for x in z["scenes"] if x["target"] == d and "dinner:" in x["key"]]
                    g[n + "_event"], g[n + "_choice"] = (last[-1]["event"], propose.parse(last[-1]["key"])["dinner"]) if last else ("", "")
                    g[n + "_why_not"] = last[-1].get("why_not", "") if last else ""
                D.append({"calendar": c, "seed": s, "date": u["date"], "weekday": WD[(d - u["week"]) % 7], "homeos_miss": u["miss"], "promise_miss": v["miss"], "homeos_dinner": u["dinner"], "promise_dinner": v["dinner"],
                          "homeos_at": u["dinner_at"], "promise_at": v["dinner_at"], **{k: x for k, x in g.items() if k != "promise_why_not"}})
    write(out / "scene_diff.csv", S)
    write(out / "scene_diff_days.csv", D)
    n = len(next(iter(by.values()))["weeks"]) * len({(c, s) for _, _, c, s in by})
    tot = defaultdict(Counter)
    for (home, p, c, s), r in by.items():
        if r["chores"] and p in ("enjoy_food", "save_money"):
            tot[p, home].update(r["chores"])
    n = sum(len(r["weeks"]) for (home, p, _, _), r in by.items() if (home, p) == ("usual", "enjoy_food"))
    write(out / "scene_diff_chores.csv", [dict(zip(("policy", "weekday", "band", "kind"), (p, *k.split("|"))), usual=round(tot[p, "usual"][k] / n, 2), meeting=round(tot[p, "meeting"][k] / n, 2), diff=round((tot[p, "meeting"][k] - tot[p, "usual"][k]) / n, 2))
                                           for p in ("enjoy_food", "save_money") for k in sorted(set(tot[p, "usual"]) | set(tot[p, "meeting"]))])
    print("写しの確かめ:", dict(sum((Counter(r["check"]) for r in L), Counter())))


# ---------------------------------------------------------------- 表
def f_(v, p=None, d=None) -> str:
    d = d if d is not None else 2 if p == "enjoy_food" else 0
    return f"{0 if abs(v) < 0.5 * 10 ** -d else v:+,.{d}f}" if abs(v) >= 0.5 * 10 ** -d else "0"


def wlt(v) -> str:
    return f"{sum(x < -0.5e-2 for x in v)}／{sum(x > 0.5e-2 for x in v)}／{sum(abs(x) <= 0.5e-2 for x in v)}"


def q_(v, x):
    v = sorted(v)
    return v[min(len(v) - 1, int(x * len(v)))]


def table(a):
    out = Path(a.dev) if a.dev else OUT
    R = lambda n: list(csv.DictReader(open(out / n, encoding="utf-8-sig")))          # noqa: E731
    S, D, C = R("scene_diff.csv"), R("scene_diff_days.csv"), R("scene_diff_chores.csv")
    years = len({(s["calendar"], s["seed"]) for s in S})
    L = ["# 本番の2回目を、場面ごとに分けた表", "", f"本番の2回目（種1〜5 × 2つの暦の{years}年）を同じ条件で動かし直し、記録だけ増やした。週の数は2回目の記録と全部同じ。調べ方は、回す前に [計画の8章](../homeos/計画_設定と評価_2026-12-16.md) に書いた。",
         "差はどれも Home OS − 約束。マイナスは Home OS のほうが目標に近い（お金・時間は少ない）。「勝ち／負け／同じ」は方針の目標だけで数える。", "",
         "- **同じ家で試した差**: 場面が起きたときの Home OS の家を写し、Home OS の行動と約束の行動を1つずつ入れて、本当の天気・帰宅で暮らした。そのあとの提案はどちらにも入れない。選んだ行動だけの差になる。",
         "- **2つの家の実際の差**: 別々に暮らしてきた約束の家と Home OS の家の、その日の数の差。それまでの選択の分も混ざる。1日に場面が2つあれば、同じ日を2回数える。",
         "- 「その日」は場面の日の終わりまで。前日17時の場面は、明日の終わりまで。「土曜まで」は Home OS が選ぶときに見る期間。", "- お金は、期間の終わりに残った食材の分を引いた額（選ぶときと同じ）。2つの家の実際の差では、払った額。",
         "- 家族の時間・食を楽しむ・ゆとりの目標は平日だけを数えるので、休みの日の場面は「その日」では必ず「同じ」になる。",
         "- 場面ごとの差を足しても、週の表の差にはならない。同じ週の場面は期間が重なり、同じ家で試した差には、そのあとの提案が入っていないため。",
         "- 「2026の暦」の1年は、2025-12 から 2026-12 まで。「守る条件」は、選ぶときに方針の目標より先に見るもの（計画の4章）。", ""]
    for p, ja in NAME.items():
        X, u = [s for s in S if s["policy"] == p and s["key"]], UNIT[p]
        only = [s for s in S if s["policy"] == p and not s["key"]]
        d1 = 2 if p == "enjoy_food" else 0
        L += [f"## 方針「{ja}」", "", "### 1. 場面の数と、選んだ行動", "", "| 場面 | 年あたり | Home OS が「今のまま」 | 約束の家が「今のまま」 | 2つの家の行動が同じ | 同じ家の状態で、行動が同じ |", "|---|--:|--:|--:|--:|--:|"]
        pc = lambda v: f"{sum(v) / len(v):.0%}（{sum(v)}/{len(v)}）" if v else "—"          # noqa: E731
        for e in [*EV, None]:
            Y = [s for s in X if e in (None, s["event"])]
            if not Y:
                L.append(f"| {EV[e]} | 0 | — | — | — | — |")
                continue
            two = [s for s in Y if s["same_two"] != ""]
            L.append(f"| {EV.get(e, '全部')} | {len(Y) / years:.1f} | {pc([s['key'] == 'keep' for s in Y])} | {pc([s['promise_key'] == 'keep' for s in two])} | {pc([s['same_two'] == '1' for s in two])} | {pc([s['same_here'] == '1' for s in Y])} |")
        L += ["", f"片方の家だけで起きた場面: Home OS だけ {sum(s['same_two'] == '' for s in X)}、約束の家だけ {len(only)}（外に干しているかどうかが、家で違うため）。", "",
              f"### 2. 行動が違った場面の差（目標の単位は{u}）", "", "同じ家で試した差。",
              "", "| 場面 | 違った数 | その日 勝ち／負け／同じ | 翌日まで 勝ち／負け／同じ | 土曜まで 勝ち／負け／同じ | その日 まん中（いちばん良い〜悪い） | 土曜まで まん中（いちばん良い〜悪い） | 土曜まで 平均 |", "|---|--:|--:|--:|--:|--:|--:|--:|"]
        N = [s for s in X if s["same_here"] == "0"]
        for e in [*EV, None]:
            Y = [s for s in N if e in (None, s["event"])]
            if not Y:
                continue
            v = {k: [float(s[f"{k}_{p}"]) for s in Y] for k in WIN}
            rng = lambda z: f"{f_(median(z), p)}（{f_(min(z), p)}〜{f_(max(z), p)}）"          # noqa: E731
            L.append(f"| {EV.get(e, '全部')} | {len(Y)} | {wlt(v['day'])} | {wlt(v['next'])} | {wlt(v['week'])} | {rng(v['day'])} | {rng(v['week'])} | {f_(sum(v['week']) / len(Y), p)} |")
        L += ["", "お金・時間・21時より後の家事の差（同じ家で試した差。まん中／平均）。", "", "| 場面 | お金 その日（円） | お金 土曜まで（円） | 家事と買い物 その日（分） | 家事と買い物 土曜まで（分） | 21時より後 その日（分） | 21時より後 土曜まで（分） |", "|---|--:|--:|--:|--:|--:|--:|"]
        for e in [*EV, None]:
            Y = [s for s in N if e in (None, s["event"])]
            if Y:
                c = lambda k: (lambda v: f"{f_(median(v))}／{f_(sum(v) / len(v))}")([float(s[k]) for s in Y])          # noqa: E731
                L.append(f"| {EV.get(e, '全部')} | " + " | ".join(c(f"{k}_{g}") for g in ("save_money", "time", "easy_evening") for k in ("day", "week")) + " |")
        T = [s for s in X if s["same_two"] == "0" and s["real_time"] != ""]
        L += ["", "2つの家の実際の差（その日。2つの家で行動が違った場面だけ）。", "", "| 場面 | 違った数 | 勝ち／負け／同じ | 目標 まん中／平均 | お金 まん中／平均（円） | 家事と買い物 まん中／平均（分） | 21時より後 まん中／平均（分） |", "|---|--:|--:|--:|--:|--:|--:|"]
        for e in [*EV, None]:
            Y = [s for s in T if e in (None, s["event"])]
            if Y:
                c = lambda k, pp=None: (lambda v: f"{f_(median(v), pp)}／{f_(sum(v) / len(v), pp)}")([float(s[k]) for s in Y])          # noqa: E731
                L.append(f"| {EV.get(e, '全部')} | {len(Y)} | {wlt([float(s['real_' + p]) for s in Y])} | {c('real_' + p, p)} | {c('real_save_money')} | {c('real_time')} | {c('real_easy_evening')} |")
        wk = [float(s[f"week_{p}"]) for s in N]
        L += ["", f"差の分布（土曜まで）: 下から1割 {f_(q_(wk, .1), p)}、4分の1 {f_(q_(wk, .25), p)}、まん中 {f_(median(wk), p)}、4分の3 {f_(q_(wk, .75), p)}、上から1割 {f_(q_(wk, .9), p)}。", "",
              "例（土曜までの差が大きい順に、Home OS の勝ち4つ・負け4つ。同じ差なら、その日の差、暦・種・日付の順）。", "", "| | 日付 | 場面 | Home OS | 約束 | 目標 その日 | 目標 土曜まで | お金 土曜まで（円） |", "|---|---|---|---|---|--:|--:|--:|"]
        for name, sg in (("勝ち", 1), ("負け", -1)):
            for s in sorted([s for s in N if sg * float(s[f"week_{p}"]) < -0.005], key=lambda s: (sg * float(s[f"week_{p}"]), sg * float(s[f"day_{p}"]), s["calendar"], int(s["seed"]), int(s["d"])))[:4]:
                L.append(f"| {name} | {s['date']} {s['time']}（{s['calendar']}の暦・種{s['seed']}） | {EV[s['event']]} | `{s['key']}` | `{s['promise_here']}` | {f_(float(s['day_' + p]), p)} | {f_(float(s['week_' + p]), p)} | {f_(float(s['week_save_money']))} |")
        B = [s for s in N if float(s[f"week_{p}"]) > 0.005]
        L += ["", "### 3. Home OS が負けた場面（土曜まで）の分け方", "", f"負けは{len(B)}場面。上から順に、最初に当てはまる1つに入れた。", "", "| 分け方 | 数 | 割合 | 負けの大きさの合計 | 場面の内訳 |", "|---|--:|--:|--:|---|"]
        for s in B:
            s["cls"] = s["why_not"] or ("later" if float(s[f"day_{p}"]) <= 0.005 else "off")
        for c, name in CLASS.items():
            Y = [s for s in B if s["cls"] == c]
            L.append(f"| {name} | {len(Y)} | {len(Y) / max(1, len(B)):.0%} | {f_(sum(float(s[f'week_{p}']) for s in Y), p)} | {'、'.join(f'{EV[e]} {n}' for e, n in Counter(s['event'] for s in Y).most_common()) or '—'} |")
        turn = sum(float(s[f"day_{p}"]) > 0.005 and float(s[f"week_{p}"]) <= 0.005 for s in N)
        L += ["", f"その日は負けて、土曜までには同じか勝ちになった場面: {turn}。", "", "見込みと実際のちがい（その日）が、どのくらいの場面にあったか。**一緒に起きた割合で、負けの原因とは言えない。**", "",
              "| 違った場面のうち | 数 | 雨の予報が外れた | ママの帰りが見込みのまん中より30分以上ずれた | パパの帰りが30分以上ずれた | 土曜までに、まだ知らない発熱があった |", "|---|--:|--:|--:|--:|--:|"]
        for name, Y in (("負け", B), ("勝ち", [s for s in N if float(s[f"week_{p}"]) < -0.005]), ("同じ", [s for s in N if abs(float(s[f"week_{p}"])) <= 0.005])):
            if Y:
                off = lambda k: [abs(float(s[k] or 0)) >= 30 for s in Y]          # noqa: E731
                L.append(f"| {name} | {len(Y)} | {pc([s['rain_fc'] != s['rain_real'] for s in Y])} | {pc(off('wife_off'))} | {pc(off('husband_off'))} | {pc([s['fever_after'] == '1' for s in Y])} |")
        L.append("")
    L += food(D, years) + habits(C)
    (out / "scene_diff.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L))


DIN = {"handmade": "手作り", "stock": "手作り（あるもので）", "simple": "簡単な料理", "quick": "惣菜", "out": "外食", "none": "なし", "": "—"}
CH = {"full": "手作り", "bento": "手作り＋弁当", "simple": "簡単な料理", "quick": "惣菜", "": "夕食は変えていない"}


def food(D, years) -> list:
    weeks = 49 * years
    plus, minus = [r for r in D if int(r["homeos_miss"]) > int(r["promise_miss"])], [r for r in D if int(r["homeos_miss"]) < int(r["promise_miss"])]
    L = ["## 4. 「食を楽しむ」の週+0.25日は、どこから来ているか", "",
         f"2つの家の実際の平日を1日ずつ比べた。Home OS だけ「19:30までの手作り」ができなかった日が{len(plus)}日、約束の家だけできなかった日が{len(minus)}日。差 {len(plus) - len(minus)}日 ÷ {weeks}週 ＝ 週{(len(plus) - len(minus)) / weeks:+.3f}日。",
         "「決めた場面」は、その日の夕食を最後に変えた場面。", ""]
    for name, X, sg in (("Home OS だけできなかった日", plus, 1), ("約束の家だけできなかった日", minus, -1)):
        G = Counter((r["homeos_event"], r["homeos_choice"], r["homeos_dinner"], r["promise_event"], r["promise_choice"], r["promise_dinner"]) for r in X)
        L += [f"### {name}", "", "| Home OS の決めた場面 | Home OS の選択 | Home OS の夕食 | 約束の家の決めた場面 | 約束の家の選択 | 約束の家の夕食 | 日数 | 週あたり |", "|---|---|---|---|---|---|--:|--:|"]
        L += [f"| {EV.get(k[0], '—')} | {CH[k[1]]} | {DIN.get(k[2], k[2])} | {EV.get(k[3], '—')} | {CH[k[4]]} | {DIN.get(k[5], k[5])} | {n} | {sg * n / weeks:+.3f}日 |" for k, n in G.most_common()] + [""]
    Y = [r for r in plus if r["homeos_choice"] in ("simple", "quick")]
    L += ["### Home OS が簡単な料理か惣菜を選んだ日に、約束の行動を選ばなかった理由", "", f"上の{len(plus)}日のうち、Home OS が簡単な料理か惣菜を選んだ{len(Y)}日。その場面で、約束の行動の見込みとの比べ。", "", "| 理由 | 日数 |", "|---|--:|"]
    L += [f"| {CLASS.get(k, '見込みでは、約束の行動も目標は同じか悪かった')} | {n} |" for k, n in Counter(r["homeos_why_not"] for r in Y).most_common()]
    return L + [""]


def habits(C) -> list:
    L = ["## 5. 習慣を変えた家（会議だけ）で増える手間の、曜日と時間帯", "", "会議だけの家 − 今までどおりの家。1週間あたりの分。週の表は月〜土なので、日曜は合計に入れず別に書く。",
         "17時からの家事の時刻は、家のモデルの割り振り（[推測]。evening.py）。「17時より前」は、1日の家事から17時からの分を引いた残り。", ""]
    for p, name in (("save_money", "買い物 週7回（お金をためる）"), ("enjoy_food", "手作り 週6回（食を楽しむ）")):
        X = [r for r in C if r["policy"] == p]
        sm = lambda **k: sum(float(r["diff"]) for r in X if all(r[a] in b for a, b in k.items()))          # noqa: E731
        bands = [*BAND, *(["時刻の記録なし"] if any(r["band"] == "時刻の記録なし" and abs(float(r["diff"])) >= 0.05 for r in X) else [])]
        L += [f"### {name}", "", "| 曜日 | " + " | ".join(bands) + " | 合計 |", "|---|" + "--:|" * (len(bands) + 1)]
        for w in "月火水木金土":
            L.append(f"| {w} | " + " | ".join(f_(sm(weekday=w, band=(b,)), d=1) for b in bands) + f" | {f_(sm(weekday=w), d=1)} |")
        L.append("| **月〜土** | " + " | ".join(f_(sm(weekday="月火水木金土", band=(b,)), d=1) for b in bands) + f" | **{f_(sm(weekday='月火水木金土'), d=1)}** |")
        L += ["| 日（別） | " + " | ".join(f_(sm(weekday="日", band=(b,)), d=1) for b in bands) + f" | {f_(sm(weekday='日'), d=1)} |", "", "種類ごと（月〜土）:", "", "| 種類 | " + " | ".join(bands) + " | 合計 |", "|---|" + "--:|" * (len(bands) + 1)]
        for k in dict.fromkeys(r["kind"] for r in X):
            if any(abs(sm(weekday="月火水木金土", kind=(k,), band=(b,))) >= 0.05 for b in bands):
                L.append(f"| {k} | " + " | ".join(f_(sm(weekday="月火水木金土", kind=(k,), band=(b,)), d=1) for b in bands) + f" | {f_(sm(weekday='月火水木金土', kind=(k,)), d=1)} |")
        L.append("")
    return L


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["record", "table"])
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3, 4, 5])
    ap.add_argument("--dev", default="")
    a = ap.parse_args()
    assert not set(a.seeds) & {901, 902, 903, 904, 905}
    (record if a.what == "record" else table)(a)


if __name__ == "__main__":
    main()

"""「提案 → 結果」の台帳: 場面ごとに、取れる行動の組み合わせを全部、仮想の家で実際に先へ進めて記録する（計画の8章「提案と結果の台帳」）。

どれが良いかは決めない。1行＝1つの場面 × 1つの組み合わせ（「今のまま」も1行）。家は、提案なしの「今までどおり」の家。
枝に分けたあとは、どの枝にも提案を入れず、同じ本当の天気・帰宅・発熱で暮らす。開発用の種（11〜15）だけで動く。

  python -m homeos.outcomes run --cals 2026 --seeds 11                 → out/outcomes/（scenes.csv＝場面、rows-暦-種.csv.gz＝台帳、info.json）
  python -m homeos.outcomes run --cals 2026 --seeds 11 --sample 40 --out DIR    40場面に1つだけ（時間の見積もり）
  家族を変える: --family single / elderly
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import subprocess
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .compare_easy import CALS, DAYS, OUT, WARM
from .four_homes import by_promise, event_of
from .house import House, late_night
from .propose import KID, KINDS, NAME, PLAN, Table, _blind_lots, _fever, action_of, choices, choices_next, choose, fly, parse, try_all
from .real_weather import load_real, obs, real_world
from .scenes import Scene, Watcher
from .world import DAY_AHEAD, latest_forecast, hm, said

DEV = (11, 12, 13, 14, 15)
SPAN = {"day": "その日", "next": "翌日まで", "week": "週の終わりまで"}
GOAL = {"kid_short": "子どもとの時間の不足（平日、分）", "no_handmade": "19:30までの手作りでない平日（日）", "yen": "電気代＋食費−残った食材（円）", "after21": "平日の21時より後の家事（分）"}
MORE = {"elec": "電気代（円）", "food": "食費（円）", "time": "家事と買い物（分）", "loss_g": "食品ロス（g）", "wet": "濡れた洗濯物（回）", "broken": "守る条件を破った数"}
COLS, V = (*GOAL, *MORE), ("v_dinner", "v_late", "v_stop", "v_food", "v_easy")
OF = dict(zip(NAME, GOAL))                                # 方針 → その目標の列
QUIET = {"quiet_morning": "普通の平日の朝（5時）", "quiet_evening": "普通の平日の前の夜（21時）"}
SEASON = {12: "冬", 1: "冬", 2: "冬", 3: "春", 4: "春", 5: "春", 6: "夏", 7: "夏", 8: "夏", 9: "秋", 10: "秋", 11: "秋"}
WD = "月火水木金土日"


# ---------------------------------------------------------------- 結果
def measure(x, tb) -> dict:
    """いままでの結果。数え方は propose.Table.play と同じ（同じになることを check で確かめる）。x は日付が変わった0時に止まっていること。"""
    R, keep = x.day_rows, tb.keep
    week = [r for r in R if r["eve"]["weekday"] != 6 and r["day"] >= tb.first]
    work = [r for r in week if r["eve"]["workday"]]
    t, e = x.period_total(), [r["eve"] for r in work]
    late = tb.used["late"] + sum(late_night(x.world.day(r["day"]), r["eve"]) for r in work)
    easy = tb.used["easy"] + sum(r["dinner"] in ("simple", "quick") for r in work)
    food = tb.used["food"] + sum(r["food_yen"] for r in week)
    v = {"v_dinner": sum((a["dinner_at"] or 0) > keep["dinner_by"] for a in e), "v_late": max(0, late - keep["late_days"]), "v_stop": sum(a["end"] > keep["stop_at"] for a in e),
         "v_food": int(food > keep["food_week"]), "v_easy": 0 if keep.get("easy_dinners") is None else max(0, easy - keep["easy_dinners"])}
    return {"kid_short": sum(max(0, KID - a["kid_min"]) for a in e),
            "no_handmade": sum(not (r["dinner"] in ("handmade", "stock") and r["eve"]["dinner_at"] is not None and r["eve"]["dinner_at"] <= 1170) for r in work),
            "yen": t["elec_yen"] + t["food_yen"] - sum(l.g * l.ppg for l in x.inv), "after21": sum(a["after21"] for a in e),
            "elec": t["elec_yen"], "food": t["food_yen"], "time": t["chore_min"] + t["shopping_min"], "loss_g": t["loss_direct_g"] + t["loss_leftover_g"],
            "wet": sum(r["wet"] for r in R), "broken": sum(v.values()), **v}


def branch(h, key, tb, target):
    """いまの家の写しに行動を1つ入れ、本当の天気・帰宅で暮らす。"""
    x = h.clone(h.world, dt=5, noise=True)
    x.rng.setstate(h.rng.getstate())
    action_of(key).apply(x)
    ends, out = {"day": target + 1, "next": target + 2, "week": tb.sun}, {}
    for end in sorted(set(ends.values())):
        x.run_until(end, 0)
        m = measure(x, tb)
        out.update({k: m for k, v in ends.items() if v == end})
    return out, x


EXP = {"kid_short": "family_time", "no_handmade": "enjoy_food", "yen": "yen", "after21": "easy_evening", "elec": "elec_yen", "food": "food_yen", "time": "time", "loss_g": "loss_g", "wet": "wet", "broken": "broken"}


def expected(r) -> dict:
    """エンジンの見込み（選ぶときと同じ10通りの未来の平均。週の終わりまで）。"""
    return {k: sum(a[c] for a in r["raw"]) / len(r["raw"]) for k, c in EXP.items()}


# ---------------------------------------------------------------- 場面の様子
def _typical(bins):
    """いつもの帰宅（分布のまん中）。"""
    half, acc = sum(b[2] for b in bins) / 2, 0.0
    for lo, hi, p in bins:
        if acc + p >= half:
            return round(lo + (hi - lo) * (half - acc) / p)
        acc += p


def state(h, sc, ev, target, sun) -> dict:
    """場面の様子。see_＝その時点で家に見えていること、real_＝あとから分かる本当のこと（その日か、決める先の日）。"""
    wd, p, t, cfg, nxt = h.wd, h.plan, h.world.day(target), h.cfg, target > h.d
    fc = t.fc[DAY_AHEAD] if nxt else latest_forecast(wd, h.m)
    food = defaultdict(float)
    for l in h.inv:
        if not l.frozen:
            food[l.cat] += l.g
    fresh = [l.label - h.d for l in h.inv if not l.frozen and l.cat != "leftover"]
    f, y = _fever(h), h.day_rows[-1] if h.day_rows else None
    shop = (t.weekday in cfg.weekly.shop_days or t.d in h.shop_add) and t.d not in h.shop_skip if nxt else p.shop is not None and not h.done & {"shop", "netsuper"}
    ob = obs().get(t.date)
    mm = [v or 0.0 for v in ob["rain_mm"]] if ob else None
    S = {"event": ev, "date": wd.date.isoformat(), "time": hm(sc.minute), "weekday": WD[wd.weekday], "target_date": t.date.isoformat(), "target_weekday": WD[t.weekday], "target_workday": int(t.workday),
         "month": t.month, "season": SEASON[t.month], "days_to_week_end": sun - target,
         "see_fc_rain": int(said(fc)["rain"]), "see_fc_p": round(said(fc)["p"], 2), "see_fc_p_before": round(sc.context["from"]["p"], 2) if "from" in sc.context else "", "see_rain_now": int(wd.rain[min(23, h.m // 60)]),
         "see_papa_late": int(wd.late_notice is not None and wd.late_notice <= h.m), "see_papa_eats_out": int(wd.late_notice is not None and wd.late_notice <= h.m and bool(wd.husband_eats_out)),
         "see_mama_late": int(wd.wife_late_notice is not None and wd.wife_late_notice <= h.m), "see_fever": ("" if not f else "1日目" if f["first"] else "2日目"), "see_carer": f["carer"] if f else "",
         "see_dinner_plan": cfg.weekly.dinner[t.weekday] if nxt else p.dinner, "see_dinner_done": int("dinner" in h.done), "see_shop_plan": int(shop),
         **{f"see_fridge_{c}_g": round(food[c]) for c in ("veg", "meat", "other", "leftover")}, "see_frozen_g": round(sum(l.g for l in h.inv if l.frozen)), "see_fridge_yen": round(sum(l.g * l.ppg for l in h.inv)),
         "see_fridge_dinners": round(min(food[c] / g for c, g in cfg.food.recipe.dinner.items()), 2), "see_first_label_days": min(fresh) if fresh else "", "see_spoiling": int(any(l.seen for l in h.inv)),
         "see_laundry": h.ls, "see_wash_plan": p.method or "", "see_dried_min": round(h.l_prog), "see_soc_kwh": round(h.soc, 1), **{f"see_home_{w}": int(w in cfg.people and h.home(w, h.m)) for w in ("wife", "husband", "kids")},
         "see_week_easy": h.week_used["easy"], "see_week_late": h.week_used["late"], "see_week_food": round(h.week_used["food"]),
         **({"see_yday_dinner": y["dinner"], "see_yday_shopped": int(y["grocery_yen"] > 0), "see_yday_wet": y["wet"], "see_yday_dry": "dryer" if y["dryer_used"] else "indoor" if y["indoor"] else "outdoor" if y["outdoor_dry"] else "",
             "see_yday_after21": round(y["eve"]["after21"]), "see_yday_end": hm(y["eve"]["end"])} if y else {}), "see_carry_min": round(h.carry),
         "real_rain_hours_8_18": sum(t.rain[8:18]), "real_rain_first_hour": next((i for i in range(24) if t.rain[i]), ""), "real_rain_mm_day": round(sum(mm), 1) if mm else "", "real_rain_mm_8_18": round(sum(mm[8:18]), 1) if mm else ""}
    for ja, who in (("mama", "wife"), ("papa", "husband")):
        back, bins = getattr(t, who + "_return"), (cfg.people.get(who) or {}).get("return_bins")
        S[f"real_{ja}_return"] = hm(back)
        S[f"real_{ja}_delay"] = back - _typical(bins) if back is not None and bins else ""
    later = [h.world.day(i) for i in range(target + 1, sun)]
    S.update(real_papa_eats_out=int(bool(t.husband_eats_out)), real_fever=int(bool(t.fever)), real_fever_later=sum(bool(a.fever) for a in later), real_late_later=sum(a.late_notice is not None or a.wife_late_notice is not None for a in later),
             real_rain_days_later=sum(any(a.rain[8:18]) for a in later), real_sale=int(bool(t.sale)), real_spoil=int(bool(t.spoil)))
    return S


# ---------------------------------------------------------------- 1年
def quiet(h, o, found):
    """何も起きていない普通の平日の、朝5時と前の夜21時。その時点で見えていることだけで決める（あとで何かが起きる日も入る）。"""
    if o and o["type"] == "forecast" and o["issued_at"] == 300 and h.wd.weekday < 5 and not found and not _fever(h):
        return Scene("quiet_morning", h.d, 300, {})
    return None


def live(job) -> dict:
    """1年を歩き、場面のうち番号が shard のものだけ枝に分ける（歩くのは速いので、プロセスごとに歩き直す）。"""
    from .variants import make, thinks
    var = job.get("variant") or "base"
    if job.get("variant"):                                   # 条件ちがい（variants.py）
        cfg, world = make(job["variant"], job["cal"], job["seed"])
    else:
        cfg = load_real(job["family"])
        world = real_world(cfg, job["cal"], job["seed"])
    h = House(cfg, world)
    h.track, w = True, Watcher(cfg, daily=False, changed=True)
    prom, (shard, n), sample = job["promises"], job["shard"], job["sample"]
    S, L, keeps, T, i, changed, nacts = [], [], [], Counter(), -1, set(), Counter()
    t0 = time.perf_counter()
    while h.d < DAYS:
        h.step()
        o_, h.obs = h.obs, []
        if h.d < WARM:
            w.detect(h, o_)
            continue
        found = [s for s in w.detect(h, o_) if s.kind in KINDS]
        changed |= {s.context["day"] for s in found if s.kind == "forecast_change"}
        q = next((q for q in (quiet(h, o, any(s.kind == "forecast_change" for s in found) or h.d in changed) for o in o_) if q), None)
        if h.m == 1265 and h.world.day(h.d + 1).weekday < 5 and h.d + 1 not in changed and not _fever(h):
            q = Scene("quiet_evening", h.d, 1260, {"next": True})
        if q and h.d % job.get("quiet", 1):                  # 普通の平日だけ間引く
            q = None
        for sc in found + ([q] if q else []):
            nxt = bool(sc.context.get("next"))
            ev = sc.kind if q is sc else event_of(sc)
            if job.get("events") and ev not in job["events"]:
                continue
            i += 1
            ch, target = (choices_next if nxt else choices)(h), h.d + nxt
            k = 1
            for v in ch.values():
                k *= len(v) + 1
            nacts[ev, "場面"] += 1
            nacts[ev, "行"] += k
            if i % (n * sample) != shard * sample or k < 2:
                continue
            a = time.perf_counter()
            with thinks(h, var):
                tb = Table(h, PLAN["futures"], 0, PLAN["keep"], nxt)
                try_all(tb, ch)
            b = time.perf_counter()
            real, x = {}, None
            for key in tb.rows:
                real[key], x = branch(h, key, tb, target)
                if key == "keep":
                    keeps.append((h.d, x.day_rows))
            c = time.perf_counter()
            T["見込み"] += b - a
            T["実際"] += c - b
            T["行"] += len(real)
            T["枝の日数"] += len(real) * (x.d - h.d)
            if len(S) < 3:                               # 数え方が propose と同じか、見込みの未来で1つ確かめる
                key = list(tb.rows)[-1]
                with thinks(h, var):
                    x = h.clone(tb.fws[0], dt=5)
                    _blind_lots(x, h.d)
                    action_of(key).apply(x)
                    x._presence()
                    fly(x, (tb.sun, 0), 15)
                m, r = measure(x, tb), tb.rows[key]["raw"][0]
                assert all(abs(m[c_] - r[EXP[c_]]) < 1e-6 for c_ in COLS), (key, m)
            sid = f"{job['family']}-{job['cal']}-{job['seed']}-{i:04d}"
            rows, ok = list(tb.rows.values()), PLAN["stay_unless"]["others_ok"]
            pick = {p: choose(rows, tb.rows["keep"], p, PLAN["extra_week_yen"] - tb.used["extra"], ok)["key"] for p in NAME}
            made = {p: (by_promise(h, sc, prom[p])[0] or "keep") if prom and q is not sc else "" for p in NAME}
            best = {}
            for p, g in OF.items():
                m = min(r["week"][g] for r in real.values())
                tie = [key for key, r in real.items() if r["week"][g] <= m + 1e-6]
                best[p] = (set(tie), min(tie, key=lambda key: (len(parse(key)), real[key]["week"]["yen"], key)))
            S.append({"scene": sid, "family": job["family"], "calendar": job["cal"], "seed": job["seed"], **state(h, sc, ev, target, tb.sun), "n_actions": len(real),
                      **{f"pick_{p}": v for p, v in pick.items()}, **{f"promise_{p}": v for p, v in made.items()}, **{f"best_{p}": v[1] for p, v in best.items()}})
            e0, r0 = expected(tb.rows["keep"]), real["keep"]
            for key, r in real.items():
                e, parts = expected(tb.rows[key]), parse(key)
                L.append({"scene": sid, "event": ev, "action": key, **{k_: parts.get(k_, "") for k_ in ("laundry", "shop", "dinner", "chores", *(["food"] if "food" in ch else []))},
                          **{f"{s}_{c_}": r[s][c_] for s in SPAN for c_ in COLS}, **{f"week_{v}": r["week"][v] for v in V}, **{f"d_{s}_{c_}": r[s][c_] - r0[s][c_] for s in SPAN for c_ in COLS},
                          **{f"exp_{c_}": e[c_] for c_ in COLS}, **{f"d_exp_{c_}": e[c_] - e0[c_] for c_ in COLS},
                          **{f"pick_{p}": int(v == key) for p, v in pick.items()}, **{f"promise_{p}": int(v == key) if v else "" for p, v in made.items()},
                          **{f"best_{p}": 0 if key not in v[0] else 2 if key == v[1] else 1 for p, v in best.items()}})
    h.run_until(DAYS + 2, 0)
    # 写しの確かめ: 「今のまま」の枝は、提案なしの家のその後と、最後の日まで同じはず
    same = Counter("同じ" if all(abs(h.day_rows[r["day"]][k] - r[k]) < 1e-6 for r in R for k in ("food_yen", "elec_yen", "chore_min", "shopping_min", "wet")) and all(h.day_rows[r["day"]]["eve"]["blocks"] == r["eve"]["blocks"] for r in R) else "違う"
                   for d, R in keeps if max(r["day"] for r in R) < len(h.day_rows))
    return {"scenes": S, "rows": L, "time": dict(T), "all_s": time.perf_counter() - t0, "counts": {"|".join(k): v for k, v in nacts.items()}, "same": dict(same)}


def _r(v):
    return (0 if abs(v) < 5e-3 else round(v, 2) if abs(v) < 100 else round(v, 1)) if isinstance(v, float) else v


def write(path, rows):
    cols = list(dict.fromkeys(k for r in rows for k in r))
    with (gzip.open(path, "wt", encoding="utf-8-sig", newline="") if path.suffix == ".gz" else open(path, "w", encoding="utf-8-sig", newline="")) as f:
        w = csv.DictWriter(f, cols, restval="")
        w.writeheader()
        w.writerows({k: _r(v) for k, v in r.items()} for r in rows)


def run(a):
    out = Path(a.out) if a.out else OUT / "outcomes"
    out.mkdir(parents=True, exist_ok=True)
    f = OUT / "promises.json"
    prom = json.loads(f.read_text(encoding="utf-8"))["promises"] if a.family == "family" and a.variant in ("", "base") else None      # 約束は「よくある家族」の分しかない
    jobs = [{"family": a.family, "cal": c, "seed": s, "promises": prom, "shard": (k, a.jobs), "sample": a.sample, "variant": a.variant, "quiet": a.quiet, "events": a.events} for c, s in a.years for k in range(a.jobs)]
    t0, S, L, T, same, counts, n = time.perf_counter(), [], [], Counter(), Counter(), {}, 0
    with ProcessPoolExecutor(a.jobs) as ex:
        for j, r in zip(jobs, ex.map(live, jobs)):
            S, L = S + r["scenes"], L + r["rows"]
            T.update(r["time"])
            same.update(r["same"])
            if j["shard"][0] == a.jobs - 1:                # 1年分がそろった
                L.sort(key=lambda r: r["scene"])
                write(out / f"rows-{j['cal']}-{j['seed']}.csv.gz", L)
                counts[f"{j['cal']}-{j['seed']}"], n, L = r["counts"], n + len(L), []
                print(j["cal"], j["seed"], len(S), "場面", n, "行", round(time.perf_counter() - t0), "秒", dict(same), flush=True)
    S.sort(key=lambda s: s["scene"])
    write(out / "scenes.csv", S)
    git = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=Path(__file__).parent).stdout.strip()
    info = {"commit": git, "family": a.family, "calendars": sorted({c for c, _ in a.years}), "seeds": sorted({s for _, s in a.years}), "years": [f"{c}-{s}" for c, s in a.years], "variant": a.variant, "quiet": a.quiet, "events": a.events, "sample": a.sample, "jobs": a.jobs, "wall_s": round(time.perf_counter() - t0), "scenes": len(S), "rows": n,
            "cpu_s": {k: round(v, 1) for k, v in T.items()}, "branch_check": dict(same), "counts": counts}
    (out / "info.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(info, ensure_ascii=False))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["run"])
    ap.add_argument("--cals", nargs="+", default=list(CALS))
    ap.add_argument("--seeds", type=int, nargs="+", default=[11])
    ap.add_argument("--family", default="family")
    ap.add_argument("--sample", type=int, default=1)
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--out", default="")
    ap.add_argument("--variant", default="", help="variants.py の名前")
    ap.add_argument("--quiet", type=int, default=1, help="普通の平日は、日の番号がこの数で割り切れる日だけ")
    ap.add_argument("--events", nargs="+", default=[], help="この種類の場面だけ")
    ap.add_argument("--years", nargs="+", default=[], help="暦-種 を1つずつ（例 2025-11 2026-12）")
    a = ap.parse_args()
    a.years = [(c, int(s)) for c, s in (y.split("-") for y in a.years)] or [(c, s) for c in a.cals for s in a.seeds]
    assert {s for _, s in a.years} <= set(DEV), "開発用の種だけ"
    run(a)


if __name__ == "__main__":
    main()

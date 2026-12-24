"""1年分を回す道具。

「今までどおり（提案なし）」と「Home OS の提案を選ぶ」を、同じ天気・同じ出来事の暦（World）で
1年ずつ走らせ、日ごとの成績表（CSV）・場面の記録・答え合わせの表を出す。

  python -m homeos.year --seed 1 --days 365 --out out/seed1
"""
from __future__ import annotations

import argparse
import csv
import json
import time
from pathlib import Path

from .config import load_household
from .decision import chosen_action
from .engine import ideal_per_day, recommend
from .house import House, score_of
from .scenes import Watcher
from .world import World, hm


def run(cfg, world, mode: str, ndays: int, engine_seed: int = 0, record: bool = False,
        on_scene=None, futures: int | None = None, daily: bool = True, on_rec=None,
        new_scenes: bool = False, accept=None, on_morning=None):
    """mode: baseline（今までどおり。提案なし）/ careful（しっかり者。在庫を全部数え、ちょうどのパック数で買う。提案なし）
    / homeos（今までどおりの家族が Home OS の提案を選ぶ）/ careful_homeos（しっかり者が Home OS の提案を選ぶ）。
    accept(h, sc, rec) -> bool を渡すと、家族が勧めを受けるか断るかを外から決められる（decision.py。既定はいつも受ける）。
    on_morning(h) は毎朝、5時の予報と「今日の段取り」のあとに呼ぶ（月末の着地見込み用。家は変えないこと）。"""
    h = House(cfg, world, mode, record=record)
    # 12/15 に足した場面: 濡れた洗濯物の「洗い直す／乾燥機だけ」（ファミリー）と、夕食の簡単なレシピ（独身）。
    # Fabric 側の見張り役（triggers・KQL）はまだこの2つを知らないので、既定は False（今までと同じ動き）
    h.wet_choice = h.cook_choice = new_scenes and mode.endswith("homeos")
    watcher = Watcher(cfg, daily=daily and cfg.energy.battery_kwh > 0)    # 蓄電池のない家は「今日の段取り」なし
    log = []
    while h.d < ndays:
        h.step()
        if not h.obs:
            continue
        obs, h.obs = h.obs, []
        for sc in watcher.detect(h, obs):
            rec = None
            if mode.endswith("homeos"):
                rec = recommend(h, sc, n=futures, seed=engine_seed)
                yes = True if accept is None else bool(accept(h, sc, rec))
                act = chosen_action(sc, rec, yes)
                if not yes:
                    watcher.reopen(sc)      # 断ったら今の段取りのまま。次の変化（新しい予報など）でまた計算する
            else:
                act = sc.actions[0]
            if on_rec:
                on_rec(h, sc, rec)          # 行動を入れる前の家（答え合わせ用）
            act.apply(h)
            h._presence()
            entry = {"day": sc.day, "date": h.wd.date.isoformat(), "time": hm(sc.minute), "scene": sc.kind,
                     "no": sc.no, "action": act.key, "label": act.label,
                     "options": "|".join(a.key for a in sc.actions)}
            if rec:
                entry.update({"gain_yen": rec["gain_yen"], "win_rate": rec["win_rate"],
                              "compute_s": rec["compute_s"], "message": rec["message"]})
                if accept is not None:
                    entry.update({"recommended": rec["chosen"], "accepted": yes})
            log.append(entry)
            if on_scene:
                on_scene(h, sc, rec)
        if on_morning and h.m == 305:
            on_morning(h)
    return h, log


DAY_COLS = ["day", "date", "mode", "weekday", "weather", "solar_kwh", "load_kwh", "buy_kwh", "sell_kwh",
            "buy_evening_kwh", "grid_charge_kwh", "elec_yen", "food_yen", "grocery_yen", "quick_yen", "out_yen",
            "extra_yen", "chore_min", "shopping_min", "loss_direct_g", "loss_leftover_g", "loss_plate_g", "loss_g_person",
            "pref_yen", "dinner", "quick_dinners", "wet", "dryer_used", "indoor", "outdoor_dry", "soc_end", "stock_g",
            "ideal_elec_yen", "ideal_food_yen", "ideal_chore_min", "ideal_loss_g",
            "gap_elec_yen", "gap_food_yen", "gap_chore_min", "gap_loss_g", "score", "scenes", "actions", "daily_plan"]


def day_table(cfg, world, rows, log, mode):
    ideal = ideal_per_day(cfg)
    by_day = {}
    for e in log:
        by_day.setdefault(e["day"], []).append(e)
    out = []
    wk = "月火水木金土日"
    for r in rows:
        wd = world.day(r["day"])
        loss = r["loss_direct_g"] + r["loss_leftover_g"] + r["loss_plate_g"]
        es = by_day.get(r["day"], [])
        o = {k: (round(v, 2) if isinstance(v, float) else v) for k, v in r.items() if k in DAY_COLS}
        o.update({
            "mode": mode, "weekday": wk[wd.weekday], "weather": wd.kind + ("+予報にない雨" if wd.surprise else ""),
            "loss_g_person": round(loss / cfg.ideal.persons, 1),
            "ideal_elec_yen": round(ideal["elec_yen"]), "ideal_food_yen": round(ideal["food_yen"]),
            "ideal_chore_min": ideal["chore_min"], "ideal_loss_g": ideal["loss_g"],
            "gap_elec_yen": round(r["elec_yen"] - ideal["elec_yen"]), "gap_food_yen": round(r["food_yen"] - ideal["food_yen"]),
            "gap_chore_min": round(r["chore_min"] - ideal["chore_min"]), "gap_loss_g": round(loss - ideal["loss_g"]),
            "score": round(score_of(cfg, {**r, "loss_direct_g": r["loss_direct_g"], "loss_leftover_g": r["loss_leftover_g"]})),
            "scenes": " ".join(f"{e['no']}:{e['scene']}" for e in es if e["no"]),
            "actions": " ".join(e["action"] for e in es if e["no"]),
            "daily_plan": " ".join(e["action"] for e in es if not e["no"]),
        })
        out.append(o)
    return out


def write_csv(path, rows, cols=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = cols or list(rows[0].keys()) if rows else []
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def summarize(cfg, rows) -> dict:
    n = len(rows)
    S = lambda k: sum(r[k] for r in rows)
    loss = S("loss_direct_g") + S("loss_leftover_g") + S("loss_plate_g")
    return {
        "days": n,
        "elec_yen_month": round(S("elec_yen") / n * 365 / 12),
        "food_yen_month": round(S("food_yen") / n * 365 / 12),
        "chore_min_day": round(S("chore_min") / n, 1),
        "shopping_min_day": round(S("shopping_min") / n, 1),
        "loss_g_person_day": round(loss / n / cfg.ideal.persons, 1),
        "loss_direct_leftover_g_day": round((S("loss_direct_g") + S("loss_leftover_g")) / n, 1),
        "solar_kwh_year": round(S("solar_kwh") / n * 365),
        "load_kwh_year": round(S("load_kwh") / n * 365),
        "wet_days": S("wet"), "dryer_days": S("dryer_used"), "quick_dinners": S("quick_dinners"),
        "score_day": round(S("score") / n),
    }


def monthly(rows):
    out = {}
    for r in rows:
        mo = r["date"][:7]
        o = out.setdefault(mo, {"month": mo, "days": 0, "elec_yen": 0, "food_yen": 0, "chore_min": 0, "loss_g_person": 0,
                                "gap_elec_yen": 0, "gap_food_yen": 0, "score": 0})
        o["days"] += 1
        for k in ("elec_yen", "food_yen", "chore_min", "loss_g_person", "gap_elec_yen", "gap_food_yen", "score"):
            o[k] += r[k]
    res = []
    for o in out.values():
        n = o["days"]
        res.append({"month": o["month"], "days": n, "elec_yen": round(o["elec_yen"]), "food_yen": round(o["food_yen"]),
                    "chore_min_day": round(o["chore_min"] / n, 1), "loss_g_person_day": round(o["loss_g_person"] / n, 1),
                    "gap_elec_yen": round(o["gap_elec_yen"]), "gap_food_yen": round(o["gap_food_yen"]),
                    "score_day": round(o["score"] / n)})
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description="1年分を、提案なしと Home OS で同じ暦で回す")
    ap.add_argument("--seed", type=int, default=1, help="暦（天気・出来事）の種")
    ap.add_argument("--days", type=int, default=365)
    ap.add_argument("--futures", type=int, default=None, help="未来の通り数（既定は family.json の engine.futures）")
    ap.add_argument("--out", default=None)
    ap.add_argument("--only", choices=["baseline", "homeos"], default=None)
    ap.add_argument("--careful", action="store_true", help="しっかり者の家族（提案なし／Home OS あり）も回す")
    ap.add_argument("--no-daily", action="store_true", help="毎朝の「今日の段取り（蓄電池）」を出さない")
    ap.add_argument("--household", choices=["family", "single", "elderly"], default="family",
                    help="family（共働き＋子2人）／single（独身）／elderly（老夫婦）")
    ap.add_argument("--new-scenes", action="store_true", help="12/15 に足した場面（濡れたあとの2択・独身のレシピ）も出す")
    a = ap.parse_args(argv)
    cfg = load_household(a.household)
    world = World.generate(cfg, seed=a.seed, ndays=a.days)
    sub = f"seed{a.seed}" if a.household == "family" else f"{a.household}/seed{a.seed}"
    out = Path(a.out or Path(__file__).resolve().parents[1] / "out" / sub)
    out.mkdir(parents=True, exist_ok=True)
    result = {}
    # まず提案なし（理想の電気代＝提案なしの1割減 を決めるため）
    modes = [a.only] if a.only else ["baseline", "homeos"]
    base_rows = None
    if "baseline" in modes or cfg.ideal.elec_month_yen_baseline is None:
        t0 = time.perf_counter()
        h, log = run(cfg, world, "baseline", a.days, daily=False)
        base_rows = h.day_rows
        cfg["ideal"]["elec_month_yen_baseline"] = sum(r["elec_yen"] for r in base_rows) / len(base_rows) * 365 / 12
        rows = day_table(cfg, world, base_rows, log, "baseline")
        write_csv(out / "daily_baseline.csv", rows, DAY_COLS)
        write_csv(out / "scenes_baseline.csv", log, ["day", "date", "time", "no", "scene", "action", "label", "options"])
        result["baseline"] = {**summarize(cfg, rows), "scenes": sum(1 for e in log if e["no"]), "seconds": round(time.perf_counter() - t0, 1)}
        print("baseline", result["baseline"], flush=True)
    if "homeos" in modes:
        t0 = time.perf_counter()
        done = [0]

        def prog(h, sc, rec):
            done[0] += 1
            if done[0] % 25 == 0:
                print(f"  homeos {h.wd.date} 場面{done[0]}件 経過{time.perf_counter() - t0:.0f}秒", flush=True)
        h, log = run(cfg, world, "homeos", a.days, on_scene=prog, futures=a.futures, daily=not a.no_daily,
                     new_scenes=a.new_scenes)
        rows = day_table(cfg, world, h.day_rows, log, "homeos")
        write_csv(out / "daily_homeos.csv", rows, DAY_COLS)
        write_csv(out / "scenes_homeos.csv", log, ["day", "date", "time", "no", "scene", "action", "label", "options",
                                                   "gain_yen", "win_rate", "compute_s", "message"])
        cs = [e["compute_s"] for e in log] or [0]
        result["homeos"] = {**summarize(cfg, rows), "scenes": sum(1 for e in log if e["no"]),
                            "seconds": round(time.perf_counter() - t0, 1),
                            "recommend_max_s": max(cs), "recommend_mean_s": round(sum(cs) / len(cs), 2),
                            "changed": sum(1 for e in log if e["action"] != "keep" and e["no"]),
                            "daily_changed": sum(1 for e in log if e["action"] != "keep" and not e["no"]),
                            "daily_plan": a.no_daily is False and cfg.energy.battery_kwh > 0}
        print("homeos", result["homeos"], flush=True)
    if a.careful:
        for mode in ("careful", "careful_homeos"):
            t0 = time.perf_counter()
            h, log = run(cfg, world, mode, a.days, daily=(mode == "careful_homeos"))
            crow = day_table(cfg, world, h.day_rows, log, mode)
            write_csv(out / f"daily_{mode}.csv", crow, DAY_COLS)
            result[mode] = {**summarize(cfg, crow), "scenes": sum(1 for e in log if e["no"]),
                            "changed": sum(1 for e in log if e["action"] != "keep" and e["no"]),
                            "seconds": round(time.perf_counter() - t0, 1)}
            print(mode, result[mode], flush=True)
    write_csv(out / "truth.csv", [world.day(d).truth_row(extra=a.household != "family") for d in range(a.days)])
    if base_rows is not None and "homeos" in result:
        mb = {m["month"]: m for m in monthly(day_table(cfg, world, base_rows, [], "baseline"))}
        mh = monthly(rows)
        comp = []
        for m in mh:
            b = mb[m["month"]]
            comp.append({"month": m["month"], **{f"baseline_{k}": b[k] for k in b if k not in ("month", "days")},
                         **{f"homeos_{k}": m[k] for k in m if k not in ("month", "days")}})
        write_csv(out / "monthly_compare.csv", comp)
    result["ideal_per_day"] = {k: round(v, 1) for k, v in ideal_per_day(cfg).items()}
    (out / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


if __name__ == "__main__":
    main()

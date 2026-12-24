"""簡単な料理の選びすぎを、6通りの直し方で比べる（開発用の種だけ。決まりは 計画_設定と評価_2026-12-16.md の8章に、回す前に書いた）。

  python -m homeos.compare_easy            → out/compare_easy.csv（1行＝1つの家の1年）・out/compare_easy.md
"""
from __future__ import annotations

import argparse
import csv
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .house import House, late_night
from .propose import KID, KINDS, NAME, PLAN, action_of, recommend_by_policy
from .real_weather import load_real, real_world
from .scenes import Watcher

OUT = Path(__file__).resolve().parents[1] / "out"
SEEDS, CALS, WARM, DAYS = (11, 12, 13, 14), ("2025", "2026"), 14, 365
ARMS = {  # 名前: (日本語, 簡単な料理と惣菜の平日の上限, 「今のまま」の線を直すか)。並びは、決まりが少なく、ゆるい順
    "none": ("制限なし（今のまま）", None, False), "e": ("(e) 線だけ直す", None, True), "3": ("週3日まで", 3, False), "2": ("週2日まで", 2, False),
    "f": ("(f) 線を直す＋週2日まで", 2, True), "1": ("週1日まで", 1, False)}
LIMITS, JA = tuple(ARMS), {k: v[0] for k, v in ARMS.items()}
MIN50 = ("none", "e", "f")                              # 簡単な料理を35分でなく50分にしても回す案


def live(job) -> dict:
    """1つの家の1年。policy=None は今までどおり（提案なし）。"""
    policy, limit, cal, seed, simple = job
    t0 = time.perf_counter()
    cfg = load_real("family")
    cfg["chores"]["dinner_simple"] = simple
    h = House(cfg, real_world(cfg, cal, seed))
    h.track, w = True, Watcher(cfg, daily=False, changed=True)
    pol = {"priority": policy, "extra_yen": PLAN["extra_week_yen"], "keep": {"easy_dinners": ARMS[limit][1]}, "others_ok": ARMS[limit][2]}
    n = {k: 0 for k in ("scenes", "kept", "chose_simple", "chose_quick", "hole", "gone", "gone_dry", "unconfirmed", "r_keep", "r_target", "r_yen", "r_time")}
    while h.d < DAYS:
        h.step()
        obs, h.obs = h.obs, []
        for sc in w.detect(h, obs) if obs else []:
            if sc.kind not in KINDS or h.d < WARM:
                continue
            n["scenes"] += 1
            if policy:
                r = recommend_by_policy(h, sc, pol, others=False)
                n["kept"] += not r["changed"]
                n["chose_simple"] += "dinner:simple" in r["chosen"]
                n["chose_quick"] += "dinner:quick" in r["chosen"]
                o = {x["key"]: x["policy"] for x in r["options"]}
                b, c = o["keep"], o[r["chosen"]]
                n["hole"] += r["reason"] in ("yen", "time") and c["enjoy_food"] >= b["enjoy_food"] + 0.5 - 1e-9
                n["unconfirmed"] += not r["confirmed"]
                if r["reason"]:
                    n["r_" + r["reason"]] += 1
                if sc.kind == "forecast_change" and not sc.context["to"]["rain"]:
                    n["gone"] += 1
                    n["gone_dry"] += "laundry:dryer" in r["chosen"] or "laundry:indoor" in r["chosen"]
                action_of(r["chosen"], yen=r["d_yen"]).apply(h)
    return {"policy": policy or "usual", "limit": limit, "simple_min": simple, "calendar": cal, "seed": seed, **n, **weekly(h), "compute_s": round(time.perf_counter() - t0)}


def week_row(h, wk) -> dict:
    """1週間（月〜土の6日）の数字。提案を選ぶとき（propose.Table）と同じ数え方。お金は、残った食材の分を引かない実際の額。"""
    keep, work = PLAN["keep"], [r for r in wk if r["eve"]["workday"]]
    food, made = sum(r["food_yen"] for r in wk), ("handmade", "stock")
    o = {"simple": sum(r["dinner"] == "simple" for r in work), "quick": sum(r["dinner"] == "quick" for r in work), "handmade": sum(r["dinner"] in made for r in work),
         "family_time": sum(max(0, KID - r["eve"]["kid_min"]) for r in work),
         "enjoy_food": sum(not (r["dinner"] in made and r["eve"]["dinner_at"] is not None and r["eve"]["dinner_at"] <= 1170) for r in work),
         "save_money": food + sum(r["elec_yen"] for r in wk), "easy_evening": sum(r["eve"]["after21"] for r in work), "kid_min": sum(r["eve"]["kid_min"] for r in work),
         "food_yen": food, "time_min": sum(r["chore_min"] + r["shopping_min"] for r in wk), "shopping_min": sum(r["shopping_min"] for r in wk), "wet": sum(r["wet"] for r in wk),
         "b_dinner": sum((r["eve"]["dinner_at"] or 0) > keep["dinner_by"] for r in work),
         "b_late": max(0, sum(late_night(h.world.day(r["day"]), r["eve"]) for r in work) - keep["late_days"]),
         "b_stop": sum(r["eve"]["end"] > keep["stop_at"] for r in work), "b_food": int(food > keep["food_week"])}
    return {**o, "easy": o["simple"] + o["quick"], "broken": o["b_dinner"] + o["b_late"] + o["b_stop"] + o["b_food"]}


def weekly(h) -> dict:
    """月〜土がそろった週の平均（1週間あたり）。"""
    rows = h.day_rows
    start = next(d for d in range(WARM, WARM + 7) if rows[d]["eve"]["weekday"] == 0)
    W = [week_row(h, rows[d:d + 6]) for d in range(start, DAYS - 5, 7)]
    return {"weeks": len(W), **{k: round(sum(w[k] for w in W) / len(W), 4) for k in W[0]}}


COL = [("easy", "簡単＋惣菜（日）", ".2f"), ("simple", "簡単な料理（日）", ".2f"), ("quick", "惣菜（日）", ".2f"), ("handmade", "手作り（日）", ".2f"), ("kept", "「今のまま」（年・回）", ".0f"),
       ("scenes", "場面（年・回）", ".0f"), ("hole", "お金か時間だけの理由で手作りが減る（年・回）", ".0f"), ("family_time", "子どもとの時間の不足（分）", ".0f"), ("enjoy_food", "19:30までの手作りでない日", ".2f"), ("save_money", "電気代と食費（円）", ",.0f"),
       ("easy_evening", "21時より後の家事（分）", ".0f"), ("kid_min", "子どもと過ごす時間（分）", ".0f"), ("food_yen", "食費（円）", ",.0f"), ("time_min", "家事と買い物（分）", ",.0f"),
       ("broken", "守る条件を破った数", ".2f")]
BROKEN = [("b_dinner", "夕食が20:30に間に合わない日"), ("b_late", "22時を過ぎる日が週1日を超えた分"), ("b_stop", "23:30に終わらない日"), ("b_food", "食費が25,000円を超えた週の割合")]


def mean(rows, p, lim, k, simple=35):
    v = [float(r[k]) for r in rows if r["policy"] == p and r["limit"] == lim and int(r["simple_min"]) == simple]
    return sum(v) / len(v)


def decide(rows):
    """先に書いた決まりで選ぶ。→ (選んだ上限, 上限ごとの確かめ)"""
    M = lambda p, lim, k: mean(rows, p, lim, k)          # noqa: E731
    res = []
    for lim in LIMITS:
        bad = []
        for p in NAME:
            d, w = M(p, lim, p) - M("usual", "none", p), PLAN["policies"][p]["width"]
            if d > w + 1e-9:
                bad.append(f"「{NAME[p]}」の目標が今までどおりより悪い")
            if M(p, lim, "broken") > M(p, "none", "broken") + 0.1 + 1e-9:
                bad.append(f"「{NAME[p]}」で守る条件を破る数が増える")
        gap = sum(abs(M(p, lim, "easy") - M("usual", "none", "easy")) for p in NAME) / len(NAME)
        res.append({"limit": lim, "bad": bad, "gap": gap})
    ok = [r for r in res if not r["bad"]]
    if not ok:
        return "none", res
    low = min(r["gap"] for r in ok)
    return min((r for r in ok if r["gap"] <= low + 0.1 + 1e-9), key=lambda r: LIMITS.index(r["limit"]))["limit"], res


def md(rows) -> str:
    M = lambda p, lim, k: mean(rows, p, lim, k)          # noqa: E731
    pick, res = decide(rows)
    L = ["# 簡単な料理の選びすぎを、どう直すか（6通り）", "", "**この表は、前の探し方（総当たりにする前）の数。** 組み合わせの探し方は、このあと総当たりに変えた（計画の8章）。", "",
         "仮想の家のシミュレーション。開発用の種11〜14 × 2つの暦（2025年、2025/12/11〜2026/12/10）の8年の平均。決まりは回す前に書いた（[計画の8章](../homeos/計画_設定と評価_2026-12-16.md)）。",
         "年・回と書いた列のほかは、月〜土の1週間あたり。「日」は平日の日数。予報が変わった・予報になかった雨・発熱・遅い帰りの場面で、勧めに全部従った家。", ""]
    for p in NAME:
        L += [f"## 方針「{NAME[p]}」", "", "| | " + " | ".join(("**" + ja + "**" if k == p else ja) for k, ja, _ in COL) + " |", "|---|" + "--:|" * len(COL)]
        L.append("| 今までどおり（提案なし） | " + " | ".join("—" if k in ("kept", "hole") else format(M("usual", "none", k), f) for k, _, f in COL) + " |")
        L += [f"| {JA[lim]} | " + " | ".join(format(M(p, lim, k), f) for k, _, f in COL) + " |" for lim in LIMITS]
        L += ["", "太字がこの方針の目標（小さいほど良い）。制限なしとの差:", ""]
        for lim in LIMITS[1:]:
            good, bad = [], []
            for k, ja, f in COL:
                if k in ("scenes", "kept", "easy", "hole"):
                    continue
                d = M(p, lim, k) - M(p, "none", k)
                if format(abs(d), f) == format(0, f):
                    continue
                (good if (d > 0) == (k in ("handmade", "kid_min")) else bad).append(f"{ja} {'+' if d > 0 else '−'}{format(abs(d), f)}")
            L.append(f"- {JA[lim]}: 良くなる: {'、'.join(good) or 'なし'}。悪くなる: {'、'.join(bad) or 'なし'}。")
        L.append("")
    L += ["## 守る条件を破った数の中身（1週間あたり）", "", "| 方針 | 直し方 | " + " | ".join(ja for _, ja in BROKEN) + " |", "|---|---|" + "--:|" * len(BROKEN),
          "| 今までどおり | — | " + " | ".join(f"{M('usual', 'none', k):.2f}" for k, _ in BROKEN) + " |"]
    L += [f"| {NAME[p]} | {JA[lim]} | " + " | ".join(f"{M(p, lim, k):.2f}" for k, _ in BROKEN) + " |" for p in NAME for lim in LIMITS]
    L += ["", "## 変えた理由と、確かめ（1年あたりの回数）", "",
          "「確かめで消えた」は、選んだ理由（守る条件・目標・お金・時間）が、選ぶのに使っていない別の未来10通りでは出なかった回数。", "",
          "| 方針 | 直し方 | 守る条件 | 目標 | お金だけ | 時間だけ | 今のまま | 確かめで消えた | 予報の雨が消えた場面 | うち乾燥機か部屋干しに変えた |", "|---|---|" + "--:|" * 8]
    L += [f"| {NAME[p]} | {JA[lim]} | " + " | ".join(f"{M(p, lim, k):.1f}" for k in ("r_keep", "r_target", "r_yen", "r_time", "kept", "unconfirmed", "gone", "gone_dry")) + " |" for p in NAME for lim in LIMITS]
    if any(int(r["simple_min"]) == 50 for r in rows):
        L += ["", "## 簡単な料理が35分でなく50分だったら", "", "35分は出典のない[推測]。手作りは70分。", "", "| 方針 | 直し方 | 簡単な料理（日）35分→50分 | 今のまま（年・回） | 方針の目標 | 家事と買い物（分） |", "|---|---|--:|--:|--:|--:|"]
        for p in NAME:
            for lim in MIN50:
                c = [(k, f) for k, _, f in COL if k in ("simple", "kept", p, "time_min")]
                D = dict(c)
                L.append(f"| {NAME[p]} | {JA[lim]} | " + " | ".join(f"{format(M(p, lim, k), D[k])}→{format(mean(rows, p, lim, k, 50), D[k])}" for k in ("simple", "kept", p, "time_min")) + " |")
    L += ["", "## 先に書いた決まりの答え", "", "| 直し方 | 今までどおりとの日数の差（4方針の平均） | 外れる理由 |", "|---|--:|---|"]
    L += [f"| {JA[r['limit']]} | {r['gap']:.2f}日 | {'、'.join(r['bad']) or 'なし'} |" for r in res]
    L += ["", f"決まりどおりなら **{JA[pick]}**。決めるのは指揮と家族で、この表はその材料。", ""]
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=5)
    a = ap.parse_args()
    assert not set(SEEDS) & {1, 2, 3, 4, 5, 901, 902, 903, 904, 905}
    jobs = [(None, "none", c, s, 35) for c in CALS for s in SEEDS] + [(p, lim, c, s, 35) for c in CALS for s in SEEDS for lim in LIMITS for p in NAME]
    jobs += [(p, lim, c, s, 50) for c in CALS for s in SEEDS for lim in MIN50 for p in NAME]
    rows = []
    with ProcessPoolExecutor(a.workers) as ex:
        for r in ex.map(live, jobs):
            rows.append(r)
            print(len(rows), "/", len(jobs), r["policy"], r["limit"], r["simple_min"], r["calendar"], r["seed"], r["easy"], r["compute_s"], "秒", flush=True)
    with open(OUT / "compare_easy.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    (OUT / "compare_easy.md").write_text(md(rows), encoding="utf-8")


if __name__ == "__main__":
    main()

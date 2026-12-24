"""12/15 に足した2つの場面の効き目を見る表。

  C ファミリー: 帰ったら洗濯物が濡れていた → 「洗い直して乾燥機」と「乾燥機だけ」を比べる（ダミーの天気と実データの天気）
  B 独身: 平日の夕食に、冷蔵庫と帰りの時間に合う簡単なレシピを勧める（好みの重み0・上達なし・弁当が安い場合も並べる）

  python -m homeos.compare_new_scenes        → out/compare_wet.md・out/compare_single_cook.md
"""
from __future__ import annotations

import argparse
import os
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .compare_real_weather import CALS, f3
from .config import load_household
from .house import score_of
from .real_weather import load_real, real_world
from .recipes import BY_ID
from .world import World
from .year import day_table, run, summarize

OUT = Path(__file__).resolve().parents[1] / "out"
SEEDS = [1, 2, 3]
COOK = [("baseline", "提案なし", {}, False), ("plain", "Home OS（レシピなし）", {}, False), ("full", "Home OS（レシピあり）", {}, True),
        ("w0", "レシピあり・自炊の重み0", {"goal_yen": 0}, True), ("noskill", "レシピあり・上達なし", {"skill": False}, True),
        ("w0noskill", "レシピあり・重み0・上達なし", {"goal_yen": 0, "skill": False}, True),
        ("bento500", "レシピあり・重み0・上達なし・弁当500円", {"goal_yen": 0, "skill": False, "_bento": 500}, True)]


def wet_job(a):
    cal, seed, new = a
    cfg = load_household("family") if cal == "dummy" else load_real("family")
    w = World.generate(cfg, seed=seed) if cal == "dummy" else real_world(cfg, cal, seed)
    ctx = []

    def grab(h, sc, rec):
        if sc.kind == "wet":
            ctx.append((h.wd.date.isoformat(), sc.context["rain_min"], rec["chosen"], rec["gain_yen"]))
    h, log = run(cfg, w, "homeos", 365, on_scene=grab, new_scenes=new)
    r = summarize(cfg, day_table(cfg, w, h.day_rows, log, "homeos"))
    r.update(wet=ctx, year=sum(score_of(cfg, x) for x in h.day_rows), chore=sum(x["chore_min"] for x in h.day_rows),
             rain=[(e["day"], e["action"]) for e in log if e["scene"] == "rain"])
    return a, r


def cook_job(a):
    key, seed = a
    _, _, over, new = next(c for c in COOK if c[0] == key)
    over = dict(over)
    bento = over.pop("_bento", None)
    cfg = load_household("single", cook=over)
    mode = "baseline" if key == "baseline" else "homeos"
    w = World.generate(cfg, seed=seed)
    if bento:
        cfg["food"]["quick_dinner_yen"] = bento
    h, log = run(cfg, w, mode, 365, daily=False, new_scenes=new)
    r = summarize(cfg, day_table(cfg, w, h.day_rows, log, mode))
    S = lambda k: sum(x[k] for x in h.day_rows)      # noqa: E731
    es = [e for e in log if e["scene"] == "cook"]
    r.update(cook_week=S("handmade_dinners") / 365 * 7, skill=h.skill(), scenes_cook=len(es),
             score_nobonus=(sum(score_of(cfg, x) for x in h.day_rows) + S("cook_bonus_yen")) / 365,
             acts=Counter(e["action"].split(":")[0] for e in es), ids=Counter(e["action"].split(":")[1] for e in es if ":" in e["action"]),
             late=[(e["action"] == "keep", "%02d" % min(23, (int(e["time"][:2]) * 60 + int(e["time"][3:]) + 30) // 60)) for e in es])
    return a, r


def wet_md(R):
    md = ["# 洗濯物が濡れたあとの選択肢（ファミリー）", "",
          "これまでは、濡れていたら必ず「もう一度洗って乾燥機」だった。帰って濡れているのを見つけたときに、「乾燥機だけ」と比べるようにした。"
          "提案なしの家族は、今までどおり必ず洗い直す。数字は仮想の家のシミュレーション。", "",
          "- 洗い直す: 家事20分＋洗濯の電気＋乾燥機2時間。",
          "- 乾燥機だけ: 家事5分。乾燥機は、雨に当たった時間が長いほど延びる（雨に1時間当たると、それまでの乾きは帳消し）[推測]。"
          "においや汚れの気になる度合いを、雨に当たった10分ごとに30円の好みの損とした [推測]。",
          "- 朝や昼の場面で「このまま」を見積もるときも、濡れたら帰ってから安いほうを選ぶ、とみなす。", "",
          "## 変わる前と後（Home OS の1年。予定の種 " + f3(SEEDS, "d") + "）", "",
          "| | " + " | ".join(f"{ja} 前 | 後" for _, ja in CALS) + " |", "|---|" + "--:|" * 6]
    for ja, k, fmt in (("点数（日）", "score_day", ",.0f"), ("電気代（月・円）", "elec_yen_month", ",.0f"), ("食費（月・円）", "food_yen_month", ",.0f"),
                       ("食品ロス（人・日・g）", "loss_g_person_day", ".1f"), ("家事（年・分）", "chore", ",.0f"), ("濡れた日（年）", "wet_days", "d")):
        md.append(f"| {ja} | " + " | ".join(f3([R[(c, s, n)][k] for s in SEEDS], fmt) for c, _ in CALS for n in (False, True)) + " |")
    md.append("| 1年の点数の差（円） | " + " | ".join(" | " + f3([R[(c, s, True)]["year"] - R[(c, s, False)]["year"] for s in SEEDS], "+,.0f")
                                             for c, _ in CALS) + " |")
    same = all([x for x in R[(c, s, True)]["rain"]] == R[(c, s, False)]["rain"] for c, _ in CALS for s in SEEDS)
    md += ["", "## 濡れていた日に、どちらを勧めたか（" + "・".join(ja for _, ja in CALS) + " の合計）", "",
           "| 雨に当たった時間 | 洗い直す | 乾燥機だけ | 乾燥機だけの得（平均） |", "|---|--:|--:|--:|"]
    al = [x for k, r in R.items() if k[2] for x in r["wet"]]
    for ja, lo, hi in (("30分以下", 0, 30), ("35〜60分", 31, 60), ("65〜120分", 61, 120), ("2時間より長い", 121, 9999)):
        xs = [x for x in al if lo <= x[1] <= hi]
        dr = [x for x in xs if x[2] == "dryer_only"]
        md.append(f"| {ja} | {len(xs) - len(dr)}回 | {len(dr)}回 | {'' if not dr else format(sum(x[3] for x in dr) / len(dr), '.0f') + '円'} |")
    md += ["", "- 雨が来る前の勧め（取り込む・子に頼む・そのまま）は、" + ("前と同じだった。" if same else "一部の日で変わった。")]
    return md


def cook_md(R):
    g = lambda c, k: [R[(c, s)][k] for s in SEEDS]      # noqa: E731
    rows = [("自炊（週・回）", "cook_week", ".1f"), ("食費（月・円）", "food_yen_month", ",.0f"), ("家事（日・分）", "chore_min_day", ".1f"),
            ("買い物（日・分）", "shopping_min_day", ".1f"), ("食品ロス（人・日・g）", "loss_g_person_day", ".1f"),
            ("電気代（月・円）", "elec_yen_month", ",.0f"), ("点数（日。自炊の好みを除く）", "score_nobonus", ",.0f"),
            ("1年後の調理の時間（最初を1として）", "skill", ".2f")]
    cfg = load_household("single")
    c = cfg.cook
    md = ["# 独身（家事をあまりしない会社員の男性）に、簡単なレシピを勧める", "",
          "「今から帰る」のときに、冷蔵庫の中身と家に着く時刻に合うレシピ（10〜20分・材料3つまで。[12品を自分で作った](../homeos/recipes.py)）を、コンビニ弁当や惣菜と比べる。"
          f"数字は仮想の家のシミュレーション。予定の種は {f3(SEEDS, 'd')}。", "",
          f"- 弁当・惣菜は1回 {cfg.food.quick_dinner_yen}円・5分。レシピは材料＋ご飯など{c.staple_yen}円・10〜20分＋片付け5分 [推測]。家事1分は20円で比べる。",
          f"- 「自炊を増やしたい」の重み: 週{c.goal_per_week}回まで、自炊1回につき **{c.goal_yen}円** の好み [推測]。下に重み0の結果を並べた。",
          f"- 上達: 作った回数が2倍になるたびに調理の時間が{c.per_double}倍（下限{c.floor}倍）[推測]。提案なしの週1回の自炊も同じ決まりで上達する。",
          f"- {c.tired_from // 60}時より遅く作る日は、1時間につき{c.tired_yen_hour}円の「疲れて作りたくない」分を足す [推測]。21時を過ぎる日は12分以内のレシピだけを出す。", "",
          "## 1年の結果", "", "| | " + " | ".join(ja for _, ja, _, _ in COOK) + " |", "|---|" + "--:|" * len(COOK)]
    for ja, k, fmt in rows:
        md.append(f"| {ja} | " + " | ".join(f3(g(c[0], k), fmt) for c in COOK) + " |")
    md += ["", "## 提案なしとの差（3つの種の平均）", "", "| | " + " | ".join(ja for _, ja, _, _ in COOK[1:]) + " |", "|---|" + "--:|" * (len(COOK) - 1)]
    for ja, k, fmt in rows[:-1]:
        md.append(f"| {ja} | " + " | ".join(format(sum(b - a for a, b in zip(g("baseline", k), g(c[0], k))) / 3, "+" + fmt)
                                            if c[0] != "bento500" else "（下の注）" for c in COOK[1:]) + " |")
    md += ["", "弁当500円の列は、提案なしの家も弁当が安くなるので、上の提案なしとは比べられない。見るのは自炊の回数だけ。", "",
           "## 何を勧めたか（レシピあり）", ""]
    F = [R[("full", s)] for s in SEEDS]
    n = sum(r["scenes_cook"] for r in F)
    ac = sum((r["acts"] for r in F), Counter())
    md.append(f"- 平日の夕食 {n}回のうち、冷蔵庫のもので作る {ac['cook'] / n:.0%}、1パック買い足して作る {ac['buy'] / n:.0%}、弁当か惣菜 {ac['keep'] / n:.0%}。")
    w0 = sum((R[("w0", s)]["acts"] for s in SEEDS), Counter())
    n0 = sum(w0.values())
    md.append(f"- 重み0でも、作る {1 - w0['keep'] / n0:.0%}、弁当か惣菜 {w0['keep'] / n0:.0%}。")
    md += ["", "| 家に着く時刻 | 回数 | 弁当・惣菜を勧めた割合 |", "|---|--:|--:|"]
    late = [x for r in F for x in r["late"]]
    for lo, hi, ja in ((0, 19, "19時より前"), (19, 20, "19時台"), (20, 21, "20時台"), (21, 24, "21時より後")):
        xs = [k for k, hh in late if lo <= int(hh) < hi]
        if xs:
            md.append(f"| {ja} | {len(xs)} | {sum(xs) / len(xs):.0%} |")
    ids = sum((r["ids"] for r in F), Counter())
    md += ["", "よく勧めたレシピ: " + "、".join(f"{BY_ID[i]['name']}（{k}回）" for i, k in ids.most_common(6))]
    return md


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["wet", "cook"])
    a = ap.parse_args(argv)
    with ProcessPoolExecutor(min(8, os.cpu_count() or 1)) as ex:
        for key, fn, jobs, md, name in (
                ("wet", wet_job, [(c, s, n) for c, _ in CALS for s in SEEDS for n in (False, True)], wet_md, "compare_wet"),
                ("cook", cook_job, [(c[0], s) for c in COOK for s in SEEDS], cook_md, "compare_single_cook")):
            if a.only in (None, key):
                lines = md(dict(ex.map(fn, jobs)))
                note = OUT.parent / "homeos" / f"{name}_notes.md"
                if note.exists():
                    lines += ["", note.read_text(encoding="utf-8").strip()]
                (OUT / f"{name}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
                print("\n".join(lines), flush=True)


if __name__ == "__main__":
    main()

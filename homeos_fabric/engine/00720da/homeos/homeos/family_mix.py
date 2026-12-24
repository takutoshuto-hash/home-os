"""いろいろな家族: 人数・働き方・住まいと設備・犬の有無を部品にして、組み合わせから家族の設定を作り、同じ天気で Home OS の得を比べる。

  cfg = build("dual_kids2", "solar", dog=True)     # 設定を作る（手書きの JSON は使わない）
  row = run_family({"family": "dual_kids2", "home": "solar", "dog": True, "seed": 1})      # → 1行の結果
  python -m homeos.family_mix                      → out/family_mix.csv・out/family_mix.md

人数による量の変え方は、統計のある3つの家族（1人・2人・4人）の間を、こちらで決めた式でつないだもの [推測]。
"""
from __future__ import annotations

import argparse
import copy
import os
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .config import _wrap, load_household
from .house import score_of
from .year import day_table, run, summarize, write_csv

OUT = Path(__file__).resolve().parents[1] / "out"
# 大人（うち祖父母）・子・働き方。work: dual=2人とも外で働く / one=1人は家 / wfh=1人は在宅勤務 / solo=大人1人で外で働く / retired=無職
FAMILIES = {
    "single": ("独身（会社員）", 1, 0, 0, "solo"), "dual": ("共働き・子なし", 2, 0, 0, "dual"),
    "dual_kids1": ("共働き＋子1人", 2, 0, 1, "dual"), "dual_kids2": ("共働き＋子2人", 2, 0, 2, "dual"),
    "dual_kids3": ("共働き＋子3人", 2, 0, 3, "dual"), "one_kids2": ("片働き＋子2人", 2, 0, 2, "one"),
    "wfh_kids1": ("親の1人が在宅勤務＋子1人", 2, 0, 1, "wfh"), "solo_kids1": ("ひとり親＋子1人", 1, 0, 1, "solo"),
    "solo_kids2": ("ひとり親＋子2人", 1, 0, 2, "solo"), "three_gen5": ("3世代5人（共働き＋子2人＋祖母）", 3, 1, 2, "dual"),
    "three_gen7": ("3世代7人（共働き＋子3人＋祖父母）", 4, 2, 3, "dual"), "elderly": ("老夫婦", 2, 0, 0, "retired"),
}
HOMES = {"apart": "集合住宅（乾燥機・太陽光なし）", "house": "戸建（乾燥機あり・太陽光なし）", "solar": "戸建＋太陽光5kW＋蓄電池（乾燥機あり）"}
DOG = {"safe": [20.0, 23.0], "ua_kw": 0.07, "heat_kwh": 0.7, "max_kw": 4.0, "cop_cool": 4.5, "cop_heat": 4.0, "sun_kw": 0.4, "inside_kw": 0.1,
       "_src": "室温は環境省「動物取扱業における犬猫の飼養管理基準の解釈と運用指針」の『通年で20〜23℃前後が基本』。業者向けの基準を家庭にも当てた。"
               "16畳・熱の逃げやすさ 70W/℃（床26m2×2.7W/m2K）・熱をためる量 0.7kWh/℃・冷暖房の効率 4.5／4.0 [推測]"}
DOG_HOMES = [("single", "apart"), ("dual", "apart"), ("dual", "solar"), ("dual_kids1", "solar"), ("dual_kids2", "apart"), ("dual_kids2", "house"),
             ("dual_kids2", "solar"), ("solo_kids1", "house"), ("one_kids2", "solar"), ("three_gen5", "solar"), ("elderly", "house")]


def all_settings():
    """比べる家族の一覧。独身の戸建と、老夫婦の太陽光以外はすべての組み合わせ ＋ 犬のいる家。"""
    out = [{"family": f, "home": h, "dog": False} for f in FAMILIES for h in HOMES if not (f == "single" and h != "apart")]
    return out + [{"family": f, "home": h, "dog": True} for f, h in DOG_HOMES]


def build(family: str, home: str, dog: bool = False):
    """部品から家族の設定を作る。1人は独身、無職の2人は老夫婦、ほかはファミリーの設定を土台にして、人数で量を変える。"""
    _, adults, grand, kids, work = FAMILIES[family]
    base = load_household("single" if family == "single" else "elderly" if work == "retired" else "family")
    cfg = copy.deepcopy(base)
    n = adults + kids
    cfg["household"] = f"mix-{family}-{home}{'-dog' if dog else ''}"
    cfg["household_id"] = cfg["household"] + "-01"
    if family not in ("single", "elderly"):
        eat = (adults + 0.7 * kids) / 3.4                 # 食べる量（子は大人の7割）。ファミリー＝1
        f, ch, p = cfg["food"], cfg["chores"], cfg["people"]
        f["recipe"] = {meal: {c: g * eat for c, g in need.items()} for meal, need in f["recipe"].items()}
        f["recipe"]["sick_lunch"] = {"other": 100}
        for k in ("quick_dinner_yen", "quick_dinner_veg", "out_dinner_yen"):
            f[k] = round(f[k] * eat)
        f["const_day_yen"] = round(f["const_day_yen"] * eat ** 0.9)
        f["plate_waste_g_day"] = round(f["plate_waste_g_day"] * n / 4, 1)
        f["init_fridge"] = {"veg": 1000 * eat, "meat": 600 * eat, "other": 900 * eat}
        for k in ("breakfast", "dinner_handmade", "lunch", "cleaning", "misc"):
            ch[k] = round(ch[k] * (0.5 + 0.5 * n / 4))    # 手間は、人数に比例する分と変わらない分が半分ずつ
        for k in ("hang", "fold"):
            ch[k] = round(ch[k] * n / 4)
        if not kids:
            p.pop("kids")
            cfg["fever"]["p_day"] = 0.0
        else:
            cfg["fever"]["p_day"] *= kids / 2
        if work == "solo":
            p.pop("husband")
        if work in ("one", "wfh"):
            p["wife"]["home"] = True
            cfg["late_mama"]["notice_p"] = 0.0
        if grand:
            p["grand"] = {"n": grand}
        cfg["energy"]["load_scale"] *= 0.72 + 0.07 * n      # 戸建の2人 4,456・4人 5,250kWh（統計に合わせた2つの家族）の間をまっすぐ結ぶ
        cfg["sale"]["grams"] = [round(g * eat / 50) * 50 for g in cfg["sale"]["grams"]]
        cfg["ideal"].update(persons=n, food_month_yen=round(92000 * eat, -3), chore_min_day=round(215 * (0.5 + 0.5 * n / 4)))
    if family != "single" and home == "apart":
        cfg["energy"]["load_scale"] *= 0.7                  # 集合住宅は戸建の約7割 [推測]
    if family != "single":
        cfg["has_dryer"] = home != "apart"
    fam = load_household("family")["energy"]
    if home == "solar":
        for k in ("solar_kw", "solar_scale", "battery_kwh", "battery_kw", "roundtrip", "battery_start"):
            cfg["energy"][k] = fam[k]
        cfg["energy"]["has_solar"] = True
    else:
        cfg["energy"].update(has_solar=False, solar_kw=0.0, battery_kwh=0.0, battery_kw=0.0, battery_start=0.0)
    cfg["ideal"]["elec_month_yen_baseline"] = cfg["ideal"].get("elec_month_yen_baseline") or 3700
    cfg["food"]["charge_shortage"] = True                   # 材料が足りない分は必ずお金を払う（lifestyles.py と同じ）
    if dog:
        cfg["dog"] = dict(DOG)
    return _wrap(cfg)


COLS = ["family", "family_ja", "home", "dog", "persons", "kids", "grand", "work", "home_daytime", "calendar", "seed", "base_score_day", "homeos_score_day",
        "gain_day", "gain_pct", "gain_yen_month", "base_elec_month", "d_elec_month", "base_food_month", "d_food_month", "d_chore_day", "d_shopping_day",
        "base_loss_g", "d_loss_g", "scenes", "changed", "dog_kwh_base", "dog_kwh_homeos", "dog_yen_gain_month", "dog_unsafe_min", "compute_s"]


def run_family(setting: dict) -> dict:
    """設定 → 1行の結果（提案なしと Home OS の1年）。"""
    from .real_weather import calib, real_world
    t0 = time.perf_counter()
    s = {"dog": False, "calendar": "2026", "seed": 1, **setting}
    cfg = build(s["family"], s["home"], s["dog"])
    cfg["energy"]["clear_kwh_day"] = list(calib()["clear_kwh_day"])
    cfg["energy"]["solar_scale"] = 1.0
    w = real_world(cfg, s["calendar"], s["seed"])
    ja, adults, grand, kids, work = FAMILIES[s["family"]]
    res, log_h, rows_h = {}, None, {}
    for mode in ("baseline", "homeos"):
        h, log = run(cfg, w, mode, 365, daily=mode == "homeos", new_scenes=s["family"] == "single")
        r = summarize(cfg, day_table(cfg, w, h.day_rows, log, mode))
        r["score_day"] = sum(score_of(cfg, x) for x in h.day_rows) / 365
        r["dog_kwh"] = sum(x.get("dog_kwh", 0) for x in h.day_rows)
        r["unsafe"] = sum(x.get("dog_unsafe_min", 0) for x in h.day_rows)
        res[mode], rows_h[mode], log_h = r, h, log
    b, o = res["baseline"], res["homeos"]
    d = lambda k, nd=0: round(o[k] - b[k], nd)      # noqa: E731
    gain = b["score_day"] - o["score_day"]
    dog_gain = ""
    if s["dog"]:                                            # 犬の冷暖房の勧めだけを止めた Home OS との、電気代の差
        h, _ = run(cfg, w, "homeos", 365, new_scenes=s["family"] == "single", accept=lambda h, sc, rec: sc.kind != "dog")
        dog_gain = round((sum(x["elec_yen"] for x in h.day_rows) - sum(x["elec_yen"] for x in rows_h["homeos"].day_rows)) / 12, 1)
    row = {"family": s["family"], "family_ja": ja, "home": s["home"], "dog": s["dog"], "persons": adults + kids, "kids": kids, "grand": grand,
           "work": work, "home_daytime": work in ("one", "wfh", "retired") or grand > 0, "calendar": s["calendar"], "seed": s["seed"],
           "base_score_day": round(b["score_day"]), "homeos_score_day": round(o["score_day"]), "gain_day": round(gain, 1),
           "gain_pct": round(gain / b["score_day"] * 100, 2),
           "gain_yen_month": round(b["elec_yen_month"] + b["food_yen_month"] - o["elec_yen_month"] - o["food_yen_month"]),
           "base_elec_month": b["elec_yen_month"], "d_elec_month": d("elec_yen_month"), "base_food_month": b["food_yen_month"],
           "d_food_month": d("food_yen_month"), "d_chore_day": d("chore_min_day", 1), "d_shopping_day": d("shopping_min_day", 1),
           "base_loss_g": b["loss_g_person_day"], "d_loss_g": d("loss_g_person_day", 1), "scenes": sum(1 for e in log_h if e["no"]),
           "changed": sum(1 for e in log_h if e["no"] and e["action"] != "keep"), "dog_kwh_base": round(b["dog_kwh"]) if s["dog"] else "",
           "dog_kwh_homeos": round(o["dog_kwh"]) if s["dog"] else "", "dog_yen_gain_month": dog_gain,
           "dog_unsafe_min": (b["unsafe"] + o["unsafe"]) if s["dog"] else "", "compute_s": round(time.perf_counter() - t0, 1)}
    return {c: row[c] for c in COLS}


def md_of(rows, seeds):
    keys = []
    for r in rows:
        k = (r["family"], r["home"], r["dog"])
        if k not in keys:
            keys.append(k)
    by = {k: [r for r in rows if (r["family"], r["home"], r["dog"]) == k] for k in keys}
    av = lambda k, c: sum(r[c] for r in by[k]) / len(by[k])      # noqa: E731
    L = [f"# いろいろな家族: Home OS の得は、どんな家族で大きいか（{len(keys)}家族）", "",
         "> **ここの「Home OS」は前の選び方（engine.recommend。点数がいちばん良い行動を選ぶ）で動く。会議の方針で選ぶ今の Home OS（propose.py）とは別物。** 4つの家の表（four_homes.md）の数と並べない。使うなら「前の選び方の Home OS」と書く。目安。", "",
         f"人数・働き方・住まいと設備・犬の有無の部品から家族の設定を作り、同じ天気（東京の実データ 2025/12/11〜2026/12/10）で、今までどおりと Home OS を比べた。予定と食材の出来事は種{'・'.join(map(str, seeds))}の平均。",
         "数字はすべて仮想の家のシミュレーション。人数による食べる量・手間・電気の変え方は、統計のある1人・2人・4人の間をこちらの式でつないだもの（[推測]）。材料が足りない分は必ずお金を払う決まりにしてある（暮らし方の幅の比較と同じ）。", "",
         "## 得の大きい順", "", "| # | 家族 | 住まい | 犬 | 点数の得（日） | 1人あたり | 得の割合 | お金の得（月） | 食品ロスの差（1人1日） | 家事の差（日） | 変えた勧め（年） |", "|--:|---|---|---|--:|--:|--:|--:|--:|--:|--:|"]
    for i, k in enumerate(sorted(keys, key=lambda k: -av(k, "gain_day")), 1):
        r = by[k][0]
        L.append(f"| {i} | {r['family_ja']} | {HOMES[k[1]]} | {'いる' if k[2] else ''} | {av(k, 'gain_day'):.0f}点 | {av(k, 'gain_day') / r['persons']:.0f}点 | {av(k, 'gain_pct'):.1f}% | "
                 f"{av(k, 'gain_yen_month'):+,.0f}円 | {av(k, 'd_loss_g'):+.1f}g | {av(k, 'd_chore_day'):+.1f}分 | {av(k, 'changed'):.0f}件 |")
    L += ["", "## 部品ごとに見る（犬のいない家族の平均）", "", "| 部品 | 分け方 | 家族の数 | 点数の得（日） | お金の得（月） |", "|---|---|--:|--:|--:|"]
    nd = [k for k in keys if not k[2]]
    for title, f, gs in (("人数", lambda r: "1〜2人" if r["persons"] <= 2 else "3〜4人" if r["persons"] <= 4 else "5〜7人", ["1〜2人", "3〜4人", "5〜7人"]),
                         ("昼に大人が家にいるか", lambda r: "いる" if r["home_daytime"] else "いない", ["いない", "いる"]),
                         ("住まいと設備", lambda r: HOMES[r["home"]], list(HOMES.values()))):
        for g in gs:
            ks = [k for k in nd if f(by[k][0]) == g]
            L.append(f"| {title} | {g} | {len(ks)} | {sum(av(k, 'gain_day') for k in ks) / len(ks):.0f}点 | {sum(av(k, 'gain_yen_month') for k in ks) / len(ks):+,.0f}円 |")
    dg = [k for k in keys if k[2]]
    if dg:
        L += ["", "## 犬のいる家: 留守番の冷暖房", "",
              "| 家族 | 住まい | 留守中の冷暖房（年） | 犬で増える電気代（月・提案なし） | 冷暖房の勧めだけの得（月） | 室温が範囲を出た時間（年） |", "|---|---|--:|--:|--:|--:|"]
        for k in dg:
            w = (k[0], k[1], False)
            up = f"{av(k, 'base_elec_month') - av(w, 'base_elec_month'):+,.0f}円" if w in by else ""
            L.append(f"| {by[k][0]['family_ja']} | {HOMES[k[1]]} | {av(k, 'dog_kwh_base'):.0f}kWh | {up} | {av(k, 'dog_yen_gain_month'):.0f}円 | {av(k, 'dog_unsafe_min'):.0f}分 |")
    return L + [""]


def main(argv=None):
    ap = argparse.ArgumentParser(description="いろいろな家族")
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    ap.add_argument("--no-dog", action="store_true")
    a = ap.parse_args(argv)
    jobs = [{**s, "seed": x} for s in all_settings() if not (a.no_dog and s["dog"]) for x in a.seeds]
    with ProcessPoolExecutor(min(12, os.cpu_count() or 1)) as ex:
        rows = list(ex.map(run_family, jobs))
    md = md_of(rows, a.seeds)
    print("\n".join(md))
    print(f"1家族（提案なし＋Home OS）平均{sum(r['compute_s'] for r in rows) / len(rows):.0f}秒")
    if a.no_dog:
        return
    write_csv(OUT / "family_mix.csv", rows, COLS)
    note = OUT.parent / "homeos" / "family_mix_notes.md"
    if note.exists():
        md += [note.read_text(encoding="utf-8").strip()]
    (OUT / "family_mix.md").write_text("\n".join(md) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

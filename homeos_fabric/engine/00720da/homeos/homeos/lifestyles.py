"""暮らし方の幅: 1つの家族（ファミリー）・同じ天気・同じ出来事で、暮らし方の選び方だけを変えた1年。

  row = run_year({"style": 12})                        # 12番の暮らし方（番号から決まる）→ 1行の結果（辞書）
  row = run_year({"style": "usual"})                   # 今までどおり
  row = run_year({"style": "usual", "who": "homeos"})  # 今までどおりの家族が Home OS の勧めに従う
  row = run_year({"style": "usual", "who": "god"})     # 神さま（同じ行動の中から、本当の未来を見て選ぶ）

設定のキー: style（番号 / "usual" / 辞書）, who（none・homeos・god）, calendar（dummy・2025・2026）, seed, accept（従う割合 0〜1）。
1行の列は COLS。Spark では、設定の表の1行ごとに run_year を呼べばよい（ほかのファイルは読み書きしない）。

  python -m homeos.lifestyles --n 50       # 時間をはかる
  python -m homeos.lifestyles --n 1000     → out/lifestyles.csv・out/lifestyles.md
"""
from __future__ import annotations

import argparse
import os
import random
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .config import _wrap, load_household
from .decision import at_rate
from .world import World
from .year import day_table, run, summarize, write_csv

OUT = Path(__file__).resolve().parents[1] / "out"
SHOP = {1: [5], 2: [2, 5], 3: [0, 3, 5], 4: [0, 2, 4, 5], 5: [0, 1, 3, 4, 5], 6: [0, 1, 2, 3, 4, 5], 7: list(range(7))}
QUICK_ORDER = [4, 2, 0, 3, 1]                  # 手作りを減らすとき、惣菜にする曜日の順（金・水・月・木・火）。土は外食のまま
CHOICES = {                                    # 選び方の幅（どれも同じ確率で引く）
    "shop": [1, 2, 3, 4, 5, 6, 7], "look": ["guess", "usual", "count"], "freeze": ["none", "sale", "meat"],
    "sale": ["skip", "buy", "buy_less"], "handmade": [1, 2, 3, 4, 5, 6], "late_cook": [False, True],
    "dry": ["outdoor", "indoor", "dryer"], "battery": ["always", "no_night", "evening", "night_full"],
}
LOOK = {"guess": 0.2, "usual": 0.6, "count": 1.0}
USUAL = {"shop": 4, "look": "usual", "freeze": "none", "sale": "buy", "handmade": 5, "late_cook": False, "dry": "outdoor", "battery": "always"}
JA = {
    "shop": ("買い物（週）", lambda v: f"{v}回"), "look": ("買う前に冷蔵庫を見るか", {"guess": "ほとんど見ない", "usual": "ざっと見る", "count": "全部数える"}.get),
    "freeze": ("冷凍", {"none": "しない", "sale": "特売の半分だけ", "meat": "使い切れない肉も"}.get),
    "sale": ("特売", {"skip": "買わない", "buy": "買う", "buy_less": "買って次を減らす"}.get),
    "handmade": ("手作りの夕食（週）", lambda v: f"{v}回"), "late_cook": ("帰りが遅い日", {False: "惣菜", True: "それでも作る"}.get),
    "dry": ("洗濯物", {"outdoor": "予報を見て外干し", "indoor": "いつも部屋干し", "dryer": "いつも乾燥機"}.get),
    "battery": ("蓄電池", {"always": "いつでも使う", "no_night": "夜中は使わない", "evening": "夕方だけ使う", "night_full": "毎晩満タンに買う"}.get),
}
SRC = {
    "shop": "週1〜7回 [推測]。今までどおりの4回は妻 約3.4日/週＋週末 [計算 research/16]", "look": "在庫のうち頭に入っている割合 0.2／0.6／1.0 [推測]",
    "freeze": "[推測]。手間は1回10分（場面の勧めと同じ）", "sale": "[推測]。特売に当たる確率と量は家族の設定と同じ",
    "handmade": "週1〜6回 [推測]。土曜の外食は全員同じ", "late_cook": "[推測]。19:30を過ぎた手作りは、遅い夕食の不便150円（家族の設定）",
    "dry": "[推測]。部屋干し30円・乾燥機40円ぶんの不便（家族の設定）", "battery": "[推測]。場面の勧めで選べる使い方と同じ4つ",
}
COLS = ["style_id", "who", "calendar", "seed", "accept", *CHOICES, "score_day", "elec_yen_month", "food_yen_month", "chore_min_day",
        "shopping_min_day", "loss_g_person_day", "wet_days", "quick_dinners", "pref_yen_day", "ideal_food", "ideal_elec", "ideal_loss",
        "compute_s"]


def style_of(x) -> dict:
    if isinstance(x, dict):
        return {**USUAL, **x}
    if x == "usual":
        return dict(USUAL)
    rng = random.Random(int(x) * 9973 + 5)
    return {k: rng.choice(v) for k, v in CHOICES.items()}


def apply_style(cfg, st):
    """家族の設定に、暮らし方の選び方を入れる（家族の人数・設備・好み・単価は変えない）。"""
    cfg["weekly"]["shop_days"] = SHOP[st["shop"]]
    quick = QUICK_ORDER[:max(0, 6 - st["handmade"])]
    cfg["weekly"]["dinner"] = ["out" if d == 5 else "quick" if d in quick else "handmade" for d in range(7)]
    cfg["food"]["shop_visibility"] = LOOK[st["look"]]
    cfg["food"]["charge_shortage"] = True         # 材料が足りない分は必ずお金を払う（買わない家がただで得をしないように）
    cfg["habits"] = _wrap({k: st[k] for k in ("freeze", "sale", "late_cook", "dry", "battery")})
    return cfg


def run_year(setting: dict) -> dict:
    """設定 → 1行の結果。"""
    t0 = time.perf_counter()
    s = {"style": "usual", "who": "none", "calendar": "2026", "seed": 1, "accept": 1.0, **setting}
    st = style_of(s["style"])
    if s["calendar"] == "dummy":
        cfg = load_household("family")
        w = World.generate(cfg, seed=s["seed"])
    else:
        from .real_weather import load_real, real_world
        cfg = load_real("family")
        w = real_world(cfg, s["calendar"], s["seed"])
    apply_style(cfg, st)
    cfg["ideal"]["elec_month_yen_baseline"] = 3700
    if s["who"] == "god":
        from .compare_modes import run_mode
        h, log, _ = run_mode(cfg, w, "god", god=True)
    else:
        home = s["who"] == "homeos"
        acc = at_rate(s["accept"], s["seed"]) if home and s["accept"] < 1 else None
        h, log = run(cfg, w, "homeos" if home else "baseline", 365, daily=home, accept=acc)
    r = summarize(cfg, day_table(cfg, w, h.day_rows, log, s["who"]))
    row = {"style_id": s["style"] if not isinstance(s["style"], dict) else "custom", "who": s["who"], "calendar": s["calendar"], "seed": s["seed"],
           "accept": s["accept"] if s["who"] == "homeos" else "", **st, **{k: r[k] for k in COLS if k in r},
           "pref_yen_day": round(sum(x["pref_yen"] for x in h.day_rows) / len(h.day_rows), 1)}
    row["score_day"] = round(sum(_score(cfg, x) for x in h.day_rows) / len(h.day_rows), 1)
    row["ideal_food"] = r["food_yen_month"] <= cfg.ideal.food_month_yen
    row["ideal_elec"] = r["elec_yen_month"] <= 3700 * (1 - cfg.ideal.elec_cut)
    row["ideal_loss"] = r["loss_g_person_day"] <= cfg.ideal.loss_g_person_day
    row["compute_s"] = round(time.perf_counter() - t0, 2)
    return {c: row[c] for c in COLS}


def _score(cfg, r):
    from .house import score_of
    return score_of(cfg, r)


# ---------------------------------------------------------------- 表
METRIC = [("score_day", "点数（日）", ",.0f"), ("food_yen_month", "食費（月・円）", ",.0f"), ("elec_yen_month", "電気代（月・円）", ",.0f"),
          ("chore_min_day", "家事（日・分）", ".0f"), ("loss_g_person_day", "食品ロス（1人1日・g）", ".0f")]


def rank(vals, x):
    """小さいほど良い値で、上から何%の位置か。"""
    return sum(v < x for v in vals) / len(vals)


def md_of(rows, ref, sec, n, title_cal):
    L = [f"# 暮らし方の幅: 同じ家族・同じ天気・同じ出来事で、選び方だけを変えた{n:,}通りの1年", "",
         "> **表の「Home OS」は前の選び方（engine.recommend）で動く。会議の方針で選ぶ今の Home OS（propose.py）とは別物。** 4つの家の表（four_homes.md）の数と並べない。目安。", "",
         f"ファミリー（共働き＋小学生2人）の1年を、買い物や料理などの選び方だけを乱数で変えて{n:,}通り回した。天気は{title_cal}、家族の予定と食材の出来事は種1で全員同じ。",
         "数字はすべて仮想の家のシミュレーションで、決めた仮定の中での幅。実際の家庭の上限・下限ではない。", "",
         "この比較だけの決まり: 材料が足りない分は、どんなに少しでも割高に買ったことにした（ほかの表のファミリーは、朝と昼の不足と、夕食の3割までの不足にお金がかからない）。そのため、ほかの表の数字とは少し違う。", "",
         "## 変えたもの", "", "| 選び方 | 選べるもの（太字が今までどおり） | 根拠 |", "|---|---|---|"]
    for k, vs in CHOICES.items():
        L.append(f"| {JA[k][0]} | " + "／".join(f"**{JA[k][1](v)}**" if v == USUAL[k] else JA[k][1](v) for v in vs) + f" | {SRC[k]} |")
    L += ["", "## 分布（小さいほど良い）", "", "| | いちばん良い | 上から1割 | まん中 | 下から1割 | いちばん悪い | 今までどおり | Home OS | 神さま |", "|---|--:|--:|--:|--:|--:|--:|--:|--:|"]
    for k, ja, f in METRIC:
        v = sorted(r[k] for r in rows)
        q = lambda p: v[min(len(v) - 1, int(p * len(v)))]      # noqa: E731
        cell = lambda w: f"{ref[w][k]:{f}}（上から{rank(v, ref[w][k]):.0%}）"      # noqa: E731
        L.append(f"| {ja} | {v[0]:{f}} | {q(.1):{f}} | {q(.5):{f}} | {q(.9):{f}} | {v[-1]:{f}} | {cell('none')} | {cell('homeos')} | {cell('god')} |")
    L += ["", "「上から何%」は、それより良い暮らし方が全体の何%あったか。Home OS と神さまは、今までどおりの暮らし方のまま、場面ごとの勧めに従った1年。"
          "神さまは、同じ行動の中から本当の未来を見て選ぶ上限で、買い物の回数や手作りの回数は変えない。だから分布のいちばん上にはならない。", "",
          "理想に届いた暮らし方の割合: " + "、".join(f"{ja} {sum(r[k] for r in rows) / n:.0%}" for k, ja in (("ideal_food", "食費 9.2万円以下"), ("ideal_elec", "電気代 3,589円以下"), ("ideal_loss", "食品ロス 45g以下"))) + "。", "",
          "## 点数の上位1割と下位1割で、選び方の何が違ったか", "", "| 選び方 | 上位1割で多いもの | 下位1割で多いもの | 点数への効き目（まん中の差の最大・日） |", "|---|---|---|--:|"]
    s = sorted(rows, key=lambda r: r["score_day"])
    top, bot = s[:n // 10], s[-(n // 10):]
    eff = []
    for k, vs in CHOICES.items():
        def most(g):
            c = sorted(((sum(r[k] == v for r in g) / len(g), i, v) for i, v in enumerate(vs)), reverse=True)
            return "、".join(f"{JA[k][1](v)} {p:.0%}" for p, _, v in c[:2])
        med = []
        for v in vs:
            x = sorted(r["score_day"] for r in rows if r[k] == v)
            med.append((x[len(x) // 2], v))
        lo, hi = min(med, key=lambda t: t[0]), max(med, key=lambda t: t[0])
        eff.append((hi[0] - lo[0], f"| {JA[k][0]} | {most(top)} | {most(bot)} | {hi[0] - lo[0]:,.0f}点（{JA[k][1](lo[1])} が良く、{JA[k][1](hi[1])} が悪い） |"))
    L += [e for _, e in sorted(eff, key=lambda t: -t[0])]
    L += ["", f"1通り（提案なし）の計算は平均{sec:.2f}秒。Home OS は{ref['homeos']['compute_s']:.0f}秒、神さまは{ref['god']['compute_s']:.0f}秒（PCの1コア）。", ""]
    return L


def main(argv=None):
    ap = argparse.ArgumentParser(description="暮らし方の幅")
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--calendar", default="2026", choices=["dummy", "2025", "2026"])
    a = ap.parse_args(argv)
    base = {"calendar": a.calendar, "seed": 1}
    jobs = [{**base, "style": i} for i in range(a.n)] + [{**base, "style": "usual", "who": w} for w in ("none", "homeos", "god")]
    t0 = time.perf_counter()
    with ProcessPoolExecutor(min(8, os.cpu_count() or 1)) as ex:
        res = list(ex.map(run_year, jobs, chunksize=4))
    rows, ref = res[:a.n], {r["who"]: r for r in res[a.n:]}
    sec = sum(r["compute_s"] for r in rows) / a.n
    print(f"{a.n}通り: 1通り平均{sec:.2f}秒（最長{max(r['compute_s'] for r in rows):.2f}）、全体{time.perf_counter() - t0:.0f}秒")
    for r in ref.values():
        print(r)
    if a.n < 200:
        return
    write_csv(OUT / "lifestyles.csv", res, COLS)
    from .real_weather import PERIOD_JA
    md = md_of(rows, ref, sec, a.n, "ダミー" if a.calendar == "dummy" else "東京の実データ " + PERIOD_JA[a.calendar])
    note = OUT.parent / "homeos" / "lifestyles_notes.md"
    if note.exists():
        md += [note.read_text(encoding="utf-8").strip()]
    (OUT / "lifestyles.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()

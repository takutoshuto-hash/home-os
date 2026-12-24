"""3つの家族（ファミリー・独身・老夫婦）を、同じエンジン・同じ暦（天気）で1年ずつ回して並べる。

  python -m homeos.compare_households --seeds 1 2 3
  → out/single/seed<N>/・out/elderly/seed<N>/（year と同じ CSV）と out/compare_households.md・.csv

ファミリーは out/seed<N>/summary.json を読む（compare_seeds で作ったもの）。--family で作り直す。
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

from .config import load_household
from .scenes import TITLES
from .year import main as year_main, write_csv

ROOT = Path(__file__).resolve().parents[1]
HH = [("family", "ファミリー"), ("single", "独身"), ("elderly", "老夫婦")]
ROWS = [("電気代（月・円）", "elec_yen_month"), ("食費（月・円）", "food_yen_month"),
        ("家事（日・分）", "chore_min_day"), ("買い物（日・分）", "shopping_min_day"),
        ("食品ロス（人・日・g）", "loss_g_person_day"), ("洗濯物が濡れた日（年）", "wet_days"),
        ("点数（日）", "score_day"), ("あるあるの場面（年）", "scenes")]
SETTING = [
    ("人数", "4人（共働きの夫婦＋小学生2人）", "1人（家事をあまりしない会社員の男性）", "2人（2人とも無職）"),
    ("住まい・設備", "戸建・太陽光5kW＋蓄電池6kWh・乾燥機あり", "集合住宅・太陽光と蓄電池なし・乾燥機なし", "戸建・太陽光と蓄電池なし・乾燥機なし"),
    ("日中", "夫婦は仕事、子は学校", "仕事（帰りは正規職員の分布）", "2人とも家"),
    ("好み", "手作りが好き・外干しが好き", "平日夜は弁当・惣菜が中心。自炊を週3回に増やしたい", "歩いて週3回買い物・手作り"),
    ("その家だけの場面", "子の発熱・パパとママの遅い帰り・蓄電池", "急な飲み会・残業で夕食がいらない、帰りに合う簡単なレシピ（毎日のことなので、場面の回数には入れない）", "子や孫が急に夕食に来る"),
]


def _dir(hh, s):
    return ROOT / "out" / (f"seed{s}" if hh == "family" else f"{hh}/seed{s}")


def _scenes(hh, s):
    p = _dir(hh, s) / "scenes_homeos.csv"
    with open(p, encoding="utf-8-sig") as f:
        return [r for r in csv.DictReader(f) if r["no"] != "0"]


def _ideal(hh, r):
    cfg = load_household(hh)
    i = cfg.ideal
    elec = i.get("elec_month_yen") or round(r["ideal_per_day"]["elec_yen"] * 365 / 12)
    return {"elec_yen_month": elec, "food_yen_month": i.food_month_yen,
            "chore_min_day": i.chore_min_day, "loss_g_person_day": i.loss_g_person_day}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    ap.add_argument("--family", action="store_true", help="ファミリーも回し直す")
    ap.add_argument("--table-only", action="store_true", help="1年は回さず、out/ の結果から表だけ作る")
    a = ap.parse_args(argv)
    res = defaultdict(dict)
    for hh, _ in HH:
        for s in a.seeds:
            if (hh == "family" and not a.family) or a.table_only:
                res[hh][s] = json.loads((_dir(hh, s) / "summary.json").read_text(encoding="utf-8"))
                continue
            print(f"== {hh} seed {s}", flush=True)
            res[hh][s] = year_main(["--household", hh, "--seed", str(s)] + (["--new-scenes"] if hh == "single" else []))
    seeds = a.seeds
    sl = "／".join(str(s) for s in seeds)
    md = ["# 3つの家族の比較（同じ仕組み・同じ暦）", "",
          "エンジン・場面の見つけ方・点数の付け方は同じで、家族の設定ファイル（family.json／single.json／elderly.json）だけを変えた。"
          "天気と予報は3つの家族で同じ暦（同じ seed なら同じ雨の日）。人の予定と食材の出来事は家族ごとに引いた。"
          "数字はすべて仮想の家のシミュレーション。料金は架空の時間帯別料金表。", "",
          "| | ファミリー | 独身 | 老夫婦 |", "|---|---|---|---|"]
    md += [f"| {r[0]} | {r[1]} | {r[2]} | {r[3]} |" for r in SETTING]
    csv_rows = []
    for hh, name in HH:
        ideal = _ideal(hh, res[hh][seeds[0]])
        md += ["", f"## {name}（暦 seed {sl}）", "",
               f"| | 提案なし（{sl}） | Home OS（{sl}） | 理想 |", "|---|--:|--:|--:|"]
        for label, k in ROWS:
            b = [res[hh][s]["baseline"][k] for s in seeds]
            h = [res[hh][s]["homeos"][k] for s in seeds]
            fmt = (lambda v: f"{v:,}") if isinstance(b[0], int) else (lambda v: f"{v:,.1f}")
            iv = ideal.get(k)
            md.append(f"| {label} | {'／'.join(fmt(v) for v in b)} | {'／'.join(fmt(v) for v in h)} | "
                      f"{'' if iv is None else format(iv, ',')} |")
            for s, bv, hv in zip(seeds, b, h):
                csv_rows.append({"household": hh, "seed": s, "item": label, "key": k, "baseline": bv, "homeos": hv,
                                 "ideal": "" if iv is None else iv})
        d = [res[hh][s]["homeos"]["score_day"] - res[hh][s]["baseline"]["score_day"] for s in seeds]
        md += ["", f"点数（日・小さいほど良い）の差 Home OS−提案なし: {'／'.join(f'{x:+,}' for x in d)}。"
               f"Home OS が勧めを変えた場面: {'／'.join(str(res[hh][s]['homeos'].get('changed', '')) for s in seeds)} 件／年。"]
    md += ["", "独身の Home OS には、平日の夕食の簡単なレシピが入っている。独身の点数には「自炊を増やしたい」という好み（1回100円・週3回まで）も入る。"
           "重みを0にした結果は [compare_single_cook.md](compare_single_cook.md)。"]
    md += recommend_tables(seeds)
    (ROOT / "out" / "compare_households.md").write_text("\n".join(md), encoding="utf-8")
    write_csv(ROOT / "out" / "compare_households.csv", csv_rows)
    print("\n".join(md))


def recommend_tables(seeds):
    """同じ仕組みでも勧めることが違う、を見せる表。"""
    logs = {hh: {s: _scenes(hh, s) for s in seeds} for hh, _ in HH}
    md = ["", "## 同じ仕組みでも、勧めることが違う", "",
          f"### 場面ごとの「いちばん多い勧め」（3つの暦 {len(seeds)}年分の合計）", "",
          "| 場面 | ファミリー | 独身 | 老夫婦 |", "|---|---|---|---|"]
    kinds = ["rain", "food_sale", "food_spoil", "fever", "late", "late_mama", "battery", "drink", "guests"]
    for k in kinds:
        cells = []
        for hh, _ in HH:
            rows = [r for s in seeds for r in logs[hh][s] if r["scene"] == k]
            if not rows:
                cells.append("（起きない）")
                continue
            c = Counter((r["action"], r["label"]) for r in rows)
            (act, lab), n = c.most_common(1)[0]
            changed = sum(1 for r in rows if r["action"] != "keep")
            cells.append(f"{len(rows)}回。{lab}（{round(n / len(rows) * 100)}%）。このまま以外 {round(changed / len(rows) * 100)}%")
        md.append(f"| {TITLES[k]} | " + " | ".join(cells) + " |")
    # 同じ雨の日
    md += ["", "### 同じ雨の日に、それぞれ何を勧めたか", "",
           "天気は同じ暦なので、同じ日付なら同じ空。ファミリーで雨の場面が出た日のうち、ほかの家族でも場面が出た日（なければ理由）を並べた。", "",
           "| 日付（暦） | ファミリー | 独身 | 老夫婦 |", "|---|---|---|---|"]
    lines = []
    for s in seeds:
        by = {hh: {r["date"]: r for r in logs[hh][s] if r["scene"] == "rain"} for hh, _ in HH}
        for date, fr in by["family"].items():
            cells, hit = [], 0
            for hh, _ in HH:
                r = by[hh].get(date)
                if r:
                    hit += 1
                    cells.append(f"{r['time']} {r['label']}")
                else:
                    cells.append(_why_no_rain(hh, date))
            lines.append((hit, f"| {date}（{s}） | " + " | ".join(cells) + " |"))
    lines.sort(key=lambda x: -x[0])
    md += [l for _, l in lines[:10]]
    md += ["", "- 老夫婦は家にいるので、雨の前に「今すぐ取り込んで部屋干し」ができる（Home OS ありの1年で濡れた日は0）。",
           "- ファミリーは平日の昼にだれも家にいないので、「帰ってから取り込む」しかない日が多い。上の子が帰る前に降る日や、ママが早く帰るほどではない日。",
           "- 独身は洗濯が水・土だけ。平日は家にだれもいないので打つ手がなく、場面にしない（濡れた日は提案なしと同じ）。"]
    return md


def _why_no_rain(hh, date):
    import datetime as dt
    wd = dt.date.fromisoformat(date).weekday()
    cfg = load_household(hh)
    days = cfg.weekly.get("wash_days")
    if days is not None and wd not in days:
        return "場面なし（洗濯しない日）"
    return "場面なし（打つ手がない・予報が変わったときに外干しでない）"


if __name__ == "__main__":
    main()

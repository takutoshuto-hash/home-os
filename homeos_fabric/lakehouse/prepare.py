"""homeos/out の1年分の CSV を、Lakehouse lh_homeos に載せる形（表ごとに1つの CSV）にまとめる。

  python lakehouse/prepare.py            # → lakehouse/upload/*.csv（UTF-8・BOM なし・見出しは英数字）

家族の種類（household: family／single／elderly）、暦（seed）、暮らし方（mode）を列にして縦に積む。Lakehouse では1つのフォルダ Files/homeos/ に置き、
「テーブルに読み込む」（Load to Tables）か、ノートブック（load_tables.py）で Delta の表にする。表の形は schema.md。
homeos/out は読むだけで、書き換えない。
"""
import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parents[1] / "homeos" / "out"
UP = HERE / "upload"
MODES = ("baseline", "careful", "homeos", "careful_homeos")
MODE_JA = {"baseline": "今までどおり", "careful": "しっかり者", "homeos": "Home OS", "careful_homeos": "しっかり者＋Home OS"}
SCENE_JA = {"daily": "今日の段取り", "rain": "外干しのあと雨予報", "fever": "子どもの発熱", "late": "パパが遅い",
            "late_mama": "ママが遅い", "food_spoil": "野菜が早く傷む", "food_sale": "特売で買いすぎ",
            "battery": "曇りで蓄電池不足", "drink": "急な飲み会・残業", "guests": "子や孫が夕食に来る"}


def read(p):
    with open(p, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write(name, rows, cols):
    UP.mkdir(exist_ok=True)
    with open(UP / name, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    print(f"{name}: {len(rows)} 行")


HOUSEHOLDS = {"family": "ファミリー", "single": "独身", "elderly": "老夫婦"}


def household_dirs():
    """(家族, 暦, フォルダ)。ファミリーは out/seed<N>、独身・老夫婦は out/<家族>/seed<N>。"""
    out = []
    for hh in HOUSEHOLDS:
        base = OUT if hh == "family" else OUT / hh
        for p in sorted(base.glob("seed*")):
            if p.is_dir() and p.name[4:].isdigit():
                out.append((hh, int(p.name[4:]), p))
    return out


def cols_of(rows, first):
    cols = list(first)
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    return cols


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    daily, scenes, truth, months, summ = [], [], [], [], []
    for hh, s, d in household_dirs():
        key = {"household": hh, "household_ja": HOUSEHOLDS[hh], "seed": s}
        for m in MODES:
            if (d / f"daily_{m}.csv").exists():
                for r in read(d / f"daily_{m}.csv"):
                    daily.append({**key, "mode_ja": MODE_JA[m], **r, "mode": m})
        for m in ("baseline", "homeos"):
            if (d / f"scenes_{m}.csv").exists():
                for r in read(d / f"scenes_{m}.csv"):
                    scenes.append({**key, "mode": m, "scene_ja": SCENE_JA.get(r["scene"], r["scene"]), **r})
        for r in read(d / "truth.csv"):
            truth.append({**key, **r})
        if (d / "monthly_compare.csv").exists():
            for r in read(d / "monthly_compare.csv"):
                months.append({**key, **r})
        js = json.loads((d / "summary.json").read_text(encoding="utf-8"))
        for m, v in js.items():
            if isinstance(v, dict) and m in MODES:
                summ.append({**key, "mode": m, "mode_ja": MODE_JA[m], **{k: v.get(k) for k in SUMMARY_COLS}})
    k3 = ["household", "household_ja", "seed"]
    write("daily.csv", daily, cols_of(daily, k3 + ["mode", "mode_ja"]))
    write("scenes.csv", scenes, k3 + ["mode", "day", "date", "time", "no", "scene", "scene_ja", "action", "label",
                                      "options", "gain_yen", "win_rate", "compute_s", "message"])
    write("truth.csv", truth, cols_of(truth, k3))
    write("monthly_compare.csv", months, cols_of(months, k3))
    write("summary.csv", summ, k3 + ["mode", "mode_ja"] + SUMMARY_COLS)


SUMMARY_COLS = ["days", "elec_yen_month", "food_yen_month", "chore_min_day", "shopping_min_day", "loss_g_person_day",
                "wet_days", "dryer_days", "quick_dinners", "score_day", "scenes", "changed"]

if __name__ == "__main__":
    main()

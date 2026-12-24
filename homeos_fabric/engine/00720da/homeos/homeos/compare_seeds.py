"""暦（seed）を変えて1年の比較を何回か回し、比較表を out/ に出す。

  python -m homeos.compare_seeds --seeds 1 2 3
  → out/seed<N>/（year と同じ CSV）と out/compare_seeds.md・out/compare_seeds.csv
"""
from __future__ import annotations

import argparse
from pathlib import Path

from .year import main as year_main, write_csv

ROWS = [("電気代（月・円）", "elec_yen_month"), ("食費（月・円）", "food_yen_month"),
        ("家事（日・分）", "chore_min_day"), ("買い物（日・分）", "shopping_min_day"),
        ("食品ロス（人・日・g）", "loss_g_person_day"), ("洗濯物が濡れた日（年）", "wet_days"),
        ("点数（日）", "score_day"), ("あるあるの場面（年）", "scenes")]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    a = ap.parse_args(argv)
    out = Path(__file__).resolve().parents[1] / "out"
    res = {}
    for s in a.seeds:
        print(f"== seed {s}", flush=True)
        res[s] = year_main(["--seed", str(s), "--careful"])
    md = ["# 1年の比較（今までどおり／しっかり者／Home OS、同じ暦）", "",
          "暦（天気・出来事）を変えた年ごとに、同じ暦で4つの暮らし方を1年ずつ回した結果。数字はすべて仮想の家のシミュレーション。", "",
          "- **今までどおり**: 提案なし。買い物のとき在庫の6割しか数えず（忘れる）、パックは切り上げで買う。",
          "- **しっかり者**: 提案なし。在庫を全部数え、期限までに使える分を引いて、ちょうどのパック数で買う。",
          "- **Home OS**: 今までどおりの家族が、あるある5場面の提案と毎朝の「今日の段取り（蓄電池）」を選ぶ。",
          "- **しっかり者＋Home OS**: しっかり者の家族が、Home OS の提案を選ぶ（得の内訳を見るため）。", ""]
    csv_rows = []
    cols = [("baseline", "今までどおり"), ("careful", "しっかり者"), ("homeos", "Home OS"), ("careful_homeos", "しっかり者＋Home OS")]
    for s, r in res.items():
        ideal = r["ideal_per_day"]
        ideal_vals = {"elec_yen_month": round(ideal["elec_yen"] * 365 / 12), "food_yen_month": 92000,
                      "chore_min_day": ideal["chore_min"], "loss_g_person_day": ideal["loss_g"] / 4}
        md += [f"## 暦 seed={s}", "", "| | " + " | ".join(n for _, n in cols) + " | 理想 |",
               "|---|" + "--:|" * (len(cols) + 1)]
        for name, k in ROWS:
            vals = [r[m][k] for m, _ in cols]
            fmt = ",.0f" if isinstance(vals[0], int) else ",.1f"
            iv = ideal_vals.get(k, "")
            md.append(f"| {name} | " + " | ".join(format(v, fmt) for v in vals)
                      + f" | {format(iv, fmt) if iv != '' else ''} |")
            csv_rows.append({"seed": s, "item": name, "key": k, **{m: r[m][k] for m, _ in cols}, "ideal": iv})
        b, c, h, ch = (r[m]["score_day"] for m, _ in cols)
        md += ["", f"点数（日・小さいほど良い）の差: 今までどおり→Home OS {h - b:+,}、うち「うっかりを防ぐ分」の目安は "
               f"今までどおり→しっかり者 {c - b:+,}、「未来を見て選ぶ分」の目安は しっかり者→しっかり者＋Home OS {ch - c:+,}。", ""]
    (out / "compare_seeds.md").write_text("\n".join(md), encoding="utf-8")
    write_csv(out / "compare_seeds.csv", csv_rows)
    print("\n".join(md))


if __name__ == "__main__":
    main()

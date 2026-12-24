"""P の表 → out/outcomes_P/P.md（数は paths.py の csv）。結論・良い悪いは書かない。"""
from __future__ import annotations

import csv
from collections import defaultdict
from statistics import mean, median

from . import variants
from .paths import DIR, MODES

HJ = {"base": "よくある家族", **{k: v[0] for k, v in variants.A.items()}, "single": "独身", "elderly": "老夫婦"}
MJ = {k: v["label"] for k, v in MODES.items()}
TC = list(dict.fromkeys(t["col"] for m in MODES.values() for t in m["targets"]))
CJ = {"time": "家事と買い物の時間（週・分）", "off_after21": "土日の21時より後の家事（週・分）", "kid_avg": "子どもとの時間（仕事の日1日・分）", "no_handmade": "手作りでない日（週）", "food": "食費（週・円）", "after21_days": "21時より後に家事がある日（週）", "paid": "払ったお金（週・円）",
      "elec": "電気代（週・円）", "after21": "21時より後の家事（週・分）", "off_chore": "土日の家事（週・分。前の日から回ってきた分を含む）", "off_kid_min": "土日の子どもとの時間（週・分）", "loss_g": "食品ロス（週・g）",
      "broken": "守る条件の破り（週）", "shop_days": "買い物に出た日（週）", "shortage_g": "足りなかった量（週・g）", "stock": "在庫の値段の変わり（週・円）", "early": "パパが早く帰った日（週）"}
LJ = {"shop": "買い物 週{}回", "look": "冷蔵庫を{}", "freeze": "冷凍 {}", "sale": "特売 {}", "handmade": "手作り 週{}回", "late_cook": "遅くても作る", "dry": "洗濯物 {}", "battery": "蓄電池 {}",
      "prom": "約束（{}）", "oshop": "{}", "early": "パパが早く帰る", "sat": "土曜まで回す"}
VJ = {"guess": "ほとんど見ない", "count": "全部数える", "sale": "特売の半分", "meat": "肉も", "skip": "買わない", "buy_less": "買って次を減らす", "indoor": "いつも部屋干し", "dryer": "いつも乾燥機",
      "no_night": "夜中は使わない", "evening": "夕方だけ", "night_full": "毎晩満タン", "kid_short": "子どもとの時間", "no_handmade": "手作りでない日", "yen": "お金", "after21": "21時より後の家事",
      "shop:bulk": "まとめ買い", "shop:none": "コンビニだけ", "shop:net17": "ネットスーパー17時"}


def rd(n):
    with open(DIR / n, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def path_ja(p):
    if p == "今までどおり":
        return "変えない"
    out = []
    for x in p.split(" ＋ "):
        k, v = x.split("=", 1)
        out.append(LJ[k].format(VJ.get(v, v)) if "{}" in LJ[k] else LJ[k])
    return "＋".join(out)


def f(v, c):
    v = float(v)
    return f"{v:,.0f}" if c in ("food", "paid", "elec", "stock", "loss_g", "shortage_g") else f"{v:.1f}" if c in ("kid_avg", "after21", "off_chore", "off_kid_min") else f"{v:.2f}"


def d(r, a, b, c):
    x = float(r[f"{a}_{c}"]) - float(r[f"{b}_{c}"])
    s = f(abs(x), c)
    return "0" if s.strip("0.,") == "" else ("+" if x > 0 else "−") + s


def tgt(r, pre, mode):
    return "・".join(f(r[f"{pre}_{t['col']}"], t["col"]) for t in MODES[mode]["targets"])


def main():
    P = rd("paths.csv")
    L = ["## P. 目標から逆に道を出す（開発用の種11〜15。計画の8章、回す前に書いた決め方のまま）", "",
         "習慣8つ・約束・O の行動5つから4つまでを組み合わせ、1年続けた家で回した。選ぶ年（F1＝2025の暦、F2＝2026の暦の5年）で道を選び、もう一方の暦の5年で確かめた。数は1週間あたり（子どもとの時間は仕事の日1日あたり）の、5年の平均。",
         "「足りない分」は、目標に届かない分を幅で割って足したもの（0＝届いた）。「引き換え」は、目標にしていない数が悪くなった分を幅で割って足したもの（計画の8章の幅）。", ""]
    U = {}
    for r in P:
        U[r["house"], r["fold"]] = r
    L += ["### 今までどおりの家（目標にした数。選ぶ年 F1＝2025の暦／F2＝2026の暦）", "", "| 家 | " + " | ".join(CJ[c] for c in TC) + " |", "|---|" + "--:|" * len(TC)]
    for h in dict.fromkeys(r["house"] for r in P):
        a, b = U[h, "F1"], U[h, "F2"]
        L.append(f"| {HJ[h]} | " + " | ".join(f"{f(a['usual_sel_' + c], c)}／{f(b['usual_sel_' + c], c)}" for c in TC) + " |")
    L += ["", "目標（`homeos/paths_targets.json`）: " + "・".join(MJ.values()) + "。「週◯減らす」は、その家の今までどおり（選ぶ年・確かめる年それぞれ）からの差。", ""]
    # 届いたかの数
    L += ["### 届いたか（家9つ × 年の分け方2つ ＝ 18 のうち）", "", "| 目標 | パパが早く帰る | 選び方 | 見込みで届く | 選ぶ年の実際で届く | 確かめる年で届く | 確かめる年の5年のうち届いた年（平均） |", "|---|---|---|--:|--:|--:|--:|"]
    G = defaultdict(list)
    for r in P:
        G[r["mode"], r["papa"], r["how"]].append(r)
    for (m, p, how), X in G.items():
        L.append(f"| {MJ[m]} | {p} | {how} | {sum(float(x['short_pred']) == 0 for x in X)} | {sum(float(x['short_sel']) == 0 for x in X)} | {sum(float(x['short_ver']) == 0 for x in X)} | {mean(int(x['reach_ver_years']) for x in X):.1f} |")
    # 道ごと
    for m in MODES:
        L += ["", f"### 目標: {MJ[m]}", "",
              "目標の数は「今までどおり → 確かめる年の実際」。差は確かめる年の、今までどおりとの差。数えていないもの: パパが早く帰った日・土日の家事（分）・在庫の値段の変わり・買い物に出た日・足りなかった量。", "",
              "| 家 | パパ | 分け方 | 選び方 | 道 | 足りない分（見込み／選ぶ年／確かめる年） | 引き換え（同） | 目標の数 | 払ったお金 | 家事と買い物の時間（分） | 21時より後の家事（分） | 子どもとの時間 | 手作りでない日 | **パパが早く帰った日** | **土日の家事（分）** | **土日の21時より後（分）** | 在庫 | 買い物に出た日 | 足りなかった量（g） |",
              "|---|---|---|---|---|---|---|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|"]
        for r in P:
            if r["mode"] != m:
                continue
            L.append(f"| {HJ[r['house']]} | {r['papa']} | {r['fold']} | {r['how'].replace('で選んだ道', '')} | {path_ja(r['path'])} | {r['short_pred']}／{r['short_sel']}／{r['short_ver']} | {r['cost_pred']}／{r['cost_sel']}／{r['cost_ver']} | "
                     f"{tgt(r, 'usual_ver', m)} → {tgt(r, 'ver', m)} | {d(r, 'ver', 'usual_ver', 'paid')} | {d(r, 'ver', 'usual_ver', 'time')} | {d(r, 'ver', 'usual_ver', 'after21')} | {d(r, 'ver', 'usual_ver', 'kid_avg')} | {d(r, 'ver', 'usual_ver', 'no_handmade')} | "
                     f"{f(r['ver_early'], 'early')} | {d(r, 'ver', 'usual_ver', 'off_chore')} | {d(r, 'ver', 'usual_ver', 'off_after21')} | {d(r, 'ver', 'usual_ver', 'stock')} | {d(r, 'ver', 'usual_ver', 'shop_days')} | {d(r, 'ver', 'usual_ver', 'shortage_g')} |")
    # 見込みと実際のずれ
    L += ["", "### 見込み（1つずつ入れた差の足し算）と、組み合わせて続けた実際のずれ（選ぶ年。見込みで選んだ道、変えるものが2つ以上のもの）", "",
          "| 数 | 道の数 | 見込みの差のまん中 | 実際の差のまん中 | 実際 ÷ 見込み（まん中） | 実際が見込みより小さかった道 |", "|---|--:|--:|--:|--:|--:|"]
    X = [r for r in P if r["how"] == "見込みで選んだ道" and int(r["n"]) >= 2]
    seen = {}
    for r in X:
        seen.setdefault((r["house"], r["fold"], r["path"]), r)
    X = list(seen.values())
    for c in ("kid_avg", "no_handmade", "food", "after21_days", "paid", "time", "after21", "off_chore"):
        pr = [float(r["pred_" + c]) - float(r["usual_sel_" + c]) for r in X]
        ac = [float(r["sel_" + c]) - float(r["usual_sel_" + c]) for r in X]
        ratio = [a / p for a, p in zip(ac, pr) if abs(p) > 1e-9]
        L.append(f"| {CJ[c]} | {len(X)} | {median(pr):,.2f} | {median(ac):,.2f} | {median(ratio):.2f} | {sum(abs(a) < abs(p) for a, p in zip(ac, pr))} |" if ratio else f"| {CJ[c]} | {len(X)} | – | – | – | – |")
    S = rd("ledger_sum.csv")
    L += ["", "### 約束1つだけの家: 台帳の足し算と、続けた実際（選ぶ年、1年ごと。N と同じ比べ方）", "", "| 約束の目標 | 年の数 | 台帳の足し算（まん中） | 続けた実際（まん中） | 実際 ÷ 足し算（全部の年の合計） |", "|---|--:|--:|--:|--:|"]
    for g in ("kid_short", "no_handmade", "yen", "after21"):
        Y = [r for r in S if r["goal"] == g]
        L.append(f"| {VJ[g]} | {len(Y)} | {median(float(r['ledger_sum']) for r in Y):,.1f} | {median(float(r['real']) for r in Y):,.1f} | {sum(float(r['real']) for r in Y) / sum(float(r['ledger_sum']) for r in Y):.2f} |")
    O = rd("others.csv")
    L += ["", "### 独身・老夫婦（約束だけ。目標ごとに、選ぶ年でいちばん良い約束の組を選び、確かめる年で回した）", "",
          "| 家 | 目標（幅） | 分け方 | 今までどおり → 選ぶ年の実際 | 今までどおり → 確かめる年の実際 | 引き換え（選ぶ年／確かめる年） | 払ったお金の差（確かめる年） |", "|---|---|---|---|---|---|--:|"]
    for r in O:
        L.append(f"| {HJ[r['house']]} | {r['goal']}（{r['width']}） | {r['fold']} | {float(r['usual_sel']):,.2f} → {float(r['sel']):,.2f} | {float(r['usual_ver']):,.2f} → {float(r['ver']):,.2f} | {r['cost_sel']}／{r['cost_ver']} | {float(r['dver_paid']):+,.0f} |")
    L += ["", "### 読むときの注意", "",
          "- 道は、決めた決まり（足りない分 → 引き換え → 変える数）で1つ選んだもの。引き換えの幅の重みは決めうちで、ほかの重みなら別の道になりうる。",
          "- 見込みは、1つだけ入れた家の差の足し算。習慣どうしや、習慣と約束の重なりは入っていない。",
          "- 「パパが早く帰る」の負担（仕事を切り上げること）は、どの数にも入っていない。早く帰った日の数だけを出した。土日の家事は引き換えに入れたが、目標の4つには入っていない。",
          "- 約束は、その家の台帳（N の家8条件は N の台帳、よくある家族は台帳の10年）の選ぶ年で選んだ。O の行動は、約束と同じ場面では約束が使っていない分野にだけ入る。",
          "- 種の番号は選ぶ年と確かめる年で同じ（暦が違うので、出来事の日は違う）。",
          "- 習慣は lifestyles の作り（買い物の回数を変えると、買い物の曜日も決まった並びになる）。"]
    (DIR / "P.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print(len(L), "行 →", DIR / "P.md")


if __name__ == "__main__":
    main()

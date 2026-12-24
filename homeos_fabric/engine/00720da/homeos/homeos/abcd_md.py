"""A〜D の表 → out/outcomes_ABCD/ABCD.md。結論・良い悪いは書かない。"""
from __future__ import annotations

import csv
from collections import defaultdict
from statistics import median

from .abcd import DIR, PRICES, WID
from .paths_md import HJ, path_ja

KJ = {"A": "A 今までどおり", "B": "B 別々に良くする", "C": "C 家全体で決める", "D": "D C＋その場で計算し直す"}
M = {"time": "人の時間（家事＋買い物、週・分）", "paid": "払ったお金（週・円）", "loss_g": "捨てた食材（週・g）"}


def rd(n):
    with open(DIR / n, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def main():
    Y, CH = rd("years.csv"), rd("choices.csv")
    X = defaultdict(dict)
    for r in Y:
        X[r["house"], r["fold"], int(r["price"])][r["kind"]] = {k: float(v) for k, v in r.items() if k not in ("house", "fold", "price", "kind")}
    L = ["## A〜D: 別々に良くする家と、家全体で決める家（開発用の種11〜15。決め方は計画の8章、回す前に書いた）", "",
         "家9つ × 年の分け方2つ（決めた暦と別の暦の5年で測った）× 1時間の値段3つ。差は A（今までどおり）との差、1週間あたり。B は値段によらず同じ。", ""]
    L += ["### まとめ（18の家と分け方の、差のまん中［いちばん小さい〜大きい］）", "", "| 1時間の値段 | 家 | " + " | ".join(M.values()) + " |", "|---|---|---|---|---|"]
    for p in PRICES:
        for k in "BCD":
            cells = []
            for m in M:
                v = sorted(x[k][m] - x["A"][m] for (h, f, pp), x in X.items() if pp == p)
                cells.append(f"{median(v):+,.0f}［{v[0]:+,.0f}〜{v[-1]:+,.0f}］")
            L.append(f"| {p:,}円 | {KJ[k]} | " + " | ".join(cells) + " |")
    L += ["", "### D − C（その場の計算し直しの上乗せ）", "", "| 1時間の値段 | " + " | ".join(M.values()) + " | 幅より良い／幅の中／幅より悪い（時間・お金・捨てた食材） |", "|---|---|---|---|---|"]
    for p in PRICES:
        cells, cnt = [], []
        for m in M:
            v = sorted(x["D"][m] - x["C"][m] for (h, f, pp), x in X.items() if pp == p)
            cells.append(f"{median(v):+,.1f}［{v[0]:+,.0f}〜{v[-1]:+,.0f}］")
            cnt.append(f"{sum(d < -WID[m] for d in v)}／{sum(abs(d) <= WID[m] for d in v)}／{sum(d > WID[m] for d in v)}")
        L.append(f"| {p:,}円 | " + " | ".join(cells) + " | " + "・".join(cnt) + " |")
    L += ["", "### B が C より良かった所（幅 15分・100円・100g を超えて）", "", "| 家 | 分け方 | 1時間の値段 | 数 | B − C |", "|---|---|---|---|--:|"]
    n = 0
    for (h, f, p), x in X.items():
        for m in M:
            d = x["B"][m] - x["C"][m]
            if d < -WID[m]:
                n += 1
                L.append(f"| {HJ[h]} | {f} | {p:,}円 | {M[m]} | {d:+,.0f} |")
    if not n:
        L.append("| （なし） | | | | |")
    L += ["", "### 家ごと（確かめる年の5年の平均。差は A との差）", "", "| 家 | 分け方 | 値段 | 家 | 時間 | うち買い物 | お金 | 捨てた食材 | 子どもとの時間（1日） | 21時より後の家事 | 土日の家事 | 守る条件の破り | 場面に入れた数（年） |", "|---|---|---|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|"]
    for (h, f, p), x in X.items():
        a = x["A"]
        for k in "ABCD":
            b = x[k]
            dd = lambda m, fmt="{:+,.0f}": fmt.format(b[m] - a[m]) if k != "A" else f"{a[m]:,.0f}"      # noqa: E731, B023
            L.append(f"| {HJ[h]} | {f} | {p:,} | {k} | {dd('time')} | {dd('shop_min')} | {dd('paid')} | {dd('loss_g')} | {dd('kid_avg', '{:+.1f}')} | {dd('after21')} | {dd('off_chore')} | {dd('broken', '{:+.2f}')} | {b['applied']:.0f} |")
    L += ["", "### 選んだもの（決める年で決めた）", "", "| 家 | 分け方 | 値段 | B | C | D |", "|---|---|---|---|---|---|"]
    for r in CH:
        L.append(f"| {HJ[r['house']]} | {r['fold']} | {int(r['price']):,} | {path_ja(r['B'])} | {path_ja(r['C'])} | {path_ja(r['D'].replace(' ＋ その場で計算し直す', ''))}＋その場で計算し直す |")
    L += ["", "### 読むときの注意", "",
          "- B の過程ごとの物差し（買い物と料理は食費、洗濯は電気代）と、過程の分け方は、こちらで決めたもの。",
          "- C と D は「お金＋1時間の値段×時間」を小さくするように決めた。値段を変えると選ぶものが変わる。",
          "- D の計算し直しは、エンジンがもともと持っている行動（O で足した5つは除く）から選ぶ。パパが早く帰るは、B・C・D のどれでも使わない。",
          "- 人の時間は、洗濯物の取り込みとネットスーパーの受け取りを数えていない（`out/outcomes_P/時間の数え方.md`）。土曜に回した家事は、時間の合計を変えない（土日の家事の列に出る）。"]
    (DIR / "ABCD.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print(len(L), "行 →", DIR / "ABCD.md")


if __name__ == "__main__":
    main()

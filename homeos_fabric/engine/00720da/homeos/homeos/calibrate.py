"""生かす: 見込みと結果の差を、次の見込みに戻す（計画の8章「生かす」、14章の5）。台帳だけを使う。事実だけを出す。

  python -m homeos.calibrate   → out/outcomes_cal/summary.csv・cal.md
"""
from __future__ import annotations

import csv
import gzip
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from statistics import mean

from .compare_easy import OUT
from .outcomes_table import EPS
from .propose import TOL

DIR = OUT / "outcomes_cal"
HOUSES = {"base": OUT / "outcomes", **{n: OUT / "outcomes_N" / n for n in ("A1_fixed", "A1_big", "A1_small", "A2_quick0", "A2_quick2", "A3_one", "A3_small", "A3_teen")}}
FOLDS = (("2025", "2026"), ("2026", "2025"))             # (学ぶ暦, 確かめる暦)
G = ("time", "paid")
MIN_ROWS = 20


def read(d):
    """場面 → [(行動, 部品, 実際{時間,お金}, 見込み{時間,お金}, 見込みの守る条件の破り)]、場面 → (暦, 種類)。"""
    S, info = defaultdict(list), {}
    for p in sorted(d.glob("rows-*.csv.gz")):
        cal = p.name.split("-")[1]
        with gzip.open(p, "rt", encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                k = r["action"]
                parts = () if k == "keep" else tuple(k.removeprefix("next+").split("+"))
                w = {"time": float(r["d_week_time"]), "paid": float(r["d_week_food"]) + float(r["d_week_elec"])}
                e = {"time": float(r["d_exp_time"]), "paid": float(r["d_exp_food"]) + float(r["d_exp_elec"])}
                S[r["scene"]].append((k, parts, w, e, float(r["d_exp_broken"])))
                info[r["scene"]] = (cal, r["event"])
    return S, info


def pick(rows, g, fix):
    ok = [x for x in rows if not x[4] > TOL + EPS]
    return min(ok, key=lambda x: (round(x[3][g] + fix(x, g), 6), len(x[1]), x[0].removeprefix("next+")))


def one(item):
    name, d = item
    S, info = read(d)
    out = []
    for learn, check in FOLDS:
        L = [x for s, R in S.items() if info[s][0] == learn for x in R if x[0] != "keep"]
        b1 = {g: mean(x[2][g] - x[3][g] for x in L) for g in G}
        P = defaultdict(lambda: defaultdict(list))
        for x in L:
            for q in x[1]:
                for g in G:
                    P[g][q].append((x[2][g] - x[3][g]) / len(x[1]))
        b2 = {g: {q: mean(v) for q, v in P[g].items() if len(v) >= MIN_ROWS} for g in G}
        fixes = {"直す前": lambda x, g: 0.0, "①1つの数": lambda x, g: 0.0 if x[0] == "keep" else b1[g], "②部品ごと": lambda x, g: sum(b2[g].get(q, 0.0) for q in x[1])}
        T = {s: R for s, R in S.items() if info[s][0] == check}
        weeks = 49 * 5
        for g in G:
            base = {s: pick(R, g, fixes["直す前"]) for s, R in T.items()}
            for fx, fn in fixes.items():
                pk = {s: pick(R, g, fn) for s, R in T.items()}
                allrows = [x for R in T.values() for x in R if x[0] != "keep"]
                o = {"house": name, "learn": learn, "check": check, "pick_by": g, "fix": fx, "scenes": len(T),
                     "bias_learn": round(b1[g], 2), "parts_learned": len(b2[g]),
                     "err_pick": round(mean(abs(x[2][g] - x[3][g] - fn(x, g)) for x in pk.values()), 2),
                     "err_all": round(mean(abs(x[2][g] - x[3][g] - fn(x, g)) for x in allrows), 2),
                     "bias_all": round(mean(x[2][g] - x[3][g] - fn(x, g) for x in allrows), 2),
                     "changed": sum(pk[s][0] != base[s][0] for s in T),
                     "changed_from_keep": sum(base[s][0] == "keep" and pk[s][0] != "keep" for s in T), "changed_to_keep": sum(base[s][0] != "keep" and pk[s][0] == "keep" for s in T),
                     "real_time_week": round(sum(x[2]["time"] for x in pk.values()) / weeks, 2), "real_paid_week": round(sum(x[2]["paid"] for x in pk.values()) / weeks, 1)}
                ev = defaultdict(int)
                for s in T:
                    if pk[s][0] != base[s][0]:
                        ev[info[s][1]] += 1
                o["changed_by_event"] = " ".join(f"{k}:{v}" for k, v in sorted(ev.items()))
                out.append(o)
    print(name, flush=True)
    return out


def main():
    DIR.mkdir(exist_ok=True)
    with ProcessPoolExecutor(5) as ex:
        rows = [r for R in ex.map(one, HOUSES.items()) for r in R]
    with open(DIR / "summary.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    md(rows)


def md(rows):
    from .paths_md import HJ
    GJ = {"time": "時間（分）", "paid": "お金（円）"}
    L = ["## 生かす: 見込みのくせを、次の見込みに戻す（台帳だけ。開発用の種11〜15、のべ10年・天気は2年分。決め方は計画の8章、回す前に書いた）", "",
         "学ぶ暦の5年で「実際 − 見込み」の平均を出し、もう一方の暦の5年（確かめる年）の見込みに足した。数は確かめる年のもの。差は週の終わりまでの、今のままとの差。", "",
         "### まとめ（家9つ × 分け方2つ ＝ 18 の合計・まん中）", "", "| 選ぶ物差し | 直し方 | 選んだ行動の外れ幅（まん中） | 全部の行の外れ幅（まん中） | くせ（実際 − 見込み、まん中） | 勧めが変わった場面（合計／場面の合計） | 選んだ行動の実際の差の合計の変わり（直す前との差、まん中）: 時間・お金 |", "|---|---|--:|--:|--:|--:|---|"]
    from statistics import median
    for g in G:
        for fx in ("直す前", "①1つの数", "②部品ごと"):
            X = [r for r in rows if r["pick_by"] == g and r["fix"] == fx]
            B = {(r["house"], r["learn"]): r for r in rows if r["pick_by"] == g and r["fix"] == "直す前"}
            dt = median(r["real_time_week"] - B[r["house"], r["learn"]]["real_time_week"] for r in X)
            dp = median(r["real_paid_week"] - B[r["house"], r["learn"]]["real_paid_week"] for r in X)
            L.append(f"| {GJ[g]} | {fx} | {median(r['err_pick'] for r in X):,.2f} | {median(r['err_all'] for r in X):,.2f} | {median(r['bias_all'] for r in X):+,.2f} | {sum(r['changed'] for r in X):,}／{sum(r['scenes'] for r in X):,} | {dt:+.2f}分・{dp:+,.1f}円（週） |")
    L += ["", "### 家ごと", "", "| 家 | 学ぶ→確かめる | 選ぶ物差し | 直し方 | 学んだくせ | 選んだ行動の外れ幅 | 全部の行の外れ幅 | 勧めが変わった場面 | うち「今のまま」から変わった／「今のまま」に変わった | 選んだ行動の実際の差（週）: 時間・お金 | 変わった場面の種類 |", "|---|---|---|---|--:|--:|--:|--:|---|---|---|"]
    for r in rows:
        L.append(f"| {HJ[r['house']]} | {r['learn']}→{r['check']} | {GJ[r['pick_by']]} | {r['fix']} | {r['bias_learn']:+,.2f} | {r['err_pick']:,.2f} | {r['err_all']:,.2f} | {r['changed']} | {r['changed_from_keep']}／{r['changed_to_keep']} | {r['real_time_week']:+.2f}分・{r['real_paid_week']:+,.1f}円 | {r['changed_by_event']} |")
    L += ["", "### 読むときの注意", "",
          "- 台帳の場面は、どれも今までどおりの家から見たもの。「選んだ行動の実際の差の合計」は、場面ごとの差を足したもので、続けて暮らした家の差ではない（P・N では、続けた実際は足し算の 0.9 前後だった）。",
          "- 直し方①は、今のままと「何かを変える」の間の順番しか動かさない。",
          "- 台帳のよくある家族には普通の平日の場面が入っている。N の8条件には入っていない。"]
    (DIR / "cal.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print(len(L), "行 →", DIR / "cal.md")


if __name__ == "__main__":
    main()

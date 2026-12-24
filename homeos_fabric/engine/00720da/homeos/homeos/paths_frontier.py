"""P2: 時間とお金の引き換えの線（計画の8章「時間とお金の2軸に絞る」）。事実だけを出す。

P と同じ家・組み合わせ（4つまで）・年の分け方。見込み（1つずつ入れた差の足し算）で全部の組み合わせの（時間の差, お金の差）を出し、
引き換えの線（どちらも悪くせずにもう一方を良くできないもの）を取り出して、選ぶ年と確かめる年で実際に回す。

  python -m homeos.paths_frontier   → out/outcomes_P/frontier.csv・levels.csv・P2.md
"""
from __future__ import annotations

import itertools

from .paths import DIR, FAM, FOLDS, MAXN, SHOWN, agg, jid, job_of, ledgers, levers, name, pool, promises_of, write, years_of
from .paths_md import HJ, path_ja

TIME = (30, 60, 120, 180, 240)                            # 週に○分ほしい
MONEY = (250, 500, 1000, 1500, 2000)                      # 週に○円浮かせたい
NMAX = 20


def thin(F):
    if len(F) <= NMAX:
        return F
    return [F[round(i * (len(F) - 1) / (NMAX - 1))] for i in range(NMAX)]


def main():
    D = ledgers()
    PR = {(v, f): promises_of(D[v], FOLDS[f][0]) for v in FAM for f in FOLDS}
    LV = {(v, f): levers(v, PR[v, f]) for v in FAM for f in FOLDS}
    J = [job_of(v, y, c, PR[v, f]) for v in FAM for f, (sel, ver) in FOLDS.items() for y in (*years_of(sel), *years_of(ver)) for c in [(), *[(l,) for l in LV[v, f]]]]
    R = pool(J)
    A = lambda v, f, ys, c: agg([R[jid(job_of(v, y, c, PR[v, f]))] for y in ys])      # noqa: E731
    front, levels, J2 = {}, [], []
    for v in FAM:
        for f, (sel, ver) in FOLDS.items():
            u = A(v, f, years_of(sel), ())
            d1 = {l: {c: x - u[c] for c, x in A(v, f, years_of(sel), (l,)).items() if c in u} for l in LV[v, f]}
            for papa in ("あり", "なし"):
                ls = [l for l in LV[v, f] if not (papa == "なし" and l[0] == "early")]
                C = []
                for n in range(1, MAXN + 1):
                    for c in itertools.combinations(ls, n):
                        if len({k for k, _ in c}) == n:
                            C.append((c, sum(d1[l]["time"] for l in c), sum(d1[l]["paid"] for l in c)))
                C.sort(key=lambda x: (round(x[1], 6), round(x[2], 6), len(x[0]), name(x[0])))
                F, best = [], float("inf")
                for c, dt, dp in C:
                    if dp < best - 1e-9 and (dt < -1e-9 or dp < -1e-9):
                        F.append((c, dt, dp))
                        best = dp
                F = thin(F)
                front[v, f, papa] = F
                J2 += [job_of(v, y, c, PR[v, f]) for c, _, _ in F for y in (*years_of(sel), *years_of(ver))]
                for L in TIME:
                    levels.append({"house": v, "fold": f, "papa": papa, "axis": "time", "level": L, "combos": len(C), "reach_pred": sum(dt <= -L for _, dt, _ in C)})
                for L in MONEY:
                    levels.append({"house": v, "fold": f, "papa": papa, "axis": "money", "level": L, "combos": len(C), "reach_pred": sum(dp <= -L for _, _, dp in C)})
    R.update(pool(J2))
    rows = []
    for (v, f, papa), F in front.items():
        sel, ver = FOLDS[f]
        us, uv = A(v, f, years_of(sel), ()), A(v, f, years_of(ver), ())
        for c, dt, dp in F:
            s, w = A(v, f, years_of(sel), c), A(v, f, years_of(ver), c)
            r = {"house": v, "fold": f, "papa": papa, "path": name(c), "n": len(c), "pred_time": round(dt, 1), "pred_paid": round(dp, 1),
                 "sel_time": round(s["time"] - us["time"], 1), "sel_paid": round(s["paid"] - us["paid"], 1), "ver_time": round(w["time"] - uv["time"], 1), "ver_paid": round(w["paid"] - uv["paid"], 1)}
            r["yen_per_hour_ver"] = round(r["ver_paid"] / (-r["ver_time"] / 60), 0) if r["ver_time"] < 0 and r["ver_paid"] > 0 else ""
            r.update({f"dver_{k}": round(w[k] - uv[k], 3) for k in SHOWN if k in w and k not in ("time", "paid")})
            rows.append(r)
    for x in levels:
        F = [r for r in rows if (r["house"], r["fold"], r["papa"]) == (x["house"], x["fold"], x["papa"])]
        ok = [r for r in F if (r["ver_time"] <= -x["level"] if x["axis"] == "time" else r["ver_paid"] <= -x["level"])]
        x["front"], x["front_reach_ver"] = len(F), len(ok)
        if ok:
            b = min(ok, key=lambda r: r["ver_paid"] if x["axis"] == "time" else r["ver_time"])
            x.update(best_other_ver=b["ver_paid"] if x["axis"] == "time" else b["ver_time"], best_path=b["path"], best_early=b["dver_early"])
    write(DIR / "frontier.csv", rows)
    write(DIR / "levels.csv", levels)
    md(rows, levels)


def md(rows, levels):
    L = ["## P2. 時間とお金の引き換えの線（開発用の種11〜15。決め方は計画の8章、回す前に書いた）", "",
         "時間＝家事と買い物の時間の合計（週・分）、お金＝払ったお金（食費＋電気、週・円）。差は今までどおりとの差（負＝減った）。線の道は見込みで選び、選ぶ年と確かめる年で実際に回した。",
         "だれの・どの時間帯の時間が減ったかは、この数からは言えない。", "",
         "### 届く道の数（見込みは全部の組み合わせのうち。確かめる年は線の上の道のうち）", "",
         "| 目標 | パパが早く帰る | 見込みで届く組み合わせ（家と分け方18のまん中） | 18のうち、確かめる年に線の上で届いた道がある数 | 届いた道のうち、もう一方の軸がいちばん良い値（まん中） |", "|---|---|--:|--:|--:|"]
    for ax, lv, unit, other in (("time", TIME, "分ほしい", "円"), ("money", MONEY, "円浮かせたい", "分")):
        for x in lv:
            for papa in ("あり", "なし"):
                X = [r for r in levels if r["axis"] == ax and r["level"] == x and r["papa"] == papa]
                rp = sorted(r["reach_pred"] for r in X)
                ok = sorted(r["best_other_ver"] for r in X if r["front_reach_ver"])
                L.append(f"| 週に{x:,}{unit} | {papa} | {rp[len(rp) // 2]:,}（全部で約{X[0]['combos']:,}） | {sum(bool(r['front_reach_ver']) for r in X)} | {f'{ok[len(ok) // 2]:+,.0f}{other}' if ok else '–'} |")
    L += ["", "### 線の上の道（確かめる年）", "", "| 家 | 分け方 | パパ | 道 | 時間（見込み／選ぶ年／確かめる年） | お金（同） | 1時間の値段（円） | 子どもとの時間（1日） | 21時より後の家事 | 土日の家事 | パパが早く帰った日 | 食品ロス（g） | 守る条件の破り |", "|---|---|---|---|---|---|--:|--:|--:|--:|--:|--:|--:|"]
    for r in rows:
        yph = "" if r["yen_per_hour_ver"] == "" else f"{r['yen_per_hour_ver']:,.0f}"
        L.append(f"| {HJ[r['house']]} | {r['fold']} | {r['papa']} | {path_ja(r['path'])} | {r['pred_time']:+.0f}／{r['sel_time']:+.0f}／{r['ver_time']:+.0f} | {r['pred_paid']:+,.0f}／{r['sel_paid']:+,.0f}／{r['ver_paid']:+,.0f} | {yph} | "
                 f"{r['dver_kid_avg']:+.1f} | {r['dver_after21']:+.0f} | {r['dver_off_chore']:+.0f} | {r['dver_early']:.2f} | {r['dver_loss_g']:+.0f} | {r['dver_broken']:+.2f} |")
    L += ["", "- 線は見込み（足し算）で取り出したもの。実際に回すと、線から外れる（ほかの道に負ける）ことがある。",
          "- 1時間の値段は、時間が減ってお金が増えた道だけ（確かめる年の差で計算）。",
          "- パパが早く帰る負担、土曜に回した家事の負担は、時間（家事と買い物の時間）に入っていない。土日の家事と、早く帰った日の数を横に出した。"]
    (DIR / "P2.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print(len(L), "行 →", DIR / "P2.md")


if __name__ == "__main__":
    main()

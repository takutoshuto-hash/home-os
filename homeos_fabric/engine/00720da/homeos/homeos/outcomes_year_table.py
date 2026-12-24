"""L・N・M・O のまとめと表（計画の8章「台帳をもう一度広げる」）。良い悪いは決めない。outcomes_wide_table が wide.md に差し込む。

  python -m homeos.outcomes_year_table M|O     → out/outcomes_M/cells.csv・out/outcomes_O/cells.csv ほか（台帳のまとめ）
  python -m homeos.outcomes_year_table show    → 画面に表を出す
"""
from __future__ import annotations

import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from statistics import mean, median

from . import variants
from .compare_easy import OUT
from .outcomes import GOAL, write
from .outcomes_next import EPS, Ev, load
from .outcomes_next_table import E2, MIN, NAME, NUM, W, big, n, pc, rd, show
from .outcomes_others import GJ, GOALS
from .outcomes_table import EVJ, WIDTH

WAY = ("100%", *(f"{k} {p}" for p in ("70%", "40%") for k in ("どの日も同じ", "忙しい日ほど断る", "余裕のある日ほど断る")), "断る: 家事を後ろへ", "断る: 惣菜・簡単な料理")
KIND = {"same": "いつも同じ", "calc": "その場の計算"}
CALLS = ("late", "late_mama")


def per_week(R, c):
    return sum(r[c] or 0 for r in R) / sum(r["weeks"] for r in R)      # 空欄は、入れた行動が1つもない年（差は0）


def lots_of(R, c):
    by = defaultdict(list)
    for r in R:
        by[r["lot"]].append(r)
    return [per_week(x, c) for x in by.values()]


# ---------------------------------------------------------------- L
def sec_l():
    R, F = rd(OUT / "outcomes_L" / "years.csv"), rd(OUT / "outcomes_L" / "followed.csv")
    by = defaultdict(list)
    for r in R:
        by[r["kind"], r["goal"], r["way"]].append(r)
    L = ["## L. 断り方に偏りがある家", "", "1年続けた家の、1週間あたりの差（今までどおりとの差。10年、守る条件あり、8種類の場面のたびに入れた）。「いつも同じ」は、測る年と種も天気の年も違う4年で選んだ。70%・40% は、くじ5回の平均［いちばん小さい〜大きい］。（ ）は、100% 従う家の差に対する割合。忙しさは、今までどおりの家の、帰宅の遅さと21時より後の家事の順位で決めた [推測]。", ""]
    for g in GOAL:
        L += [f"**{NAME[g]}**", "", "| 従い方 | いつも同じ | その場の計算 | 計算 − いつも同じ | 計算のほうが良い年（100%・くじなしは10年、ほかは50） | 守る条件の破り（いつも同じ／計算） | 払ったお金（いつも同じ／計算） |", "|---|--:|--:|--:|--:|--:|--:|"]
        for w in WAY:
            t, v = [], {}
            for k in KIND:
                X = by[k, g, w]
                z = lots_of(X, "d_" + g)
                v[k], full = mean(z), per_week(by[k, g, "100%"], "d_" + g)
                t.append(n(v[k], g) + (f"［{n(min(z), g)}〜{n(max(z), g)}］" if len(z) > 1 else "") + ("" if w == "100%" else f"（{pc(v[k] / full) if v[k] * full > 0 else '向きが逆'}）"))
            S = {(r["lot"], r["calendar"], r["seed"]): r["d_" + g] for r in by["same", g, w]}
            C = [(r["d_" + g], S[r["lot"], r["calendar"], r["seed"]]) for r in by["calc", g, w]]
            o = [" ／ ".join(n(per_week(by[k, g, w], c), u) for k in KIND) for c, u in (("d_broken", "no_handmade"), ("d_paid", "yen"))]
            L.append(f"| {w} | {t[0]} | {t[1]} | {n(v['calc'] - v['same'], g)} | {sum(a < b - EPS for a, b in C)}/{len(C)} | {o[0]} | {o[1]} |")
        L.append("")
    L += ["実際に従った割合（場面の種類ごと。「その場の計算」の家の、4つの目標とくじの全部）:", "", "| 場面 | " + " | ".join(WAY[1:7]) + " |", "|---|" + "--:|" * 6]
    c = defaultdict(Counter)
    for r in F:
        if r["kind"] == "calc":
            for e in (r["event"], "全部"):
                c[e, r["way"]].update(s=r["scenes"], f=r["followed"])
    for e in (*[e for e in EVJ if (e, WAY[1]) in c], "全部"):
        L.append(f"| {EVJ.get(e, e)} | " + " | ".join(pc(c[e, w]["f"] / c[e, w]["s"]) for w in WAY[1:7]) + " |")
    return [*L, ""]


# ---------------------------------------------------------------- N
def cond_ja(c):
    return {"base": "よくある家族", "single": "独身", "elderly": "老夫婦"}.get(c) or variants.A[c][0]


def sec_n():
    R = rd(OUT / "outcomes_N" / "years.csv") + [{**r, "cond": "base"} for r in rd(OUT / "outcomes_L" / "years.csv") if r["way"] == "100%"]
    by = defaultdict(list)
    for r in R:
        by[r["cond"], r["goal"], r["kind"]].append(r)
    L = ["## N. 家の違いごとに、1年続けた家", "", "1週間あたりの差（その家の「今までどおり」との差。10年、守る条件あり、普通の平日を除く場面のたびに入れた）。「いつも同じ」は、その家の台帳の、測る年と種も天気の年も違う4年で選んだ。「足し算」は、台帳の場面ごとの差を同じ期間で足したもの。年の数は10年のうち。", ""]
    head = ["| 家 | いつも同じ（良くなった年） | その場の計算（良くなった年） | 計算 − いつも同じ（計算のほうが良い年） | 足し算（いつも同じ／計算） | 守る条件の破り（いつも同じ／計算） | 払ったお金（いつも同じ／計算） |", "|---|--:|--:|--:|--:|--:|--:|"]

    def line(c, g, label):
        S, C = by[c, g, "same"], by[c, g, "calc"]
        a, b = per_week(S, "d_" + g), per_week(C, "d_" + g)
        s = {(r["calendar"], r["seed"]): r["d_" + g] for r in S}
        yr = lambda X: sum(r["d_" + g] < -EPS for r in X)      # noqa: E731
        two = lambda k, u: " ／ ".join(n(per_week(X, k), u) for X in (S, C))      # noqa: E731
        return f"| {label} | {n(a, g)}（{yr(S)}） | {n(b, g)}（{yr(C)}） | {n(b - a, g)}（{sum(r['d_' + g] < s[r['calendar'], r['seed']] - EPS for r in C)}） | {two('sum_' + g, g)} | {two('d_broken', 'no_handmade')} | {two('d_paid', 'yen')} |"
    for g in GOAL:
        L += [f"**{NAME[g]}**", "", *head, *(line(c, g, cond_ja(c)) for c in ("base", *variants.A)), ""]
    for k, goals in GOALS.items():
        L += [f"**{cond_ja(k)}**（目標と守る条件は K で置き直したもの）", "", head[0].replace("| 家 |", "| 目標 |"), head[1], *(line(k, g, f"{GJ[g][0]}（{GJ[g][1]}）") for g in goals), ""]
    return L


# ---------------------------------------------------------------- M
def m1(c):
    a = c[2:-3]
    D, D0, out = load(OUT / "outcomes_M" / c, GOAL), load(OUT / "outcomes_A" / a, GOAL), []      # 元の家＝くじを当てる前の同じ家
    for ev, X in D.items():
        E, E0 = Ev(X, WIDTH), Ev(D0[ev], WIDTH)
        for g in GOAL:
            for lim in (0, 1):
                o = E.four(g, lim, E0)
                out.append({"cond": c, "home": a, "lot": c[-2:], "event": ev, "goal": g, "limit": lim, **E.four(g, lim), "same_old": o.get("same_mean"), "near_old": o.get("same_near"), "broken_old": o.get("same_broken")})
    return out


def m():
    with ProcessPoolExecutor(8) as ex:
        write(OUT / "outcomes_M" / "cells.csv", [r for R in ex.map(m1, variants.M) for r in R])


def cells(p, keep=lambda r: True):
    return {(r["cond"], r["event"], r["goal"]): r for r in rd(p) if r["limit"] == 1 and r["scenes"] >= MIN and keep(r)}


def sec_m():
    M, A = cells(OUT / "outcomes_M" / "cells.csv"), cells(OUT / "outcomes_wide" / "cells.csv", lambda r: r["cond"] in ("base", *variants.A))
    G = cells(OUT / "outcomes_G" / "cells.csv", lambda r: r["cond"] <= "G_09")
    EG = [(e, g) for e in EVJ for g in GOAL]
    L = ["## M. 家の違いと推測の値を同時に変えた家（80条件）", "", "A の8条件のそれぞれに、G のくじの先頭10通りを当てた。4年、守る条件あり。場面が20より少ない種類は出していない。「動いた」は、くじを当てる前の同じ家（A）から、10通りのどれかで動いたます目の数。", "",
         "| 家 | 良くなる行動がある割合 | 一番の差 | いつも同じで足りる割合 | 計算の上乗せ | 上乗せが幅を超えた数（計算が良い／悪い／全部） | 元の家の行動を当てて、計算との差が幅を超えた数（計算が良い／悪い） |", "|---|--:|--:|--:|--:|--:|--:|"]
    for a in ("base", *variants.A):
        src, name = (G, lambda i: f"G_{i:02d}") if a == "base" else (M, lambda i, a=a: f"M_{a}_{i:02d}")
        C = [(k, A[(a, *k)], [src[(name(i), *k)] for i in range(10) if (name(i), *k) in src]) for k in EG if (a, *k) in A]
        mv = [f"{sum(any(big(q, k[1], r[q], o[q]) for r in X) for k, o, X in C)}/{len(C)}" for q in NUM]
        z = [(r["gain"], W[k[1]], r["see_mean"] - r["same_old"] if r["same_old"] is not None and r["see_mean"] is not None else 0) for k, _, X in C for r in X if r["gain"] is not None]
        L.append(f"| {'よくある家族（G_00〜G_09）' if a == 'base' else cond_ja(a)} | " + " | ".join(mv) + f" | {sum(v < -w - EPS for v, w, _ in z)}／{sum(v > w + EPS for v, w, _ in z)}／{len(z)} | {sum(v < -w - EPS for _, w, v in z)}／{sum(v > w + EPS for _, w, v in z)} |")
    L += ["", "場面と目標ごと（80条件の［いちばん小さい｜まん中｜いちばん大きい］）:", "", "| 場面 | 目標 | 条件の数 | 良くなる行動がある割合 | 一番の差 | いつも同じで足りる割合 | 計算の上乗せ | 計算のほうが良い条件 |", "|---|---|--:|---|---|---|---|--:|"]
    for k in EG:
        X = [r for (c, *q), r in M.items() if tuple(q) == k]
        if X:
            t = []
            for q in NUM:
                v = sorted(r[q] for r in X if r[q] is not None)
                t.append("［" + "｜".join(show(q, x, k[1]) for x in (v[0], median(v), v[-1])) + "］" if v else "—")
            gs = [r["gain"] for r in X if r["gain"] is not None]
            L.append(f"| {EVJ[k[0]]} | {NAME[k[1]]} | {len(X)} | " + " | ".join(t) + f" | {sum(v < -EPS for v in gs)}/{len(gs)} |")
    # 足し算で言い当てられるか
    L += ["", "「家の違いだけ」と「くじだけ」の動きを足した値と、同時に変えた値の差（大きさの平均。（ ）は、その差が「動いた」の線を超えた割合）:", "", "| 目標 | " + " | ".join(("良くなる行動がある割合", "一番の差", "いつも同じで足りる割合", "計算の上乗せ")) + " |", "|---|--:|--:|--:|--:|"]
    for g in GOAL:
        t = []
        for q in NUM:
            d = []
            for (c, e, g_), r in M.items():
                o = (A.get((c[2:-3], e, g)), G.get(("G_" + c[-2:], e, g)), A.get(("base", e, g)))
                if g_ == g and all(o) and None not in (r[q], *(x[q] for x in o)):
                    d.append((r[q], o[0][q] + o[1][q] - o[2][q]))
            s = mean(abs(a - b) for a, b in d)
            t.append((f"{s * 100:.0f}ポイント" if q in ("any_better", "same_near") else f"{s:,.{2 if g == 'no_handmade' else 1 if g != 'yen' else 0}f}") + f"（{pc(mean(big(q, g, a, b) for a, b in d))}）")
        L.append(f"| {NAME[g]} | " + " | ".join(t) + " |")
    return [*L, ""]


# ---------------------------------------------------------------- O
def o():
    C = (*GOAL, "loss_g", "time", "food", "elec")
    D0, D1, out, act, chk = load(OUT / "outcomes_A" / "base", C), load(OUT / "outcomes_O" / "O_add5", C), [], [], Counter()
    new = lambda k: any(q in variants.FIVE for q in k.split("+"))      # noqa: E731
    for ev, X in D1.items():
        B = {x.day: x for x in D0.get(ev, [])}
        for x in X:
            if x.day not in B:
                chk["増えた場面"] += 1
                continue
            old = {k for k in x.acts if not new(k)}
            chk["元の組み合わせ"] += len(old)
            chk["元にあって無いもの"] += len(set(B[x.day].acts) - old)
            chk["足した行動が入った行"] += len(x.acts) - len(old)
            chk["違う数"] += sum(x.acts[k] != B[x.day].acts.get(k) for k in old)
        Y = [x for x in X if x.day in B]
        E0, E1 = Ev(D0[ev], WIDTH), Ev(Y, WIDTH)
        for g in GOAL:
            for lim in (0, 1):
                a, b = E0.four(g, lim), E1.four(g, lim)
                out.append({"event": ev, "goal": g, "limit": lim, **{k + s: r.get(k) for k in ("scenes", "actions", *NUM, "same_mean", "see_mean") for s, r in (("_0", a), ("_1", b))}, "same_actions_1": b.get("same_actions")})
                # 一番良い行動に、足した行動のどれが入っているか
                top = Counter()
                for x in Y:
                    A = {k: r for k, (r, _) in x.acts.items() if not (lim and r["broken"] > EPS)}
                    k = min(A, key=lambda k: (round(A[k][g], 6), k != "keep", k.count("+"), k))      # noqa: B023
                    top.update(q for q in k.split("+") if q in variants.FIVE)
                out[-1].update({"top_" + q: top[q] / len(Y) for q in variants.FIVE})
        for q in variants.FIVE:
            R = [x.acts[q][0] for x in Y if q in x.acts]
            if R:
                act.append({"event": ev, "action": q, "scenes": len(Y), "available": len(R), **{c: mean(r[c] for r in R) for c in (*C, "broken")}, "paid": mean(r["food"] + r["elec"] for r in R)})
    print(dict(chk))
    assert chk["足した行動が入った行"], "行動が足されていない"
    write(OUT / "outcomes_O" / "cells.csv", out)
    write(OUT / "outcomes_O" / "actions.csv", act)
    write(OUT / "outcomes_O" / "check.csv", [dict(chk)])


def sec_o():
    ck = rd(OUT / "outcomes_O" / "check.csv")[0]
    L = ["## O. 残りの行動を5つ足した家", "", f"足した行動: {'、'.join(variants.FIVE.values())}。家のモデルに新しい決まりは足していない。残りの17は要る決まりを一覧にした（`out/outcomes_O/要る決まり.md`）。同じ場面で、足す前 → 足したあと。もとの組み合わせ {ck['元の組み合わせ']:,.0f}行のうち、足す前と違う行は {ck['違う数']:.0f}。**パパが仕事を切り上げる負担と、土曜に回した家事の時間は、4つの目標に入っていない。**", "",
         "| 場面 | 目標 | 良くなる行動がある割合 | 一番の差 | いつも同じで足りる割合 | 計算の上乗せ | 一番の行動に入っていた割合: " + "／".join(variants.FIVE.values()) + " |", "|---|---|--:|--:|--:|--:|---|"]
    for r in rd(OUT / "outcomes_O" / "cells.csv"):
        if r["limit"] == 1 and r["scenes_0"] >= MIN:
            g = r["goal"]
            L.append(f"| {EVJ[r['event']]} | {NAME[g]} | " + " | ".join(f"{show(q, r[q + '_0'], g)} → {show(q, r[q + '_1'], g)}" for q in NUM) + " | " + "／".join(pc(r["top_" + q]) for q in variants.FIVE) + " |")
    L += ["", "**1年続けた家**（10年の平均、1週間あたり。10種類の場面のたびに、できるときは必ず入れた。「今までどおり」は値、ほかはその差）:", ""]
    R = rd(OUT / "outcomes_O" / "years.csv")
    by = defaultdict(list)
    for r in R:
        by[r["action"]].append(r)
    L += ["| 見る数 | 今までどおり | " + " | ".join(variants.FIVE.values()) + " |", "|---|" + "--:|" * 6]
    rows = [(NAME[g], g, g) for g in GOAL] + [("払ったお金（円。食費＋電気）", "paid", "yen"), ("捨てた食材（g）", "loss_g", "loss_g"), ("足りなくて買い足した量（g）", "shortage_g", "loss_g"), ("買い物に出た日（日）", "shop_days", "no_handmade"), ("家事と買い物の時間（分）", "time", "time"), ("守る条件の破り（回）", "broken", "no_handmade"),
                                              ("土日の21時より後の家事（分）", "off_after21", "time"), ("土日の17〜21時に子どもと過ごせる時間（分）", "off_kid_min", "time")]
    one = by["shop:bulk"]
    for ja, c, u in rows:
        b = per_week([{**r, "usual_paid": r["usual_food"] + r["usual_elec"]} for r in one], "usual_" + c)
        L.append(f"| {ja} | {b:,.{2 if u == 'no_handmade' else 0}f} | " + " | ".join(n(per_week(by[q], "d_" + c), u) + (f"（良くなった年 {sum(r['d_' + c] < -EPS for r in by[q])}）" if c in GOAL else "") for q in variants.FIVE) + " |")
    L.append("| 入れた日（1週間あたり） | — | " + " | ".join(f"{per_week(by[q], 'days'):.1f}" for q in variants.FIVE) + " |")
    L.append("| 期間の終わりの在庫の値段（円。1年の差） | — | " + " | ".join(n(mean(r["stock"] for r in by[q]), "yen") for q in variants.FIVE) + " |")
    return [*L, ""]


def sections():
    return [x for s, d in ((sec_l, "L/years"), (sec_m, "M/cells"), (sec_n, "N/years"), (sec_o, "O/cells")) if (OUT / f"outcomes_{d}.csv").exists() for x in s()]


if __name__ == "__main__":
    {"M": m, "O": o, "show": lambda: print("\n".join(sections()))}[sys.argv[1]]()

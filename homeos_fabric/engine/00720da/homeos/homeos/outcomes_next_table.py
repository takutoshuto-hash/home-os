"""F〜K の表（outcomes_wide_table が wide.md に差し込む）。数は outcomes_next・outcomes_others・outcomes_freeze の csv。良い悪いは決めない。"""
from __future__ import annotations

import csv
from collections import defaultdict
from statistics import mean

from .compare_easy import OUT
from .outcomes import GOAL
from .outcomes_next import LOSS
from .outcomes_others import GJ, GOALS
from .outcomes_table import EVJ, JA, WIDTH

MIN = 20
W = {**WIDTH, "loss_g": LOSS, "paid": 100}
NAME = {"kid_short": "子どもとの時間の不足（分）", "no_handmade": "手作りでない日（日）", "yen": "お金（円）", "after21": "夜の家事（分）", "loss_g": "食品ロス（g）"}
E2 = {**EVJ, "cook": "今から帰る", "drink": "急な飲み会", "guests": "来客"}
NUM = ("any_better", "best_mean", "same_near", "gain")
WAYS = {"今までどおり": "今までどおり", "冷凍": "冷凍を続ける", "在庫を見る": "在庫を見て買うのを続ける", "両方": "両方"}


def rd(p):
    with open(p, encoding="utf-8-sig") as fh:
        return [{k: num(v) for k, v in r.items()} for r in csv.DictReader(fh)]


def num(v):
    try:
        return float(v)
    except ValueError:
        return None if v == "" else v


def n(v, g):
    """目標の単位に合わせた桁。"""
    if v is None:
        return "—"
    d = 2 if g in ("no_handmade", "no_cook", "trips") else 1 if g in ("kid_short", "after21", "carry_kg", "time", "after22") else 0
    s = f"{v:+,.{d}f}"
    return s.replace("-", "−") if float(s.replace(",", "")) else "0"


def pc(v):
    return "—" if v is None else f"{v:.0%}"


def show(k, v, g):
    return pc(v) if k in ("any_better", "same_near") else n(v, g)


def big(k, g, a, b):
    return a is not None and b is not None and abs(a - b) >= (0.1 if k in ("any_better", "same_near") else W[g] / 2) - 1e-9


def act(q):
    k, v = q.split(":", 1)
    return {"food:aware": "この先4日の買い物を在庫を見て減らす", "food:freeze": "早く使う食材を冷凍", "food:both": "冷凍＋在庫を見る", "food:first": "傷みかけを先に使う", "laundry:until": "途中まで外干し"}.get(q) or JA.get((k, v)) or JA.get(q) or q


# ---------------------------------------------------------------- それぞれの節
def sec_f():
    R = [r for r in rd(OUT / "outcomes_F" / "cells.csv") if r["limit"] == 1 and r["scenes"] >= MIN]
    from .variants import F
    L = ["## F. 思い込みがずれた家", "", "本当の家だけを変え、エンジンは元の「よくある家族」のままと思っている。「いつも同じ」の知らない側は、元の家の別の年で選んだ行動。差は「今のまま」との差で、マイナスが良い向き。場面が20以上の種類を、場面の数で重みをつけて平均した。", "",
         "| 変えたもの | 目標 | いつも同じ: 知っている → 知らない | その場の計算: 知っている → 知らない | 知らないと選ぶ行動が変わる割合（計算） |", "|---|---|--:|--:|--:|"]
    for c in F:
        for g in GOAL:
            X = [r for r in R if r["cond"] == c and r["goal"] == g]
            t = sum(r["scenes"] for r in X)
            m = lambda k: sum(r[k] * r["scenes"] for r in X) / t      # noqa: B023, E731
            L.append(f"| {F[c][0].removesuffix('（エンジンは知らない）')} | {NAME[g]} | {n(m('same_known'), g)} → {n(m('same_old'), g)} | {n(m('calc_known'), g)} → {n(m('calc_old'), g)} | {pc(m('changed'))} |")
    L += ["", "幅の半分以上動いた組（場面の種類 × 目標 × 11条件。プラスは、知らないことで悪くなった）:", "", "| 条件 | 場面（数） | 目標 | いつも同じ | その場の計算 |", "|---|---|---|--:|--:|"]
    c = defaultdict(int)
    for r in R:
        g, a, b = r["goal"], r["same_loss"], r["calc_loss"]
        for k, v in (("s", a), ("c", b)):
            c[k + ("+" if v > 0 else "-")] += abs(v) >= W[g] / 2
        if max(abs(a), abs(b)) >= W[g] / 2:
            L.append(f"| {F[r['cond']][0].removesuffix('（エンジンは知らない）')} | {E2[r['event']]}（{r['scenes']:.0f}） | {NAME[g]} | {n(a, g)} | {n(b, g)} |")
    L += ["", f"{len(R)}組のうち、いつも同じは {c['s+']}組が悪く・{c['s-']}組が良く、計算は {c['c+']}組が悪く・{c['c-']}組が良くなった。知らないほうが良くなるのは、いつも同じ行動を少ない場面から選んでいるための揺れを含む。", ""]
    G = defaultdict(list)
    for r in rd(OUT / "outcomes_F" / "gap.csv"):
        if r["goal"] != "no_handmade":
            G[r["cond"], r["goal"]].append(r)
    L += ["見込みと実際のずれ（行動1つあたりの、ずれの大きさの平均。場面の種類の単純な平均）:", "", "| 変えたもの | " + " | ".join(NAME[g] for g in ("kid_short", "yen", "after21")) + " |", "|---|--:|--:|--:|"]
    for k in F:
        L.append(f"| {F[k][0].removesuffix('（エンジンは知らない）')} | " + " | ".join(f"{mean(r['abs_known'] for r in G[k, g]):.0f} → {mean(r['abs_old'] for r in G[k, g]):.0f}" for g in ("kid_short", "yen", "after21")) + " |")
    return [*L, ""]


def sec_g():
    p = OUT / "outcomes_G" / "cells.csv"
    if not p.exists():
        return []
    R = [r for r in rd(p) if r["limit"] == 1]
    Z = {(r["cond"], r["event"], r["goal"]): r for r in rd(OUT / "outcomes_wide" / "cells.csv") if r["limit"] == 1}
    B = sorted({c for c, *_ in Z if str(c).startswith("B_")})
    L = ["## G. 推測の値が同時にずれた家（30通り）", "", "11の値を、Bの下〜上の間から一様にくじで引いた家（くじの値は `out/outcomes_G/lots.csv`）。エンジンは本当の値を知っている。「元の値［いちばん小さい｜下から1割｜まん中｜上から1割｜いちばん大きい］動いた通り数/30　B: 1つずつ振ったときの幅」。場面が20より少ない種類は出していない。", "",
         "| 場面 | 目標 | 良くなる行動がある割合 | 一番の差 | いつも同じで足りる割合 | 計算の上乗せ |", "|---|---|---|---|---|---|"]
    D = defaultdict(list)
    for r in R:
        D[r["event"], r["goal"]].append(r)
    tot = {k: [0, 0] for k in NUM}
    for ev in EVJ:
        for g in GOAL:
            X, b = D.get((ev, g)), Z.get(("base", ev, g))
            if not X or not b or b["all_scenes"] < MIN:
                continue
            row = []
            for k in NUM:
                v = sorted(r[k] for r in X if r[k] is not None)
                z = [Z[c, ev, g][k] for c in B]
                m = sum(big(k, g, b[k], x) for x in v)
                tot[k][0] += m > 0
                tot[k][1] += 1
                row.append(f"{show(k, b[k], g)}［{'｜'.join(show(k, v[i], g) for i in (0, 3, 15, 26, 29))}］{m}/30　B: {show(k, min(z), g)}〜{show(k, max(z), g)}")
            L.append(f"| {EVJ[ev]} | {NAME[g]} | " + " | ".join(row) + " |")
    L += ["| 30通りのどれかで動いたます目 | | " + " | ".join(f"{a}/{z}" for a, z in tot.values()) + " |", "", "元の家で選んだ「いつも同じ行動」を、30の家に当てたとき（その家の別の年で選んだものと比べる。30通りの平均と、悪くなった通り数）:", "",
          "| 場面 | 目標 | その家で選ぶ | 元の家で選ぶ | その場の計算 | 計算のほうが「元の家で選ぶ」より良い通り数 |", "|---|---|--:|--:|--:|--:|"]
    for (ev, g), X in sorted(D.items(), key=lambda x: (list(EVJ).index(x[0][0]), list(GOAL).index(x[0][1]))):
        Y = [r for r in X if r["same_mean"] is not None and r["same_old"] is not None and r["scenes"] >= MIN]
        if Y:
            L.append(f"| {EVJ[ev]} | {NAME[g]} | {n(mean(r['same_mean'] for r in Y), g)} | {n(mean(r['same_old'] for r in Y), g)} | {n(mean(r['see_mean'] for r in Y), g)} | {sum(r['see_mean'] < r['same_old'] - 1e-9 for r in Y)}/{len(Y)} |")
    return [*L, ""]


def sec_h():
    R = [r for r in rd(OUT / "outcomes_H" / "cells.csv") if r["limit"] == 1 and r["scenes_0"] >= MIN]
    L = ["## H. 行動を4つ足した家", "", "足した行動: 早く使う食材を冷凍、この先4日の買い物を在庫を見て減らす、傷みかけを先に使う、途中まで外干し。同じ569場面で、足す前 → 足したあと。もとの組み合わせ42,226行は、足す前と全部同じ。食品ロスの幅は100g [推測]。", "",
         "| 場面 | 目標 | 良くなる行動がある割合 | 一番の差 | いつも同じで足りる割合 | 計算の上乗せ | 一番の行動を選んだときの食品ロス |", "|---|---|--:|--:|--:|--:|--:|"]
    for r in R:
        g = r["goal"]
        L.append(f"| {E2[r['event']]} | {NAME[g]} | " + " | ".join(f"{show(k, r[k + '_0'], g)} → {show(k, r[k + '_1'], g)}" for k in NUM) + f" | {n(r['loss_at_best_0'], 'loss_g')} → {n(r['loss_at_best_1'], 'loss_g')}g |")
    L += ["", "お金の差の中身（週の終わりまで。全部の場面の平均）。残った在庫は元の値段で数えている:", "", "| 足した行動 | 場面 | お金 | 払った食費と電気 | 残った在庫の値段ぶん |", "|---|--:|--:|--:|--:|"]
    for r in rd(OUT / "outcomes_H" / "money.csv"):
        L.append(f"| {act(r['action'])} | {r['scenes']:.0f} | {n(r['yen'], 'yen')}円 | {n(r['food'] + r['elec'], 'yen')}円 | {n(r['stock_left'], 'yen')}円 |")
    Y, t = rd(OUT / "outcomes_H" / "freeze_year.csv"), {}
    for w in WAYS:
        X = [r for r in Y if r["way"] == w]
        t[w] = {k: mean(r[k] / r["weeks"] for r in X) for k in X[0] if isinstance(X[0][k], float) and not k.startswith(("calendar", "stock", "ice_peak"))}
        t[w].update({k: mean(r[k] for r in X) for k in ("stock1_fresh", "stock1_ice", "stock1_ice_g", "ice_in", "ice_used", "ice_lost")}, peak=max(r["ice_peak"] for r in X))
    b = t["今までどおり"]
    L += ["", "**1年続けた家**（10年の平均。10種類の場面のたびに入れた。「今までどおり」は1週間あたりの値、ほかはその差）:", "", "| 見る数 | " + " | ".join(WAYS.values()) + " |", "|---|" + "--:|" * 4]
    for k, j, g in (("food", "払った食費（円）", "yen"), ("elec", "払った電気代（円）", "yen"), ("loss_g", "捨てた食材（g）", "yen"), ("lost_yen_fresh", "　うち冷蔵庫で期限を越えたもの（円）", "yen"), ("lost_yen_ice", "　うち冷凍庫で期限を越えたもの（円）", "yen"), ("shortage_g", "足りなくて買い足した量（g）", "yen"), ("time", "家事と買い物の時間（分）", "time"),
                    ("kid_short", NAME["kid_short"], "time"), ("no_handmade", NAME["no_handmade"], "no_handmade"), ("after21", NAME["after21"], "time"), ("broken", "守る条件の破り（回）", "no_handmade")):
        L.append(f"| {j} | {b[k]:,.{2 if g == 'no_handmade' else 1 if g == 'time' else 0}f} | " + " | ".join(n(t[w][k] - b[k], g) for w in list(WAYS)[1:]) + " |")
    L.append("| 期間の終わりの在庫の値段（円。冷蔵／冷凍。そのままの値） | " + " | ".join(f"{t[w]['stock1_fresh']:,.0f}／{t[w]['stock1_ice']:,.0f}" for w in WAYS) + " |")
    L.append("| 冷凍した → 使った／捨てた／残った（kg。1つの期間49週） | " + " | ".join("—" if not t[w]["ice_in"] else f"{t[w]['ice_in'] / 1000:.1f} → {t[w]['ice_used'] / 1000:.1f}／{t[w]['ice_lost'] / 1000:.1f}／{t[w]['stock1_ice_g'] / 1000:.1f}" for w in WAYS) + " |")
    L.append("| 冷凍庫にいちばん多く入っていた量（kg。10年の中で） | " + " | ".join("—" if not t[w]["peak"] else f"{t[w]['peak'] / 1000:.1f}" for w in WAYS) + " |")
    return [*L, "", "冷凍の決まり: 30日持つ。普段の買い物では冷凍庫の中身は3割しか目に入らない。夕食では冷凍していないものから使う。手間は1つ10分。**冷凍庫の広さ・味の落ち方・解凍の手間は、決まりがない。**", ""]


def sec_paid():
    C = [r for r in rd(OUT / "outcomes_wide" / "paid_cells.csv") if r["limit"] == 1 and r["scenes"] >= MIN]
    A, P = rd(OUT / "outcomes_wide" / "paid_actions.csv"), rd(OUT / "outcomes_wide" / "paid_pairs.csv")
    L = ["## 払ったお金だけで見た場合", "", "「お金」は、食費＋電気 − 期間の終わりに残った食材の値段。「払った分」は、食費＋電気だけ。払った分だけで見ると、買わずに冷蔵庫を空に近づける行動が良く見える。どちらが正しいとは決めていない。", "",
         "| 台帳 | 場面 | 良くなる行動がある割合（お金／払った分） | 一番の差（お金／払った分） | 計算の上乗せ（お金／払った分） | お金で一番の行動が、払った分でも一番から100円以内 |", "|---|---|--:|--:|--:|--:|"]
    for r in C:
        L.append(f"| {r['ledger']} | {E2[r['event']]} | {pc(r['any_better_yen'])}／{pc(r['any_better_paid'])} | {n(r['best_yen'], 'yen')}／{n(r['best_paid'], 'yen')} | {n(r['gain_yen'], 'yen')}／{n(r['gain_paid'], 'yen')} | {pc(r['near'])} |")
    L += ["", "| 台帳 | お金と払った分で、向きが逆の行動（どちらも50円以上） | 順番が入れ替わる2つの行動の組（どちらも100円以上の差） |", "|---|--:|--:|"]
    for z in dict.fromkeys(r["ledger"] for r in A):
        a, p = [r for r in A if r["ledger"] == z], [r for r in P if r["ledger"] == z]
        L.append(f"| {z} | {sum(r['flip'] for r in a):.0f}/{len(a)} | {sum(r['flip'] for r in p):.0f}/{len(p)} |")
    L += ["", "行動1つずつの中身（もとの10年。在庫の分が50円以上のものだけ。全部は `paid_actions.csv`）:", "", "| 場面（数） | 行動 | お金 | 払った分 | 在庫の分 |", "|---|---|--:|--:|--:|"]
    for r in A:
        if r["ledger"] == "家族10年" and abs(r["stock"]) >= 50:
            L.append(f"| {E2[r['event']]}（{r['scenes']:.0f}） | {act(r['action'])} | {n(r['yen'], 'yen')} | {n(r['paid'], 'yen')} | {n(r['stock'], 'yen')} |")
    return [*L, ""]


def sec_i():
    R = [r for r in rd(OUT / "outcomes_I" / "follow.csv") if r["kind"] in ("eight", "calc") and r["limit"] == 1]
    Y = {(r["calendar"], r["seed"]) for r in R if r["kind"] == "calc"}
    ways = list(dict.fromkeys(r["way"] for r in R))
    L = ["## I. 提案に毎回は従わない家", "", "1年続けた家の、1週間あたりの差（今までどおりとの差）。8種類の場面のたびに入れた。同じ4年で、70%・40%は「いつも同じ」がくじ3回の平均、「その場の計算」はくじ1回。（ ）は、100%従う家の差に対する割合。「いつも同じ」の行動は10年の台帳の全部で選んだもので、測る年も選ぶ年に入っている（計算より有利な置き方）。", "",
         "| 目標 | 勧め方 | " + " | ".join(ways) + " |", "|---|---|" + "--:|" * len(ways)]
    for lab, k in (("", None), ("守る条件の破り（回）", "broken")):
        if lab:
            L += ["", f"{lab}の差（1週間あたり）:", "", "| 目標 | 勧め方 | " + " | ".join(ways) + " |", "|---|---|" + "--:|" * len(ways)]
        for g in GOAL:
            for kind, j in (("eight", "いつも同じ"), ("calc", "その場の計算")):
                v = {}
                for w in ways:
                    X = [r for r in R if r["kind"] == kind and r["goal"] == g and r["way"] == w and (r["calendar"], r["seed"]) in Y]
                    v[w] = mean(r["d_" + (k or g)] / r["weeks"] for r in X)
                L.append(f"| {NAME[g]} | {j} | " + " | ".join(n(v[w], "no_handmade") if k else n(v[w], g) + ("" if w == "100%" else f"（{v[w] / v['100%']:.0%}）") for w in ways) + " |")
    return [*L, ""]


def sec_j():
    R = {(r["cond"], r["event"], r["goal"]): r for r in rd(OUT / "outcomes_J" / "cells.csv") if r["limit"] == 1}
    L = ["## J. 分かる早さ", "", "連絡の時刻だけを1時間動かした（発熱は、看病の人が帰る時刻もいっしょに動く）。同じ10年・同じ日の場面。「1時間早い｜今｜1時間遅い」。", "", "| 場面（数） | 目標 | 選べる行動の数 | 良くなる行動がある割合 | 一番の差 | いつも同じで足りる割合 | 計算の上乗せ |", "|---|---|--:|--:|--:|--:|--:|"]
    for ev, z in (("late", "call"), ("late_mama", "call"), ("fever", "fever")):
        for g in GOAL:
            X = [R[c, ev, g] for c in (f"J_{z}_early", "base", f"J_{z}_late")]
            L.append(f"| {EVJ[ev]}（{X[1]['scenes']:.0f}） | {NAME[g]} | " + "｜".join(f"{r['actions']:.0f}" for r in X) + " | " + " | ".join("｜".join(show(k, r[k], g) for r in X) for k in NUM) + " |")
    return [*L, ""]


def sec_k():
    L = ["## K. 独身と老夫婦", "", "守る条件と目標を、その家に合わせて置き直した版（[推測]。中身は計画の8章）。10年、普通の平日は4日に1日。差は「今のまま」との差で、マイナスが減る向き。買い物に出る回数が減るのを良いとは決めていない。", ""]
    for kind, t in (("single", "独身"), ("elderly", "老夫婦")):
        L += [f"### {t}", "", "| 場面（数） | 目標 | 良くなる行動がある割合 | 一番の差 | いつも同じで足りる割合 | いつも同じの差 | その場の計算の差 | 計算の上乗せ |", "|---|---|--:|--:|--:|--:|--:|--:|"]
        for r in rd(OUT / "outcomes_K" / kind / "cells.csv"):
            if r["limit"] == 1 and r["scenes"] >= MIN:
                g = r["goal"]
                L.append(f"| {E2[r['event']]}（{r['scenes']:.0f}） | {GJ[g][0]}（{GJ[g][1]}） | {pc(r['any_better'])} | {n(r['best_mean'], g)} | {pc(r['same_near'])} | {n(r['same_mean'], g)} | {n(r['see_mean'], g)} | {n(r['gain'], g)} |")
        L.append("")
    assert set(GOALS) == {"single", "elderly"}
    return L


def sections():
    return [x for s in (sec_f, sec_g, sec_h, sec_paid, sec_i, sec_j, sec_k) for x in s()]


if __name__ == "__main__":
    print("\n".join(sections()))

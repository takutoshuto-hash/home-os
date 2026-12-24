"""台帳を広げた分の横並びの1枚 → out/outcomes_wide/wide.md（数は outcomes_wide.py の cells.csv・span.csv・d_split.csv）。

  python -m homeos.outcomes_wide_table
"""
from __future__ import annotations

import csv

from .compare_easy import OUT
from .outcomes import GOAL
from .outcomes_next_table import sections
from .outcomes_year_table import sections as year_sections
from .outcomes_table import EVJ, PJ, UNIT, WIDTH, f, ja, pc
from .outcomes_wide import WIDE
from .variants import A, ALL, B

KEY = ("cond", "event", "goal", "limit")
NUM = ("any_better", "best_mean", "same_near", "gain")                       # 比べる4つの数
NJ = {"any_better": "良くなる行動がある割合", "best_mean": "一番の差（平均）", "same_near": "いつも同じで足りる割合", "gain": "その場の計算の上乗せ"}
TOP = {"家族10年": "**よくある家族・10年**（前の台帳）", "家族2024年": "よくある家族・2024年の天気", "独身10年": "独身・10年", "base": "**よくある家族・同じ4年**（A・B を比べる相手）"}
MIN = 20


def rd(p):
    out = []
    with open(p, encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            out.append({k: v if k in ("cond", "event", "goal", "actions", "split", "weekday") else None if v == "" else float(v) for k, v in r.items()})
    return out


def name(c):
    return TOP.get(c) or ALL[c][0]


def moved(k, g, a, b):
    """動いた: 割合は10ポイント以上、差は幅の半分以上。どちらかが空欄なら None。"""
    if a is None or b is None:
        return None
    return abs(a - b) >= (0.1 if k in ("any_better", "same_near") else WIDTH[g] / 2) - 1e-9


def one(r):
    g = r["goal"]
    v = lambda k, s: "—" if r[k] is None else s(r[k])      # noqa: E731
    n = f"{r['all_scenes']:.0f}" + ("" if r["scenes"] == r["all_scenes"] else f"（{r['scenes']:.0f}）")
    yr = "" if not r["years"] else f"（{r['years_better']:.0f}/{r['years']:.0f}年）"
    return (f"{n} | {v('any_better', pc)} | {v('best_mean', lambda x: f(x, g))}／{v('best_median', lambda x: f(x, g))} | {v('same_near', pc)} | {v('same_mean', lambda x: f(x, g))}"
            f" | {v('see_mean', lambda x: f(x, g))} | {v('gain', lambda x: f(x, g))}{yr}")


HEAD = ["| 条件 | 場面の数 | 良くなる行動がある | 一番の差 平均／まん中 | いつも同じで足りる | いつも同じの差 | その場の計算の差 | 計算の上乗せ（良くなった年） |", "|---|--:|--:|--:|--:|--:|--:|--:|"]


def cmp1(C, base, c, k, ev, g):
    a, b = C.get((base, ev, g, 1.0)), C.get((c, ev, g, 1.0))
    if not a or not b or min(a["all_scenes"], b["all_scenes"]) < MIN:
        return None
    return moved(k, g, a[k], b[k])


def out_(S, ev, g, k, v, t):
    """年を取り替えただけで動く幅の外に出た値は太字。"""
    r = S.get((ev, g, 1.0))
    return f"**{t}**" if r and r["combos"] == 30 and not r[k + "_min"] - 1e-9 <= v <= r[k + "_max"] + 1e-9 else t


def by_cell(C, S, cs, title, word):
    """ます目ごとに、条件を変えたときのいちばん小さい値〜大きい値と、動いた条件の数。"""
    L = [f"### {title}", "", f"「元の値（{word}での、いちばん小さい値〜大きい値）動いた条件の数」。動いた条件がないます目は「動かない」。**太字**は、動いたうえに、年を取り替えただけで動く幅の外に出た条件があるもの。場面が{MIN}より少ない種類は出していない。", "",
         "| 場面 | 目標 | " + " | ".join(NJ.values()) + " |", "|---|---|" + "---|" * len(NUM)]
    n = {k: [0, 0] for k in NUM}
    for ev in EVJ:
        for g in GOAL:
            b, sp, row = C.get(("base", ev, g, 1.0)), S.get((ev, g, 1.0)), []
            if not b or b["all_scenes"] < MIN:
                continue
            for k in NUM:
                s = pc if k in ("any_better", "same_near") else lambda x: f(x, g)      # noqa: B023
                v = [r[k] for c in cs if (r := C.get((c, ev, g, 1.0))) and r["all_scenes"] >= MIN and r[k] is not None]
                m = [x for x in v if moved(k, g, b[k], x)]
                o = any(not sp[k + "_min"] - 1e-9 <= x <= sp[k + "_max"] + 1e-9 for x in m)
                n[k][0] += bool(m)
                n[k][1] += 1
                w = f"{s(b[k])}（{s(min(v))}〜{s(max(v))}）" + (f"{len(m)}条件" if m else "動かない")
                row.append(f"**{w}**" if o else w)
            L.append(f"| {EVJ[ev]} | {PJ[g]} | " + " | ".join(row) + " |")
    return L + ["| 動いたます目 | | " + " | ".join(f"{a}/{z}" for a, z in n.values()) + " |", ""]


def main():
    R = rd(WIDE / "cells.csv")
    C = {tuple(r[k] for k in KEY): r for r in R}
    S = {(r["event"], r["goal"], r["limit"]): r for r in rd(WIDE / "span.csv")}
    conds = list(dict.fromkeys(r["cond"] for r in R))
    hasA, hasB = [c for c in A if c in conds], [c for c in B if c in conds]
    L = ["# 台帳を広げた分を、全部横に並べた表", "",
         "条件ごと・場面の種類ごと・目標ごとの4つの数。決まりは [計画の8章](../../homeos/計画_設定と評価_2026-12-16.md)の「台帳を広げる」（回す前に書いた）。開発用の種11〜15だけ。すべて仮想の家の計算で、良い悪いは決めていない。", "",
         "- 差は「今のまま」との差（週の終わりまで）で、**マイナスが良い向き**。幅は、子どもとの時間15分・手作り0.5日・お金100円・夜の家事15分。この表は「守る条件を増やさない」選び方。制限なしの数は `cells.csv`。",
         "- **良くなる行動がある**: 幅を超えて良くなる行動が1つでもある場面の割合。**一番の差**: あとから選んだ一番良い行動の差。どちらも、その場で当てられるとは限らない。",
         "- **いつも同じで足りる**: いつも同じ1つの行動が、一番と幅の中で同じだった場面の割合。行動は、測る年と種も天気の年も違う年で選んだ。",
         "- **計算の上乗せ**: 場面の時点で見えることだけで計算して選んだ行動の差 −（いつも同じ行動の差）。**マイナスなら、その場の計算のほうが良い。** （ ）は、良くなった年の数。",
         f"- 場面の数の（ ）は、別の年で測れた場面の数。「—」は、場面が少なく別の年で選べなかったもの。場面が{MIN}より少ない行は、数が大きく揺れる。", ""]
    note = WIDE / "言えること_言えないこと.md"
    if note.exists():
        L += [note.read_text(encoding="utf-8").rstrip(), ""]
    # ---- A・B で何が動いたか
    for title, cs, pairs in (("A. 家の違いで、どれだけ動いたか", hasA, [(c, (c,)) for c in hasA]), ("B. 推測の値を振って、どれだけ動いたか", hasB, [(c[:-3], (c, c[:-3] + "_hi")) for c in hasB if c.endswith("_lo")])):
        if not cs:
            continue
        L += [f"## {title}", "", f"比べる相手は、同じ4年の「よくある家族」。「動いた」は、割合なら10ポイント以上、差なら幅の半分以上の違い（回す前に決めた）。数字は、動いたます目／比べたます目（場面の種類 × 4つの目標。場面が{MIN}以上の所だけ）。" + ("下と上のどちらかで動けば1つと数える。" if cs is hasB else "") + "**太字**は、変えたあとの値が、年を取り替えただけで動く幅（下の「目安」）の外に出たもの（太字は結果を見たあとに足した見分け）。", "",
              "| 変えたもの | " + " | ".join(NJ.values()) + " | 動いた所（場面・目標。 元 → 変えたあと） |", "|---|" + "--:|" * len(NUM) + "---|"]
        cells_ = sorted({(e, g) for _, e, g, _ in C}, key=lambda x: (list(EVJ).index(x[0]), list(GOAL).index(x[1])))
        for _, vs in pairs:
            row, where = [], []
            for k in NUM:
                m = []
                for ev, g in cells_:
                    q = [cmp1(C, "base", v, k, ev, g) for v in vs]
                    if any(x is not None for x in q):
                        m.append(any(x for x in q))
                        if m[-1]:
                            s = pc if k in ("any_better", "same_near") else lambda x, g=g: f(x, g)
                            h = [C.get((v, ev, g, 1.0)) for v in ("base", *vs)]
                            where.append((k, f"{EVJ[ev]}・{PJ[g]} {s(h[0][k])} → " + "・".join("—" if not x or x[k] is None else out_(S, ev, g, k, x[k], s(x[k])) for x in h[1:])))
                row.append(f"{sum(m)}/{len(m)}")
            t = ALL[vs[0]][0] if len(vs) == 1 else ALL[vs[0]][0] + "／" + ALL[vs[1]][0].split("→ ")[1]
            w = "<br>".join(f"【{NJ[k]}】" + "、".join(x for j, x in where if j == k) for k in NUM if any(j == k for j, _ in where)) or "なし"
            L.append(f"| {t} | " + " | ".join(row) + f" | {w} |")
        L.append("")
        L += by_cell(C, S, cs, "ます目ごとに見ると" + ("（B）" if cs is hasB else "（A）"), f"{len(cs)}条件")
    L += ["### 目安: 年を取り替えただけで動く幅", "", "10年の台帳から、暦ごとに種を2つずつ取った4年の組を30通り作って、同じ数を出したときの、いちばん小さい値〜大きい値。普通の平日は、A・B と同じく8日に1日だけにした。A・B は同じ4年どうしで比べているので、この幅より小さい違いも、条件のせいではある。ただし、**別の4年でも同じだけ動くとは限らない**。", "",
          "| 場面 | 目標 | " + " | ".join(NJ.values()) + " |", "|---|---|" + "--:|" * len(NUM)]
    for ev in EVJ:
        for g in GOAL:
            r = S.get((ev, g, 1.0))
            if r and r["combos"] == 30:
                s = lambda k, g=g: pc if k in ("any_better", "same_near") else lambda x: f(x, g)      # noqa: E731
                L.append(f"| {EVJ[ev]} | {PJ[g]} | " + " | ".join("—" if r[k + "_min"] is None else f"{s(k)(r[k + '_min'])}〜{s(k)(r[k + '_max'])}" for k in NUM) + " |")
    if (WIDE / "weekday.csv").exists():
        W = {(r["cond"], r["weekday"], r["goal"]): r for r in rd(WIDE / "weekday.csv")}
        L += ["", "## 曜日ごと: 普通の平日（朝と前の夜）", "", "帰宅のくせと夕食の予定を変えた家だけ。「良くなる行動がある割合／一番の差の平均」。曜日ごとに42〜47場面（朝と前の夜の合計）なので、揺れは大きい。", "", "| 目標 | 条件 | 月 | 火 | 水 | 木 | 金 |", "|---|---|" + "--:|" * 5]
        for g in GOAL:
            for c in dict.fromkeys(k[0] for k in W):
                L.append(f"| {PJ[g]} | {name(c)} | " + " | ".join(f"{pc(W[c, d, g]['any_better'])}／{f(W[c, d, g]['best_mean'], g)}" for d in "月火水木金") + " |")
    # ---- D
    f_ = OUT / "outcomes" / "d_split.csv"
    if f_.exists():
        L += ["", "## D. 選んだ年と別の年", "", "「いつも同じ行動」を、選んだ年と違う年で測った差。天気は種が違っても同じなので、「種で半分」は同じ天気の年の中での確かめ。「見えることだけで計算」は年から選ばないので、測る年が変わるだけ。守る条件を増やさない選び方。", "",
              "| 場面 | 目標 | 分け方 | 場面の数 | いつも同じの差 | 足りる割合 | 計算の差（未来10通り） | 同（30通り。前の表） | 上乗せ（良くなった年） |", "|---|---|---|--:|--:|--:|--:|--:|--:|"]
        for r in rd(f_):
            if r["limit"] != 1 or r["scenes"] is None and r["same_mean"] is None or r["split"].endswith("大きい"):
                continue
            g = r["goal"]
            if r["split"].endswith("小さい"):
                h = next(x for x in rd_(f_) if (x["event"], x["goal"], x["limit"]) == (r["event"], g, 1) and x["split"].endswith("大きい"))
                z = lambda k, s: f"{s(r[k])}〜{s(h[k])}"      # noqa: E731
                L.append(f"| {EVJ[r['event']]} | {PJ[g]} | 種の分け方20通りの幅 | | {z('same_mean', lambda x: f(x, g))} | {z('same_near', pc)} | {z('see_mean', lambda x: f(x, g))} | | {z('gain', lambda x: f(x, g))} |")
                continue
            L.append(f"| {EVJ[r['event']]} | {PJ[g]} | {r['split']} | {r['scenes']:.0f} | {f(r['same_mean'], g)} | {pc(r['same_near'])} | {f(r['see_mean'], g)} | {'' if r['see30_mean'] is None else f(r['see30_mean'], g)} | {f(r['gain'], g)}（{r['years_better']:.0f}/{r['years']:.0f}年） |")
    L += ["", *sections()]                                             # F〜K と、払ったお金だけの表
    L += ["", *year_sections()]                                        # L〜O
    # ---- 全部
    L += ["", "## 全部の条件（場面 × 目標）", ""]
    for ev in EVJ:
        for g in GOAL:
            rows = [(c, C[c, ev, g, 1.0]) for c in conds if (c, ev, g, 1.0) in C]
            if rows:
                L += [f"### {EVJ[ev]}・{PJ[g]}（{UNIT[g]}）", "", *HEAD] + [f"| {name(c)} | {one(r)} |" for c, r in rows] + [""]
    (WIDE / "wide.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print(len(L), "行 →", WIDE / "wide.md")


_cache = {}


def rd_(p):
    if p not in _cache:
        _cache[p] = rd(p)
    return _cache[p]


if __name__ == "__main__":
    main()

"""「提案 → 結果」の台帳（outcomes.py）のまとめ。決まりは計画の8章「提案と結果の台帳」。事実だけを出し、どれが良いかは決めない。

  python -m homeos.outcomes_table            → out/outcomes/summary.md と t1〜t4 の csv
  python -m homeos.outcomes_table --dir DIR  別の場所の台帳
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
from collections import defaultdict
from operator import add
from pathlib import Path
from statistics import mean, median

from .compare_easy import OUT
from .outcomes import COLS, GOAL, MORE, OF, QUIET, write
from .propose import NAME, PARTS, PLAN, TOL, key_of
from .scene_diff import EV

EVJ = {**EV, **QUIET}
WIDTH = {OF[p]: v["width"] for p, v in PLAN["policies"].items()}
UNIT = {"kid_short": "分", "no_handmade": "日", "yen": "円", "after21": "分"}
PJ = {OF[p]: v for p, v in NAME.items()}
JA = {"laundry:outdoor": "外に干す", "laundry:indoor": "部屋干し", "laundry:dryer": "乾燥機", "laundry:now_indoor": "すぐ取り込んで部屋干し", "laundry:now_dryer": "すぐ取り込んで乾燥機", "laundry:kid": "上の子が取り込む",
      "shop:net": "ネットスーパー", "shop:tomorrow": "買い物を次の日へ", "shop:papa": "パパが買って帰る", "shop:before": "前の日に買う",
      "dinner:full": "遅くても手作り", "dinner:simple": "簡単な料理", "dinner:quick": "惣菜", "dinner:bento": "全員分作って弁当に", "chores:night": "家事を21時より後へ", "chores:tomorrow": "家事を次の日へ"}
EPS = 1e-9
IX = {c: i for i, c in enumerate(COLS)}


def ja(key):
    return "今のまま" if key == "keep" else "＋".join(JA[k] for k in key.split("+"))


class Sc:
    """1つの場面。acts: 行動（next+ を外した名前）→ (実際の差, 見込みの差)。どちらも COLS の順。"""
    __slots__ = ("s", "acts", "parts", "year")


def load(d: Path):
    with open(d / "scenes.csv", encoding="utf-8-sig") as f:
        S = {r["scene"]: r for r in csv.DictReader(f)}
    out = {}
    for p in sorted(d.glob("rows*.csv.gz")):
        with gzip.open(p, "rt", encoding="utf-8-sig", newline="") as f:
            rd = csv.reader(f)
            h = {c: i for i, c in enumerate(next(rd))}
            a, b = [h["d_week_" + c] for c in COLS], [h["d_exp_" + c] for c in COLS]
            for r in rd:
                x = out.get(r[0])
                if x is None:
                    x = out[r[0]] = Sc()
                    x.s, x.acts, x.parts = S[r[0]], {}, {k: set() for k in PARTS}
                    x.year = (x.s["calendar"], x.s["seed"])
                x.acts[r[h["action"]].removeprefix("next+")] = (tuple(float(r[i]) for i in a), tuple(float(r[i]) for i in b))
                for k in PARTS:
                    if r[h[k]]:
                        x.parts[k].add(r[h[k]])
    assert len(out) == len(S)
    by = defaultdict(list)
    for x in out.values():
        by[x.s["event"]].append(x)
    return {e: by[e] for e in EVJ if by[e]}


def q(v, p):
    v = sorted(v)
    return v[min(len(v) - 1, int(p * len(v)))]


# ---------------------------------------------------------------- 1 良くなる行動
def t1(D):
    out = []
    for ev, X in D.items():
        for g, w in WIDTH.items():
            for lim in (0, 1):
                share, best, i, b = [], [], IX[g], IX["broken"]
                for x in X:
                    A = [r for k, (r, _) in x.acts.items() if k != "keep" and not (lim and r[b] > EPS)]
                    share.append(sum(r[i] < -w - EPS for r in A) / (len(x.acts) - 1))
                    best.append(min([0.0] + [r[i] for r in A]))
                out.append({"event": ev, "goal": g, "limit": lim, "scenes": len(X), "actions": mean(len(x.acts) - 1 for x in X), "better_share": mean(share), "any_better": mean(v < -w - EPS for v in best),
                            "best_median": median(best), "best_p10": q(best, .1), "best_p90": q(best, .9), "best_min": min(best), "best_max": max(best), "best_mean": mean(best)})
    return out


# ---------------------------------------------------------------- 2 行動の種類
def t2(D):
    out = []
    for pv in JA:
        for ev, X in D.items():
            R = [x.acts[pv][0] for x in X if pv in x.acts]
            if not R:
                continue
            o = {"part": pv, "event": ev, "scenes": len(R)}
            for c, i in IX.items():
                o["mean_" + c] = mean(r[i] for r in R)
                if c in WIDTH:
                    o["better_" + c], o["worse_" + c] = mean(r[i] < -WIDTH[c] - EPS for r in R), mean(r[i] > WIDTH[c] + EPS for r in R)
            out.append(o)
    return out


# ---------------------------------------------------------------- 3 約束で足りるか
def feats(X) -> dict:
    """場面の様子の列 → (種類, 場面ごとの値)。数の列は境目で、言葉の列は「それか、それ以外か」で分ける。"""
    out = {}
    for c in X[0].s:
        if not c.startswith(("see_", "real_")) and c not in ("weekday", "target_weekday", "month", "season", "days_to_week_end", "time"):
            continue
        v = [x.s[c] for x in X]
        if len(set(v)) < 2:
            continue
        num = []
        for a in v:
            try:
                num.append(int(a[:2]) * 60 + int(a[3:]) if ":" in a else 99.0 if c == "real_rain_first_hour" and a == "" else float(a))
            except ValueError:
                num = None
                break
        out[c] = ("num", num) if num else ("cat", v)
    return out


def cuts(kind, v):
    """分け方の候補（場面の様子だけで決め、結果は見ない）。数は最大8つの境目。"""
    if kind == "cat":
        return sorted(set(v))
    u = sorted(v)
    return sorted({u[int(len(u) * k / 9)] for k in range(1, 9)} - {u[0]})


class Grid:
    """1つの場面の種類で、全部の行動の候補 × 全部の場面。できない部分は飛ばす（約束と同じ）。"""

    def __init__(self, X):
        self.X = X
        vals = [[None] + sorted(set().union(*(x.parts[k] for x in X))) for k in PARTS]
        C = [{k: v for k, v in zip(PARTS, (a, b, c, d)) if v} for a in vals[0] for b in vals[1] for c in vals[2] for d in vals[3]]
        C.sort(key=lambda c: (len(c), key_of(c)))        # 同点なら、変える分野が少ないほう
        self.keys = [key_of(c) for c in C]
        eff = [[x.acts[key_of({k: v for k, v in c.items() if v in x.parts[k]})][0] for c in C] for x in X]
        self.M = {g: [[r[IX[g]] for r in row] for row in eff] for g in (*GOAL, "broken")}
        self.years = sorted({x.year for x in X})

    def total(self, g, ids):
        acc = [0.0] * len(self.keys)
        for i in ids:
            acc = list(map(add, acc, self.M[g][i]))
        return acc


def pick(goal, broken, n, lim) -> int:
    """合計がいちばん良い行動。lim なら、守る条件を破る数が平均で0.1より増えないものだけ。"""
    best = 0
    for i, v in enumerate(goal):
        if v < goal[best] - 1e-6 and not (lim and broken[i] > TOL * n + EPS):
            best = i
    return best


def t3(D):
    fixed, split = [], []
    for ev, X in D.items():
        G, F, n = Grid(X), feats(X), len(X)
        Y = {y: [i for i, x in enumerate(X) if x.year == y] for y in G.years}
        train = {y: [z for z in G.years if z[0] != y[0] and z[1] != y[1]] for y in G.years}
        cv = len(G.years) >= 4 and all(sum(len(Y[z]) for z in t) >= 8 for t in train.values())
        tot = {g: {y: G.total(g, ids) for y, ids in Y.items()} for g in (*GOAL, "broken")}
        summ = lambda g, ys: [sum(v) for v in zip(*(tot[g][y] for y in ys))]          # noqa: E731
        # 列 × 区切り × 年の合計
        B = {}
        for c, (kind, v) in F.items():
            ct = cuts(kind, v)
            if not ct or (kind == "num" and len(ct) < 1):
                continue
            part = [ct.index(a) if kind == "cat" else sum(a >= b for b in ct) for a in v]
            ids = defaultdict(list)
            for i, k in enumerate(part):
                ids[k, X[i].year].append(i)
            B[c] = (kind, ct, {k: len(a) for k, a in ids.items()}, {g: {k: G.total(g, a) for k, a in ids.items()} for g in (*GOAL, "broken")})
        zero = [0.0] * len(G.keys)
        for g, w in WIDTH.items():
            p = next(k for k, v in OF.items() if v == g)
            for lim in (0, 1):
                br = IX["broken"]
                best = [min([0.0] + [r[IX[g]] for r, _ in x.acts.values() if not (lim and r[br] > EPS)]) for x in X]
                a0 = pick(summ(g, G.years), summ("broken", G.years), n, lim)
                fx = {y: pick(summ(g, train[y]), summ("broken", train[y]), sum(len(Y[z]) for z in train[y]), lim) for y in G.years} if cv else {}
                held = [G.M[g][i][fx[y]] for y in fx for i in Y[y]]
                near = [G.M[g][i][a0] <= best[i] + w + EPS for i in range(n)]
                prom = [x.s["promise_" + p] for x in X]
                o = {"event": ev, "goal": g, "limit": lim, "scenes": n, "fixed": G.keys[a0], "fixed_mean": mean(G.M[g][i][a0] for i in range(n)), "fixed_broken": mean(G.M["broken"][i][a0] for i in range(n)),
                     "fixed_heldout": mean(held) if held else "", "best_mean": mean(best), "fixed_near_best": mean(near),
                     "pick_mean": mean(x.acts[x.s["pick_" + p].removeprefix("next+")][0][IX[g]] for x in X), "pick_broken": mean(x.acts[x.s["pick_" + p].removeprefix("next+")][0][br] for x in X),
                     "promise_mean": mean(x.acts[k.removeprefix("next+")][0][IX[g]] for x, k in zip(X, prom)) if prom[0] else "", "promise_broken": mean(x.acts[k.removeprefix("next+")][0][br] for x, k in zip(X, prom)) if prom[0] else ""}
                fixed.append(o)
                if not cv:
                    continue
                for c, (kind, ct, cnt, T) in B.items():
                    K = range(len(ct) + (kind == "num"))

                    def two(ys):
                        """ys の年で、境目と、両側の行動を選ぶ。"""
                        N = {k: sum(cnt.get((k, y), 0) for y in ys) for k in K}
                        Z = {m: {k: [sum(v) for v in zip(*(T[m].get((k, y), zero) for y in ys))] for k in K} for m in (g, "broken")}
                        al = {m: [sum(v) for v in zip(*Z[m].values())] for m in Z}
                        nn, res = sum(N.values()), None
                        for j in range(len(ct)):
                            side = [k for k in K if (k == j if kind == "cat" else k > j)]
                            n1 = sum(N[k] for k in side)
                            if min(n1, nn - n1) < max(4, 0.1 * nn):
                                continue
                            s1 = {m: [sum(v) for v in zip(*(Z[m][k] for k in side))] for m in Z}
                            s0 = {m: [a - b for a, b in zip(al[m], s1[m])] for m in Z}
                            a1, a2 = pick(s1[g], s1["broken"], n1, lim), pick(s0[g], s0["broken"], nn - n1, lim)
                            v = s1[g][a1] + s0[g][a2]
                            if res is None or v < res[0] - 1e-6:
                                res = (v, j, a1, a2, n1)
                        return res
                    gain, yrs = 0.0, 0
                    for y in G.years:
                        r = two(train[y])
                        base = tot[g][y][fx[y]]
                        if r is None:
                            continue
                        side = [k for k in K if (k == r[1] if kind == "cat" else k > r[1])]
                        got = sum(T[g].get((k, y), zero)[r[2] if k in side else r[3]] for k in K)
                        gain += base - got
                        yrs += base - got > 1e-6
                    r = two(G.years)
                    if r is None:
                        continue
                    split.append({"event": ev, "goal": g, "limit": lim, "column": c, "visible": int(not c.startswith("real_")), "cut": ("= " if kind == "cat" else ">= ") + str(ct[r[1]]), "scenes_in": r[4], "scenes": n,
                                  "action_in": G.keys[r[2]], "action_out": G.keys[r[3]], "heldout_gain": gain / n, "years_better": yrs, "years": len(G.years)})
    return fixed, split


# ---------------------------------------------------------------- 4 見込みと実際
def t4(D):
    out = []
    for ev, X in D.items():
        for what in ("全部の行動", *JA):
            R = [[(a, b) for k, (a, b) in x.acts.items() if (k != "keep" if what == "全部の行動" else k == what)] for x in X]
            R = [r for r in R if r]
            if not R:
                continue
            for c, i in IX.items():
                gap = [mean(a[i] - b[i] for a, b in r) for r in R]
                w = WIDTH.get(c, 0)
                out.append({"event": ev, "action": what, "column": c, "scenes": len(R), "expected": mean(mean(b[i] for _, b in r) for r in R), "actual": mean(mean(a[i] for a, _ in r) for r in R), "bias": mean(gap),
                            "abs_median": median(median(abs(a[i] - b[i]) for a, b in r) for r in R),
                            "flip": mean(mean(b[i] < -w - EPS and a[i] > w + EPS for a, b in r) for r in R) if c in WIDTH else ""})
    return out


# ---------------------------------------------------------------- 表
def f(v, g="yen"):
    d = 2 if g in ("no_handmade", "broken", "wet") else 0
    return "—" if v == "" else "0" if abs(v) < 0.5 * 10 ** -d else f"{v:+,.{d}f}"


pc = lambda v: f"{v:.0%}"          # noqa: E731
LIM = ("制限なし", "守る条件を増やさない")


def cut_ja(c, cut):
    if c in ("time", "real_mama_return", "real_papa_return", "see_yday_end") and cut.startswith(">="):
        m = int(float(cut[3:]))
        return f"`{c}` {m // 60}:{m % 60:02d} 以上"
    return f"`{c}` {cut[3:]} 以上" if cut.startswith(">=") else f"`{c}` が {cut[2:] or '空'}"


def md(D, A, P, FX, SP, GP, info):
    n = sum(len(X) for X in D.values())
    L = ["# 「提案 → 結果」の台帳のまとめ", "",
         f"開発用の種 {'・'.join(map(str, info['seeds']))} × 暦 {'・'.join(info['calendars'])} の、提案なしの「今までどおり」の家（{info['family']}）。{n:,}場面 × 取れる行動の全部 ＝ {info['rows']:,}行。決まりは [計画の8章](../../homeos/計画_設定と評価_2026-12-16.md)（結果を見る前に書いた）。", "",
         "- 差はどれも「今のまま」との差で、**週の終わりまで**。マイナスは良い向き（不足・手作りでない日・お金・夜の家事が減る）。",
         f"- 「良くなる・悪くなる」は、幅（子どもとの時間15分、手作り0.5日、お金100円、夜の家事15分）を超えた差だけ。",
         "- 「守る条件を増やさない」は、夕食20:30・家事22時と23:30・食費・簡単な料理の日数を破る数が「今のまま」より増えない行動だけに限った場合。",
         "- **一番良い行動は、結果を見てから選んだもの。** その場で当てられるとは限らない。",
         f"- 天気は{len(info['calendars'])}つの暦の実際の{len(info['calendars'])}年分だけ。種が違っても、同じ暦なら同じ天気。枝に分けたあとは、どの枝にも提案を入れない。",
         "- **どの行も、その場面で1回だけ変えた結果。** 毎回同じ行動を続けた年の結果ではない。週に何日までという条件（簡単な料理の日数・22時過ぎの日数）は、続けると破る数がこの表より増えうる。",
         "- 家事の時刻の割り振りと、買い物・料理の時間は、家のモデルの決まり（多くは[推測]）。", ""]
    if info.get("variant"):
        from .variants import ALL
        L[-1:] = [f"- 条件: **{ALL[info['variant']][0]}**（計画の8章「台帳を広げる」）。年は {'・'.join(info['years'])}。普通の平日は{info['quiet']}日に1日だけ。「別の年」は、選ぶ年が足りないと「—」になる。", ""]
    if info["family"] == "single":
        L[-1:] = ["- **独身の家**: 列の名前の「mama」は本人の帰宅のこと。守る条件（夕食20:30・簡単な料理や惣菜は週に何日まで、など）は「よくある家族」で決めた値のままで、独身に合わせていない。今までどおりの家は惣菜が週4日なので、はじめから多く破っている。",
                  "- 急な飲み会と「今から帰る」のレシピの場面は入っていない。約束はないので「—」。", ""]
    L += ["## 1. 「今のまま」より良くなる行動", "", "「良くなる行動」は、場面ごとの割合の平均。「ある場面」は、良くなる行動が1つでもある場面の割合。", ""]
    for g in GOAL:
        L += [f"### {PJ[g]}（{GOAL[g]}）", "", "| 場面 | 場面の数 | 行動の数 | 良くなる行動 | ある場面 | 一番良い行動の差 まん中（下から1割〜9割） | いちばん大きい | 守る条件を増やさない: ある場面 | 同: 差 まん中（1割〜9割） |", "|---|--:|--:|--:|--:|--:|--:|--:|--:|"]
        for ev in D:
            a, b = [next(r for r in A if (r["event"], r["goal"], r["limit"]) == (ev, g, k)) for k in (0, 1)]
            r_ = lambda r: f"{f(r['best_median'], g)}（{f(r['best_p10'], g)}〜{f(r['best_p90'], g)}）"          # noqa: E731
            L.append(f"| {EVJ[ev]} | {a['scenes']} | {a['actions']:.0f} | {pc(a['better_share'])} | {pc(a['any_better'])} | {r_(a)} | {f(a['best_min'], g)} | {pc(b['any_better'])} | {r_(b)} |")
        L.append("")
    L += ["## 2. 行動の種類ごと（それ1つだけを変えたとき）", "", "目標の列は「良くなる場面／悪くなる場面（平均の差）」。", ""]
    for pv in JA:
        R = [r for r in P if r["part"] == pv]
        if not R:
            continue
        L += [f"### {JA[pv]}（`{pv}`）", "", "| 場面 | 場面の数 | " + ("子どもとの時間の不足（分） | " if "kid_short" in GOAL else "") + "手作りでない日 | お金（円） | 21時より後の家事（分） | 家事と買い物（分） | 食品ロス（g） | 濡れた洗濯物（回） | 守る条件を破った数 |", "|---|--:|" + "--:|" * (len(GOAL) + 4)]
        L += [f"| {EVJ[r['event']]} | {r['scenes']} | " + " | ".join(f"{pc(r['better_' + g])}／{pc(r['worse_' + g])}（{f(r['mean_' + g], g)}）" for g in GOAL) + " | " + " | ".join(f(r["mean_" + c], c) for c in ("time", "loss_g", "wet", "broken")) + " |" for r in R] + [""]
    L += ["## 3. いつも同じ行動で足りるか", "", "- **いつも同じ行動**: その場面の種類で、平均がいちばん良い1つの行動（できない部分は飛ばす）。「別の年」は、種も暦も違う4年で選び、残した年で測った平均。",
          "- **場面ごとの一番**: あとから選んだ上限の平均。「ほぼ同じ」は、いつも同じ行動が、場面ごとの一番と幅の中で同じだった場面の割合。", "- エンジンと約束は、守る条件とお金の範囲と「今のまま」の線に従って選んだもの（約束は種11〜14の家で決めた）。（ ）は守る条件を破った数の差。", ""]
    for g in GOAL:
        L += [f"### {PJ[g]}（{UNIT[g]}）", "", "| 場面 | 選び方 | いつも同じ行動 | その平均 | 別の年 | 場面ごとの一番 | ほぼ同じ | エンジン | 約束 |", "|---|---|---|--:|--:|--:|--:|--:|--:|"]
        for r in FX:
            if r["goal"] == g:
                e = (f"{f(r['pick_mean'], g)}（{f(r['pick_broken'], 'broken')}）", "—" if r["promise_mean"] == "" else f"{f(r['promise_mean'], g)}（{f(r['promise_broken'], 'broken')}）") if not r["limit"] else ("〃", "〃")
                L.append(f"| {EVJ[r['event']]} | {LIM[r['limit']]} | {ja(r['fixed'])} | {f(r['fixed_mean'], g)}（{f(r['fixed_broken'], 'broken')}） | {f(r['fixed_heldout'], g)} | {f(r['best_mean'], g)} | {pc(r['fixed_near_best'])} | {e[0]} | {e[1]} |")
        L.append("")
    L += ["### 場面の様子1つで分けると、どれだけ良くなるか", "", "「良くなる分」は、別の年で測った、いつも同じ行動との差の1場面あたりの平均（プラスが良い）。良い順に、その時点で見えている列を3つ、あとから分かる列（`real_`）を2つ。プラスで、分けた両側の行動が違うものだけ。守る条件を増やさない選び方の分で、制限なしは csv。", "",
          "「残り」は、別の年で測った「いつも同じ行動」と「場面ごとの一番」の差。", ""]
    for g in GOAL:
        L += [f"#### {PJ[g]}（{UNIT[g]}）", "", "| 場面 | 残り | 分け方 | 良くなる分 | 良くなった年 | そのとき | それ以外 |", "|---|--:|---|--:|--:|---|---|"]
        for ev in D:
            o = next(r for r in FX if (r["event"], r["goal"], r["limit"]) == (ev, g, 1))
            if o["fixed_heldout"] == "":
                L.append(f"| {EVJ[ev]} | — | 場面が少なく、別の年で確かめられない | — | — | — | — |")
                continue
            R = sorted((r for r in SP if (r["event"], r["goal"], r["limit"]) == (ev, g, 1) and r["action_in"] != r["action_out"] and r["heldout_gain"] > (0.005 if g == "no_handmade" else 0.5)), key=lambda r: -r["heldout_gain"])
            R = [r for r in R if r["visible"]][:3] + [r for r in R if not r["visible"]][:2]
            rest = f(o["fixed_heldout"] - o["best_mean"], g).lstrip("+")
            if not R:
                L.append(f"| {EVJ[ev]} | {rest} | 良くなる分け方なし | — | — | — | — |")
            L += [f"| {EVJ[ev]} | {rest} | {cut_ja(r['column'], r['cut'])}（{r['scenes_in']}/{r['scenes']}場面） | {f(r['heldout_gain'], g)} | {r['years_better']}/{r['years']} | {ja(r['action_in'])} | {ja(r['action_out'])} |" for r in R]
        L.append("")
    L += ["## 4. 見込みと実際のずれ", "", "「今のまま」との差について、実際 − 見込み。プラスは、実際のほうが見込みより悪かった。場面ごとに平均してから、場面で平均した。見込みは未来10通りの平均、実際は1通りなので、ずれの大きさには運の分が入る。「逆」は、良くなる見込みだったのに実際は悪くなった割合。", "",
          "### 場面の種類ごと（全部の行動）", "", "| 場面 | " + " | ".join(f"{PJ[g]}（{UNIT[g]}）: かたより／大きさ／逆" for g in GOAL) + " | 守る条件: かたより |", "|---|" + "--:|" * (len(GOAL) + 1)]
    gp = {(r["event"], r["action"], r["column"]): r for r in GP}
    for ev in D:
        L.append(f"| {EVJ[ev]} | " + " | ".join((lambda r: f"{f(r['bias'], g)}／{f(r['abs_median'], g).lstrip('+')}／{pc(r['flip'])}")(gp[ev, "全部の行動", g]) for g in GOAL) + f" | {f(gp[ev, '全部の行動', 'broken']['bias'], 'broken')} |")
    L += ["", "### かたよりが大きい行動と場面", "", "1つだけ変えた行動で、場面が20以上あるもの。かたよりを幅で割って、大きい順に15。", "", "| 行動 | 場面 | 目標 | 場面の数 | 見込みの差 | 実際の差 | かたより | 大きさ |", "|---|---|---|--:|--:|--:|--:|--:|"]
    T = sorted((r for r in GP if r["action"] != "全部の行動" and r["column"] in GOAL and r["scenes"] >= 20), key=lambda r: -abs(r["bias"]) / WIDTH[r["column"]])[:15]
    L += [f"| {JA[r['action']]} | {EVJ[r['event']]} | {PJ[r['column']]}（{UNIT[r['column']]}） | {r['scenes']} | {f(r['expected'], r['column'])} | {f(r['actual'], r['column'])} | {f(r['bias'], r['column'])} | {f(r['abs_median'], r['column']).lstrip('+')} |" for r in T]
    return L


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(OUT / "outcomes"))
    d = Path(ap.parse_args().dir)
    D = load(d)
    info = json.loads((d / "info.json").read_text(encoding="utf-8"))
    if info["family"] != "family":                       # 子どもがいない家では「家族の時間」を出さない
        WIDTH.pop("kid_short"), GOAL.pop("kid_short")
    A, P, (FX, SP), GP = t1(D), t2(D), t3(D), t4(D)
    for name, r in (("t1_better", A), ("t2_parts", P), ("t3_fixed", FX), ("t3_split", SP), ("t4_gap", GP)):
        if r:
            write(d / f"{name}.csv", r)
    (d / "summary.md").write_text("\n".join(md(D, A, P, FX, SP, GP, info)) + "\n", encoding="utf-8")
    print(len(D), "種類", sum(map(len, D.values())), "場面 →", d / "summary.md")


if __name__ == "__main__":
    main()

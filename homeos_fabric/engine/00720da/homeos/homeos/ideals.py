"""理想から選ぶ（12/15 の小さな試作。18_理想から逆算する設計_案.md の2章）。ふだんの勧め（engine.recommend）はまだ変えていない。

選び方:
  1 守る条件を破る段取りを外す（LIMITS）
  2 残りから、家族の理想の目標にいちばん近いもの（IDEALS の gap がいちばん小さいもの）を探す
  3 差が「ほぼ同じ」の幅（eps）の中にあるものは、使うお金が少ないほう、お金も100円以内なら時間が少ないほう、
    時間も5分以内なら今の段取りから変える分野が少ないほう
  4 譲れる範囲（1回に増えるお金 EXTRA_YEN まで）を出るもの、家族のだれかの仕事を動かすものは、勝手に選ばず「家族に聞く」
「効率重視」は今までの点数（円に直して足す）で選ぶ。
"""
from __future__ import annotations

import random
import time
from dataclasses import dataclass
from typing import Callable

from .engine import _blind_lots, period_of, sample_future

KID_TARGET = 120          # 平日の17〜21時に子どもと過ごす時間の仮の目標（分）。今の暮らしの平日の平均は約124分
NIGHT_TARGET = 1260       # 夜のゆとり: 21時に家事が終わっている
EXTRA_YEN = 1000          # 譲れる範囲: 月5,000円まで増えてよい ÷ 遅い帰りは月に約4〜5回 [推測]
LAST_CHORE = 1410         # 守る条件: 家事は23:30までに終わる（寝る時刻） [推測]
LAST_DINNER = 1230        # 守る条件: 夕食は20:30までに作り始める [推測]
EPS_MIN = 5               # 時間の理想の「ほぼ同じ」の幅。家の時計の1きざみ（5分）。12/15 に10分から狭めた（ideal_trial_notes.md）
QUICK_AFTER = 1170        # 料理を楽しむ: 19:30 までに作り始めた手作りの夕食だけを数える（ゆとりがあった）


@dataclass
class Ideal:
    key: str
    name: str
    unit: str
    eps: float            # これより差が小さければ「ほぼ同じ」
    gap: Callable         # 1つの未来 → 目標までの差（小さいほど理想に近い）


def _days(f):
    return lambda r: sum(f(e) for e in r["eve"])


IDEALS = [
    Ideal("kids", "子どもとの時間", "分", EPS_MIN, _days(lambda e: max(0, KID_TARGET - e["kid_min"]))),
    Ideal("cooking", "料理を楽しむ", "回", 0.2, _days(lambda e: 0 if e["dinner"] in ("handmade", "stock") and e["dinner_at"] <= QUICK_AFTER else 1)),
    Ideal("trip", "旅行の積立", "円", 100, lambda r: r["yen"]),
    Ideal("night", "夜のゆとり", "分", EPS_MIN, _days(lambda e: max(0, e["end"] - NIGHT_TARGET))),
    Ideal("efficient", "効率重視（今までの点数）", "点", 20, lambda r: r["score"]),
]


# ---------------------------------------------------------------- 段取り（夕食 × 片付けと家事 × 買い物 × 電気）
@dataclass
class Combo:
    key: str
    parts: dict           # 分野ごとの言い方（夕食・家事・買い物・電気）
    apply: Callable
    ask: str = ""         # 家族に聞かないと決められないこと


def combos(h, who) -> list[Combo]:
    """「今日は遅くなる」が来た時点で取れる段取り。先頭は「このまま」。10〜20通り。who: husband / wife"""
    p = h.plan
    n = h.persons
    eats_out = who == "husband" and h.wd.husband_eats_out
    planned = p.dinner
    shop_left = p.shop is not None and "shop" not in h.done and p.shop_by == "wife"

    def d_plan(x): pass
    def d_bento(x): x.carry_leftover_lunch = True
    def d_full(x): x.plan.dinner, x.plan.late_cook, x.plan.portions = "stock" if planned == "quick" else planned, True, n - bool(eats_out)
    def d_simple(x): x.plan.dinner, x.plan.portions = "simple", n - bool(eats_out)
    def d_quick(x): x.plan.dinner = "quick"
    ja_plan = "惣菜（いつもの金曜どおり）" if planned == "quick" else ("手作り（19:30を過ぎたら惣菜）" if who == "wife" else "手作り（いつもどおり4人分）")
    dinners = [("plan", ja_plan, d_plan)]
    if eats_out and planned == "handmade":
        dinners.append(("bento", "手作り（パパの分は明日の弁当に）", d_bento))
    if planned == "quick" or who == "wife":
        dinners.append(("full", "手作り" + ("（冷蔵庫の材料で）" if planned == "quick" else "（遅くなっても作る）"), d_full))
    elif eats_out:
        dinners.append(("full", "手作り（3人分）", d_full))
    dinners.append(("simple", "簡単な料理（同じ材料を1皿に）", d_simple))
    if planned != "quick":
        dinners.append(("quick", "惣菜", d_quick))

    def c_usual(x): pass
    def c_night(x):
        x.defer = {"cleanup": "night", "fold": "night", "tidy": "night"}
        x.plan.dish_night = True
    def c_tomorrow(x): x.defer = {"fold": "tomorrow", "tidy": "tomorrow"}
    chores = [("usual", "いつもどおり夕食のあとに", "いつもどおり", c_usual),
              ("night", "片付け・洗濯物・掃除は21時より後に", "食洗機は23時（安い電気）", c_night),
              ("tomorrow", "洗濯物と掃除は明日に回す", "いつもどおり", c_tomorrow)]

    def s_plan(x): pass
    def s_net(x): x.plan.netsuper, x.plan.shop = 1110, None
    shop_ja = "ママが帰りに買う" if shop_left else "なし（買い物の日ではない・もう済んだ）"
    out = []

    def add(dk, ck, sk="plan", papa=False):
        d, c = next(x for x in dinners if x[0] == dk), next(x for x in chores if x[0] == ck)

        def f(x):
            if papa:
                x.plan.husband_early = 1080
            d[2](x); c[3](x)
            if sk == "net":
                s_net(x)
            x._presence()
        key = "+".join([dk, ck] + (["net"] if sk == "net" else []) + (["papa"] if papa else []))
        out.append(Combo("keep" if key == "plan+usual" else key,
                         {"夕食": d[1], "家事": c[1], "買い物": "ネットスーパー（18:30に届く）" if sk == "net" else shop_ja, "電気": c[2],
                          **({"パパ": "18:00に帰る"} if papa else {})},
                         f, "パパに18:00に帰れるか" if papa else ""))
    for dk, *_ in dinners:
        for ck, *_ in chores:
            add(dk, ck)
    if shop_left:                                  # 買い物がまだなら、代わりにネットスーパー（片付けは いつもどおり／21時より後 だけ）
        for dk in ("plan", "simple") if planned != "quick" else ("plan", "full"):
            for ck in ("usual", "night"):
                add(dk, ck, "net")
    if who == "wife" and h.wd.fever is None and h.away["husband"] and h.away["husband"][0][1] > 1080 and h.m <= 1000:
        for dk in ("plan", "simple"):
            add(dk, "usual", papa=True)            # パパに早く帰ってもらう（仕事を動かすので、必ず家族に聞く）
    return out[:20]


# ---------------------------------------------------------------- 未来を動かす
def play(h, combo, world, horizon, dt=15, blind=True):
    """段取りを入れて、horizon 日先の0時まで動かす → 期間の合計と、夕方の時間（1日ごと）。"""
    x = h.clone(world, dt=dt, noise=False)
    if blind:
        _blind_lots(x, h.d)
    combo.apply(x)
    x._presence()
    x.run_until(h.d + horizon, 0)
    r = period_of(h.cfg, x)
    r["yen"] = r["elec_yen"] + r["food_yen"]
    r["time_min"] = r["chore_min"] + r["shopping_min"]
    r["eve"] = [d["eve"] for d in x.day_rows]
    r["quick"] = x.day_rows[0]["dinner"]
    return r


def broken(r) -> bool:
    e = r["eve"][0]
    return e["end"] > LAST_CHORE or (e["dinner_at"] or 0) > LAST_DINNER


MEAN = ("yen", "elec_yen", "food_yen", "time_min", "loss_g", "score")


def evaluate(h, who, n=10, horizon=3, seed=0):
    """同じ10通りの未来で、段取りを全部動かす。→ 段取り名 → 平均の表（理想ごとの差もここで出す）"""
    t0 = time.perf_counter()
    rng = random.Random(seed * 7919 + h.d * 1440 + h.m)
    futures = [sample_future(h, rng, horizon) for _ in range(n)]
    cs = combos(h, who)
    out = []
    for c in cs:
        rs = [play(h, c, fw, horizon) for fw in futures]
        out.append(summary(c, rs))
    return {"combos": cs, "rows": out, "compute_s": round(time.perf_counter() - t0, 2)}


def summary(c, rs):
    n = len(rs)
    avg = lambda f: sum(f(r) for r in rs) / n
    return {"key": c.key, "parts": c.parts, "ask": c.ask, **{k: avg(lambda r: r[k]) for k in MEAN},
            "kid_today": avg(lambda r: r["eve"][0]["kid_min"]), "kid_tomorrow": avg(lambda r: r["eve"][1]["kid_min"]) if len(rs[0]["eve"]) > 1 else 0,
            "end_today": avg(lambda r: r["eve"][0]["end"]), "home_cook": avg(lambda r: r["eve"][0]["dinner"] in ("handmade", "stock")),
            "broken": avg(broken), "gap": {i.key: avg(i.gap) for i in IDEALS}}


# ---------------------------------------------------------------- 選ぶ
def _near_best(rs, ideal, base):
    """目標にいちばん近いものと「ほぼ同じ」の中から、お金（100円以内は同じ）→ 時間（5分以内は同じ）→ 今の段取りから変える分野が少ない順に選ぶ。
    最後の決まりがないと、食洗機の電気代の数円だけで「21時より後に回す」が選ばれ、見かけの違いが増える。"""
    g = min(r["gap"][ideal.key] for r in rs)
    near = [r for r in rs if r["gap"][ideal.key] <= g + ideal.eps]
    if ideal.key != "efficient":                   # 効率重視の点数には、お金も時間も入っている
        yen = min(r["yen"] for r in near)
        near = [r for r in near if r["yen"] <= yen + 100]
        t = min(r["time_min"] for r in near)
        near = [r for r in near if r["time_min"] <= t + 5]
    change = lambda r: sum(r["parts"].get(k) != v for k, v in base["parts"].items()) + bool(r["ask"])
    return min(near, key=lambda r: (change(r), r["gap"][ideal.key]))


def choose(rows, ideal: Ideal):
    """→ {"pick": 譲れる範囲の中での勧め, "ask": 範囲を出るが、もっと理想に近い段取り（家族に聞く。なければ None）, "removed": 守る条件で外した数}"""
    base = rows[0]
    free = [r for r in rows if not r["ask"]]
    if ideal.key == "efficient":                   # 今までの選び方: 守る条件も譲れる範囲もなく、点数だけ
        return {"pick": _near_best(free, ideal, base), "ask": None, "removed": 0}
    least = min(r["broken"] for r in free)
    ok = [r for r in rows if r["broken"] <= least + 0.1]      # だれも帰れない日は全部が条件を破るので、いちばん破らないものに合わせる
    inside = [r for r in ok if not r["ask"] and r["yen"] <= base["yen"] + EXTRA_YEN] or [base]
    pick, top = _near_best(inside, ideal, base), _near_best(ok, ideal, base)
    ask = top if top["gap"][ideal.key] < pick["gap"][ideal.key] - ideal.eps else None
    return {"pick": pick, "ask": ask, "removed": len(rows) - len(ok)}

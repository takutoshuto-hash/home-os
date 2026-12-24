"""台帳の条件ちがい（計画の8章「台帳を広げる」）。家の設定・推測の値・天気の年だけを変える。家のモデルの本体は変えない。

make(名前, 暦, 種) → (cfg, world)。設定にない決めごと（evening.py の割り振りなど）は、このプロセスの中だけで差し替え、呼ぶたびに元へ戻してから入れる。
"""
from __future__ import annotations

import copy
import datetime as dt
import random

from contextlib import contextmanager

from . import engine, evening, outcomes, propose, real_weather
from .config import _wrap
from .house import House
from .scenes import freeze
from .world import DAY_AHEAD, latest_forecast, pick_bin

real_weather.PERIODS.setdefault("2024", dt.date(2024, 1, 1))      # 公式データの2024年。日射の晴れの値と雨の続きやすさを決めた年でもある
_ORG = {"sample": engine.sample_future, "timeline": evening.timeline, "choices": propose.choices, "next": propose.choices_next, "PARTS": propose.PARTS, "SET": dict(propose.SET),
        "TIDY": dict(evening.TIDY), "PREP": dict(evening.PREP), "start_day": House._start_day, "clone": House.clone}
PAPA_DAY, MAMA_DAY = 2, 1                                          # くせのある家: パパは水曜、ママは火曜が遅い [こちらで決めた]


# ---------------------------------------------------------------- 設定を変える
def _food(k):
    def fn(c):
        for m, g in c["food"]["recipe"]["dinner"].items():
            c["food"]["recipe"]["dinner"][m] = g * k
    return fn


def _cook(k):
    def fn(c):
        ch = c["chores"]
        ch["dinner_simple"] = ch.get("dinner_simple", 35) * k
        ch["dinner_handmade"] *= k
        ch["dinner_quick"] *= k
        evening.PREP = {"quick": 5 * k, "simple": 20 * k, "handmade": 45 * k, "stock": 45 * k}
    return fn


def _set(*path, v):
    def fn(c):
        for p in path[:-1]:
            c = c[p]
        c[path[-1]] = v
    return fn


def _tidy(**kw):
    return lambda c: evening.TIDY.update(kw)


def stretch(bins, k):
    """帰宅の分布の、まん中より遅い側だけを k 倍に伸び縮みさせる。"""
    med, out = outcomes._typical(bins), []
    for lo, hi, p in bins:
        if hi <= med:
            out.append([lo, hi, p])
            continue
        if lo < med:
            q = p * (med - lo) / (hi - lo)
            out.append([lo, med, q])
            lo, p = med, p - q
        out.append([*(min(top, round(med + (x - med) * k)) for x, top in ((lo, 1430), (hi, 1435))), p])     # 0時を過ぎる分は 23:50〜55
    return out


def _delay(k):
    def fn(c):
        for w in ("husband", "wife"):
            c["people"][w]["return_bins"] = stretch(c["people"][w]["return_bins"], k)
    return fn


def _one(c):
    """45家族の「片働き＋子2人・太陽光つき戸建」（family_mix）と同じ設定。出来事の乱数をそろえるため、暦の引き方は「よくある家族」のまま。"""
    from .family_mix import build
    m = build("one_kids2", "solar")
    for k in ("food", "chores", "people", "fever", "late_mama", "sale", "ideal"):
        c[k] = copy.deepcopy(dict(m[k]))
    c["has_dryer"] = True
    c["people"]["wife"]["return_bins"] = [[960, 965, 1.0]]         # 家にいるので使わない。22時すぎを数えるとき「帰りが遅い日」にならないように


def _kid_until(end, small=False):
    """子どもと過ごせる時間の終わり（寝る時刻）だけを変える。家事の時刻の決まりは変えない。"""
    def fn(c):
        def tl(h):
            e = _ORG["timeline"](h)
            n = {"wife": 0, "husband": 0}
            kid = 0
            for x in range(evening.FROM, end, 5):
                if not h.home("kids", x):
                    continue
                free = [p for p in n if h.home(p, x) and not any(a < x + 5 and b > x for a, b, q, _ in e["blocks"] if q == p)]
                kid += 5 if free else 0
                for p in free:
                    n[p] += 5
            return {**e, "kid_min": kid, "kid_wife": n["wife"], "kid_husband": n["husband"]}
        evening.timeline = tl
        if small:                                                 # 保育園くらい: 洗濯物の取り込みは頼めない
            def ch(h):
                o = _ORG["choices"](h)
                o["laundry"] = [a for a in o["laundry"] if a[0] != "kid"]
                return o
            outcomes.choices = propose.choices = ch
    return fn


# ---------------------------------------------------------------- 毎週決まった曜日が遅い
def _habit_bins(cfg, who, weekday):
    b = cfg["people"][who]["return_bins"]
    lim = cfg["late"]["eats_out_if_after"] if who == "husband" else cfg["late_mama"]["if_after"]
    late = weekday == (PAPA_DAY if who == "husband" else MAMA_DAY)
    return [x for x in b if (x[0] >= lim) == late]


def _habit_world(cfg, w):
    la, lm = cfg.late, cfg.late_mama
    for t in w.days:
        if not t.workday:
            continue
        r = random.Random(t.seed ^ 0x4AB1)
        t.husband_return, t.wife_return = (pick_bin(r, _habit_bins(cfg, x, t.weekday)) for x in ("husband", "wife"))
        u = [r.random() for _ in range(3)]
        n1, n2 = r.randint(la.notice_from // 5, la.notice_to // 5) * 5, r.randint(lm.notice_from // 5, lm.notice_to // 5) * 5
        t.husband_eats_out = t.husband_return >= la.eats_out_if_after and u[0] < la.eats_out_p
        t.late_notice = n1 if t.husband_eats_out and u[1] < la.notice_p else None
        t.wife_late_notice = n2 if t.wife_return >= lm.if_after and u[2] < lm.notice_p else None


def _habit_sample(h, rng, hz):
    """エンジンも曜日のくせを知っている（家族から聞いてある）ことにする。"""
    fw, cfg, d, m = _ORG["sample"](h, rng, hz), h.cfg, h.d, h.m
    now = h.world.day(d)
    for dd, t in fw.days.items():
        if not t.workday:
            continue
        r = random.Random(t.seed ^ rng.getrandbits(32))
        for who, note in (("husband", now.late_notice), ("wife", now.wife_late_notice)):
            b = _habit_bins(cfg, who, t.weekday)
            if dd > d:
                setattr(t, who + "_return", pick_bin(r, b))
            elif (m >= getattr(now, who + "_return") and h.home(who, m)) or (note is not None and note <= m):
                continue
            else:
                setattr(t, who + "_return", engine._cond_bin(r, b, m))
            if who == "husband":
                p = cfg.late.eats_out_p * (1 if dd > d or m < cfg.late.notice_from else 1 - cfg.late.notice_p)
                t.husband_eats_out = t.husband_return >= cfg.late.eats_out_if_after and r.random() < p
    return fw


WD = lambda *q: ["out" if d == 5 else "quick" if d in q else "handmade" for d in range(7)]       # noqa: E731
A = {
    "A1_fixed": ("帰宅: 毎週決まった曜日が遅い（パパ水・ママ火）", None),
    "A1_big": ("帰宅: 遅れが大きい（いつもより遅い分が1.5倍）", _delay(1.5)), "A1_small": ("帰宅: 遅れが小さい（同0.5倍）", _delay(0.5)),
    "A2_quick0": ("夕食: 平日は毎日手作りの予定", _set("weekly", "dinner", v=WD())), "A2_quick2": ("夕食: 惣菜が週2日（水・金）の予定", _set("weekly", "dinner", v=WD(2, 4))),
    "A3_one": ("働き方: 片方だけ働く（45家族の片働き＋子2人）", _one),
    "A3_small": ("子どもが小さい（20時に寝る）", _kid_until(1200, True)), "A3_teen": ("子どもが大きい（22時まで起きている）", _kid_until(1320)),
}
B = {}
for _n, _ja, _lo, _hi, _f in (
        ("rain_shop", "雨の日の買い物の長さ", "+0分", "+20分", [_set("shopping_min", "rain_extra", v=x) for x in (0, 20)]),
        ("indoor", "部屋干しが乾く時間", "6時間", "10時間", [_set("laundry", "indoor_min", v=x) for x in (360, 600)]),
        ("cook", "夕食を作る・片付ける時間", "0.7倍", "1.3倍", [_cook(x) for x in (0.7, 1.3)]),
        ("shop", "買い物の時間（ママ45・パパ25分）", "30・17分", "60・33分", [lambda c, w=w, p=p: c["shopping_min"].update(wife=w, husband=p) for w, p in ((30, 17), (60, 33))]),
        ("tidy_eve", "掃除・雑事のうち夕食のあとにする分（60分）", "30分", "88分", [_tidy(before=x) for x in (30, 88)]),
        ("tidy_night", "掃除・雑事のうち21時より後にする分（30分）", "0分", "58分", [_tidy(after=x) for x in (0, 58)]),
        ("quick_after", "手作りをやめて惣菜にする時刻（19:30）", "19:00", "20:00", [_set("weekly", "quick_after", v=x) for x in (1140, 1200)]),
        ("quick_yen", "惣菜の夕食の値段（2,400円）", "1,800円", "3,000円", [_set("food", "quick_dinner_yen", v=x) for x in (1800, 3000)]),
        ("look", "買う前に覚えている在庫の割合（0.6）", "0.4", "0.8", [_set("food", "shop_visibility", v=x) for x in (0.4, 0.8)]),
        ("amount", "夕食1回の材料の量", "0.8倍", "1.2倍", [_food(x) for x in (0.8, 1.2)]),
        ("net_fee", "ネットスーパーの配達料（330円）", "0円", "660円", [_set("food", "netsuper_fee", v=x) for x in (0, 660)])):
    for _s, _v, _fn in (("lo", _lo, _f[0]), ("hi", _hi, _f[1])):
        B[f"B_{_n}_{_s}"] = (f"{_ja} → {_v}", _fn)

# ---------------------------------------------------------------- 行動を足す（H）
def _soon(h, day):
    """冷凍する食材: あと2日以内の肉・魚と、傷みかけが見えた食材（day は、する日）。"""
    return [l.id for l in h.inv if not l.frozen and l.cat != "leftover" and l.g > 0 and l.label >= day and (l.seen or l.cat == "meat" and l.label <= day + 2)]


def _food_part(x, v):
    if v in ("freeze", "both"):
        n = len(x.clog)
        for i in _soon(x, x.d):
            freeze(x, i, 1.0)
        if x.track and x.m and not x.adult_home(x.m):          # 大人が家にいなければ、帰ってからの家事
            t = min(1435, x.next_adult_return(x.m))
            x.clog = list(x.clog[:n]) + [(w, t, g) for w, _, g in x.clog[n:]]
    if v in ("aware", "both"):
        x.stock_aware_until = max(x.stock_aware_until, x.d + 4)
    if v == "first":
        x.plan.priority = [l.id for l in x.inv if l.seen and not l.frozen] + list(x.plan.priority)


def _laundry_until(x, v):
    if v.startswith("until"):
        if x.ls in ("none", "wash"):
            x.plan.method = "outdoor"
        x.plan.take_in_at, x.plan.take_in_then = int(v[5:]), "dryer"
    else:
        propose._laundry(x, v)


def _until(h, day, m0):
    """途中まで外で干すときの、取り込む時刻（雨の予報の45分前）。短すぎれば None。"""
    t = h.world.day(day)
    fc = t.fc[DAY_AHEAD] if day > h.d else latest_forecast(t, h.m)
    hours = [x for x in range(m0 // 60, 17) if fc["rain_p"][x] >= 0.5]
    at = hours[0] * 60 - 45 if hours else 0
    return at if at > m0 + 30 else None


def _more(h, nxt):
    o = _ORG["next" if nxt else "choices"](h)
    day = h.d + nxt
    F = [("aware", "この先4日の買い物は、冷蔵庫を見て減らす")]
    if _soon(h, day):
        F += [("freeze", "早く使う食材を冷凍する"), ("both", "早く使う食材を冷凍し、この先4日の買い物も減らす")]
    if any(l.seen and not l.frozen for l in h.inv) and (nxt or "dinner" not in h.done):
        F.append(("first", "傷みかけた食材を、夕食で先に使う"))
    o["food"] = F
    if h.has_dryer and (not h.world.day(day).workday or not nxt and propose._fever(h)):
        start = 540 if not h.world.day(day).workday else 390
        m0 = start + 60 if nxt or h.ls in ("none", "wash") else h.m
        at = _until(h, day, m0) if (o["laundry"] or h.ls == "out") and (nxt or h.plan.wash and h.ls in ("none", "wash", "out")) else None
        if at:
            o["laundry"] = o["laundry"] + [(f"until{at}", "途中まで外で干し、雨の前に取り込んで乾燥機にかける")]
    return o


def _add4(c):
    propose.PARTS = (*_ORG["PARTS"], "food")
    propose.SET = {**propose.SET, "food": _food_part, "laundry": _laundry_until}
    outcomes.choices = propose.choices = lambda h: _more(h, False)
    outcomes.choices_next = propose.choices_next = lambda h: _more(h, True)


H = {"H_add4": ("行動を4つ足した家", _add4)}


# ---------------------------------------------------------------- 連絡の早さ（J）
def _call(by):
    def fn(c):
        for k in ("late", "late_mama"):
            c[k]["notice_from"] += by
            c[k]["notice_to"] += by
    return fn


def _fever_call(by):
    def fn(c):
        c["fever"]["call_from"] += by
        c["fever"]["call_to"] += by
    return fn


J = {"J_call_early": ("帰宅の連絡が1時間早い", _call(-60)), "J_call_late": ("帰宅の連絡が1時間遅い", _call(60)),
     "J_fever_early": ("発熱の呼び出しが1時間早い", _fever_call(-60)), "J_fever_late": ("発熱の呼び出しが1時間遅い", _fever_call(60))}

# ---------------------------------------------------------------- 思い込みのずれ（F）: 本当の家だけを変え、エンジンは元の家のままと思っている
F = {"F_" + k: ((A.get(k) or B.get(k))[0] + "（エンジンは知らない）", (A.get(k) or B.get(k))[1])
     for k in ("A1_big", "A1_small", "A1_fixed", "B_cook_lo", "B_cook_hi", "B_shop_lo", "B_shop_hi", "B_tidy_eve_lo", "B_tidy_eve_hi", "B_quick_yen_lo", "B_quick_yen_hi")}

# ---------------------------------------------------------------- 同時のずれ（G）: B の11の値を、下〜上の間から一様に引く
RANGE = {"rain_shop": (0, 20), "indoor": (360, 600), "cook": (0.7, 1.3), "shop": (0, 1), "tidy_eve": (30, 88), "tidy_night": (0, 58), "quick_after": (1140, 1200),
         "quick_yen": (1800, 3000), "look": (0.4, 0.8), "amount": (0.8, 1.2), "net_fee": (0, 660)}


def lots(n=30, seed=20261217):
    r, out = random.Random(seed), []
    while len(out) < n:
        v = {k: r.uniform(*x) for k, x in RANGE.items()}
        if v["tidy_eve"] + v["tidy_night"] > 118:
            continue
        for k in ("rain_shop", "indoor", "quick_after"):          # 5分きざみで動くもの
            v[k] = round(v[k] / 5) * 5
        out.append({k: round(x, 3) for k, x in v.items()})
    return out


def _many(v):
    def fn(c):
        for f in (_set("shopping_min", "rain_extra", v=v["rain_shop"]), _set("laundry", "indoor_min", v=v["indoor"]), _cook(v["cook"]),
                  lambda c: c["shopping_min"].update(wife=round(30 + 30 * v["shop"]), husband=round(17 + 16 * v["shop"])),
                  _tidy(before=v["tidy_eve"], after=v["tidy_night"]), _set("weekly", "quick_after", v=v["quick_after"]), _set("food", "quick_dinner_yen", v=v["quick_yen"]),
                  _set("food", "shop_visibility", v=v["look"]), _food(v["amount"]), _set("food", "netsuper_fee", v=v["net_fee"])):
            f(c)
    return fn


G = {f"G_{i:02d}": (f"推測の値を同時に振った家 {i + 1}", _many(v)) for i, v in enumerate(lots())}

# ---------------------------------------------------------------- 家の違い × 同時のずれ（M）: A の8条件 × G のくじの先頭10
M = {f"M_{a}_{i:02d}": (f"{ja}・推測の値を同時に振った家 {i + 1}", (lambda f, v: lambda c: ((f or (lambda _: None))(c), _many(v)(c)))(f, v)) for a, (ja, f) in A.items() for i, v in enumerate(lots()[:10])}


# ---------------------------------------------------------------- 残りの行動（O）: 家のモデルにもう動きがあるものだけ
FIVE = {"shop:bulk": "次の買い物の日の分までまとめ買い", "shop:none": "買い物に行かず、足りない分だけコンビニ", "shop:net17": "ネットスーパー（17:00の便）", "early:papa": "パパが早く帰る", "chores:sat": "たたむのと掃除を土曜まで回す"}


def _next_shop(x):
    """次に買い物へ行く日。なければ None。"""
    return next((d for d in range(x.d + 1, x.d + 8) if ((x.wd.weekday + d - x.d) % 7 in x.cfg.weekly.shop_days or d in x.shop_add) and d not in x.shop_skip), None)


def _shop_more(x, v):
    if v == "bulk":                                       # 買う量は、家が「次に行く日」までの分を自分で決める
        d = _next_shop(x)
        if d is not None:
            x.shop_skip = set(x.shop_skip) | {d}
    elif v == "none":
        x.plan.shop = None
    elif v == "net17":
        x.plan.shop, x.plan.netsuper = None, 1020
    else:
        propose._shop(x, v)


def _early_papa(x, v):
    """18:00 か、頼んでから60分後に家に着く（propose の「家族に聞く案」と同じ）。買い物もパパなら、前からある決まりのとおり、20分で買って帰る。"""
    at = max(x.m + 60, 1080)
    if x.plan.shop_by == "husband" and x.plan.husband_shop_at is not None and x.wd.workday and x.wd.husband_return > at:
        at += 20
        x.plan.husband_shop_at = at
    x.plan.husband_early = at


def _chores_more(x, v):
    propose._chores(x, "tomorrow" if v == "sat" else v)
    if v == "sat":
        x.to_sat = x.d + 4 - x.wd.weekday                  # 金曜まで「次の日へ」を続ける


def _five_start(h):
    _ORG["start_day"](h)
    if h.d <= h.to_sat and h.wd.workday:
        propose._chores(h, "tomorrow")


def _five_clone(h, world, dt=None, noise=False):
    x = _ORG["clone"](h, world, dt, noise)
    x.to_sat = h.to_sat
    return x


def _more5(h, nxt):
    o = _ORG["next" if nxt else "choices"](h)
    t, wd, p = h.world.day(h.d + nxt), h.wd, h.plan
    buys = (t.weekday in h.cfg.weekly.shop_days or t.d in h.shop_add) and t.d not in h.shop_skip if nxt else p.shop is not None and p.shop_by == "wife" and not h.done & {"shop", "netsuper"}
    if buys and t.workday:
        after = any(((t.weekday + i) % 7 in h.cfg.weekly.shop_days or t.d + i in h.shop_add) and t.d + i not in h.shop_skip for i in range(1, 8))
        o["shop"] = o["shop"] + ([("bulk", FIVE["shop:bulk"])] if after else []) + [("none", FIVE["shop:none"])] + ([("net17", FIVE["shop:net17"])] if nxt or h.m <= 960 else [])
    if t.workday and t.weekday < 4 and (nxt or h.m < 1260):
        o["chores"] = o["chores"] + [("sat", FIVE["chores:sat"])]
    sick = None if nxt else propose._fever(h)
    can = t.workday and "husband" in h.cfg.people and (nxt or not h.home("husband", h.m) and h.m < 1080 and not (wd.late_notice is not None and wd.late_notice <= h.m) and (sick or {}).get("carer") != "husband")
    o["early"] = [("papa", FIVE["early:papa"])] if can else []
    return o


def _add5(c):
    propose.PARTS = (*_ORG["PARTS"], "early")
    propose.SET = {**propose.SET, "shop": _shop_more, "chores": _chores_more, "early": _early_papa}
    outcomes.choices = propose.choices = lambda h: _more5(h, False)
    outcomes.choices_next = propose.choices_next = lambda h: _more5(h, True)
    House._start_day, House.clone = _five_start, _five_clone


House.to_sat = -1                                          # 「土曜まで回す」の終わりの日。O の家だけが使う
O = {"O_add5": ("行動を5つ足した家", _add5)}
ALL = {"base": ("よくある家族（そのまま）", None), **A, **B, **H, **J, **F, **G, **M, **O}


@contextmanager
def thinks(h, name):
    """F の家だけ: この中では、エンジンが思っている設定（元の「よくある家族」）で試し走りをする。本当の家は変えない。"""
    if name not in F:
        yield
        return
    real = h.cfg, evening.TIDY, evening.PREP, propose.sample_future
    h.cfg, evening.TIDY, evening.PREP, propose.sample_future = real_weather.load_real("family"), dict(_ORG["TIDY"]), dict(_ORG["PREP"]), _ORG["sample"]
    try:
        yield
    finally:
        h.cfg, evening.TIDY, evening.PREP, propose.sample_future = real


def make(name: str, cal: str, seed: int):
    evening.TIDY, evening.PREP = dict(_ORG["TIDY"]), dict(_ORG["PREP"])
    evening.timeline, outcomes.choices, propose.choices, propose.sample_future = _ORG["timeline"], _ORG["choices"], _ORG["choices"], _ORG["sample"]
    outcomes.choices_next = propose.choices_next = _ORG["next"]
    propose.PARTS, propose.SET = _ORG["PARTS"], dict(_ORG["SET"])
    House._start_day, House.clone = _ORG["start_day"], _ORG["clone"]
    cfg = real_weather.load_real("family")
    if ALL[name][1]:
        ALL[name][1](cfg)
        cfg = _wrap(cfg)
    w = real_weather.real_world(cfg, cal, seed, 372 if cal == "2024" else 365)      # 2024年は曜日の並びで、最後の週の終わりが365日の少し先になる
    if name in ("A1_fixed", "F_A1_fixed") or name.startswith("M_A1_fixed"):
        _habit_world(cfg, w)
        propose.sample_future = _habit_sample
    return cfg, w

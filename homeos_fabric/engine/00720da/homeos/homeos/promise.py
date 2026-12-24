"""会議＋約束: 会議で「起きたらこうする」まで決めておく家と、22時を過ぎてよい日数の上限（条件は week_trial_plan2.md）。

policy.py（最初の試し）はそのまま残し、次の測定はこのファイルの家を使う。違いは3つ。
- 約束 promises = {出来事の種類: 段取り}。段取りの部品に keep（計画のまま）がある。平日は計算しない。
- 22時の上限 Policy.late_days。None なら何もしない（今までと同じ）。どの暮らし方でも、家のほうで同じように効く。
- エンジンの未来に、遅くなる連絡・発熱・予報にない雨も入れる（World と同じ確率。どの暮らし方でも同じ作り方）。
"""
from __future__ import annotations

import random
from dataclasses import dataclass

from .engine import _blind_lots, _cond_bin, period_of, sample_future
from .policy import DEFAULT, WeekHouse, choose, next_sunday, options
from .world import DAY_AHEAD, make_forecast, pick_key

KINDS = {"papa": "パパが遅い（夕飯いらない）", "mama": "ママが遅い", "fever": "子の発熱", "sale": "特売で買った", "spoil": "食材が傷みかけ", "rain": "朝の予報になかった雨"}
TEN = 1320                       # 22:00
KEEP = "keep+keep+keep"


@dataclass(frozen=True)
class Promise:
    key: str = KEEP              # 夕食+家事+買い物。keep＝計画のまま、go＝自分で行く、net＝ネットスーパー
    extra: float = 0.0           # 計画のままより増える見込みのお金（減るならマイナス）


def rain_news(wd):
    """朝5時の予報になかった雨が、18時までの分として新しい予報に出た時刻。なければ None。"""
    if max(wd.fc[300]["rain_p"][5:18]) >= 0.5:
        return None
    for t in sorted(wd.fc):
        if t != DAY_AHEAD and 300 < t < 1080 and max(wd.fc[t]["rain_p"][t // 60:18]) >= 0.5:
            return t
    return None


def unavoidable(wd) -> bool:
    """だれも21:10までに帰れない平日。惣菜（並べる5・食べる30・片付け15分）でも22時を過ぎる。本当の予定だけで決まり、どの暮らし方でも同じ日になる。"""
    return bool(wd.workday and not wd.fever and min(x for x in (wd.wife_return, wd.husband_return) if x is not None) + 50 > TEN)


class PromiseHouse(WeekHouse):
    promises = None              # {種類: Promise}。None＝約束なし
    obey = True                  # False なら、起きたことを覚えるだけで約束は使わない（変化のたびの家。自分で計算するため）
    belief = None                # エンジンが思っている家の設定（本当の家とずらすときだけ）
    spent = 0.0                  # 今週のお金の台帳: 今の計画の見込み − 今までどおりの見込み（安ければマイナス）。変えるたびに、増える見込みを足す
    late_used, fired = 0, frozenset()
    kept = ()                    # 今日起きた出来事と、約束をどうしたか（記録だけ）

    def clone(self, world, dt=None, noise=False):
        x = super().clone(world, dt, noise)
        x.__class__ = PromiseHouse
        for k in ("promises", "obey", "belief", "spent", "late_used", "fired"):
            setattr(x, k, getattr(self, k))
        return x

    def view(self):
        """エンジンから見えるこの家: 今の状態は本当のもの、設定は思っているもの。"""
        x = self.clone(self.world, noise=True)
        x.cfg, x.belief = self.belief or self.cfg, None
        x.day_rows = list(self.day_rows)
        return x

    def _shop(self, who, visibility, via_netsuper=False):
        """ネットスーパーの量はエンジンのリストで決まるので、思っているほうの設定で計算する。"""
        real = self.cfg
        if self.belief is not None and via_netsuper:
            self.cfg = self.belief
        super()._shop(who, visibility, via_netsuper)
        self.cfg = real

    # ------------------------------------------------ 22時の上限
    def _start_day(self):
        self.fired, self.kept = frozenset(), ()
        if self.world.day(self.d).weekday == 0:
            self.late_used = 0
        super()._start_day()

    def set_key(self, key):
        cap = self.policy.late_days
        if cap is not None and self.late_used >= cap:
            key = key.replace("+night", "+usual")          # もう使い切っている
        if "dinner" not in self.done:
            self.key_now = key
        super().set_key(key)

    def _stop(self, what):
        """上限があるとき: 「家事は21時より後」の日だけ22時を過ぎてよい。ほかの平日は22時でやめる（夕食作りと片付けは途中でやめない）。"""
        if self.policy.late_days is None or not self.wd.workday or what in ("cook", "cleanup") or self.defer.get("tidy") == "night":
            return self.policy.stop_at
        return TEN

    def _end_day(self):
        wd, night = self.wd, self.defer.get("tidy") == "night"
        super()._end_day()
        row = self.day_rows[-1]
        over = wd.workday and row["eve"]["end"] > TEN
        forced = over and not night and unavoidable(wd)                  # 選んだのではない日は、上限に数えない
        self.late_used += over and not forced
        cap = self.policy.late_days
        row.update({"over22": over, "forced": forced, "broken": bool(cap is not None and over and not forced and self.late_used > cap),
                    "carry_out": self.carry, "fired": self.fired, "kept": self.kept, "ledger": self.spent})
        if wd.workday:
            row["key"] = getattr(self, "key_now", DEFAULT)
        self.key_now = DEFAULT

    # ------------------------------------------------ 約束
    def step(self):
        d, seen = self.d, {l.id for l in self.inv if l.seen}
        super().step()
        if self.d != d or not self.wd.workday:
            return
        wd, m = self.wd, self.m
        past = lambda t: t is not None and t < m
        if wd.fever:
            call = 420 if not wd.fever["first"] else wd.fever["call"]
        now = {"papa": past(wd.late_notice), "mama": past(wd.wife_late_notice), "fever": bool(wd.fever) and past(call),
               "sale": bool(wd.sale) and "shop" in self.done and self.plan.netsuper is None and not (wd.fever and self.carer == "wife"),
               "spoil": any(l.seen and not l.frozen and l.id not in seen for l in self.inv),
               "rain": 300 < m and "rain" not in self.fired and past(rain_news(wd))}
        for k in KINDS:
            if now[k] and k not in self.fired:
                self.fired = self.fired | {k}
                if self.obey and self.promises and k in self.promises:
                    self.kept += ((k, self.keep_promise(self.promises[k])),)

    def fits(self, extra) -> bool:
        """今週のお金が、今までどおり＋譲れる範囲に収まるか。約束の家も、変化のたびの家も、変える前にこれで確かめる。"""
        return self.spent + extra <= self.policy.extra_week

    def keep_promise(self, pr):
        """約束どおりに段取りを変える。計算はしない。今までどおり＋譲れる範囲を超えるなら、変えない。"""
        if pr.key == KEEP:
            return "keep"
        if "dinner" in self.done:
            return "late"
        if not self.fits(pr.extra):
            return "money"
        self.spent += pr.extra
        self.week[self.d] = resolve(self, pr.key)
        self.set_key(self.week[self.d])
        self._presence()
        return "used"


def resolve(h, pkey) -> str:
    """約束の段取りを、今日できる形にする（keep は今の計画、パパの夕飯がいらない日は3人分、間に合わない買い物は計画のまま）。"""
    now = (h.week.get(h.d, DEFAULT) + "+").split("+")[:3]
    a, b, c = pkey.split("+")
    can = h.cfg.weekly.shop_days
    a, b = now[0] if a == "keep" else a, now[1] if b == "keep" else b
    shop = now[2] if c == "keep" or h.m > 1050 or h.wd.weekday not in can else "" if c == "go" else "net"
    if h.done & {"shop", "netsuper"}:
        shop = ""                                     # もう済んだ
    out3 = h.wd.late_notice is not None and h.wd.late_notice <= h.m and h.wd.husband_eats_out
    if out3 and a in ("simple", "full"):
        a += "3"
    if a == "bento" and not out3 or a == "quick" and h.cfg.weekly.dinner[h.wd.weekday] == "quick":
        a = "plan"                                    # もともと惣菜の日の「惣菜」は、いつもどおりと同じ
    return "+".join(x for x in (a, b, shop) if x)


def promise_options(kind):
    """変化のたびが選べるものと同じ部品＋「計画のまま」。先頭は、何もしない。"""
    ds = ["keep", "plan", "full", "simple", "quick"] + (["bento"] if kind == "papa" else [])
    return [f"{a}+{b}+{c}" for a in ds for b in ("keep", "usual", "night", "tomorrow") for c in ("keep", "go", "net")]


def day_options(h, d) -> list[str]:
    """計画と選び直しで選べる段取り。約束（resolve）と同じ組み合わせにそろえる（policy.options は最初の試しのまま残す）。"""
    ks = options(h, d)
    if "simple3+usual" in ks and "bento+usual" not in ks:          # もともと惣菜の日も、パパの分を弁当にできる
        ks += [k.replace("simple3", "bento") for k in ks if k.startswith("simple3+")]
    ks += [k.replace("+usual+net", "+tomorrow+net") for k in ks if k.endswith("+usual+net")]
    if d == h.d:
        now = resolve(h, KEEP)
        if h.m > 1050 and now.endswith("+net") and not h.done & {"shop", "netsuper"}:
            ks = [k + "+net" for k in ks]             # 買い物を変えるにはもう遅い。頼んであるネットスーパーは、そのまま届く
        assert now in ks, (now, ks)                   # 今の計画のまま、も必ず選べる
    return ks


# ---------------------------------------------------------------- 未来
def event_future(h, rng, horizon, force=None):
    """sample_future に、これから来る連絡・発熱・予報にない雨を足す。確率は設定のもの。force=(種類, 日): その日に必ず起こす。"""
    cfg, m = h.cfg, h.m
    fw = sample_future(h, rng, horizon)
    la, lm, fv, p = cfg.late, cfg.late_mama, cfg.fever, cfg.people
    real, fever_before = h.world.day(h.d), None
    for d in sorted(fw.days):
        t, today = fw.days[d], d == h.d
        start = m if today else 0
        must = force[0] if force and force[1] == d else None
        if force and force[0] == "spoil" and force[1] == d + 1 and not today:
            t.spoil = (pick_key(rng, cfg.spoil.cat_p), cfg.spoil.shift_days[1])
        if not t.workday:
            fever_before = None
            continue
        at = lambda c: rng.randint(c.notice_from // 5, c.notice_to // 5) * 5
        if must == "papa":
            t.husband_return, t.husband_eats_out = _cond_bin(rng, p.husband.return_bins, la.eats_out_if_after), True
        if must == "papa" or (t.husband_eats_out and start < la.notice_from and rng.random() < la.notice_p):
            t.late_notice = at(la)
        if must == "mama":
            t.wife_return = _cond_bin(rng, p.wife.return_bins, lm.if_after)
        if must == "mama" or (t.wife_return >= lm.if_after and start < lm.notice_from and rng.random() < lm.notice_p):
            t.wife_late_notice = at(lm)
        if today:                                  # もう来た連絡は、覚えている（もう一度は起きない）
            t.late_notice = real.late_notice if real.late_notice is not None and real.late_notice <= m else t.late_notice
            t.wife_late_notice = real.wife_late_notice if real.wife_late_notice is not None and real.wife_late_notice <= m else t.wife_late_notice
        if not t.fever and fever_before and fever_before["first"] and not today and rng.random() < fv.second_day_p:
            t.fever = {**fever_before, "call": None, "first": False}
        elif must == "fever" or (not t.fever and start < fv.call_from
                                 and rng.random() < fv.p_day * (fv.winter_x if t.month in fv.winter_months else 1.0)):
            t.fever = {"child": 1, "call": rng.randint(fv.call_from // 5, fv.call_to // 5) * 5,
                       "carer": "wife" if rng.random() < fv.carer_wife_p else "husband", "first": True}
        fever_before = t.fever
        if must == "sale":
            while t.sale is None:
                s = cfg.sale
                t.sale = (pick_key(rng, s.cat_p), rng.randint(s.grams[0] // 50, s.grams[1] // 50) * 50, round(rng.uniform(*s.discount), 2))
        if not today and (must == "rain" or (t.kind != "rain" and rng.random() < cfg.weather.surprise_rain_pct[t.month - 1] / 100)):
            if must == "rain":                     # 朝の予報は晴れか曇り、昼に変わる日にする
                t.rain, t.cloud = [False] * 24, [min(c, 0.8) for c in t.cloud]
            st = rng.randint(9, 16) if must == "rain" else rng.randint(0, 23)
            en = min(24, st + rng.randint(1, 6))
            for x in range(st, en):
                t.rain[x], t.cloud[x] = True, 0.95
            reveal = 600 if st >= 12 and rng.random() < 0.6 else max(0, st * 60 - rng.choice([30, 45, 60]))
            t.surprise = (st, en, reveal)
            fr = random.Random(t.seed)
            for x in (DAY_AHEAD, 300, reveal):
                t.fc[x] = make_forecast(t, x, fr)
    return fw


def futures(h, n, seed, kind=None):
    """kind を渡すと、その出来事が必ず1回、曜日を順に回しながら起きる未来。"""
    rng = random.Random(f"{seed}/{h.d}/{h.m}/{kind}")
    sun = next_sunday(h)
    days = [d for d in range(sun - 6, sun - 1)]
    if kind == "sale":
        days = [d for d in days if (d - sun + 6) in h.cfg.weekly.shop_days]
    if kind == "spoil":
        days = days[1:]
    return [event_future(h, rng, sun - h.d, (kind, days[i % len(days)]) if kind else None) for i in range(n)]


# ---------------------------------------------------------------- 選ぶ
def play(h, week, promises, fw, blind=True, spent=None):
    x = h.clone(fw, dt=15)
    if blind:
        _blind_lots(x, h.d)
    x.week, x.promises, x.obey, x.spent = dict(week), promises, True, h.spent if spent is None else spent
    if h.d in week and h.wd.workday and h.started:
        x.set_key(week[h.d])
        x._presence()
    sun, pol = next_sunday(h), h.policy
    x.run_until(sun, 0)
    t = period_of(h.cfg, x)
    work = [r for r in x.day_rows if r["weekday"] < 5]
    return {"yen": t["elec_yen"] + t["food_yen"], "time": t["chore_min"] + t["shopping_min"],
            "food": sum(r["food_yen"] for r in x.day_rows if r["day"] > sun - 7), "sunday": 0.0,
            "late_dinner": sum((r["eve"]["dinner_at"] or 0) > pol.dinner_by for r in work), "broken": sum(r["broken"] for r in work),
            "kid": sum(max(0, pol.kid_target - r["eve"]["kid_min"]) for r in work)}


def evaluate(h, week, promises, fws, blind=True, spent=None):
    """spent: 台帳の今の額。渡さなければ h の台帳のまま。"""
    rs = [play(h, week, promises, fw, blind, spent) for fw in fws]
    out = {k: sum(r[k] for r in rs) / len(rs) for k in rs[0]}
    monday = next_sunday(h) - 6
    out["food"] += sum(r["food_yen"] for r in h.day_rows[-7:] if r["day"] >= monday)
    out["week"] = week
    out["change"] = sum(a != b for k in week.values() for a, b in zip((k + "+").split("+")[:3], ("plan", "usual", "")))
    return out


def pick(rows, ref_yen, left, pol):
    """守る条件に22時の上限を足して、あとは policy.choose と同じ（上から順）。"""
    low = min(r["broken"] for r in rows)
    return choose([r for r in rows if r["broken"] <= low + 0.1], ref_yen, left, pol)


def plan_week(h, fws, promises=None, starts=(DEFAULT, "plan+night"), passes=2):
    """月〜金の段取り。policy.meeting と同じ探し方。→ (計画, 見込み, 今までどおりの見込み)
    見込みの ledger は、その計画の台帳のはじめの額（約束を使う前の見込み − 今までどおりの見込み）。"""
    sun, pol = next_sunday(h), h.policy
    days = [d for d in range(sun - 6, sun - 1)]
    ref = evaluate(h, {d: DEFAULT for d in days}, None, fws)

    def ev(week):
        r = evaluate(h, week, None, fws)
        ledger = r["yen"] - ref["yen"]
        return {**(evaluate(h, week, promises, fws, spent=ledger) if promises else r), "ledger": ledger}
    ends = [ev(ref["week"])]
    for s in starts:
        cur = dict(s) if isinstance(s, dict) else {d: s for d in days}
        for _ in range(passes):
            before = dict(cur)
            for d in days:
                cur = pick([ev({**cur, d: k}) for k in day_options(h, d)], ref["yen"], pol.extra_week, pol)["week"]
            if cur == before:
                break
        ends.append(ev(cur))
    best = pick(ends, ref["yen"], pol.extra_week, pol)
    return dict(best["week"]), best, ref


def make_promises(h, week, n=20, seed=0, spent=0.0) -> dict:
    """種類ごとに、その出来事が起きる未来 n 通りで、変化のたびと同じ選び方で1つ選ぶ。spent: この計画の台帳のはじめの額。"""
    out, pol = {}, h.policy
    for kind in KINDS:
        fws = futures(h, n, seed, kind)
        ref = evaluate(h, {d: DEFAULT for d in week}, None, fws)
        rows = []
        for k in promise_options(kind):
            r = evaluate(h, week, {**out, kind: Promise(k)}, fws, spent=spent)
            r["change"], r["key"] = sum(x != "keep" for x in k.split("+")), k
            rows.append(r)
        b = pick(rows, ref["yen"], pol.extra_week, pol)
        out[kind] = Promise(b["key"], b["yen"] - rows[0]["yen"])
    return out


def meeting(h, n=20, seed=0):
    """日曜20時の会議。→ {"plan": 約束をしない家の計画, "week": 約束をする家の計画, "promises": 約束, "spent": 台帳のはじめの額}
    先週の台帳は使わない（試し計算は、どれもその計画の額から始める）。"""
    fws = futures(h, n, seed)
    plan, first, ref = plan_week(h, fws)
    promises = make_promises(h, plan, n, seed, first["ledger"])
    _, again, _ = plan_week(h, fws, promises, starts=(plan,), passes=1)          # 約束があるなら、22時の分を取っておくこともできる
    ends = [{**evaluate(h, plan, promises, fws, spent=first["ledger"]), "ledger": first["ledger"]}, again]
    best = pick(ends, ref["yen"], h.policy.extra_week, h.policy)
    return {"plan": plan, "week": dict(best["week"]), "promises": promises, "spent": best["ledger"]}


def redecide(h, n=10, seed=0, truth=False):
    """変化のたび: 今日の段取りを選び直す。このあとと明日からは、計画と約束どおりに動くとみなす。→ (名前, 今の計画より増える見込みのお金)
    お金は約束の家と同じ台帳（h.spent）と同じ決まり（h.fits）で見る。超えるものは選ばない。"""
    fws = [h.world] if truth else futures(h, n, seed)
    rest, now = {d: k for d, k in h.week.items() if d > h.d}, resolve(h, KEEP)
    ev = lambda k, spent: evaluate(h, {**rest, h.d: k}, h.promises, fws, not truth, spent)
    base = ev(now, h.spent)["yen"]
    can = lambda spent: [p.key for p in (h.promises or {}).values() if spent + p.extra <= h.policy.extra_week]
    rows = []
    for k in day_options(h, h.d):
        r = ev(k, h.spent)
        if can(h.spent) != can(h.spent + r["yen"] - base):            # 今日使うと、明日からの約束に使える額が変わる
            r = ev(k, h.spent + r["yen"] - base)
        r["extra"] = r["yen"] - base
        if k == now or h.fits(r["extra"]):
            rows.append(r)
    b = pick(rows, base, float("inf"), h.policy)
    return b["week"][h.d], b["extra"]

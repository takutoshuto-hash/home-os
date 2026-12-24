"""本当の家と、エンジンが思っている家をずらす。エンジンには教えない。

同じ種の暦を先に作ってから変えるので、ずらしていない家と、天気や出来事は同じ日に起きる（ずらしたところだけが違う）。
"""
from __future__ import annotations

import copy
import random

from .config import load
from .promise import PromiseHouse
from .world import DAY_AHEAD, FC_TIMES, World, make_forecast, pick_bin

SHIFTS = {
    "none": ("ずらさない", {}),
    "chore-": ("家事の時間 0.8倍", {"chore": 0.8}), "chore+": ("家事の時間 1.2倍", {"chore": 1.2}),
    "eat-": ("食べる量 0.85倍", {"eat": 0.85}), "eat+": ("食べる量 1.15倍", {"eat": 1.15}),
    "rain+": ("予報にない雨 1.5倍", {"rain": 1.5}),
    "late+": ("遅い帰りの日 1.5倍", {"late": 1.5}),
    "back30": ("帰りが30分遅い", {"back": 30}), "back60": ("帰りが60分遅い", {"back": 60}),
    "bad": ("全部を悪いほうへ", {"chore": 1.2, "eat": 1.15, "rain": 1.5, "back": 60}),
}
LAST = 1435


def true_cfg(cfg, spec):
    c = copy.deepcopy(cfg)
    k = spec.get("chore", 1)
    if k != 1:
        c["chore_x"] = k                          # 夕方の時間割（evening.py）の倍率
        for x, v in c.chores.items():
            if isinstance(v, (int, float)):
                c.chores[x] = v * k
    e = spec.get("eat", 1)
    if e != 1:
        for meal in c.food.recipe.values():
            if isinstance(meal, dict):
                for x in meal:
                    meal[x] *= e
        c.food["quick_dinner_veg"] *= e
    return c


def true_world(cfg, seed, spec, ndays=365):
    w = World.generate(cfg, seed=seed, ndays=ndays)
    la, lm, p = cfg.late, cfg.late_mama, cfg.people
    late, back, rain = spec.get("late", 1), spec.get("back", 0), spec.get("rain", 1)
    for t in w.days:
        r = random.Random(t.seed ^ 0x7B7B)
        if t.workday and (late != 1 or back):
            h0, w0 = t.husband_return, t.wife_return
            u = r.random(), r.random()
            for who, bins, lim, x in (("husband_return", p.husband.return_bins, la.eats_out_if_after, u[0]),
                                      ("wife_return", p.wife.return_bins, lm.if_after, u[1])):
                q = sum(b[2] for b in bins if b[0] >= lim) / sum(b[2] for b in bins)
                if late != 1 and getattr(t, who) < lim and x < (late - 1) * q / (1 - q):
                    setattr(t, who, pick_bin(r, [b for b in bins if b[0] >= lim]))
                setattr(t, who, min(LAST, getattr(t, who) + back))
            if h0 < la.eats_out_if_after <= t.husband_return:              # 新しく遅くなった日の連絡は、もとの決まりと同じ確率
                t.husband_eats_out = r.random() < la.eats_out_p
                if t.husband_eats_out and r.random() < la.notice_p:
                    t.late_notice = r.randint(la.notice_from // 5, la.notice_to // 5) * 5
            if w0 < lm.if_after <= t.wife_return and r.random() < lm.notice_p:
                t.wife_late_notice = r.randint(lm.notice_from // 5, lm.notice_to // 5) * 5
        if rain != 1 and t.kind != "rain" and not t.surprise and not t.false_alarm:
            q = cfg.weather.surprise_rain_pct[t.month - 1] / 100
            if r.random() < (rain - 1) * q / (1 - q):
                st = r.randint(0, 23)
                en = min(24, st + r.randint(1, 6))
                for x in range(st, en):
                    t.rain[x], t.cloud[x] = True, round(r.uniform(0.9, 1.0), 3)
                c = [x for x in FC_TIMES[1:] if x <= st * 60 - 120]
                t.surprise = (st, en, c[0] if c and r.random() < 0.6 else max(0, st * 60 - r.choice([30, 45, 60])))
                fr = random.Random(t.seed ^ 0x5F5F)
                for x in (DAY_AHEAD, *FC_TIMES, t.surprise[2]):
                    t.fc[x] = make_forecast(t, x, fr)
    return w


def make_house(seed, shift="none", ndays=365):
    """本当の家（PromiseHouse）。エンジンが思っている設定は h.belief、エンジンに渡すのは h.view()。"""
    cfg, spec = load(), SHIFTS[shift][1]
    h = PromiseHouse(true_cfg(cfg, spec), true_world(cfg, seed, spec, ndays))
    h.belief = cfg if spec else None
    return h

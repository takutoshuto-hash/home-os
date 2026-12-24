"""本当の世界の暦（Home OS には見せない）と、そこから作る「見えていること」（予報）。

- 1年分の天気・帰宅時刻・子の発熱・食材が早く傷む日・特売を、seed から決める。
- 「提案なし」と「Home OS」は同じ World を使う（同じ天気・同じ出来事の暦）。
- 予報は本当の天気から誤差をつけて作る。予報にない雨（見逃し）と空振りも入れる。
"""
from __future__ import annotations

import datetime as dt
import math
import random

HOURS = range(24)
FC_TIMES = (300, 600, 780)          # その日の予報が出る時刻 5:00・10:00・13:00
DAY_AHEAD = -420                    # 前の日の 17:00 に出る「明日の予報」の鍵
TWO_AHEAD = -1860                   # 2日前の 17:00 に出る「明後日の予報」の鍵（仮想の予報だけにある）


def clip(x, lo=0.0, hi=1.0):
    return lo if x < lo else hi if x > hi else x


def pick_bin(rng, bins):
    r, acc = rng.random(), 0.0
    total = sum(b[2] for b in bins)
    for lo, hi, p in bins:
        acc += p / total
        if r < acc:
            return int(lo + rng.random() * (hi - lo)) // 5 * 5
    lo, hi, _ = bins[-1]
    return int(lo + rng.random() * (hi - lo)) // 5 * 5


def pick_key(rng, probs: dict):
    r, acc = rng.random(), 0.0
    for k, p in probs.items():
        acc += p
        if r < acc:
            return k
    return list(probs)[-1]


class DayTruth:
    """1日分の本当のこと。"""
    __slots__ = ("d", "date", "month", "weekday", "workday", "kind", "cloud", "rain",
                 "surprise", "false_alarm", "fc", "husband_return", "husband_eats_out",
                 "late_notice", "wife_return", "wife_late_notice", "fever", "spoil", "sale", "leftover_eaten", "seed",
                 "drink", "guests", "temp")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))

    def copy(self) -> "DayTruth":
        return DayTruth(**{k: getattr(self, k) for k in self.__slots__})

    def truth_row(self, extra: bool = False) -> dict:
        """答え合わせの表に残す1行。extra=True で独身・老夫婦の出来事（飲み会・来客）も入れる。"""
        row = {
            "day": self.d, "date": self.date.isoformat(), "weekday": self.weekday, "workday": self.workday,
            "weather": self.kind, "rain_hours": sum(self.rain),
            "surprise_rain": f"{self.surprise[0]}-{self.surprise[1]}時 予報が変わる {self.surprise[2] // 60}:{self.surprise[2] % 60:02d}"
            if self.surprise else "",
            "false_alarm": self.false_alarm,
            "husband_return": hm(self.husband_return) if self.workday else "",
            "husband_eats_out": self.husband_eats_out,
            "late_notice": hm(self.late_notice) if self.late_notice is not None else "",
            "wife_return": hm(self.wife_return) if self.workday else "",
            "wife_late_notice": hm(self.wife_late_notice) if self.wife_late_notice is not None else "",
            "fever": "" if not self.fever else f"子{self.fever['child']} {'呼び出し ' + hm(self.fever['call']) if self.fever['first'] else '2日目'} 看る人={self.fever['carer']}",
            "spoil": "" if not self.spoil else f"{self.spoil[0]} {self.spoil[1]}日早い",
            "sale": "" if not self.sale else f"{self.sale[0]} {self.sale[1]}g {round(self.sale[2] * 100)}%引き",
        }
        if extra:
            row["drink_notice"] = hm(self.drink) if self.drink is not None else ""
            row["guests"] = f"{self.guests[1]}人 連絡 {hm(self.guests[0])}" if self.guests else ""
        return row


def hm(m) -> str:
    if m is None:
        return ""
    m = int(m)
    return f"{m // 60:02d}:{m % 60:02d}"


# ---------------------------------------------------------------- 天気
def _day_kind_probs(cfg, month: int):
    w = cfg.weather
    dim = 30.4
    p_rain = w.rain_days[month - 1] / dim
    sun_frac = w.sunshine_h[month - 1] / (w.day_len_h[month - 1] * dim)
    # 晴れの日は日照 85%、曇りは 35%、雨は 5% として、月の日照に合わせる [推測]
    target = (sun_frac - p_rain * 0.05) / max(1e-6, 1 - p_rain)
    q = clip((target - 0.35) / (0.85 - 0.35), 0.05, 0.95)
    return {"sunny": (1 - p_rain) * q, "cloudy": (1 - p_rain) * (1 - q), "rain": p_rain}


def _gen_weather(rng, kind):
    cloud, rain = [0.0] * 24, [False] * 24
    if kind == "sunny":
        for h in HOURS:
            cloud[h] = round(rng.uniform(0.0, 0.3), 3)
    elif kind == "cloudy":
        base = rng.uniform(0.55, 0.85)
        for h in HOURS:
            cloud[h] = round(clip(base + rng.gauss(0, 0.08)), 3)
    else:   # 雨の日: 3〜12時間の雨のかたまり
        start = rng.randint(0, 20)
        length = rng.randint(3, 12)
        for h in HOURS:
            r = start <= h < start + length
            rain[h] = r
            cloud[h] = round(rng.uniform(0.9, 1.0) if r else rng.uniform(0.55, 0.85), 3)
    return cloud, rain


def make_forecast(day: DayTruth, issue: int, rng) -> dict:
    """issue に出る、その日の予報（時間ごとの雨の確率と雲の量）。issue=DAY_AHEAD は前日17時。"""
    rain_p, cloud = [0.0] * 24, [0.0] * 24
    s = day.surprise
    fa = day.false_alarm
    for h in HOURS:
        lead = max(0.0, h - issue / 60)
        missed = s is not None and s[0] <= h < s[1] and issue < s[2]
        if day.rain[h] and not missed:
            p = clip(0.82 - 0.015 * lead + rng.gauss(0, 0.06), 0.5, 0.95)
        elif missed:
            p = rng.uniform(0.05, 0.25)
        else:
            p = clip(0.05 + abs(rng.gauss(0, 0.05)) + (0.12 if day.cloud[h] > 0.6 else 0.0), 0.0, 0.4)
        if fa and fa[0] <= h < fa[1] and issue < 600:
            p = rng.uniform(0.5, 0.7)
        rain_p[h] = round(p, 3)
        c = clip(day.cloud[h] + rng.gauss(0, 0.08 + 0.012 * lead))
        if missed:
            c = min(c, 0.5)
        cloud[h] = round(c, 3)
    return {"issued_at": issue, "rain_p": rain_p, "cloud": cloud}


# ---------------------------------------------------------------- 1年分の暦
class World:
    """本当の世界。days[d] が d 日目の DayTruth。"""

    def __init__(self, cfg, days: list[DayTruth], seed: int):
        self.cfg = cfg
        self.days = days
        self.seed = seed

    def day(self, d: int) -> DayTruth:
        return self.days[d]

    def __len__(self):
        return len(self.days)

    @staticmethod
    def generate(cfg, seed: int = 1, start: dt.date = dt.date(2026, 1, 1), ndays: int = 365) -> "World":
        if cfg.get("household", "family") != "family":
            # 独身・老夫婦: 天気と予報はファミリーと同じ暦（同じ雨の日で比べられる）。人の予定と食材の出来事は別の乱数で引き直す
            from .config import load
            w = World.generate(load(), seed=seed, start=start, ndays=ndays)
            _overlay(cfg, w.days)
            w.cfg = cfg
            return w
        rng = random.Random(seed * 1_000_003 + 17)
        days: list[DayTruth] = []
        prev_kind = "sunny"
        prev_fever = None
        for d in range(ndays + 3):        # 先読みのため3日多く作る
            date = start + dt.timedelta(days=d)
            month, wd = date.month, date.weekday()
            workday = wd < 5
            # 天気（月ごとの雨の日数・日照に合わせ、前の日の天気を引き継ぎやすくする）
            probs = _day_kind_probs(cfg, month)
            if rng.random() < cfg.weather.persistence:
                kind = prev_kind
            else:
                kind = pick_key(rng, probs)
            prev_kind = kind
            cloud, rain = _gen_weather(rng, kind)
            surprise, false_alarm = None, None
            if kind != "rain" and rng.random() < cfg.weather.surprise_rain_pct[month - 1] / 100:
                st = rng.randint(0, 23)
                ln = rng.randint(1, 6)
                en = min(24, st + ln)
                for h in range(st, en):
                    rain[h] = True
                    cloud[h] = round(rng.uniform(0.9, 1.0), 3)
                # 予報が変わる時刻：2時間以上前の 10時・13時の予報で 6割は気づく。気づかなければ 30〜60分前
                cands = [t for t in FC_TIMES[1:] if t <= st * 60 - 120]
                if cands and rng.random() < 0.6:
                    reveal = cands[0]
                else:
                    reveal = max(0, st * 60 - rng.choice([30, 45, 60]))
                surprise = (st, en, reveal)
            elif kind != "rain" and rng.random() < cfg.weather.false_alarm_p:
                fs = rng.randint(12, 16)
                false_alarm = (fs, fs + rng.randint(2, 4))
            # 人の予定
            hb = cfg.people.husband.return_bins
            husband_return = pick_bin(rng, hb) if workday else None
            eats_out, notice = False, None
            if workday and husband_return >= cfg.late.eats_out_if_after:
                eats_out = rng.random() < cfg.late.eats_out_p
                if eats_out and rng.random() < cfg.late.notice_p:
                    notice = rng.randint(cfg.late.notice_from // 5, cfg.late.notice_to // 5) * 5
            wife_return = pick_bin(rng, cfg.people.wife.return_bins) if workday else None
            # 子の発熱（学校のある日）
            fever = None
            fc = cfg.fever
            if workday and prev_fever and prev_fever["first"] and rng.random() < fc.second_day_p:
                fever = {"child": prev_fever["child"], "call": None, "carer": prev_fever["carer"], "first": False}
            elif workday:
                p = fc.p_day * (fc.winter_x if month in fc.winter_months else 1.0)
                if rng.random() < p:
                    fever = {"child": rng.choice([1, 2]),
                             "call": rng.randint(fc.call_from // 5, fc.call_to // 5) * 5,
                             "carer": "wife" if rng.random() < fc.carer_wife_p else "husband",
                             "first": True}
            prev_fever = fever
            # 食材が早く傷む・特売
            sp = cfg.spoil
            p_sp = sp.per_month / 30.4 * (sp.summer_x if month in sp.summer_months else 1.0)
            spoil = None
            if rng.random() < p_sp:
                spoil = (pick_key(rng, sp.cat_p), rng.randint(*sp.shift_days))
            sale = None
            if rng.random() < cfg.sale.p_trip:
                sale = (pick_key(rng, cfg.sale.cat_p), rng.randint(cfg.sale.grams[0] // 50, cfg.sale.grams[1] // 50) * 50,
                        round(rng.uniform(*cfg.sale.discount), 2))
            day = DayTruth(d=d, date=date, month=month, weekday=wd, workday=workday, kind=kind,
                           cloud=cloud, rain=rain, surprise=surprise, false_alarm=false_alarm, fc={},
                           husband_return=husband_return, husband_eats_out=eats_out, late_notice=notice,
                           wife_return=wife_return, fever=fever, spoil=spoil, sale=sale,
                           leftover_eaten=rng.random() < 0.5, seed=rng.getrandbits(32))
            days.append(day)
        # ママの「遅くなる」の連絡（ほかの乱数をずらさないよう、日ごとの種から別に引く）
        lm = cfg.late_mama
        for day in days:
            r = random.Random(day.seed ^ 0x3A3A)
            if day.workday and day.wife_return >= lm.if_after and r.random() < lm.notice_p:
                day.wife_late_notice = r.randint(lm.notice_from // 5, lm.notice_to // 5) * 5
        # 予報（本当の天気から作る）
        for day in days:
            frng = random.Random(day.seed ^ 0x5F5F)
            day.fc[DAY_AHEAD] = make_forecast(day, DAY_AHEAD, frng)
            for t in FC_TIMES:
                day.fc[t] = make_forecast(day, t, frng)
            if day.surprise and day.surprise[2] not in day.fc:
                day.fc[day.surprise[2]] = make_forecast(day, day.surprise[2], frng)   # 「雨雲が近い」
        return World(cfg, days, seed)


def _overlay(cfg, days):
    """独身・老夫婦の暦。天気・予報・日の種はそのまま、人の予定・発熱・食材の出来事を家族に合わせて引き直す。"""
    works = cfg.get("works", True)
    wife = cfg.people.get("wife") or {}
    sp, sa = cfg.spoil, cfg.sale
    dr, gu = cfg.get("drink"), cfg.get("guests")
    for day in days:
        r = random.Random(day.seed ^ 0x51A6)
        day.workday = day.weekday < 5 and works
        day.husband_return, day.husband_eats_out, day.late_notice = None, False, None
        day.wife_late_notice, day.fever = None, None
        day.wife_return = pick_bin(r, wife["return_bins"]) if day.workday and "return_bins" in wife else None
        p_sp = sp.per_month / 30.4 * (sp.summer_x if day.month in sp.summer_months else 1.0)
        day.spoil = (pick_key(r, sp.cat_p), r.randint(*sp.shift_days)) if r.random() < p_sp else None
        day.sale = None
        if r.random() < sa.p_trip:
            day.sale = (pick_key(r, sa.cat_p), r.randint(sa.grams[0] // 50, sa.grams[1] // 50) * 50,
                        round(r.uniform(*sa.discount), 2))
        day.drink, day.guests = None, None
        if dr and day.workday and r.random() < dr.p_workday:
            day.drink = r.randint(dr.notice_from // 5, dr.notice_to // 5) * 5
            day.wife_return = max(day.wife_return, r.randint(dr.return_from // 5, dr.return_to // 5) * 5)
        if gu and r.random() < gu.p_day:
            day.guests = (r.randint(gu.notice_from // 5, gu.notice_to // 5) * 5, r.randint(*gu.persons))
        # ここから先は family_mix.py の家族だけ（独身・老夫婦には夫の帰りの分布も子もないので、乱数は変わらない）
        hus = cfg.people.get("husband") or {}
        if day.workday and "return_bins" in hus:
            day.husband_return = pick_bin(r, hus["return_bins"])
            if day.husband_return >= cfg.late.eats_out_if_after:
                day.husband_eats_out = r.random() < cfg.late.eats_out_p
                if day.husband_eats_out and r.random() < cfg.late.notice_p:
                    day.late_notice = r.randint(cfg.late.notice_from // 5, cfg.late.notice_to // 5) * 5
        if "late_mama" in cfg and day.workday and not wife.get("home") and day.wife_return >= cfg.late_mama.if_after \
                and r.random() < cfg.late_mama.notice_p:
            day.wife_late_notice = r.randint(cfg.late_mama.notice_from // 5, cfg.late_mama.notice_to // 5) * 5
        if "kids" in cfg.people and day.workday:
            fc = cfg.fever
            if r.random() < fc.p_day * (fc.winter_x if day.month in fc.winter_months else 1.0):
                day.fever = {"child": 1, "call": r.randint(fc.call_from // 5, fc.call_to // 5) * 5, "first": True,
                             "carer": "wife" if "return_bins" not in hus or wife.get("home") or r.random() < fc.carer_wife_p else "husband"}


def said(fc) -> dict:
    """その予報は、洗濯物を干す時間（8〜18時）に「雨」と言っているか。50%以上の時間があれば雨。"""
    p = max(fc["rain_p"][8:18])
    return {"rain": p >= 0.5, "p": p}


def latest_forecast(day: DayTruth, minute: int) -> dict:
    """minute の時点で見えている、その日の最新の予報。"""
    best = DAY_AHEAD
    for t in day.fc:
        if t <= minute and t > best:
            best = t
    return day.fc[best]


def clear_kw(cfg, month: int, minute: float) -> float:
    """雲がないときの発電（kW）。日の出〜日の入りの正弦の形で、1日の量を月の表に合わせる。"""
    L = cfg.weather.day_len_h[month - 1]
    noon = 11.75
    h = minute / 60
    rise, sett = noon - L / 2, noon + L / 2
    if h <= rise or h >= sett:
        return 0.0
    kwh = cfg.energy.clear_kwh_day[month - 1] * cfg.energy.solar_scale
    peak = kwh * math.pi / (2 * L)
    return peak * math.sin(math.pi * (h - rise) / L)


def solar_kw(cfg, month: int, minute: float, cloud: float) -> float:
    if not cfg.energy.get("has_solar", True):
        return 0.0
    return clear_kw(cfg, month, minute) * (1.0 - 0.75 * cloud)

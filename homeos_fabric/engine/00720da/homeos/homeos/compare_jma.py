"""予報の取り先を Open-Meteo から気象庁に替えると、勧めがどれだけ変わるか。

  python -m homeos.compare_jma week    # 過去1週間（気象庁が実際に出した発表。配信に残っている分だけ）
  python -m homeos.compare_jma year    # 2025年と2026年。気象庁の過去の発表は手に入らないので、今の予報を同じ粗さに直して代わりにする [推測]
結果は out/compare_jma.md に手でまとめる。
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from collections import Counter

from . import real_weather as rw
from .engine import recommend
from .jma import CLOUD, OTHER_MAX, OTHER_X, JmaForecasts
from .live_weather import LiveWeather, WebSource, now
from .scenes import Watcher
from .world import DAY_AHEAD, FC_TIMES
from .year import run


# ---------------------------------------------------------------- 過去1週間
class _Obs(WebSource):
    cache: dict = {}

    def ten_min(self, date, upto):
        if date not in self.cache:
            self.cache[date] = super().ten_min(date, dt.datetime.combine(date + dt.timedelta(days=1), dt.time(0)))
        return {t: v for t, v in self.cache[date].items() if t <= upto}


class OldSource(_Obs):
    """Open-Meteo。過ぎた日の「最新の予報」は残っていないので、前の日に出ていた予報で代わりにする。"""

    def forecast(self, at):
        return {at.date() + dt.timedelta(days=i): rw.fcst()[at.date() + dt.timedelta(days=i)][1 + i] for i in (0, 1)}

    def previous(self, at):
        return {n: {at.date(): rw.fcst()[at.date()][n]} for n in (1, 2)}


class AllJma(JmaForecasts):
    """配信に残っている発表を、はじめに全部取っておく。"""

    def _load(self, feed, at):
        pass


class NewSource(_Obs):
    issues_known = True
    jma = None

    def forecast(self, at):
        if NewSource.jma is None:
            NewSource.jma = AllJma()
            JmaForecasts._load(NewSource.jma, "regular_l", dt.datetime.combine(WEEK[0] - dt.timedelta(days=0), dt.time()))
        return NewSource.jma.days(at)


END = now().date()
WEEK = (END - dt.timedelta(days=6), END)


def live_days(src, seed):
    cfg = rw.load_real("family")
    cfg["ideal"]["elec_month_yen_baseline"] = 9000
    at = dt.datetime.combine(WEEK[0], dt.time(0, 5))
    lw = LiveWeather(cfg, at, seed=seed, source=src, buttons_only=False)
    h, _ = run(cfg, lw.world, "homeos", lw.d0)
    w, recs = Watcher(cfg), {}

    def on_step(h):
        obs, h.obs = h.obs, []
        for sc in w.detect(h, obs) if obs else []:
            r = recommend(h, sc)
            next(a for a in sc.actions if a.key == r["chosen"]).apply(h)
            h._presence()
            recs[(sc.kind, sc.day - lw.d0, sc.minute)] = r["chosen"]
    while at < dt.datetime.combine(WEEK[1], dt.time(0, 5)):
        at += dt.timedelta(minutes=5)
        lw.advance(h, at, on_step)
    return recs, h.day_rows[lw.d0:lw.d0 + 6], lw


def week(seeds=5):
    same, diff, tot = Counter(), Counter(), [[], []]
    for s in range(1, seeds + 1):
        (a, ra, la), (b, rb, lb) = live_days(OldSource(), s), live_days(NewSource(), s)
        ka, kb = {(k, d): v for (k, d, m), v in a.items()}, {(k, d): v for (k, d, m), v in b.items()}
        for k in ka.keys() | kb.keys():
            if ka.get(k) == kb.get(k):
                same[k[0]] += 1
            else:
                diff[k[0]] += 1
                print(s, WEEK[0] + dt.timedelta(days=k[1]), k[0], "今:", ka.get(k, "出ない"), "→ 気象庁:", kb.get(k, "出ない"))
        for t, r in zip(tot, (ra, rb)):
            t += r
        if s == 1:
            for x in lb.log:
                print("  ", x["at"], x["text"])
    print("同じ", dict(same), "違う", dict(diff), f"→ {sum(same.values()) + sum(diff.values())}件中 {sum(same.values())}件が同じ")
    for name, t in zip(("Open-Meteo", "気象庁"), tot):
        print(name, {k: round(sum(r[k] for r in t) / len(t), 1) for k in ("elec_yen", "food_yen", "chore_min")}, "ぬれた日", sum(r.get("wet", 0) for r in t), "日数", len(t))


# ---------------------------------------------------------------- 1年（粗さだけをまねる）
def coarse_table():
    """2024年: 予報の6時間の雨量の区切りごとに、その6時間に1mm以上降った割合（10%きざみ。気象庁の確率と同じ意味）。"""
    n, hit = Counter(), Counter()
    for d in rw.days_of(dt.date(2024, 1, 1), 366):
        for b in range(0, 24, 6):
            k = rw._bin(sum(x or 0 for x in rw.fcst()[d][1]["rain_mm"][b:b + 6]))
            n[k] += 1
            hit[k] += sum(x or 0 for x in rw.obs()[d]["rain_mm"][b:b + 6]) >= 1
    top, out = 0, []
    for k in range(len(rw.BINS) - 1):
        top = max(top, round(hit[k] / n[k], 1) if n[k] else top)
        out.append(top)
    return out


def coarse(cfg, date, v, issue, table):
    mm, cl = [x or 0 for x in v["rain_mm"]], rw.eff_cloud(cfg, date, v["ghi"], v["cloud"], rw.calib()["ghi_bias"])
    p, c = [], []
    for h in range(24):
        b3, b6 = h // 3 * 3, h // 6 * 6
        pop = table[rw._bin(sum(mm[b6:b6 + 6]))]
        rain = sum(x >= rw.RAIN_MM for x in mm[b3:b3 + 3]) >= 2
        p.append(pop if rain else min(OTHER_MAX, pop * OTHER_X))
        c.append(CLOUD["雨"] if rain else CLOUD["晴"] if sum(cl[b3:b3 + 3]) / 3 < 0.46 else CLOUD["く"])
    return {"issued_at": issue, "rain_p": p, "cloud": c}


def year(period):
    cfg, table = rw.load_real("family"), coarse_table()
    print("6時間の雨量の区切り → 確率", table)
    old = rw.real_world(cfg, period)
    h0, _ = run(cfg, old, "baseline", 362, daily=False)
    cfg["ideal"]["elec_month_yen_baseline"] = sum(r["elec_yen"] for r in h0.day_rows) / len(h0.day_rows) * 365 / 12
    res = {}
    for name in ("今（1時間ごと＋雨雲の知らせ）", "気象庁の粗さ（降り出してから知る）"):
        w = rw.real_world(cfg, period)
        if name.startswith("気象庁"):
            for t in w.days:
                F = rw.fcst()[t.date]
                mix = {k: [F[1][k][h] if h < 13 else F[2][k][h] for h in range(24)] for k in F[1]}
                t.fc = {DAY_AHEAD: coarse(cfg, t.date, mix, DAY_AHEAD, table)}
                t.fc.update({k: {**coarse(cfg, t.date, F[1], k, table)} for k in FC_TIMES})
                t.surprise = None
                st = next((h for h in range(7, 18) if t.rain[h] and not t.rain[h - 1] and t.fc[300]["rain_p"][h] < 0.5), None)
                if st is not None:                  # アメダスで降り出しを見る（10分後）
                    p = list(t.fc[300]["rain_p"])
                    p[st] = 1.0
                    r = st * 60 + 10
                    t.fc[r] = {**t.fc[300], "rain_p": p, "issued_at": r}
                    t.surprise = (st, None, r)
        h, log = run(cfg, w, "homeos", 360)
        res[name] = {(e["day"], e["scene"]): e["action"] for e in log}
        n = len(h.day_rows)
        print(period, name, {k: round(sum(r[k] for r in h.day_rows) / n, 1) for k in ("elec_yen", "food_yen", "chore_min", "score") if k in h.day_rows[0]},
              "ぬれた日", sum(r.get("wet", 0) for r in h.day_rows), "場面", dict(Counter(e["scene"] for e in log)))
    a, b = res.values()
    sm, df = Counter(), Counter()
    for k in a.keys() | b.keys():
        (sm if a.get(k) == b.get(k) else df)[k[1]] += 1
    print(period, "同じ", dict(sm), "違う", dict(df), f"{sum(sm.values())}/{sum(sm.values()) + sum(df.values())}")


if __name__ == "__main__":
    if sys.argv[1] == "week":
        week()
    else:
        for p in rw.PERIODS:
            year(p)

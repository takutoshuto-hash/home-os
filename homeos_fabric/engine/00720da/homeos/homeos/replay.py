"""過去の観測を、今の時計に合わせて流すライブ用の天気（33_進め方 の8章。ライブの既定）。

  lw = ReplayWeather(cfg, now(), weather_from=same_week(today))   # 今日の天気として、364日前の観測を流す。明日は363日前

  - 実際の天気は気象庁の過去の観測（1時間ごと）。予報は、観測にわざと外れを足して作った仮想のもの（virtual_fc.py）。
  - 先の天気は self.src に隠して持つ。家とエンジンが読む暦（self.world）には、その時刻が来た分だけを写す。先を読めば NotYet で止まる。
  - 今の雨は、家のセンサーで分かる形にする。予報になかった雨は、降り出してから知らせる（observed）。
  - 流すのは364日前（52週前の同じ曜日）からと決めてある（33_進め方 の8章）。季節が変わると、月ごとの晴れの発電の式とずれる。
気象庁の今の発表・アメダスから動かす形は live_weather.LiveWeather（差し替えの見本として残す）。
"""
from __future__ import annotations

import datetime as dt

from .live_weather import LiveWeather, Sky
from .real_weather import RAIN_MM, eff_cloud, obs
from .virtual_fc import make_virtual
from .world import DAY_AHEAD, FC_TIMES, TWO_AHEAD, World, latest_forecast

WEATHER = ("rain", "cloud", "kind", "surprise", "false_alarm", "fc")


def same_week(today: dt.date) -> dt.date:
    """ライブで流す天気の、はじめの日。364日前（52週前の同じ曜日）。"""
    return today - dt.timedelta(days=364)


def weather_days(cfg, start: dt.date, ndays: int, seed: int = 1) -> list:
    """start からの本当の天気と、仮想の予報。乱数は観測の日付と seed だけで決まる（止めて動かし直しても同じ予報になる）。"""
    days = World.generate(cfg, seed=1, start=start, ndays=ndays).days
    for t in days:
        o = obs().get(t.date)
        if o is None or None in o["rain_mm"]:
            raise LookupError(f"{t.date} の観測がそろっていない（欠測を「雨なし」にしない）")
        t.rain = [x >= RAIN_MM for x in o["rain_mm"]]
        t.cloud = eff_cloud(cfg, t.date, o["ghi"], o["cloud"])
        t.kind = "rain" if sum(t.rain) >= 3 else "sunny" if sum(t.cloud) / 24 < 0.4 else "cloudy"
        t.surprise = t.false_alarm = None
        t.fc = {k: make_virtual(t, k, seed) for k in (TWO_AHEAD, DAY_AHEAD, *FC_TIMES)}
    return days


class ReplayWeather(LiveWeather):
    def __init__(self, cfg, at: dt.datetime, weather_from: dt.date, seed: int = 1, warm_days: int = 28, ndays: int = 14, days=None):
        self.cfg, self.d0, self.buttons_only, self.by_issue = cfg, warm_days, True, True
        self.start = at.date() - dt.timedelta(days=warm_days)
        self.weather_from = weather_from
        self.src = days or weather_days(cfg, weather_from - dt.timedelta(days=warm_days), warm_days + ndays, seed)
        self.world = World.generate(cfg, seed=seed, start=self.start, ndays=warm_days + ndays)
        self.log, self.seen_at, self.last_check = [], {}, None
        for i, t in enumerate(self.world.days):
            if i < warm_days:
                for k in WEATHER:
                    setattr(t, k, getattr(self.src[i], k))
            else:
                t.cloud, t.rain, t.fc = Sky([None] * 24), Sky([None] * 24), {}
                t.kind = t.surprise = t.false_alarm = None
                if t.workday:                                  # 急な出来事は、人が押したときだけ（LiveWeather と同じ）
                    t.fever = t.late_notice = t.wife_late_notice = None
                    t.husband_eats_out = False
        self.today = self.world.day(warm_days)
        self.today.fc.update({k: self.src[warm_days].fc[k] for k in (TWO_AHEAD, DAY_AHEAD)})       # 昨日までに出ていた予報
        self.world.day(warm_days + 1).fc[TWO_AHEAD] = self.src[warm_days + 1].fc[TWO_AHEAD]
        self._say(at, f"天気は {weather_from} からの気象庁の観測を流す。予報は仮想")

    def weather_date(self, d: int) -> dt.date:
        return self.src[d].date

    def _see(self, t, at):
        self.update(t)

    def update(self, at: dt.datetime):
        """at までに起きた天気と、出た予報だけを、隠してある暦から写す。"""
        d, m = (at.date() - self.start).days, at.hour * 60 + at.minute
        day, real = self.world.day(d), self.src[d]
        for h in range(at.hour + 1):
            day.rain[h], day.cloud[h] = real.rain[h], real.cloud[h]
        for k in sorted(real.fc):
            if k not in (TWO_AHEAD, DAY_AHEAD) and k <= m and k not in day.fc:
                day.fc[k] = real.fc[k]
                self._say(at, f"仮想の予報 {k // 60}:{k % 60:02d}（天気は {real.date} の観測）")
                if real.surprise and real.surprise[2] == k and k not in FC_TIMES:
                    day.surprise = real.surprise
        if DAY_AHEAD not in day.fc:
            day.fc[DAY_AHEAD] = real.fc[DAY_AHEAD]
        if m >= 1020 and d + 1 < len(self.src) and DAY_AHEAD not in self.world.day(d + 1).fc:
            self.world.day(d + 1).fc[DAY_AHEAD] = self.src[d + 1].fc[DAY_AHEAD]
            if d + 2 < len(self.src):
                self.world.day(d + 2).fc[TWO_AHEAD] = self.src[d + 2].fc[TWO_AHEAD]
            self._say(at, "仮想の予報 明日と明後日の分（17時）")
        shown, t = latest_forecast(day, m), m // 5 * 5
        if m >= 300 and day.rain[at.hour] and shown["rain_p"][at.hour] < 0.5 and t not in day.fc:
            p = list(shown["rain_p"])
            p[at.hour] = 1.0                                   # 見たことだけを足す。先の時間は前の予報のまま
            day.fc[t] = {**shown, "rain_p": p, "issued_at": t, "observed": True}
            day.surprise = (at.hour, None, t)
            self._say(at, f"予報になかった雨が降り出した（家の雨センサー）: {at.hour}時台")

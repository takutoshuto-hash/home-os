"""本物の時計で動くライブ用の天気: 今日の本当の時刻・東京の今の天気・最新の予報で、仮想の家を早送りなしで動かす。

  cfg = load_real("family")
  lw = LiveWeather(cfg, now())                 # 今日までの暦（前の日までは早送りで暮らしておく）と、今日から先の空の暦
  h, _ = run(cfg, lw.world, "homeos", lw.d0)   # 前の日まで早送り（year.run）
  while True:
      lw.advance(h, now(), on_step)            # 今の時刻まで5分ずつ進める。on_step(h) は1ステップごと（h.obs に場面のもとが入る）
      time.sleep(60)

まだ起きていない時間の天気は、どこにも入れない（この作りの要）
  - 今日と明日から先の DayTruth の cloud・rain は、はじめは全部 None。その時刻が来て、観測が届いた時間だけを埋める。
  - 家もエンジンも、None の時間を読めば NotYet で止まる（Sky）。だから「うっかり先を見る」ことができない。
  - 予報（fc）は、その時刻に実際に出ていたものだけを入れる。

出どころ
  - 今の天気: 気象庁アメダス東京（44132）の10分ごとの雨量と日照時間。日射は公開の10分値がないので、日照から発電を見積もる（SUN_CLOUD）。
  - 予報: 切り替えの印 forecast で選ぶ（何も言わなければ FORECASTS の先頭 = 気象庁）
      "jma"        気象庁の府県天気予報（5・11・17時の発表）。家の式への直し方と、画面に出してよいものは jma.py。
                   新しい発表で雨の時間が増えたらその場で知らせる。予報になかった雨は、アメダスで降り出しを見てから知らせる（降る前には分からない）。
                   途中から始めた日・止まっていた間も、その時刻に出ていた発表を使う。
      "open_meteo" 12/16 までの取り先（気象庁の数値予報モデル。1時間ごとの雨量・雲・日射）。無料の取り口は非商用だけなので、比べるときだけ使う。
                   5:00・10:00・13:00・17:00（明日の分）に取り、間も20分ごとに見て、90分以内の雨が新しく見えたら「雨が近い」の知らせにする。
                   過ぎた分は、前の日に出ていた予報（previous_day1）で埋める。
"""
from __future__ import annotations

import datetime as dt
import json
import random
import sys

from .fetch_weather import get
from .jma import JmaForecasts
from .real_weather import (LAT, LON, RAIN_MM, _clear_hour, _rain_p, calib, eff_cloud, fcst, obs, real_forecasts)
from .world import DAY_AHEAD, FC_TIMES, World, latest_forecast, make_forecast

JST = dt.timezone(dt.timedelta(hours=9))
AMEDAS = "https://www.jma.go.jp/bosai/amedas/data/point/44132/{d:%Y%m%d}_{h:02d}.json"
NEAR = ("44136", "江戸川臨海")    # 東京（44132）の雨量が欠測のときだけ使う、いちばん近い観測所（約12km）。2026-12-16 8:40 から東京が欠測した
LATEST = "https://www.jma.go.jp/bosai/amedas/data/latest_time.txt"
_Q = (f"latitude={LAT}&longitude={LON}&models=jma_seamless&timezone=Asia%2FTokyo&forecast_days=3&past_days=1&hourly=")
FORECAST = "https://api.open-meteo.com/v1/forecast?" + _Q + "precipitation,cloud_cover,shortwave_radiation"
PREVIOUS = ("https://previous-runs-api.open-meteo.com/v1/forecast?" + _Q
            + ",".join(f"{k}_previous_day{n}" for n in (1, 2) for k in ("precipitation", "cloud_cover", "shortwave_radiation")))
NAMES = {"precipitation": "rain_mm", "cloud_cover": "cloud", "shortwave_radiation": "ghi"}
CHECK_MIN = 20                     # 予報の間の見直しの間隔（分）
NEAR_MIN = 90                      # この時間より先の雨は「雨が近い」にしない
# 1時間の日照（0、〜0.2、〜0.4、〜0.6、〜0.8、ほぼ1時間）と、雨のときの「雲の量」（家の式の値）。
# 2024年の東京の日照と日射から決めた。2025年で確かめると、1日の発電は平均16.1kWhに対し見積もり15.9、1日ごとの誤差は平均1.6kWh
SUN_CLOUD, RAIN_CLOUD = [0.995, 0.739, 0.618, 0.479, 0.292, 0.012], 1.162


def now() -> dt.datetime:
    """今の日本時間（時差の印なし）。"""
    return dt.datetime.now(JST).replace(tzinfo=None)


def _by_day(hourly, suffix=""):
    """Open-Meteo の返事 → {日付: {rain_mm, ghi, cloud}}（0〜23時台の24個。値は「前の1時間」なので1つずらす）。"""
    at = {dt.datetime.fromisoformat(t): i for i, t in enumerate(hourly["time"])}
    out = {}
    for t in at:
        if t.hour:
            continue
        v = {n: [] for n in NAMES.values()}
        for h in range(24):
            i = at.get(t + dt.timedelta(hours=h + 1), at[t + dt.timedelta(hours=h)])
            for k, n in NAMES.items():
                x = hourly[k + suffix][i]
                v[n].append(None if x is None else x / {"rain_mm": 1, "cloud": 100, "ghi": 1000}[n])
        v["rain_mm"] = [x or 0.0 for x in v["rain_mm"]]
        v["cloud"] = [0.6 if x is None else x for x in v["cloud"]]
        out[t.date()] = v
    return out


class NotYet(RuntimeError):
    """まだ起きていない時間の天気を読もうとした。"""


class Sky(list):
    """1日24時間分の天気。まだ起きていない時間（None）を読むと NotYet で止まる。"""

    def __getitem__(self, i):
        v = super().__getitem__(i)
        if v is None:
            raise NotYet(f"{i}時台の天気は、まだ起きていない")
        return v


class WebSource:
    """本物の出どころ。ほかの出どころ（テスト・再現）も、同じ3つの関数を持てばよい。"""

    def __init__(self):
        self.done = {}                              # 3時間ごとのファイルのうち、もう変わらないもの（取り直さない）
        self.filled = {}                            # 東京の雨量が欠測だった10分: {時刻: 補った観測所の名前。補えなければ None}

    def ten_min(self, date, upto: dt.datetime) -> dict:
        """{10分の終わりの時刻: (雨量mm, 日照の分)}。upto より後のものは入れない。"""
        out = {}
        last = dt.datetime.fromisoformat(get(LATEST).strip()).replace(tzinfo=None)
        for d, h in [(date, h) for h in range(0, 24, 3)] + [(date + dt.timedelta(days=1), 0)]:
            if dt.datetime.combine(d, dt.time(h)) > min(upto, last):
                break
            js = self.done.get((d, h)) or json.loads(get(AMEDAS.format(d=d, h=h)))
            if last >= dt.datetime.combine(d, dt.time(h)) + dt.timedelta(hours=3, minutes=10):
                self.done[(d, h)] = js
            for k, r in js.items():
                t = dt.datetime.strptime(k, "%Y%m%d%H%M%S")
                p, s = r.get("precipitation10m"), r.get("sun10m")
                out[t] = (p[0] if p and p[0] is not None else None, s[0] if s and s[0] is not None else None)
            lack = [t for t in map(lambda k: dt.datetime.strptime(k, "%Y%m%d%H%M%S"), js) if out[t][0] is None and t <= upto]
            if lack:                                # 欠測を「雨なし」と取り違えない
                try:
                    near = self.done.get((d, h, NEAR[0])) or json.loads(get(AMEDAS.replace("/44132/", f"/{NEAR[0]}/").format(d=d, h=h)))
                    if (d, h) in self.done:
                        self.done[(d, h, NEAR[0])] = near
                except Exception:                   # 近くの値が取れなくても、東京の日照は使う
                    near = {}
                for t in lack:
                    v = (near.get(f"{t:%Y%m%d%H%M%S}", {}).get("precipitation10m") or [None])[0]
                    out[t], self.filled[t] = (v, out[t][1]), NEAR[1] if v is not None else None
        return {t: v for t, v in out.items() if t <= upto}

    def forecast(self, at: dt.datetime) -> dict:
        """今出ている最新の予報 {日付: {rain_mm, ghi, cloud}}。"""
        return _by_day(json.loads(get(FORECAST))["hourly"])

    def previous(self, at: dt.datetime) -> dict:
        """前の日・2日前に出ていた予報 {1: {日付: ...}, 2: {日付: ...}}。"""
        h = json.loads(get(PREVIOUS))["hourly"]
        return {n: _by_day(h, f"_previous_day{n}") for n in (1, 2)}


class JmaSource(WebSource):
    """予報だけ、気象庁の発表に替えたもの。値は家の式の形（jma.to_fc）で返す。"""
    issues_known = True                             # 過ぎた時刻に何が出ていたか分かる

    def __init__(self):
        super().__init__()
        self.jma = JmaForecasts()

    def forecast(self, at: dt.datetime) -> dict:
        return self.jma.days(at)


FORECASTS = {"jma": JmaSource, "open_meteo": WebSource}


class LiveWeather:
    """天気だけが本物の暦。家族の予定は seed の乱数（buttons_only=True なら、急な出来事は人が押したときだけ起きる）。"""

    def __init__(self, cfg, at: dt.datetime, seed: int = 1, warm_days: int = 28, ndays: int = 14,
                 buttons_only: bool = True, source=None, forecast: str = next(iter(FORECASTS))):
        self.cfg, self.src, self.d0 = cfg, source or FORECASTS[forecast](), warm_days
        self.by_issue = getattr(self.src, "issues_known", False)
        self.start = at.date() - dt.timedelta(days=warm_days)
        self.world = w = World.generate(cfg, seed=seed, start=self.start, ndays=warm_days + ndays)
        self.log = []                               # 何をどこから入れたか（記録として残せる）
        self.seen_at, self.last_check = {}, None
        for t in w.days[:warm_days]:                # 前の日まで: 観測の CSV がある日は実データ、ない日は作りものの天気のまま
            if self.by_issue and t.date in obs():   # 起きた天気は観測、予報は観測から作ったもの（早送りだけに使う）
                o, r = obs()[t.date], random.Random(t.seed)
                t.rain = [(x or 0) >= RAIN_MM for x in o["rain_mm"]]
                t.cloud = eff_cloud(cfg, t.date, o["ghi"], o["cloud"])
                t.surprise = t.false_alarm = None
                t.fc = {k: make_forecast(t, k, r) for k in (DAY_AHEAD, *FC_TIMES)}
            elif not self.by_issue and t.date in obs() and t.date in fcst():
                o, f = obs()[t.date], real_forecasts(cfg, t.date)
                t.rain = [(x or 0) >= RAIN_MM for x in o["rain_mm"]]
                t.cloud = eff_cloud(cfg, t.date, o["ghi"], o["cloud"])
                t.fc = {DAY_AHEAD: f[DAY_AHEAD], **{k: f[300] for k in FC_TIMES}}
                t.surprise = t.false_alarm = None
            else:
                self._say(at, f"{t.date} は観測の CSV がないので作りものの天気（前の日までの早送りだけに使う）")
        for t in w.days[warm_days:]:                # 今日から先: 天気は空
            t.cloud, t.rain, t.fc = Sky([None] * 24), Sky([None] * 24), {}
            t.kind = t.surprise = t.false_alarm = None
            if buttons_only:
                t.late_notice = t.wife_late_notice = t.fever = t.spoil = t.sale = t.drink = t.guests = None
                t.husband_eats_out = False
        self.today = w.day(warm_days)
        if self.by_issue:
            t = dt.datetime.combine(at.date() - dt.timedelta(days=1), dt.time(17))
            self.today.fc[DAY_AHEAD] = {**self.src.forecast(t)[at.date()], "issued_at": DAY_AHEAD}
            self._say(t, f"{at.date()} の前日17時の予報 = {self._issued(self.today.fc[DAY_AHEAD])}")
            return
        prev = self.src.previous(at)
        mix = {k: [prev[1][at.date()][k][h] if h < 13 else prev[2][at.date()][k][h] for h in range(24)] for k in NAMES.values()}
        self.today.fc[DAY_AHEAD] = self._fc(self.today.date, mix, DAY_AHEAD)
        self._prev1 = prev[1]

    def _say(self, at, text):
        self.log.append({"at": at.isoformat(timespec="minutes"), "text": text})

    def _fc(self, date, v, issue):
        c = calib()
        cl = [min(1.0, max(0.0, x)) for x in eff_cloud(self.cfg, date, v["ghi"], v["cloud"], c["ghi_bias"])]
        return {"issued_at": issue, "rain_p": _rain_p(v["rain_mm"], c["rain_p"], c["k"]), "cloud": cl, "rain_mm": v["rain_mm"]}

    def _day(self, date):
        return self.world.day((date - self.start).days)

    # ------------------------------------------------------------ 新しく分かったことを入れる
    def update(self, at: dt.datetime):
        """at までに起きた天気と、at に見える予報を暦に入れる。先の時間には何も入れない。"""
        day = self._day(at.date())
        m = at.hour * 60 + at.minute
        self._observe(day, at)
        if self.by_issue:
            return self._by_issue(day, at, m)
        for t in FC_TIMES:
            if t <= m and t not in day.fc:
                v, src = (self._latest(at, day.date) if m - t < 30 else None), "最新の予報"
                if not v:
                    v, src = self._prev1.get(day.date), "前の日に出ていた予報"
                day.fc[t] = self._fc(day.date, v, t) if v else {**day.fc[max(k for k in day.fc)], "issued_at": t}
                self._say(at, f"{day.date} {t // 60}:00 の予報 = {src if v else '前の予報のまま（取れなかった）'}")
        nxt = self._day(at.date() + dt.timedelta(days=1))
        if m >= 1020 and DAY_AHEAD not in nxt.fc:
            v = self._latest(at, nxt.date)
            src = "最新の予報" if v else "前の日に出ていた予報"
            v = v or self._prev1.get(nxt.date) or self._prev1[max(self._prev1)]
            nxt.fc[DAY_AHEAD] = self._fc(nxt.date, v, DAY_AHEAD)
            self._say(at, f"{nxt.date} の前日17時の予報 = {src}")
        if 300 <= m and (self.last_check is None or at - self.last_check >= dt.timedelta(minutes=CHECK_MIN)):
            self.last_check = at
            self._near_rain(day, at, m)

    @staticmethod
    def _issued(f):
        return f"気象庁 {f['jma']['issued'].replace('T', ' ')} 発表"

    def _by_issue(self, day, at, m):
        """気象庁の発表だけで埋める。新しい発表が出ていなければ（取れなければ）、前の発表のまま。"""
        for t in FC_TIMES:
            if t <= m and t not in day.fc:
                v = self._latest(dt.datetime.combine(day.date, dt.time(t // 60)), day.date) or day.fc[max(day.fc)]
                day.fc[t] = {**v, "issued_at": t}
                self._say(at, f"{day.date} {t // 60}:00 の予報 = {self._issued(v)}")
        nxt = self._day(at.date() + dt.timedelta(days=1))
        if m >= 1020:
            v = self._latest(at, nxt.date)
            old = nxt.fc.get(DAY_AHEAD)
            if v and (old is None or v["jma"]["issued"] != old["jma"]["issued"]):
                nxt.fc[DAY_AHEAD] = {**v, "issued_at": DAY_AHEAD}
                self._say(at, f"{nxt.date} の前日17時の予報 = {self._issued(v)}")
            elif old is None:
                raise NotYet("明日の予報が、まだ1つも取れていない")
        if m < 300:
            return
        shown, t = latest_forecast(day, m), m // 5 * 5
        v = self._latest(at, day.date)
        if v and v["jma"]["issued"] > shown["jma"]["issued"] and t not in day.fc:
            day.fc[t] = {**v, "issued_at": t}
            day.surprise = (at.hour, None, t)       # 家が「予報が新しくなった」として出す
            self._say(at, f"{day.date} {m // 60}:{m % 60:02d} に新しい予報 = {self._issued(v)}")
        elif day.rain[at.hour] and shown["rain_p"][at.hour] < 0.5 and t not in day.fc:
            p = list(shown["rain_p"])
            p[at.hour] = 1.0                        # 見たことだけを足す。先の時間は気象庁の発表のまま
            day.fc[t] = {**shown, "rain_p": p, "issued_at": t, "observed": True}
            day.surprise = (at.hour, None, t)
            self._say(at, f"予報になかった雨が降り出した（アメダス東京）: {at.hour}時台")

    def _latest(self, at, date):
        try:
            return self.src.forecast(at).get(date)
        except Exception as e:                      # 取れなくても家は止めない（前の予報のまま続ける）
            self._say(at, f"予報が取れなかった: {type(e).__name__}")
            return None

    def _observe(self, day, at):
        try:
            got = self.src.ten_min(day.date, at)
            self.seen_at.update({t: v for t, v in got.items() if t <= at})
            last = max(got, default=None)
            lack = getattr(self.src, "filled", {}).get(last, "東京")
            if last and lack != self.__dict__.get("rain_from", "東京"):
                self.rain_from = lack
                self._say(at, f"雨量の観測所: {lack or 'どこも取れない（雨なしとして続ける）'}" + ("" if lack == "東京" else "（東京が欠測）"))
        except Exception as e:
            self._say(at, f"観測が取れなかった: {type(e).__name__}")
        for h in range(at.hour + 1):
            s = dt.datetime.combine(day.date, dt.time(h))
            vs = [v for t, v in self.seen_at.items() if s < t <= s + dt.timedelta(hours=1)]
            rain = sum(v[0] or 0 for v in vs) >= RAIN_MM
            sun = [v[1] for v in vs if v[1] is not None]
            if not vs:                              # その時間の最初の10分が、まだ届いていない: 直前の10分が続いているとみなす
                before = [t for t in self.seen_at if t <= s]
                if before:
                    last = self.seen_at[max(before)]
                    rain, sun = (last[0] or 0) >= RAIN_MM / 3, [last[1]] if last[1] is not None else []
            day.rain[h] = rain
            if _clear_hour(self.cfg, day.month, h) < 0.1 or not sun:
                day.cloud[h] = RAIN_CLOUD if rain else 0.6
            else:
                f = sum(sun) / len(sun) / 10
                day.cloud[h] = RAIN_CLOUD if rain else SUN_CLOUD[0 if f <= 0 else 5 if f > 0.95 else min(4, 1 + int(f * 5))]

    def _near_rain(self, day, at, m):
        """90分以内の雨が新しく見えた（前の予報では50%未満）か、予報になかった雨が降り出したら、知らせにする。"""
        v = self._latest(at, day.date)
        if not v:
            return
        shown = day.fc[max(t for t in day.fc if t <= m)]
        new = self._fc(day.date, v, m)
        if day.rain[at.hour]:
            new["rain_p"][at.hour] = 0.95
        for h in range(at.hour, min(24, (m + NEAR_MIN) // 60 + 1)):
            if new["rain_p"][h] >= 0.5 and shown["rain_p"][h] < 0.5:
                t = m // 5 * 5
                if t in day.fc:
                    return
                day.fc[t] = {**new, "issued_at": t}
                day.surprise = (h, None, t)         # 家が「雨が近い」の知らせとして出す
                self._say(at, f"雨が近い: {h}時台 {new['rain_p'][h]:.0%}（前の予報は {shown['rain_p'][h]:.0%}）")
                return

    # ------------------------------------------------------------ 家を今の時刻まで進める
    def advance(self, h, at: dt.datetime, on_step=None) -> int:
        """家を at まで5分ずつ進める（at を過ぎるステップは進めない）。進めたステップの数を返す。"""
        n = 0
        start = dt.datetime.combine(self.start, dt.time())
        clock = lambda: start + dt.timedelta(days=h.d, minutes=h.m)          # noqa: E731
        if clock() <= at:
            self._see(clock(), at)
        while clock() + dt.timedelta(minutes=h.dt) <= at:
            h.step()
            self._see(clock(), at)                  # 勧めの計算は「ステップの終わりの時刻」で見えているものを使う
            n += 1
            if on_step:
                on_step(h)
        return n

    def _see(self, t, at):
        """家の時刻 t で見えているものを入れる。本物の時刻 at より30分以上遅れているときは、最新の予報を見せない
        （t のときにはまだ出ていなかったかもしれないため。前の日に出ていた予報を使う）。"""
        if at - t <= dt.timedelta(minutes=30):
            return self.update(t)
        keep, self.last_check = self.last_check, t
        src, self.src = self.src, _Past(self, at)
        try:
            self.update(t)
        finally:
            self.src, self.last_check = src, keep

    # ------------------------------------------------------------ 人が押すボタン
    def press(self, h, what: str):
        """今起きたことにする。late=パパが遅くなる／late_mama=ママが遅くなる／fever=子が熱で呼び出し／drink=飲み会（独身）／guests=来客（老夫婦）。
        次のステップで、いつもの連絡と同じ観測が出て、勧めが計算される。"""
        t, m = h.world.day(h.d), h.m
        later = lambda x: max(x or 0, m + 120, 1260)          # noqa: E731
        if what == "late" and t.workday and t.husband_return is not None and t.husband_return > m:
            t.late_notice, t.husband_eats_out, t.husband_return = m, True, later(t.husband_return)
        elif what == "late_mama" and t.workday and t.wife_return > m and "husband" in self.cfg.people:
            t.wife_late_notice, t.wife_return = m, min(1380, max(t.wife_return, m + 60, 1170))
        elif what == "fever" and t.workday and "kids" in self.cfg.people and m < self.cfg.people.kids["return"] - 30:
            t.fever = {"child": 1, "call": m, "carer": "wife", "first": True}
        elif what == "drink" and t.workday and self.cfg.get("drink") and t.wife_return > m:
            t.drink, t.wife_return = m, later(t.wife_return)
        elif what == "guests" and self.cfg.get("guests") and m <= 960:
            t.guests = (m, 3)
        else:
            raise ValueError(f"今は押せない: {what}（{t.date} {m // 60}:{m % 60:02d}）")
        h._presence()


class _Past:
    """追いつくとき用の出どころ: 観測は1回だけ取って使い回し、最新の予報は見せない。"""

    def __init__(self, lw, at):
        self.lw, self.real, self.at = lw, lw.src, at
        self.issues_known = lw.by_issue

    def ten_min(self, date, upto):
        key = (date, self.at)
        c = self.lw.__dict__.setdefault("_cache", {})
        if key not in c:
            c.clear()
            c[key] = self.real.ten_min(date, self.at)
        return {t: v for t, v in c[key].items() if t <= upto}

    def forecast(self, at):
        return self.real.forecast(at) if self.issues_known else {}


def main():
    """今の天気と予報を見るだけ（動作の確認用）。"""
    from .real_weather import load_real
    from .year import run
    cfg, at = load_real(sys.argv[1] if len(sys.argv) > 1 else "family"), now()
    lw = LiveWeather(cfg, at)
    h, _ = run(cfg, lw.world, "homeos", lw.d0)
    n = lw.advance(h, at)
    t = lw.today
    print(f"{at:%Y-%m-%d %H:%M}（{n}ステップ進めた。家の時刻 {h.m // 60}:{h.m % 60:02d}）発電 {h.met['solar_kwh']:.1f}kWh 蓄電池 {h.soc:.1f}kWh 洗濯 {h.ls}")
    print("雨:", ["-" if x is None else int(x) for x in t.rain])
    print("雲:", ["-" if x is None else round(x, 2) for x in t.cloud])
    for k, f in sorted(t.fc.items()):
        print(k, [round(p, 2) for p in f["rain_p"]])
    for e in lw.log:
        print(e["at"], e["text"])


if __name__ == "__main__":
    main()

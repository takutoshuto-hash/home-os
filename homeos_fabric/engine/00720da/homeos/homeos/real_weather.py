"""実データの天気の暦（天気・日射・気温は気象庁の観測、予報は観測から作る仮想のもの、家族の予定と食材の出来事は乱数）。

**12/16 から**: 観測は気象庁の公式ダウンロードの CSV、予報は virtual_fc.py（公表されている当たり具合に合わせた外れを足す）。
予報になかった雨は、降り出してから家のセンサーで分かる。下の Open-Meteo を使う部分（fcst・real_forecasts・quality・calibrate）は、
12/15 までの表を説明するために残してあるだけで、real_world からは呼ばない。

実データ（research/data/。取ってくる道具は fetch_weather.py）
  - 起きた天気: 気象庁「過去の気象データ」東京・1時間ごと（雨量・全天日射量・雲量）
  - 前の日に出ていた予報: Open-Meteo Previous Runs API（気象庁の数値予報モデル MSM/GSM。previous_day1・previous_day2）

未来の漏れを防ぐための決まり（issued_at に出ていた予報だけを使う）
  - previous_day1 の値は「その時刻の24時間以上前に計算を始めた予報」。配信までの遅れを4時間とみると、
      当日 5:00 の予報  … 1日の終わり（23時台）の分でも前日 23時に始めた計算なので、previous_day1 で足りる
      前日 17:00 の予報 … 13時より後の分は previous_day1 だと前日17時にはまだ出ていない。previous_day2 を使う
  - 当日 10:00・13:00 の予報は、公開の実データがないので 5:00 と同じものを出す（新しくならない）。
  - 予報になかった雨は、降り出す 30〜60分前に雨雲レーダーで分かることにする（作りもの）。先の時間の続きやすさは 2024年の割合。

雨量 → 雨の確率、日射の予報のくせ、晴れの日の発電量は、2024年だけで決める（calibrate → real_weather_2024.json）。
評価は 2025年と 2025-12-11〜2026-12-10。

  python -m homeos.real_weather          # 2024年で決め直して、当たり具合を表示する
"""
from __future__ import annotations

import csv
import datetime as dt
import functools
import json
import math
import random
from pathlib import Path

from .config import load_household
from .world import DAY_AHEAD, TWO_AHEAD, FC_TIMES, World, clear_kw

HERE = Path(__file__).resolve().parent
DATA = HERE.parents[1] / "research" / "data"
OBS, FC = DATA / "jma_tokyo_hourly_2024_2026_official.csv", DATA / "weather_tokyo_hourly_fc.csv"      # FC（Open-Meteo）は、もう使わない
CALIB = HERE / "real_weather_2024.json"
PERIODS = {"2025": dt.date(2025, 1, 1), "2026": dt.date(2025, 12, 11)}      # 評価の年（始まりの日。365日）
PERIOD_JA = {"2025": "2025年（1/1〜12/31）", "2026": "2026年（2025/12/11〜2026/12/10）"}

RAIN_MM = 0.5                      # 1時間にこれ以上降ったら「雨」。0.0mm（ぱらつき）は雨にしない [推測]
LAT, LON = 35.69, 139.75
TILT, PV_KW, PV_K = 30.0, 5.0, 0.73     # 南向き30度 [推測]、5kW、発電の損失をまとめた係数 0.73 [推測。一般的な見積もりの値]
BINS = [0.0, 0.05, 0.25, 0.55, 1.05, 2.05, 5.05, 1e9]      # 予報の雨量（mm/時）の区切り


# ---------------------------------------------------------------- 日射 → 発電
def _sun(date, hour_mid):
    """太陽の高さ（sin）、南向き30度の面に当たる角度（cos）、大気の外の日射（kW/m2）。hour_mid は日本時間。"""
    n = date.timetuple().tm_yday
    b = 2 * math.pi * (n - 81) / 364
    eot = 9.87 * math.sin(2 * b) - 7.53 * math.cos(b) - 1.5 * math.sin(b)
    dec = math.radians(23.45 * math.sin(2 * math.pi * (284 + n) / 365))
    ha = math.radians(15 * (hour_mid + (4 * (LON - 135) + eot) / 60 - 12))
    la, ti = math.radians(LAT), math.radians(TILT)
    sinh = math.sin(la) * math.sin(dec) + math.cos(la) * math.cos(dec) * math.cos(ha)
    cosi = math.sin(la - ti) * math.sin(dec) + math.cos(la - ti) * math.cos(dec) * math.cos(ha)
    i0 = 1.367 * (1 + 0.033 * math.cos(2 * math.pi * n / 365))
    return sinh, cosi, i0


def pv_kwh(date, h, ghi):
    """h 時台（h〜h+1時）の水平面の日射 ghi（kWh/m2）から、5kW の太陽光の発電（kWh）を見積もる。
    直達と散乱に分け（Erbs の式）、南向き30度の面に直す。"""
    if not ghi or ghi <= 0:
        return 0.0
    sinh, cosi, i0 = _sun(date, h + 0.5)
    if sinh < 0.05:                                   # 日の出・日の入りのころは、そのまま散乱とみなす
        return ghi * PV_KW * PV_K
    kt = min(1.0, ghi / (i0 * sinh))
    fd = (1 - 0.09 * kt if kt <= 0.22 else
          0.9511 - 0.1604 * kt + 4.388 * kt ** 2 - 16.638 * kt ** 3 + 12.336 * kt ** 4 if kt <= 0.8 else 0.165)
    dif = ghi * fd
    rb = min(4.0, max(0.0, cosi) / sinh)
    ti = math.radians(TILT)
    poa = (ghi - dif) * rb + dif * (1 + math.cos(ti)) / 2 + ghi * 0.2 * (1 - math.cos(ti)) / 2
    return poa * PV_KW * PV_K


# ---------------------------------------------------------------- 読む
def _f(s):
    """空欄は None（値なし。0 ではない）。雲量の「10-」「0+」は、印を外して 10・0 にする。"""
    return float(s.rstrip("+-")) if s not in ("", None) else None


@functools.lru_cache(maxsize=1)
def obs():
    """日付 → {rain_mm, ghi, cloud}（どれも 0〜23時台の24個）。欠測は None のまま。"""
    out = {}
    with open(OBS, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            o = out.setdefault(dt.date.fromisoformat(r["date"]), {k: [None] * 24 for k in ("rain_mm", "ghi", "cloud")})
            i = int(r["hour"]) - 1                     # 気象庁の「6時」は 5〜6時の値
            o["rain_mm"][i] = _f(r["rain_mm"])
            mj = _f(r["solar_mj"])
            o["ghi"][i] = None if mj is None else mj / 3.6
            c = _f(r["cloud10"])
            o["cloud"][i] = None if c is None else c / 10
    for o in out.values():
        o["cloud"] = _fill(o["cloud"])
    return out


def _fill(xs, default=0.6):
    """雲量は3時間おきなので、近い時刻の値で埋める。"""
    known = [i for i, x in enumerate(xs) if x is not None]
    return [xs[min(known, key=lambda k: abs(k - i))] if known else default for i in range(len(xs))]


@functools.lru_cache(maxsize=1)
def fcst():
    """日付 → {1: {...}, 2: {...}}。1=previous_day1、2=previous_day2。どれも 0〜23時台の24個。"""
    raw = {}
    with open(FC, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            raw[dt.datetime.fromisoformat(r["time"])] = r
    out = {}
    for t in raw:
        if t.hour:
            continue
        day = {}
        for n in (1, 2):
            v = {"rain_mm": [], "ghi": [], "cloud": []}
            for h in range(24):
                r = raw.get(t + dt.timedelta(hours=h + 1)) or raw[t + dt.timedelta(hours=h)]   # 前の1時間の値
                v["rain_mm"].append(_f(r[f"precipitation_previous_day{n}"]))
                g = _f(r[f"shortwave_radiation_previous_day{n}"])
                v["ghi"].append(None if g is None else g / 1000)
                v["cloud"].append((_f(r[f"cloud_cover_previous_day{n}"]) or 0) / 100)
            day[n] = v
        out[t.date()] = day
    return out


@functools.lru_cache(maxsize=1)
def temps_obs():
    """気温の観測 {日付: 24個}。h 時台の値は h 時ちょうどの気温（公式の「24時」は次の日の0時）。欠測は近い時刻の値で埋める（2024-11-07 16時の1つだけ）。"""
    at = {}
    with open(OBS, encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            at[dt.datetime.fromisoformat(r["date"]) + dt.timedelta(hours=int(r["hour"]))] = _f(r["temp_c"])
    return {t.date(): _fill([at.get(t + dt.timedelta(hours=h - 1)) for h in range(24)]) for t in at if t.hour == 1}


def _win(xs, h, k):
    return xs[max(0, h - k):h + k + 1]


def _bin(x):
    return next(i for i in range(len(BINS) - 1) if x < BINS[i + 1])


# ---------------------------------------------------------------- 2024年で決める
def _prob_table(days, k):
    """予報の雨量（前後 k 時間の最大）の区切りごとに、「前後 k 時間のどこかで本当に降った」割合。"""
    n, hit = [0] * (len(BINS) - 1), [0] * (len(BINS) - 1)
    O, F = obs(), fcst()
    for d in days:
        for h in range(24):
            b = _bin(max(_win(F[d][1]["rain_mm"], h, k)))
            n[b] += 1
            hit[b] += any((x or 0) >= RAIN_MM for x in _win(O[d]["rain_mm"], h, k))
    p, top = [], 0.0
    for a, b in zip(hit, n):
        top = max(top, (a + 0.5) / (b + 1))           # 予報の雨量が多いほど確率が下がらないように
        p.append(round(top, 3))
    return p, n


def _rain_p(mm, table, k):
    return [table[_bin(max(_win(mm, h, k)))] for h in range(24)]


def _window(days, table, k, lo=8, hi=18):
    """昼（8〜18時。洗濯物が外にある時間）で見た当たり具合。最大の確率と、本当に降ったか。"""
    out = []
    for d in days:
        p = max(_rain_p(fcst()[d][1]["rain_mm"], table, k)[lo:hi])
        out.append((p, any((x or 0) >= RAIN_MM for x in obs()[d]["rain_mm"][lo:hi])))
    return out


def brier(ps):
    return sum((p - y) ** 2 for p, y in ps) / len(ps)


def days_of(start, n):
    return [start + dt.timedelta(days=i) for i in range(n)]


def calibrate():
    O, F = obs(), fcst()
    days = days_of(dt.date(2024, 1, 1), 366)
    # 前後の幅 k は、2024年の中で（奇数月で表を作り偶数月で測る、その逆も）昼の当たり具合がいちばん良いもの
    halves = [[d for d in days if d.month % 2 == r] for r in (0, 1)]
    cv = {}
    for k in range(4):
        ps = []
        for a, b in (halves, halves[::-1]):
            ps += _window(b, _prob_table(a, k)[0], k)
        cv[k] = round(brier(ps), 4)
    k = min(cv, key=cv.get)
    table, n = _prob_table(days, k)
    # 降り出した雨が、k 時間後も降っている割合（雨雲の知らせの先の時間に使う）
    seq = [(x or 0) >= RAIN_MM for d in days for x in O[d]["rain_mm"]]
    st = [i for i in range(1, len(seq) - 6) if seq[i] and not seq[i - 1]]
    persist = [round(sum(seq[i + j] for i in st) / len(st), 3) for j in range(6)]
    # 日射の予報のくせ（発電に直して、合計の比）と、晴れの日の発電量（月ごとの上から1割の日）
    a = b = 0.0
    month = {m: [] for m in range(1, 13)}
    for d in days:
        pv = sum(pv_kwh(d, h, O[d]["ghi"][h]) for h in range(24))
        month[d.month].append(pv)
        if None not in F[d][1]["ghi"]:
            a += pv
            b += sum(pv_kwh(d, h, F[d][1]["ghi"][h]) for h in range(24))
    clear = []
    for m in range(1, 13):
        v = sorted(month[m], reverse=True)
        clear.append(round(v[len(v) // 10], 1))
    js = {"_note": "2024年の実績と前日予報だけで決めた値（real_weather.calibrate）。評価は2025年・2026年",
          "k": k, "brier_cv": cv, "bins_mm": BINS[:-1], "rain_p": table, "bin_n": n, "rain_persist": persist,
          "ghi_bias": round(a / b, 3), "clear_kwh_day": clear}
    CALIB.write_text(json.dumps(js, ensure_ascii=False, indent=1), encoding="utf-8")
    return js


@functools.lru_cache(maxsize=1)
def calib():
    return json.loads(CALIB.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 暦を作る
def load_real(household="family"):
    """家族の設定。晴れの日の発電量だけ、2024年の日射から決めた値に替える（家は自分の太陽光のふだんの発電を知っている）。"""
    cfg = load_household(household)
    cfg["energy"]["clear_kwh_day"] = list(calib()["clear_kwh_day"])
    cfg["energy"]["solar_scale"] = 1.0
    return cfg


def _clear_hour(cfg, month, h):
    return sum(clear_kw(cfg, month, h * 60 + x) for x in range(5, 60, 10)) / 6


def eff_cloud(cfg, date, ghi, cloud, scale=1.0):
    """日射を、家の式「発電 = 晴れの発電 ×（1 − 0.75×雲）」でちょうどその発電になる雲の量に直す。
    太陽が出ていない時間と、日射の欠けは、雲量のまま。晴れの日より多く発電した時間は負になる（家の発電は実データどおり）。"""
    out = []
    for h in range(24):
        e = _clear_hour(cfg, date.month, h)
        if e < 0.1 or ghi[h] is None:
            out.append(round(cloud[h], 3))
        else:
            out.append(round(max(-1.5, (1 - pv_kwh(date, h, ghi[h]) * scale / e) / 0.75), 3))
    return out


def real_forecasts(cfg, date):
    """その日について、前日17時と当日5時に見えていた予報。"""
    c = calib()
    F = fcst()[date]
    mix = {k: [F[1][k][h] if h < 13 else F[2][k][h] for h in range(24)] for k in F[1]}      # 前日17時に出ていた分だけ
    res = {}
    for issue, v in ((DAY_AHEAD, mix), (300, F[1])):
        cl = [min(1.0, max(0.0, x)) for x in eff_cloud(cfg, date, v["ghi"], v["cloud"], c["ghi_bias"])]
        res[issue] = {"issued_at": issue, "rain_p": _rain_p(v["rain_mm"], c["rain_p"], c["k"]), "cloud": cl}
    return res


def _sensor(day):
    """予報（どの時間も50%未満）になかった雨を、降り出した時刻に家の雨センサーで知る。先の時間は「降り出した雨の続きやすさ」（2024年の観測）だけ。"""
    base = day.fc[300]
    starts = [h for h in range(6, 24) if day.rain[h] and not day.rain[h - 1] and base["rain_p"][h] < 0.5]
    if not starts:
        return
    st = next((h for h in starts if h < 18), starts[0])                # 昼の雨を先に（1日1回だけ）
    en = next((h for h in range(st, 24) if not day.rain[h]), 24)
    per = calib()["rain_persist"]
    fc = {**base, "issued_at": st * 60, "rain_p": list(base["rain_p"]), "cloud": list(base["cloud"]), "observed": True}
    for j in range(min(6, 24 - st)):
        fc["rain_p"][st + j] = 1.0 if j == 0 else round(max(fc["rain_p"][st + j], per[j]), 3)
    fc["cloud"][st] = max(0.9, fc["cloud"][st])
    day.surprise = (st, en, st * 60)
    for t in FC_TIMES:
        if t > st * 60:
            day.fc[t] = fc
    day.fc[st * 60] = fc


def real_world(cfg, period: str, seed: int = 1, ndays: int = 365) -> World:
    """家族の予定・発熱・食材は seed の乱数（今までどおり）、天気・日射は気象庁の観測、予報は観測から作った仮想のもの（外れ方は seed で変わる）。"""
    from .virtual_fc import make_virtual
    w = World.generate(cfg, seed=seed, start=PERIODS[period], ndays=ndays)
    w.cfg = cfg
    for day in w.days:
        o = obs()[day.date]
        if None in o["rain_mm"]:
            raise LookupError(f"{day.date} の雨量に欠測がある（0mm とみなさない）")
        day.rain = [x >= RAIN_MM for x in o["rain_mm"]]
        day.cloud = eff_cloud(cfg, day.date, o["ghi"], o["cloud"])
        day.kind = "rain" if sum(day.rain) >= 3 else "sunny" if sum(day.cloud) / 24 < 0.4 else "cloudy"
        day.surprise = day.false_alarm = None
        if cfg.get("dog"):                         # 犬のいる家だけ: 気温の観測（予報は make_virtual が外れを足す）
            day.temp = temps_obs()[day.date]
        day.fc = {t: make_virtual(day, t, seed) for t in (TWO_AHEAD, DAY_AHEAD, *FC_TIMES)}
        _sensor(day)
    return w


def quality(days):
    """昼（8〜18時）の予報の当たり具合: 50%以上と言った日・降った日の数、Brier、発電の前日予報の誤差。"""
    c = calib()
    ps = _window(days, c["rain_p"], c["k"])
    hit = sum(1 for p, y in ps if p >= 0.5 and y)
    fa = sum(1 for p, y in ps if p >= 0.5 and not y)
    miss = sum(1 for p, y in ps if p < 0.5 and y)
    return {"days": len(ps), "hit": hit, "false_alarm": fa, "miss": miss, "dry": len(ps) - hit - fa - miss,
            "brier": round(brier(ps), 3), "p_mean": round(sum(p for p, _ in ps) / len(ps), 3),
            "rain_rate": round(sum(y for _, y in ps) / len(ps), 3)}


if __name__ == "__main__":
    print(json.dumps(calibrate(), ensure_ascii=False, indent=1))
    calib.cache_clear()
    print("2024", quality(days_of(dt.date(2024, 1, 1), 366)))
    for k, s in PERIODS.items():
        print(k, quality(days_of(s, 365)))

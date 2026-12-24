"""気温の実データを取ってきて research/data/ に置く道具（犬のいる家の冷暖房に使う。1回だけ使う）。

  python -m homeos.fetch_temp obs --start 2025-01-01 --end 2026-12-14   # 気象庁「過去の気象データ」東京・1時間ごとの気温
  python -m homeos.fetch_temp fc  --start 2025-01-01 --end 2026-12-15   # Open-Meteo Previous Runs API（前の日に出ていた気温の予報）

取り方は fetch_weather.py と同じ（取った日は取り直さない。1ページごとに1.5秒あける）。気温はその時刻の値。
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import re
import time

from .fetch_weather import DATA, JMA, get

OBS, FC = DATA / "weather_tokyo_hourly_temp_obs.csv", DATA / "weather_tokyo_hourly_temp_fc.csv"
OM = ("https://previous-runs-api.open-meteo.com/v1/forecast?latitude=35.69&longitude=139.75&start_date={s}&end_date={e}"
      "&hourly=temperature_2m_previous_day1,temperature_2m_previous_day2&models=jma_seamless&timezone=Asia%2FTokyo")


def parse_day(html, date):
    out = []
    for tr in re.findall(r'<tr class="mtx" style="text-align:right;">(.*?)</tr>', html, re.S):
        td = [re.sub(r"<[^>]+>", "", x) for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        m = re.match(r"^\s*(-?\d+(?:\.\d+)?)", td[4])
        out.append([date.isoformat(), int(td[0]), m.group(1) if m else ""])
    if len(out) != 24:
        raise ValueError(f"{date}: {len(out)}行")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["obs", "fc"])
    ap.add_argument("--start", type=dt.date.fromisoformat, required=True)
    ap.add_argument("--end", type=dt.date.fromisoformat, required=True)
    ap.add_argument("--wait", type=float, default=1.5)
    a = ap.parse_args()
    path = OBS if a.what == "obs" else FC
    have = set()
    if path.exists():
        with open(path, encoding="utf-8-sig") as f:
            have = {r[0][:10] for r in list(csv.reader(f))[1:]}
    days = [a.start + dt.timedelta(days=i) for i in range((a.end - a.start).days + 1)]
    days = [d for d in days if d.isoformat() not in have]
    with open(path, "a", newline="", encoding="utf-8" if have else "utf-8-sig") as f:
        w = csv.writer(f)
        if a.what == "obs":
            if not have:
                w.writerow(["date", "hour", "temp_c"])
            for d in days:
                w.writerows(parse_day(get(JMA.format(y=d.year, m=d.month, d=d.day)), d))
                f.flush()
                if d.day == 1:
                    print(d, flush=True)
                time.sleep(a.wait)
        else:
            if not have:
                w.writerow(["time", "temp_previous_day1", "temp_previous_day2"])
            if days:
                h = json.loads(get(OM.format(s=days[0], e=days[-1])))["hourly"]
                w.writerows(zip(h["time"], h["temperature_2m_previous_day1"], h["temperature_2m_previous_day2"]))


if __name__ == "__main__":
    main()

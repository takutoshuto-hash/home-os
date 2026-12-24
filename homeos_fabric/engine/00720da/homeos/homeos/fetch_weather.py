"""実データの天気を取ってきて research/data/ に置く道具（1回だけ使う。エンジンや1年の比較は、置いた CSV だけを読む）。

  python -m homeos.fetch_weather obs --start 2024-01-01 --end 2026-12-14   # 気象庁「過去の気象データ」東京・1時間ごと（1日1ページ）
  python -m homeos.fetch_weather fc  --start 2024-01-01 --end 2026-12-15   # Open-Meteo Previous Runs API（前の日に出ていた予報）

- 取った日は CSV に残るので、2度取らない。気象庁は1ページごとに間をあける（既定 1.5秒）。
- 時刻はどちらも「前の1時間」の値（例: 6時 = 5〜6時の雨量・日射）。雲量だけはその時刻の値。
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import re
import time
import urllib.request
from pathlib import Path

DATA = Path(__file__).resolve().parents[2] / "research" / "data"
OBS = DATA / "weather_tokyo_hourly_obs.csv"
FC = DATA / "weather_tokyo_hourly_fc.csv"
JMA = "https://www.data.jma.go.jp/stats/etrn/view/hourly_s1.php?prec_no=44&block_no=47662&year={y}&month={m}&day={d}&view="
OM = ("https://previous-runs-api.open-meteo.com/v1/forecast?latitude=35.69&longitude=139.75&start_date={s}&end_date={e}"
      "&hourly={v}&models=jma_seamless&timezone=Asia%2FTokyo")
OM_VARS = [f"{k}_previous_day{n}" for n in (1, 2) for k in ("precipitation", "cloud_cover", "shortwave_radiation")]
OBS_COLS = ["date", "hour", "rain_mm", "sunshine_h", "solar_mj", "cloud10"]


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (personal study script)"})
    for k in range(4):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf-8")
        except Exception:
            if k == 3:
                raise
            time.sleep(10 * (k + 1))


def num(s):
    """気象庁の表の値。'--' は現象なし（0）、空・×・/// は欠け、')' や ']' は準正常・資料不足の印。"""
    s = s.replace(")", "").replace("]", "").replace("*", "").strip()
    if s == "--":
        return 0.0
    m = re.match(r"^(\d+(?:\.\d+)?)", s)
    return float(m.group(1)) if m else None


def parse_day(html, date):
    out = []
    for tr in re.findall(r'<tr class="mtx" style="text-align:right;">(.*?)</tr>', html, re.S):
        td = [re.sub(r"<[^>]+>", "", x) for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        if len(td) < 17:
            raise ValueError(f"{date}: 表の形が違う（{len(td)}列）")
        cl = td[15].strip()
        row = {"date": date.isoformat(), "hour": int(td[0]), "rain_mm": num(td[3]), "sunshine_h": num(td[10]),
               "solar_mj": num(td[11]), "cloud10": num(cl)}
        out.append({k: ("" if v is None else v) for k, v in row.items()})
    if len(out) != 24:
        raise ValueError(f"{date}: {len(out)}行")
    return out


def fetch_obs(start, end, wait):
    have = set()
    if OBS.exists():
        with open(OBS, encoding="utf-8-sig") as f:
            have = {r["date"] for r in csv.DictReader(f)}
    new = not OBS.exists()
    with open(OBS, "a", newline="", encoding="utf-8-sig" if new else "utf-8") as f:
        w = csv.DictWriter(f, fieldnames=OBS_COLS)
        if new:
            w.writeheader()
        d = start
        while d <= end:
            if d.isoformat() not in have:
                w.writerows(parse_day(get(JMA.format(y=d.year, m=d.month, d=d.day)), d))
                f.flush()
                if d.day == 1:
                    print(d, flush=True)
                time.sleep(wait)
            d += dt.timedelta(days=1)


def fetch_fc(start, end):
    rows = []
    if FC.exists():                                 # もうある分は取り直さず、続きだけ足す
        with open(FC, encoding="utf-8-sig") as f:
            rows = list(csv.reader(f))[1:]
        start = max(start, dt.date.fromisoformat(rows[-1][0][:10]) + dt.timedelta(days=1))
    s = start
    while s <= end:
        e = min(end, dt.date(s.year, 12, 31))
        h = json.loads(get(OM.format(s=s, e=e, v=",".join(OM_VARS))))["hourly"]
        for i, t in enumerate(h["time"]):
            rows.append([t] + ["" if h[v][i] is None else h[v][i] for v in OM_VARS])
        s = e + dt.timedelta(days=1)
        time.sleep(2)
    with open(FC, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["time"] + OM_VARS)
        w.writerows(rows)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["obs", "fc"])
    ap.add_argument("--start", type=dt.date.fromisoformat, required=True)
    ap.add_argument("--end", type=dt.date.fromisoformat, required=True)
    ap.add_argument("--wait", type=float, default=1.5)
    a = ap.parse_args()
    fetch_obs(a.start, a.end, a.wait) if a.what == "obs" else fetch_fc(a.start, a.end)

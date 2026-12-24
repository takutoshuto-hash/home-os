"""東京の「今の天気」と「最新の予報」を取る（標準の道具と requests だけ。Fabric のノートブックの中でも手元でも動く）。

  今: 気象庁アメダス 東京（44132）。10分ごとの観測。気温・1時間の雨量・日照
  予報: Open-Meteo。気象庁の数値予報モデル（jma_seamless）。1時間ごとの雨量・雲量・日射・気温
担当2の fetch_weather.py は過去の分（1日1回出る表）用で、「今」の値は取れない。予報のモデルは同じものにそろえた。
"""
import requests

UA = {"User-Agent": "Mozilla/5.0 (personal study script)"}
JMA = "https://www.jma.go.jp/bosai/amedas/data/"
OM = "https://api.open-meteo.com/v1/forecast"
VARS = "precipitation,cloud_cover,shortwave_radiation,temperature_2m"


def now_obs():
    t = requests.get(JMA + "latest_time.txt", headers=UA, timeout=20).text.strip()      # 2026-12-15T15:00:00+09:00
    r = requests.get(f"{JMA}point/44132/{t[:10].replace('-', '')}_{int(t[11:13]) // 3 * 3:02d}.json", headers=UA, timeout=20)
    r.raise_for_status()
    rows = r.json()
    k = max(rows)
    v = lambda n: (rows[k].get(n) or [None])[0]  # noqa: E731
    return {"observed_at": f"{k[:4]}-{k[4:6]}-{k[6:8]}T{k[8:10]}:{k[10:12]}:00+09:00", "temp": v("temp"), "humidity": v("humidity"),
            "rain_10m": v("precipitation10m"), "rain_1h": v("precipitation1h"), "sun_1h": v("sun1h"), "wind": v("wind")}


def forecast(days=3):
    r = requests.get(OM, params={"latitude": 35.69, "longitude": 139.75, "hourly": VARS, "models": "jma_seamless",
                                 "timezone": "Asia/Tokyo", "forecast_days": days}, headers=UA, timeout=20)
    r.raise_for_status()
    return r.json()["hourly"]

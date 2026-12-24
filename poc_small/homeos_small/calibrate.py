"""予報をどこまで信じてよいかを、過去の記録から学ぶ（効果測定 → 予測の改善の小さい版）。

過去の日（評価に使う日とは別の seed）について、Home OS が受け取ったイベントだけ
（forecast_issued と rain_observed）から、
「予報の雨の確率 × 何時間先か」ごとに、実際に雨が降った割合を数える。
本当の天気（sim.Day の中身）は使わない。
"""
from __future__ import annotations

import json
from pathlib import Path

from . import model as M
from .sim import Day, VirtualHome

P_BINS = [0.0, 0.1, 0.2, 0.3, 0.5, 0.7, 1.01]
LEAD_BINS = [0, 3, 6, 24]
TABLE_PATH = Path(__file__).with_name("calibration.json")


def _bin(x, edges):
    for i in range(len(edges) - 1):
        if edges[i] <= x < edges[i + 1]:
            return i
    return len(edges) - 2


def learn(seeds) -> dict:
    counts: dict = {}
    for seed in seeds:
        vh = VirtualHome(day=Day.generate(seed))
        vh.run_until(M.DAY_MIN)
        forecasts = [e for e in vh.events if e["event_type"] == "forecast_issued"]
        rain_by_hour = {}
        for e in vh.events:
            if e["event_type"] == "rain_observed":
                rain_by_hour[e["occurred_at"] // 60] = e["payload"]["raining"]
        # 時間ごとの雨（その時間の最後の観測で代表させる）
        last = False
        observed = []
        for h in range(24):
            last = rain_by_hour.get(h, last)
            observed.append(last)
        for f in forecasts:
            t = f["payload"]["issued_at"]
            for h in range(t // 60 + 1, 24):
                key = f"{_bin(f['payload']['rain_p'][h], P_BINS)}_{_bin(h - t / 60, LEAD_BINS)}"
                n, k = counts.get(key, (0, 0))
                counts[key] = (n + 1, k + int(observed[h]))
    # 少ない数のときは元の確率に寄せる（ベイズの考え方で、仮の10件を足す）
    table = {}
    for key, (n, k) in counts.items():
        pb = int(key.split("_")[0])
        prior = (P_BINS[pb] + min(P_BINS[pb + 1], 1.0)) / 2
        table[key] = round((k + 10 * prior) / (n + 10), 3)
    return {"p_bins": P_BINS, "lead_bins": LEAD_BINS, "table": table, "n_days": len(list(seeds))}


def load() -> dict | None:
    if TABLE_PATH.exists():
        return json.loads(TABLE_PATH.read_text(encoding="utf-8"))
    return None


def apply(cal: dict | None, p: float, lead_h: float) -> float:
    if not cal:
        return p
    key = f"{_bin(p, cal['p_bins'])}_{_bin(lead_h, cal['lead_bins'])}"
    return cal["table"].get(key, p)


if __name__ == "__main__":
    cal = learn(range(10_000, 10_365))     # 評価とは別の1年分
    TABLE_PATH.write_text(json.dumps(cal, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(cal["table"], ensure_ascii=False, indent=1))

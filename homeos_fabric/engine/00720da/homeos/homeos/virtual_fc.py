"""仮想の予報: 気象庁の観測に、公表されている予報の当たり具合に合わせた外れを足して作る（値は plan_1216.json の forecast）。

  fc = make_virtual(day, DAY_AHEAD, seed=1)      # world.make_forecast と同じ形 {issued_at, rain_p, cloud}。day は DayTruth
  python -m homeos.virtual_fc                    # 外れ方を公表値と比べる → out/virtual_fc.md

- 「降った」は、予報の期間の雨量が1mm以上（気象庁の検証と同じ数え方）。期間は、2日前17時の「明後日」と前日17時の「明日」＝0〜24時、当日5時の「今日」＝5〜24時。
- 見逃しと空振りを当てる確率は、月ごとに決めた値だけから出す。day.date の観測の雨量を読むので、day.date は観測の日付にしておく。
- 乱数は日付と seed だけで決まる。前日と当日は同じ引きを使う（5時に見逃す日は、ほぼ前日にも見逃している）。10時・13時は5時と同じ。
本当の天気を知っているのはこのファイルの中だけで、出てくる予報には外れが入っている。
"""
from __future__ import annotations

import functools
import json
import random
from pathlib import Path

from .world import DAY_AHEAD, TWO_AHEAD, clip

HERE = Path(__file__).resolve().parent


@functools.lru_cache(maxsize=1)
def spec():
    return json.loads((HERE / "plan_1216.json").read_text(encoding="utf-8"))["forecast"]


@functools.lru_cache(maxsize=None)
def rates(month: int, kind: str) -> dict:
    """その月の、見逃す確率（降る日のうち）・空振る確率（降らない日のうち）・雨と言って降る割合・言わずに降る割合。"""
    s = spec()
    bad = [100 - x for x in s["hit_pct_month"]]
    k = bad[month - 1] / (sum(bad) / 12)                       # その月の外れやすさ（1＝年の平均）
    miss, false = (s[kind][x] / 100 * k for x in ("miss", "false"))
    r = s["rain_day_month"][month - 1] / 30.4
    hit, dry = r - miss, 1 - r - false
    return {"miss": miss / r, "false": false / (1 - r), "p_yes": hit / (hit + false), "p_no": miss / (miss + dry)}


def make_virtual(day, issue: int, seed: int = 1) -> dict:
    from .real_weather import obs
    s = spec()
    kind, span, first = {DAY_AHEAD: ("day_ahead", "day_ahead", 0), TWO_AHEAD: ("two_ahead", "two_ahead", 0)}.get(issue, ("today_5", "today", 5))
    mm = obs()[day.date]["rain_mm"]
    if None in mm:
        raise LookupError(f"{day.date} の雨量に欠測がある（0mm とみなさない）")
    q = rates(day.date.month, kind)
    rng = random.Random(f"virtual/{day.date.isoformat()}/{seed}")      # どの発表でも同じ順に引く
    u, zs, zc, zt = rng.random(), rng.gauss(0, 1), rng.gauss(0, 1), rng.gauss(0, 1)
    f0, flen = rng.random(), rng.randint(*s["false_block_h"])
    zh = [rng.gauss(0, 1) for _ in range(24)]
    fell = sum(mm[first:]) >= s["rain_day_mm"]
    missed, false = fell and u < q["miss"], not fell and u < q["false"]
    wet = set()
    if fell and not missed:
        line = min(s["rain_hour_mm"], max(mm[first:]))
        hours = [h for h in range(first, 24) if mm[h] >= line]
        move = round(zs * s["shift_sd_h"][span])
        wet = {h + move for h in hours if first <= h + move < 24} or set(hours)      # 期間の外まで動いたら、ずらさない
    elif false:
        st = first + int(f0 * (24 - first))
        wet = set(range(st, min(24, st + flen)))
    rain_p, cloud = [], []
    for h in range(24):
        near = h - 1 in wet or h + 1 in wet
        rain_p.append(round(q["p_yes"] if h in wet else max(q["p_no"], q["p_yes"] / 2) if near else q["p_no"], 3))
        c = day.cloud[h] + zc * s["cloud_sd_day"][span] + zh[h] * s["cloud_sd_hour"]
        if h in wet:
            c = max(c, 0.9)
        elif day.rain[h]:
            c = min(c, 0.6)                                    # 言っていない雨の時間は、雲も少なめに言っている
        cloud.append(round(clip(c), 3))
    out = {"issued_at": issue, "rain_p": rain_p, "cloud": cloud, "virtual": True}
    if day.temp:
        off = zt * s["temp_max_rmse"][span]
        out["temp"] = [round(x + off, 2) for x in day.temp]
    return out


# ---------------------------------------------------------------- 公表値と比べる
def _said(fc, first=0, last=24):
    return max(fc["rain_p"][first:last]) >= 0.5


def check() -> dict:
    """観測と仮想の予報だけで数える（家は動かさない）。→ 発表ごとの、年・月・昼の外れ方。"""
    from .real_weather import PERIODS, RAIN_MM, load_real, obs, real_world
    s, out = spec(), {}
    worlds = [(p, real_world(load_real("family"), p, seed)) for p in PERIODS for seed in range(1, s["check_seeds"] + 1)]
    for kind, issue, first in (("two_ahead", TWO_AHEAD, 0), ("day_ahead", DAY_AHEAD, 0), ("today_5", 300, 5)):
        days = [(p, d, sum(obs()[d.date]["rain_mm"][first:]) >= s["rain_day_mm"], _said(d.fc[issue], first)) for p, w in worlds for d in w.days[:365]]

        def rate(rows):
            n = len(rows)
            m, f = sum(a and not b for *_, a, b in rows) / n * 100, sum(b and not a for *_, a, b in rows) / n * 100
            return {"hit": 100 - m - f, "miss": m, "false": f, "rain": sum(a for *_, a, _ in rows) / n * 100}
        noon = [(any(x >= RAIN_MM for x in obs()[d.date]["rain_mm"][8:18]), _said(d.fc[issue], 8, 18)) for _, d, _, _ in days]
        out[kind] = {"all": rate(days), **{p: rate([x for x in days if x[0] == p]) for p in PERIODS},
                     "month": [rate([x for x in days if x[1].month == m]) for m in range(1, 13)],
                     "noon": {"hit": sum(a and b for a, b in noon), "miss": sum(a and not b for a, b in noon), "false": sum(b and not a for a, b in noon),
                              "dry": sum(not a and not b for a, b in noon), "n": len(worlds)}}
    surprise = [sum(1 for d in w.days[:365] if d.surprise and 8 <= d.surprise[0] < 18) for _, w in worlds]
    out["sensor_days"] = {"mean": sum(surprise) / len(surprise), "min": min(surprise), "max": max(surprise)}
    return out


def main():
    s, c = spec(), check()
    ja = {"two_ahead": "2日前17時の「明後日」", "day_ahead": "前日17時の「明日」", "today_5": "当日5時の「今日」"}
    L = ["# 仮想の予報の外れ方を、公表値と比べる", "",
         "気象庁の観測（東京）と、公表されている予報の当たり具合から作った仮想の予報。実際に発表された予報ではない。", "",
         f"種{s['check_seeds']}通り × 2つの暦（2025年、2025/12/11〜2026/12/10）の全部の日で数えた。「降った」は期間の雨量が1mm以上。家は動かしていない。", "",
         "| 発表 | | 適中率 | 見逃し率 | 空振り率 | 降った日 |", "|---|---|--:|--:|--:|--:|"]
    ok = True
    for k, name in ja.items():
        m, f = s[k]["miss"], s[k]["false"]
        L.append(f"| {name} | 公表値（東京地方、2020〜2025年の平均） | {100 - m - f:.1f}% | {m}% | {f}% | |")
        for p, t in (("all", "**仮想の予報**"), ("2025", "　2025の暦"), ("2026", "　2026の暦")):
            r = c[k][p]
            L.append(f"| | {t} | {r['hit']:.1f}% | {r['miss']:.1f}% | {r['false']:.1f}% | {r['rain']:.0f}% |")
        a = c[k]["all"]
        ok &= max(abs(a["hit"] - 100 + m + f), abs(a["miss"] - m), abs(a["false"] - f)) <= s["check_within_pt"]
    L += ["", f"決めておいた線（3つとも公表値から±{s['check_within_pt']:.0f}ポイント以内）: **{'合格' if ok else '不合格'}**", "",
          "## 月ごとの適中率（前日17時の「明日」）", "", "公表値は関東甲信の2016〜2025年の平均、仮想は東京の2年分。", "",
          "| 月 | " + " | ".join(map(str, range(1, 13))) + " |", "|---|" + "--:|" * 12,
          "| 公表値 | " + " | ".join(f"{x}%" for x in s["hit_pct_month"]) + " |",
          "| 仮想 | " + " | ".join(f"{r['hit']:.0f}%" for r in c["day_ahead"]["month"]) + " |",
          "", "## 昼（8〜18時。洗濯物が外にある時間）の当たり方（1年あたりの日数）", "",
          "雨は1時間0.5mm以上、予報は50%以上。この数え方の公表値は無い。", "", "| 発表 | 当たり | 見逃し | 空振り | 雨なし |", "|---|--:|--:|--:|--:|"]
    for k, name in ja.items():
        n = c[k]["noon"]
        L.append(f"| {name} | " + " | ".join(f"{n[x] / n['n']:.0f}" for x in ("hit", "miss", "false", "dry")) + " |")
    d = c["sensor_days"]
    L += ["", f"朝の予報になかった雨を、昼に家のセンサーで知る日: 1年に平均{d['mean']:.0f}日（種と暦で{d['min']}〜{d['max']}日）。", ""]
    (HERE.parent / "out" / "virtual_fc.md").write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    main()

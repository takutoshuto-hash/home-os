"""勧めが外れた日を探す（答え合わせ）。

Home OS が「このまま」以外を勧めた場面ごとに、その時点の家を写し、**本当の世界**（World）で
「このまま」と「勧めた行動」を同じ先の日数だけ走らせ、本当の結果で比べる。
このままのほうが結果的に良かったら「外れ」。

  python -m homeos.misses --seeds 1 2 3
  → examples/misses_all.csv と examples/misses_top.json（外れた日.md は、これを読んで人が書く）
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .config import load
from .engine import render_md
from .house import score_of
from .world import World, hm, solar_kw
from .year import run, write_csv

KEYS = ("elec_yen", "food_yen", "chore_min", "shopping_min", "loss_g", "pref_yen", "score", "today_wet", "today_quick",
        "buy_evening_kwh")


def hindsight(h, sc, rec):
    """期間の合計は、どの日も1回だけ数える（12/15 に直した。house.period_total）。"""
    cfg = h.cfg
    H = rec["horizon_days"]
    end = (min(h.d + round(H + h.m / 1440), len(h.world.days) - 1), 0)   # 暦の終わりで止める
    out = {}
    for a in sc.actions:
        if a.key not in ("keep", rec["chosen"]):
            continue
        h2 = h.clone(h.world, dt=5, noise=False)      # 本当の世界。食材の本当の日持ちもそのまま
        a.apply(h2)
        h2._presence()
        h2.run_until(*end)
        t = h2.period_total()
        t["loss_g"] = t["loss_direct_g"] + t["loss_leftover_g"]
        t["score"] = score_of(cfg, t)
        first = h2.day_rows[0] if h2.day_rows else h2.met
        t["today_wet"] = first["wet"]
        t["today_quick"] = 1 if first["dinner"] == "quick" else 0
        out[a.key] = {k: round(t[k], 2) for k in KEYS}
    return out


def facts(world, cfg, d):
    """答え合わせのための本当のこと（その日と次の日）。"""
    t = world.day(d).truth_row()
    nd = world.day(d + 1)
    t["tomorrow_solar_kwh"] = round(sum(solar_kw(cfg, nd.month, m + 2.5, nd.cloud[m // 60]) * 5 / 60
                                        for m in range(0, 1440, 5)), 1)
    t["tomorrow_rain_hours"] = sum(nd.rain)
    return t


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    a = ap.parse_args(argv)
    cfg = load()
    rows, keep = [], []
    for seed in a.seeds:
        world = World.generate(cfg, seed=seed)

        def on_rec(h, sc, rec, seed=seed, world=world):
            if not rec or not rec["changed"]:
                return
            hs = hindsight(h, sc, rec)
            k, c = hs["keep"], hs[rec["chosen"]]
            regret = c["score"] - k["score"]           # ＋なら「このまま」のほうが良かった
            row = {"seed": seed, "day": sc.day, "date": h.wd.date.isoformat(), "time": hm(sc.minute), "scene": sc.kind,
                   "no": sc.no, "chosen": rec["chosen"], "expected_gain": rec["gain_yen"], "win_rate": rec["win_rate"],
                   "actual_gain": round(-regret), "miss": regret > 0}
            rows.append(row)
            if regret > 0:
                keep.append((regret, row, rec, hs, facts(world, cfg, sc.day)))
        run(cfg, world, "homeos", 365, on_rec=on_rec)
    out = Path(__file__).resolve().parents[1] / "examples"
    write_csv(out / "misses_all.csv", rows)
    # 場面ごとの外れの割合
    stat = {}
    for r in rows:
        s = stat.setdefault(r["scene"], [0, 0, 0, 0])
        s[0] += 1
        s[1] += r["miss"]
        s[2] += r["expected_gain"]
        s[3] += r["actual_gain"]
    summary = {k: {"changed": v[0], "missed": v[1], "miss_rate": round(v[1] / v[0], 2),
                   "expected_gain_sum": v[2], "actual_gain_sum": v[3]} for k, v in stat.items()}
    keep.sort(key=lambda x: -x[0])
    (out / "misses_top.json").write_text(json.dumps(
        {"summary": summary, "top": [{"regret": round(r), "row": row, "rec": rec, "hindsight": hs, "truth": f}
                                     for r, row, rec, hs, f in keep[:15]]},
        ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    for r, row, rec, hs, f in keep[:15]:
        print(round(r), row["seed"], row["date"], row["time"], row["scene"], row["chosen"], "expected", rec["gain_yen"],
              "win", rec["win_rate"])


if __name__ == "__main__":
    main()

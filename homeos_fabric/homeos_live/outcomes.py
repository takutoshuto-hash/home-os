"""作りものの天気のライブの、見込みと結果を表 ledger_live に残す（本物の時計の家は、家のノートブックが自分で書く）。

  python -m homeos_live.outcomes home-s1-d247-now1          # 実行の名前から家族・暦・日が決まる

Fabric に残っている勧めを読み、同じ家をもう一度同じ日まで暮らさせて、勧めを担当2の台帳（homeos.ledger.Ledger）に載せる。
ライブのあとの日は、同じエンジンの勧めで暮らしを続ける（比べる日数が過ぎるまで）。書くのは Fabric の勧めの分だけ。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import homeos_live  # noqa: E402,F401  （homeos の場所を通す）
from homeos.config import load_household  # noqa: E402
from homeos.engine import recommend  # noqa: E402
from homeos.ledger import Ledger  # noqa: E402
from homeos.world import World  # noqa: E402
from homeos_live.home import LiveHome  # noqa: E402


def ledger_rows(run_id: str, recs: dict, after_days: int = 7) -> list[dict]:
    """recs: {(scene, day, minute): 勧めの行}。"""
    m = re.match(r"home-(single-|elderly-|family-)?s(\d+)-d(\d+)-", run_id)
    household, seed, day = (m[1] or "family-")[:-1], int(m[2]), int(m[3])
    cfg = load_household(household)
    home = LiveHome(cfg, World.generate(cfg, seed=seed, ndays=365), seed, day, 1 + after_days, run_id)
    home.warm_up()
    led, rows, n = Ledger(run_id, household), [], 0
    while not home.finished:
        home.step()
        for key in list(home.pending):
            sc = home.menus[key]
            rec = recs[key] if home.h.d == day or key in recs else recommend(home.h, sc, seed=0)
            n += key in recs
            led.open(home.h, sc, rec)
            home.apply({"scene": sc.kind, "day": sc.day, "minute": sc.minute, "chosen": rec["chosen"]})
        rows += led.due(home.h)
    return [r for r in rows if r["seq"] < n]


def main(run_id):
    import fabric_items as fi
    cols, rows = fi.ft.kql(f"recommendations_live | where run_id == '{run_id}' | order by seq asc"
                           " | project seq, scene, day, minute, chosen, changed, win_rate, horizon_days, options")
    recs = {}
    for r in (dict(zip(cols, x)) for x in rows):
        r["options"] = json.loads(r["options"]) if isinstance(r["options"], str) else r["options"]
        if "period" not in r["options"][0]:
            sys.exit("この実行は 12/15 より前の司令塔の記録で、期間の見込み（period）がない。新しい司令塔で流した実行だけ確かめられる")
        recs[(r["scene"], int(r["day"]), int(r["minute"]))] = r
    for r in ledger_rows(run_id, recs):
        j = json.dumps(r, ensure_ascii=False, default=str).replace("'", "''")
        fi.ft.kql(f".set-or-append ledger_live <| print run_id = '{run_id}', seq = tolong({r['seq']}), row = parse_json(@'{j}'), written_utc = now()")
        print(r["scene"], r["chosen"], "見込みの得", r["expected_gain"], "実際の得", r["sim_gain"], "当たり" if r["sim_hit"] else "外れ" if r["changed"] else "", flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main(sys.argv[1])

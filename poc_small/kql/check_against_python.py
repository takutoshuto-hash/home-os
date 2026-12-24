"""KQL の ObservedState / DetectorTriggers が、Python の小さい版と同じ答えを出すか確かめる。

  python kql/check_against_python.py --run test-s29 --seed 29
同じ seed のイベントを手元で作り直し（event_id も同じになる）、Python の ObservedState で
同じ規則を計算して、Fabric の KQL の結果と比べる。
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.stdout.reconfigure(encoding="utf-8")
from fabric_tools import kql  # noqa: E402
from homeos_small import model as M  # noqa: E402
from homeos_small.engine import ObservedState  # noqa: E402


def local_events(seed):
    out = subprocess.run([sys.executable, str(HERE / "emit.py"), "--seed", str(seed)],
                         capture_output=True, text=True, encoding="utf-8", check=True).stdout
    return [json.loads(l) for l in out.splitlines() if l.strip()]


def python_triggers(evs):
    """司令塔が手元で使うのと同じ規則（controller.local_candidates）。"""
    from homeos_small.controller import local_candidates
    ids = local_candidates(evs)
    kinds = {"rain_observed": "rain_started", "schedule_updated": "schedule_changed",
             "forecast_issued": "forecast_issued", "meter_observed": "solar_off"}
    return [(e["occurred_at"], e["event_id"], kinds[e["event_type"]]) for e in evs if e["event_id"] in ids], None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--seed", type=int, required=True)
    a = ap.parse_args()
    evs = local_events(a.seed)
    py, _ = python_triggers(evs)
    cols, rows = kql(f"DetectorTriggers('{a.run}') | project m, event_id, trigger, detail")
    kq = [(int(r[0]), r[1], r[2]) for r in rows]
    print(f"合図の候補: Python {len(py)} 件 / KQL {len(kq)} 件 → {'一致' if sorted(py) == sorted(kq) else '不一致'}")
    for r in rows:
        print("  ", r)
    for x in sorted(set(py) ^ set(kq)):
        print("   差:", x, "Python にだけある" if x in py else "KQL にだけある")
    bad = 0
    for at in (60, 480, 720, 900, 1435):
        st = ObservedState()
        for ev in evs:
            if ev["occurred_at"] <= at:
                st.ingest(ev)
        _, r = kql(f"ObservedState('{a.run}', {at}) | project minute, laundry, raining, solar_ratio")
        k = r[0]
        ok = (k[0] == st.minute and k[1] == st.laundry and bool(k[2]) == st.raining
              and abs(float(k[3]) - st.solar_ratio()) < 1e-6)
        bad += not ok
        print(f"状態 {at:4d}分: KQL {k}  Python {[st.minute, st.laundry, st.raining, round(st.solar_ratio(), 4)]}  {'一致' if ok else '不一致'}")
    sys.exit(1 if bad or sorted(py) != sorted(kq) else 0)


if __name__ == "__main__":
    main()

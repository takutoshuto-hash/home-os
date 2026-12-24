"""仮想の家（いくつでも同時に）を動かし、Home OS の推奨を受けて行動する。

  python fabric_home.py --seeds 149,25,130,62 --local
      司令塔（homeos_small/controller.py）を手元で遅れゼロで動かす。loop.run_day(…, "D") と同じ結果になるはず。
  python fabric_home.py --seeds 149,25,130,62 --fabric
      イベントは Eventstream へ送り、推奨は Eventhouse の表 recommendations から読む。
      司令塔は Fabric のノートブック（notebook/）で動いている前提。

時間の流れ（--fabric のとき）: 仮想の 0:00〜6:30 と 17:00 以降は早送り（--fast 倍）、
6:30〜17:00 は決めごとどおり「仮想の1日＝本当の1時間」（24倍）。F2 を動かす時間を短くするため。
推奨は「家族が承認した」とみなしてすぐ家に反映する（暮らし方 D と同じ）。
"""
import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
from homeos_small import model as M  # noqa: E402
from homeos_small.controller import LocalStore, RunController, plan_from  # noqa: E402
from homeos_small.loop import run_day  # noqa: E402
from homeos_small.sim import Day, VirtualHome  # noqa: E402

HERE = Path(__file__).parent


def now():
    return datetime.now(timezone.utc).isoformat()


def hm(m):
    return f"{m // 60:02d}:{m % 60:02d}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", default="149,25,130,62")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--local", action="store_true")
    g.add_argument("--fabric", action="store_true")
    ap.add_argument("--speed", type=float, default=24.0)
    ap.add_argument("--fast", type=float, default=600.0)
    ap.add_argument("--live-from", type=int, default=6 * 60 + 30)
    ap.add_argument("--live-to", type=int, default=17 * 60)
    ap.add_argument("--tag", default=datetime.now().strftime("%m%d%H%M"))
    ap.add_argument("--out", default=str(HERE / "results"))
    a = ap.parse_args()
    seeds = [int(s) for s in a.seeds.split(",")]
    runs = {f"live-s{s}-{a.tag}": VirtualHome(day=Day.generate(s), alert=True) for s in seeds}
    cursors = {r: 0 for r in runs}
    applied = {r: [] for r in runs}      # (推奨の分, 家に反映した分, 文)

    if a.local:
        store = LocalStore()
        ctrls = {r: RunController(r) for r in runs}
        for r, vh in runs.items():
            while vh.minute < M.DAY_MIN:
                vh.step()
                new = [dict(e, run_id=r, ingested_at=now()) for e in vh.events[cursors[r]:]]
                cursors[r] = len(vh.events)
                store.add(r, new)
                for row in ctrls[r].poll(store):
                    if row["apply"]:
                        vh.apply(plan_from(row))
                        applied[r].append((row["minute"], vh.minute, row["text"]))
        report(runs, applied, None, a)
        return

    # ---- Fabric ----
    from emit import FabricOut
    from fabric_tools import kql
    out = FabricOut(HERE / "fabric_local.json")
    seen = {r: 0 for r in runs}
    recs_all = []
    vmin = 0
    t_next = time.monotonic()
    names = ",".join(f"'{r}'" for r in runs)
    print(f"開始 {now()}  run: {list(runs)}", flush=True)
    try:
        while vmin < M.DAY_MIN:
            for r, vh in runs.items():
                vh.step()
                for e in vh.events[cursors[r]:]:
                    out.write(json.dumps(dict(e, run_id=r, ingested_at=now()), ensure_ascii=False))
                cursors[r] = len(vh.events)
            out.flush()
            vmin += M.STEP_MIN
            live = a.live_from <= vmin < a.live_to
            t_next += M.STEP_MIN * 60 / (a.speed if live else a.fast)
            # 次のステップまでの間、推奨を見に行く（早送り中も最低1回）
            while True:
                _, rows = kql(f"recommendations | where run_id in ({names}) | order by run_id asc, seq asc "
                              f"| project run_id, seq, minute, apply, plan, text, reason, decided_utc, trigger_sent_utc, compute_ms")
                for row in rows:
                    r, seq = row[0], row[1]
                    if seq < seen[r]:
                        continue
                    seen[r] = seq + 1
                    d = dict(zip(["run_id", "seq", "minute", "apply", "plan", "text", "reason",
                                  "decided_utc", "trigger_sent_utc", "compute_ms"], row))
                    d["seen_at_min"] = runs[r].minute
                    d["seen_utc"] = now()
                    recs_all.append(d)
                    if d["apply"]:
                        runs[r].apply(plan_from(d))
                        applied[r].append((d["minute"], runs[r].minute, d["text"]))
                    print(f"  {r} {hm(d['minute'])} {d['reason']} → {d['text']}  家に反映 {hm(runs[r].minute)}", flush=True)
                if time.monotonic() >= t_next - 0.5:
                    break
                time.sleep(min(2.0, max(0.0, t_next - time.monotonic() - 0.5)))
            time.sleep(max(0.0, t_next - time.monotonic()))
            if vmin % 60 == 0:
                print(f"仮想 {hm(vmin)}  {now()}", flush=True)
    finally:
        out.close()
    report(runs, applied, recs_all, a)


def report(runs, applied, recs, a):
    res = []
    for r, vh in runs.items():
        seed = int(r.split("-")[1][1:])
        py = run_day(seed, "D", verbose=True)
        mine = round(vh.score(), 1)
        res.append({"run_id": r, "seed": seed, "day_type": vh.day.day_type, "score": mine,
                    "python_D": round(py["score"], 1), **vh.measured(),
                    "applied": applied[r], "python_trace": [(m, w, t) for m, w, t, *_ in py["trace"]]})
        print(f"== {r} ({vh.day.day_type}) 点数 {mine}  手元の D {py['score']:.1f}  "
              f"{'一致' if abs(mine - py['score']) < 0.05 else '差あり'}")
        for m, at, text in applied[r]:
            print(f"   推奨 {hm(m)} → 家に反映 {hm(at)}: {text}")
    if recs:
        lat = []
        for d in recs:
            if d.get("trigger_sent_utc") and d.get("decided_utc"):
                t0 = datetime.fromisoformat(str(d["trigger_sent_utc"]).replace("Z", "+00:00"))
                t1 = datetime.fromisoformat(str(d["decided_utc"]).replace("Z", "+00:00"))
                t2 = datetime.fromisoformat(d["seen_utc"])
                d["sec_to_decide"] = round((t1 - t0).total_seconds(), 1)
                d["sec_to_home"] = round((t2 - t0).total_seconds(), 1)
                lat.append(d["sec_to_home"])
        if lat:
            print(f"変化（イベント送信）→ 家が推奨を受け取るまで: 最短 {min(lat)} 秒・最長 {max(lat)} 秒（合格は60秒以内）")
    Path(a.out).mkdir(exist_ok=True)
    p = Path(a.out) / f"{'local' if a.local else 'fabric'}_{a.tag}.json"
    p.write_text(json.dumps({"runs": res, "recs": recs}, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print("結果:", p)


if __name__ == "__main__":
    main()

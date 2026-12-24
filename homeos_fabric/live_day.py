"""ライブの1日: 仮想の家を動かし、Home OS の勧めを受けて行動する（本番版。小さい版の fabric_home.py にあたる）。

  python live_day.py --seed 1 --day 247 --local
      Fabric なし。司令塔（homeos_live/controller.py）を手元で遅れゼロで動かす。
      year.run（1年を回す道具）の同じ日と、点数・選んだ行動が一致するかを確かめる。
  python live_day.py --seed 1 --day 247 --fabric
      イベントは Eventstream へ送り、勧めは Eventhouse の表 recommendations_live から読む。
      司令塔は Fabric のノートブック nb_homeos_live で動いている前提（RUN.md）。

時間の流れ（--fabric のとき）:
  --pace wait（既定）: 早送り（5分＝0.5秒）。場面が出た5分だけ、勧めが届くまで時計を止めて待つ（最長 --wait 秒）。
                       F2 を動かす時間が一番短い。勧めが届くまでの秒数は本物。
  --pace live       : --live-from〜--live-to は「仮想の1日＝本当の1時間」（5分＝12.5秒）。ほかは早送り。
                       場面が出た5分は、勧めが届くまで待つ（最長 --wait 秒）のは同じ。
時計を止めるかどうかを決めるのに、家の側の「操作の一覧」（場面が出たか）を使う。判断には使わない。

  python live_day.py --plan 筋書き.json --local|--fabric
      筋書き（種・始める日・日数・家族会議・ボタン）どおりに、1週間などを通す（homeos_live/week_home.py）。
      会議の方針とボタンは、本物の時計の家と同じ受け方。year.run との突き合わせはしない（方針とボタンで、暮らしが変わるため）。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.stdout.reconfigure(encoding="utf-8")

import homeos_live  # noqa: E402,F401  （../homeos を import できるようにする）
from homeos.config import load_household  # noqa: E402
from homeos.house import score_of  # noqa: E402
from homeos.world import World, hm  # noqa: E402
from homeos.year import run as year_run  # noqa: E402

from homeos_live.controller import LiveController, LocalStore  # noqa: E402
from homeos_live.home import LiveHome, now_utc  # noqa: E402
from homeos_live.week_home import WeekHome  # noqa: E402

POC = HERE.parent / "poc_small"          # Fabric への接続（fabric_local.json・サインイン）は小さい版のものを使う
STEP_FAST = 0.5


# ライブにする日の既定（seed 1。場面が3つ以上ある日）。ほかの日は --day で
DEFAULT_DAY = {"family": 247, "single": 293, "elderly": 215}
HH_SHORT = {"family": "", "single": "single-", "elderly": "elderly-"}


def make_run_id(household, seed, day, tag):
    """home-s1-d247-… ／ home-single-s1-d…-… ／ home-elderly-s1-d…-…（ノートブックは home- で始まる実行を拾う）。"""
    return f"home-{HH_SHORT[household]}s{seed}-d{day}-{tag}"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--household", choices=["family", "single", "elderly"], default="family",
                    help="family（共働き＋子2人・主役）／single（独身）／elderly（老夫婦）")
    ap.add_argument("--seed", type=int, default=1, help="暦の種（homeos/out/seed<N> と同じ）")
    ap.add_argument("--day", type=int, default=None,
                    help="ライブにする日（0 始まり）。既定は seed 1 の family 247（9/5 特売・雨・段取り）・single 293（傷み・飲み会）・elderly 215（来客・雨）")
    ap.add_argument("--days", type=int, default=1, help="ライブにする日数")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--local", action="store_true")
    g.add_argument("--fabric", action="store_true")
    ap.add_argument("--pace", choices=["wait", "live"], default="wait")
    ap.add_argument("--speed", type=float, default=24.0, help="--pace live のときの速さ（24 = 仮想の1日が1時間）")
    ap.add_argument("--live-from", type=int, default=5 * 60)
    ap.add_argument("--live-to", type=int, default=22 * 60)
    ap.add_argument("--wait", type=float, default=60.0, help="勧めを待つ最長の秒数（合格は60秒以内）")
    ap.add_argument("--tag", default=datetime.now().strftime("%m%d%H%M"))
    ap.add_argument("--out", default=str(HERE / "results"))
    ap.add_argument("--plan", default=None, help="筋書きの JSON（種・日・日数・家族会議・ボタン）。指定すると --seed・--day・--days より優先")
    ap.add_argument("--no-check", action="store_true", help="year.run との突き合わせをしない")
    ap.add_argument("--d", default=None, help="D（家全体＋選び直す）の家。「暦,種,1時間の円」例 2025,21,1000。HOMEOS_ENGINE=d で動かす。6つの家の本番の同じ日と比べる")
    a = ap.parse_args(argv)

    plan = None
    if a.plan:
        plan = json.loads(Path(a.plan).read_text(encoding="utf-8"))
        a.household, a.seed, a.day, a.days = plan.get("household", "family"), plan["seed"], plan["day"], plan["days"]
        a.no_check = True
    if a.day is None:
        a.day = DEFAULT_DAY[a.household]
    if a.d:
        import homeos_live
        assert homeos_live.D, "D の家は HOMEOS_ENGINE=d で（エンジン 00720da と six_homes）"
        from homeos_live.d_home import DHome
        cal, a.seed, price = a.d.split(",")
        a.seed, a.household, a.no_check = int(a.seed), "family", True
        home = DHome(cal, a.seed, int(price), a.day, a.days, make_run_id("family", a.seed, a.day, a.tag))
        cfg, world = home.cfg, home.world
    else:
        cfg = load_household(a.household)
        world = World.generate(cfg, seed=a.seed, ndays=365)
        home = (WeekHome if plan else LiveHome)(cfg, world, a.seed, a.day, a.days, make_run_id(a.household, a.seed, a.day, a.tag))
    run_id = home.run_id
    home.plan = plan
    t0 = time.perf_counter()
    first = home.warm_up()
    print(f"{run_id}: {a.day} 日目（{world.day(a.day).date}）まで手元で早送り {time.perf_counter() - t0:.1f}秒", flush=True)
    if a.local:
        res = run_local(home, first)
    else:
        res = run_fabric(home, first, a)
    report(home, world, res, a)


# ---------------------------------------------------------------- 筋書き（会議とボタン）
def plan_due(home) -> list[dict]:
    """今の5分の区切りに、筋書きの会議・ボタンがあれば入れる。→ 送るイベント。"""
    plan = getattr(home, "plan", None)
    if not plan:
        return []
    h, out = home.h, []
    now = (h.d - home.day0, h.m)
    hmm = lambda s: int(s[:2]) * 60 + int(s[3:5])            # noqa: E731
    for i, x in enumerate(plan.get("meetings", [])):
        if (x["day"], hmm(x["time"])) == now:
            sys.path.insert(0, str(HERE / "live_clock"))
            import meeting                                      # 会議の画面と同じ形の方針を作る
            today = h.world.day(h.d).date
            form = {**x["form"], "from_date": str(today + __import__("datetime").timedelta(days=x.get("from_in_days", 1)))}
            p, why = meeting.policy(form, today)
            if why:
                raise ValueError(f"会議の方針が通らない: {why}")
            out += home.meeting(p, f"policy-{home.run_id}-{i}")
            print(f"  会議 {h.d}日目 {hm(h.m)}: {form['priority']} 増えてよいお金 {form['extra']}円/週 から {form['from_date']}", flush=True)
    for i, x in enumerate(plan.get("press", [])):
        if (x["day"], hmm(x["time"])) == now:
            evs = home.press(x["button"], f"press-{home.run_id}-{i}")
            print(f"  ボタン {h.d}日目 {hm(h.m)}: {x['button']} → {home.notes[-1]}", flush=True)
            out += evs
    return out


# ---------------------------------------------------------------- 手元（遅れゼロ）
def run_local(home: LiveHome, first: dict) -> dict:
    store = LocalStore()
    ctrl = LiveController(home.run_id)
    store.add(home.run_id, [first])
    n_ev = 1
    while not home.finished:
        evs = home.step()
        evs += plan_due(home)
        n_ev += len(evs)
        store.add(home.run_id, evs)
        for row in ctrl.poll(store):
            home.apply(row)
            print_rec(row, home)
        if home.pending:
            raise RuntimeError(f"司令塔が場面を出さなかった: {home.pending}")
    store.add(home.run_id, [home.event("run_end", {}, home.t_of(home.h.d, 0))])
    ctrl.poll(store)
    return {"events": n_ev, "recs": store.recs, "late": []}


# ---------------------------------------------------------------- Fabric
def run_fabric(home: LiveHome, first: dict, a) -> dict:
    sys.path.insert(0, str(POC))
    from emit import FabricOut            # 小さい版の送り口（Eventstream のカスタムエンドポイント）
    from fabric_tools import kql           # 小さい版の KQL の道具（サインインは同じ）
    from fabric_auth import CONF_PATH     # 既定は poc_small/fabric_local.json。作り直したワークスペースは HOMEOS_FABRIC_CONF で
    out = FabricOut(CONF_PATH)
    seen = 0
    recs, late = [], []
    n_ev = 0

    def send(evs):
        nonlocal n_ev
        for e in evs:
            e["ingested_at"] = now_utc()     # 送った時刻（変化 → 家に届くまでの秒数の起点）
            out.write(json.dumps(e, ensure_ascii=False))
        out.flush()
        n_ev += len(evs)

    def fetch():
        nonlocal seen
        cols, rows = kql(f"recommendations_live | where run_id == '{home.run_id}' and seq >= {seen} | order by seq asc "
                         "| project run_id, seq, t, day, minute, scene, chosen, chosen_label, changed, win_rate, horizon_days, options, message, gain_yen, "
                         "trigger_sent_utc, decided_utc, compute_ms, context")       # 答え合わせ（week_home）は clock_home.read_recs と同じ列を使う
        got = []
        for r in rows:
            d = dict(zip(cols, r))
            for k in ("options", "context"):
                if isinstance(d.get(k), str):
                    d[k] = json.loads(d[k])
            d["seen_utc"] = now_utc()
            seen = max(seen, int(d["seq"]) + 1)
            got.append(d)
        return got

    print(f"開始 {now_utc()}", flush=True)
    send([first])
    t_next = time.monotonic()
    try:
        while not home.finished:
            evs = home.step()
            evs += plan_due(home)
            send(evs)
            write_ledger(home, kql)
            m = home.h.m
            live = a.pace == "live" and a.live_from <= m < a.live_to
            t_next += 5 * 60 / a.speed if live else STEP_FAST
            deadline = time.monotonic() + a.wait if home.pending else None
            while True:
                for d in fetch():
                    home.apply(d, d["seen_utc"])
                    recs.append(d)
                    print_rec(d, home)
                if deadline and home.pending and time.monotonic() < deadline:
                    time.sleep(1.0)
                    continue
                if home.pending:
                    late.extend(home.pending)
                    print(f"  ！{a.wait:.0f}秒以内に勧めが届かなかった: {home.pending}（このままで進める）", flush=True)
                    home.pending.clear()
                if time.monotonic() >= t_next - 0.3:
                    break
                time.sleep(min(2.0, max(0.0, t_next - time.monotonic() - 0.3)))
            time.sleep(max(0.0, t_next - time.monotonic()))
            t_next = max(t_next, time.monotonic())
            if home.h.m % 180 == 0:
                print(f"仮想 {home.h.d}日目 {hm(home.h.m)}  {now_utc()}", flush=True)
        send([home.event("run_end", {}, home.t_of(home.h.d, 0))])
        # 遅れて届いた分（家には反映しないが記録する）
        time.sleep(5)
        recs.extend(fetch())
    finally:
        out.close()
    return {"events": n_ev, "recs": recs, "late": late}


def write_ledger(home, kql):
    """答え合わせの行（筋書きの家だけ）を ledger_live に書く（clock_home.Runner.commit と同じ形）。"""
    from homeos_live.fabric_loop import _lit
    for r in getattr(home, "rows_out", []):
        j = json.dumps(r, ensure_ascii=False, default=str).replace("'", "''")
        kql(f".set-or-append ledger_live <| print run_id = {_lit(r['run_id'])}, seq = tolong({r['seq']}), row = parse_json(@'{j}'), written_utc = now()")
        home.ledger_written = getattr(home, "ledger_written", []) + [r]
    if hasattr(home, "rows_out"):
        home.rows_out = []


def print_rec(row, home):
    print(f"  {row['day']}日目 {hm(row['minute'])} {row['scene']} → {row['chosen']}  {row.get('message', '')[:60]}", flush=True)


# ---------------------------------------------------------------- 結果
def report(home: LiveHome, world, res: dict, a):
    cfg = home.cfg
    out = {"run_id": home.run_id, "household": a.household, "seed": a.seed, "day0": a.day, "days": a.days,
           "mode": "local" if a.local else f"fabric-{a.pace}", "events": res["events"], "late": res["late"], "days_rows": []}
    ref = None
    if not a.no_check:
        hr, log = year_run(cfg, world, "homeos", a.day + a.days)
        ref = {"rows": hr.day_rows, "log": [e for e in log if e["day"] >= a.day]}
    for d in range(a.day, a.day + a.days):
        row = home.h.day_rows[d]
        sc = round(score_of(cfg, row))
        line = {"day": d, "date": row["date"], "score": sc}
        if ref:
            rs = round(score_of(cfg, ref["rows"][d]))
            line.update(year_run_score=rs, match=abs(sc - rs) < 1)
        out["days_rows"].append(line)
        print(f"== {d}日目 {row['date']} 点数 {sc}" + (f"  year.run {line['year_run_score']} {'一致' if line['match'] else '差あり'}" if ref else ""))
    mine = [(r["day"], r["minute"], r["scene"], r["chosen"]) for r in home.applied]
    out["applied"] = home.applied
    if ref:
        theirs = [(e["day"], int(e["time"][:2]) * 60 + int(e["time"][3:]), e["scene"], e["action"]) for e in ref["log"]]
        out["actions_match"] = mine == theirs
        print("選んだ行動:", "year.run と一致" if mine == theirs else f"差あり\n  live: {mine}\n  year: {theirs}")
    lat = []
    for d in res["recs"]:
        if d.get("trigger_sent_utc") and d.get("decided_utc") and d.get("seen_utc"):
            f = lambda s: datetime.fromisoformat(str(s).replace("Z", "+00:00"))  # noqa: E731
            d["sec_to_decide"] = round((f(d["decided_utc"]) - f(d["trigger_sent_utc"])).total_seconds(), 1)
            d["sec_to_home"] = round((f(d["seen_utc"]) - f(d["trigger_sent_utc"])).total_seconds(), 1)
            lat.append(d["sec_to_home"])
    if lat and not a.local:
        print(f"変化（イベント送信）→ 家が勧めを受け取るまで: 最短 {min(lat)} 秒・最長 {max(lat)} 秒（合格は60秒以内）")
    out["recs"] = res["recs"]
    if getattr(home, "plan", None):
        out["plan"] = home.plan
        out["notes"] = home.notes
        out["ledger"] = getattr(home, "ledger_written", []) + getattr(home, "rows_out", [])
        out["week"] = [{**{k: r.get(k) for k in ("day", "date", "chore_min", "shopping_min", "food_yen", "elec_yen", "out_yen", "quick_yen", "extra_yen")},
                        "loss_g": sum(r.get(k) or 0 for k in ("loss_direct_g", "loss_leftover_g", "loss_plate_g"))} for r in home.h.day_rows[home.day0:home.day0 + home.ndays]]
    if a.d:
        from homeos_live.d_home import check_six
        c = check_six(home)
        out["six"] = {k: v for k, v in c.items() if k != "days_diff"} | {"days_diff": {str(k): v for k, v in c["days_diff"].items()}}
        out["week"] = [{**{k: r.get(k) for k in ("day", "date", "chore_min", "shopping_min", "food_yen", "elec_yen", "out_yen", "quick_yen", "extra_yen")},
                        "loss_g": (r.get("loss_direct_g") or 0) + (r.get("loss_leftover_g") or 0)} for r in home.h.day_rows[home.day0:home.day0 + home.ndays]]
        print("6つの家の D と比べて: 選んだ行動", "一致" if c["actions_match"] else f"差あり\n  live: {c['actions_live']}\n  six:  {c['actions_six']}",
              "／毎日の記録", "一致" if c["days_match"] else f"差あり {c['days_diff']}")
    Path(a.out).mkdir(exist_ok=True)
    p = Path(a.out) / f"{out['mode']}_{a.household}_s{a.seed}_d{a.day}_{a.tag}.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print("結果:", p)
    return out


if __name__ == "__main__":
    main()

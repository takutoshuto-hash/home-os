"""Fabric 側の司令塔（ノートブックで動く部分）。

イベントの置き場（store）から1つの実行（run）のイベントと「合図の候補」を読み、
見張り役の残りの判定（計画・冷却30分・同じ変化は1回）をして、エンジンで推奨を作る。

  store.events(run, after) -> その実行の、分 after より後のイベント（順不同でよい）
  store.candidates(run)  -> 合図の候補の event_id の集まり（Fabric では KQL の DetectorTriggers）
  store.write(rec)       -> 推奨を1件書く（Fabric では Eventhouse の表 recommendations）

1分ぶんのイベントがそろってから（その分の電力メーターが届いてから）その分を処理するので、
届く順番がばらばらでも、手元の loop.run_day(…, "D") と同じ判断になる。
"""
from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime, timezone

from .engine import Detector, ObservedState, recommend
from .sim import Plan

# 1ステップの中でイベントが出る順（sim.VirtualHome.apply → step の順）
ORDER = {"laundry_taken_in": 0, "forecast_issued": 1, "schedule_updated": 2, "rain_observed": 3,
         "laundry_started": 4, "laundry_hung_out": 5, "dryer_started": 6, "laundry_done": 7,
         "meter_observed": 9}
MORNING = 7 * 60


def seed_of(run_id: str) -> int:
    """run_id は live-s<seed>-<時刻>。エンジンの乱数の種に使う。"""
    return int(run_id.split("-")[1][1:])


class RunController:
    def __init__(self, run_id: str):
        self.run_id = run_id
        self.seed = seed_of(run_id)
        self.state = ObservedState()
        self.det = Detector()
        self.plan: Plan | None = None
        self.done_until = -1          # ここまでの分は処理済み
        self.n_written = 0
        self.finished = False

    def poll(self, store) -> list[dict]:
        evs = store.events(self.run_id, self.done_until)
        by_min: dict[int, list] = {}
        for ev in evs:
            by_min.setdefault(int(ev["occurred_at"]), []).append(ev)
        cand = None
        out = []
        m = self.done_until + 5 if self.done_until >= 0 else 0
        while m in by_min and any(e["event_type"] == "meter_observed" for e in by_min[m]):
            group = sorted(by_min[m], key=lambda e: ORDER.get(e["event_type"], 8))
            for ev in group:
                self.state.ingest(ev)
            if self.plan is None and m >= MORNING and self.state.forecast:
                trig = next(e for e in group if e["event_type"] == "meter_observed")
                out.append(self._decide("朝の計画", trig, store))
            elif self.plan is not None:
                if cand is None:
                    cand = store.candidates(self.run_id)
                for ev in group:
                    if ev["event_id"] not in cand:
                        continue
                    reason = self.det.check(ev, self.state, self.plan)
                    if reason:
                        out.append(self._decide(reason, ev, store))
                        break
            self.done_until = m
            m += 5
        if self.done_until >= 1435:
            self.finished = True
        return out

    def _decide(self, reason: str, trig: dict, store) -> dict:
        rec = recommend(self.state, self.plan, seed=self.seed * 13 + self.state.minute, alert=True)
        apply = rec["plan"] is not None and (self.plan is None or rec["changed"])
        if apply:
            self.plan = rec["plan"]
        self.det.mark_run(self.state, self.plan)
        row = {
            "run_id": self.run_id,
            "seq": self.n_written,
            "minute": self.state.minute,
            "reason": reason,
            "trigger_event_id": trig["event_id"],
            "trigger_sent_utc": trig.get("ingested_at"),
            "apply": apply,
            "plan": asdict(rec["plan"]) if rec["plan"] else None,
            "text": rec["text"],
            "changed": rec["changed"],
            "compute_ms": rec["compute_ms"],
            "top3": rec["top3"],
            "decided_utc": datetime.now(timezone.utc).isoformat(),
        }
        self.n_written += 1
        store.write(row)
        return row


def plan_from(row: dict) -> Plan:
    p = row["plan"]
    if isinstance(p, str):
        p = json.loads(p)
    return Plan(**p)


# ---------------------------------------------------------------- 手元で確かめる用
def local_candidates(evs: list[dict]) -> set:
    """KQL の DetectorTriggers と同じ規則（計画を見ない部分）を Python で。"""
    by_min: dict[int, list] = {}
    for ev in evs:
        by_min.setdefault(int(ev["occurred_at"]), []).append(ev)
    st, out = ObservedState(), set()
    for m in sorted(by_min):
        group = sorted(by_min[m], key=lambda e: ORDER.get(e["event_type"], 8))
        for ev in group:
            st.ingest(ev)
        for ev in group:
            t = ev["event_type"]
            if t == "rain_observed" and ev["payload"]["raining"] and st.laundry == "drying_out":
                out.add(ev["event_id"])
            elif t == "schedule_updated" and st.laundry not in ("done", "drying_dryer"):
                out.add(ev["event_id"])
            elif t == "forecast_issued":
                out.add(ev["event_id"])
            elif (t == "meter_observed" and st.laundry in ("waiting", "waiting_dryer")
                  and len(st.solar_obs) >= 12 and m % 60 == 0):
                r = st.solar_ratio()
                if r < 0.6 or r > 1.5:
                    out.add(ev["event_id"])
    return out


class LocalStore:
    """遅れゼロの置き場。ノートブックと同じ司令塔を、手元の1つのプロセスで動かす。"""

    def __init__(self):
        self.ev: dict[str, list] = {}
        self.recs: list[dict] = []

    def add(self, run_id, evs):
        self.ev.setdefault(run_id, []).extend(evs)

    def events(self, run_id, after=-1):
        return [e for e in self.ev.get(run_id, []) if e["occurred_at"] > after]

    def candidates(self, run_id):
        return local_candidates(self.ev.get(run_id, []))

    def write(self, row):
        self.recs.append(row)

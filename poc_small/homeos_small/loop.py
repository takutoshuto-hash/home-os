"""手元で一周させる：仮想の家 → イベント → 見張り役 → エンジン → 承認 → 仮想の家に反映 → 効果測定。

Fabric では、イベントは Eventstream、状態は Eventhouse、見張り役は KQL/Activator、
エンジンはノートブックに置き換える。ここでは同じ流れを1つのプロセスの中で回す。

比べる暮らし方（同じ seed なら天気・予報・予定は同じ）：
  A  今までどおり   : 毎日10時に洗濯して外干し（雨が降れば取り込む）
  B  決まりごと     : 朝の予報で雨の確率が30%未満なら外干し、ほかは乾燥機。発電が多い10時半に開始
  C  1日1回計算     : 7時にエンジンで計画を作り、そのあとは計算し直さない
  N  1日1回＋通知   : C と同じだが、雨が降り出したら通知だけする（計算し直しの価値を通知と切り分けるため）
  D  Home OS        : 7時に計画し、見張り役が合図を出すたびに計算し直す（雨の通知もする）
  O  神さま（上限） : 本当の天気を知っている場合。現実には無理だが「どこまで良くできるか」の目安
"""
from __future__ import annotations

from . import model as M
from .engine import Detector, ObservedState, recommend
from .sim import Day, Plan, VirtualHome


def _truth_forecast(day: Day) -> dict:
    return {"issued_at": 0, "cloud": list(day.cloud), "rain_p": [1.0 if r else 0.0 for r in day.rain]}


def run_day(seed: int, policy: str, verbose: bool = False) -> dict:
    day = Day.generate(seed)
    vh = VirtualHome(day=day, alert=(policy in ("D", "N", "O")))
    state = ObservedState()
    det = Detector()
    plan: Plan | None = None
    runs, changes, compute_ms, trace = 0, 0, [], []
    cursor = 0

    def decide(reason: str):
        nonlocal plan, runs, changes
        rec = recommend(state, plan, seed=seed * 13 + state.minute, alert=vh.alert)
        runs += 1
        compute_ms.append(rec["compute_ms"])
        if rec["plan"] is not None and (plan is None or rec["changed"]):
            if plan is not None:
                changes += 1
            plan = rec["plan"]
            vh.apply(plan)
        det.mark_run(state, plan)
        trace.append((state.minute, reason, rec["text"], rec["changed"], rec["top3"]))

    while vh.minute < M.DAY_MIN:
        vh.step()
        new = vh.events[cursor:]
        cursor = len(vh.events)
        for ev in new:
            state.ingest(ev)
        m = state.minute
        if policy == "A" and plan is None and m >= 7 * 60:
            plan = Plan(10 * 60, "outdoor")
            vh.apply(plan)
        elif policy == "B" and plan is None and m >= 7 * 60 and state.forecast:
            risk = max(state.forecast["rain_p"][10:17])
            plan = Plan(10 * 60 + 30, "outdoor" if risk < 0.3 else "dryer")
            vh.apply(plan)
        elif policy in ("C", "N", "D", "O") and plan is None and m >= 7 * 60 and state.forecast:
            if policy == "O":
                state.forecast = _truth_forecast(day)
                state.away = list(day.away)
            decide("朝の計画")
        elif policy == "D" and plan is not None:
            for ev in new:
                reason = det.check(ev, state, plan)
                if reason:
                    decide(reason)
                    break
        # 雨が降り出したら、どの暮らし方でも家にいる人は取り込む（sim の中で処理済み）

    res = vh.measured()
    res.update({
        "seed": seed, "policy": policy, "day_type": day.day_type,
        "runs": runs, "changes": changes,
        "max_compute_ms": max(compute_ms) if compute_ms else 0,
        "score": vh.score(),
    })
    if verbose:
        res["trace"] = trace
        res["skips"] = det.log
    return res

"""Parallel Home Engine（小さい版）と、計算し直しの合図を出す見張り役。

- エンジンが使ってよいのは「観測できる情報」だけ（イベントから組み立てた ObservedState）。
  本当の天気（sim.Day の中身）は見ない。
- 未来の比べ方：予報の誤差を入れた「ありえる天気」を何通りも作り、
  候補の行動ごとに仮想の家を走らせて、費用と手間の平均と幅を出す。
"""
from __future__ import annotations

import copy
import random
import time
from dataclasses import dataclass, field

from . import calibrate
from . import model as M
from .sim import Day, Plan, VirtualHome

N_SAMPLES = 24
USE_CALIBRATION = True       # 過去の記録から学んだ「予報の当たり具合」を使う
_CAL = calibrate.load()
MIN_GAIN_YEN = 20.0          # これより得が小さいなら、今の計画を変えない
UNFINISHED_PENALTY = 500.0   # 今日中に乾かない場合の罰（円換算）


@dataclass
class ObservedState:
    """イベントから分かる今の家の状態（Eventhouse に当たる部分）。"""
    minute: int = 0
    forecast: dict | None = None
    away: list = field(default_factory=list)
    laundry: str = "waiting"
    hung_out_at: int | None = None
    solar_obs: list = field(default_factory=list)   # [(分, kW)]
    raining: bool = False

    def ingest(self, ev: dict):
        t, p = ev["event_type"], ev["payload"]
        self.minute = max(self.minute, ev["occurred_at"])
        if t == "forecast_issued":
            self.forecast = p
        elif t == "schedule_updated":
            self.away = [tuple(x) for x in p["away"]]
        elif t == "rain_observed":
            self.raining = p["raining"]
        elif t == "laundry_hung_out":
            self.hung_out_at = ev["occurred_at"]
        elif t == "meter_observed":
            self.laundry = p["laundry"]
            self.solar_obs.append((ev["occurred_at"], p["solar_kw"]))
            self.solar_obs = self.solar_obs[-12:]

    def is_home(self, minute: int) -> bool:
        if minute < 7 * 60 or minute >= 22 * 60:
            return True
        return not any(s <= minute < e for s, e in self.away)

    def solar_ratio(self) -> float:
        """直近1時間の「実際の発電 ÷ 予報から見込んだ発電」。予報のずれを補正する。"""
        if not self.forecast:
            return 1.0
        exp = sum(M.solar_kw(m, self.forecast["cloud"][m // 60]) for m, _ in self.solar_obs)
        got = sum(kw for _, kw in self.solar_obs)
        if exp < 0.5:
            return 1.0
        return max(0.4, min(1.6, got / exp))


def _sample_days(state: ObservedState, n: int, seed: int) -> list[Day]:
    """予報から「ありえる天気」を n 通り作る。雨は時間の間でつながりを持たせる。"""
    fc = state.forecast
    rng = random.Random(seed)
    cal = _CAL if USE_CALIBRATION else None
    issued_h = fc.get("issued_at", 0) / 60
    rain_p = [calibrate.apply(cal, fc["rain_p"][h], h - issued_h) for h in range(24)]
    ratio = state.solar_ratio()
    days = []
    for i in range(n):
        u = (i + rng.random()) / n          # 雨の出やすさ（層別にして偏りを減らす）
        shift = rng.gauss(0, 0.12)
        cloud, rain = [], []
        for h in range(24):
            c = fc["cloud"][h] + shift
            if h <= state.minute // 60 + 1 and ratio != 1.0:
                # 直近は実際の発電に合わせて雲の量を補正
                c = 1 - (1 - c) * ratio
            rain_h = u > 1 - rain_p[h]
            if h == state.minute // 60:
                rain_h = state.raining
            if rain_h:
                c = max(c, 0.85)
            cloud.append(min(1.0, max(0.0, c)))
            rain.append(rain_h)
        days.append(Day(seed=seed * 1000 + i, day_type="sample", cloud=cloud, rain=rain,
                        rain_seen_from=0, away=list(state.away), away_known_at=-1))
    return days


def _start_home(state: ObservedState, day: Day, plan: Plan, alert: bool = False) -> VirtualHome:
    vh = VirtualHome(day=day, household_id="parallel", noise_seed=0, quiet=True, alert=alert)
    vh.minute = state.minute
    vh.plan = copy.copy(plan)
    vh.laundry = state.laundry
    if state.laundry == "drying_out" and state.hung_out_at is not None:
        # 外干しの進みは、干した時刻からの経過で見積もる
        vh.dry_progress = (state.minute - state.hung_out_at) * 0.85
    if state.laundry == "washing":
        vh.phase_end = state.minute + M.WASH_MIN // 2
    if state.laundry == "drying_dryer":
        vh.phase_end = state.minute + M.DRYER_MIN // 2
    return vh


def candidates(state: ObservedState) -> list[Plan]:
    """今の状態から実行できる行動の候補を作る（あらかじめ決めた3案ではない）。"""
    now = -(-state.minute // 15) * 15
    out: list[Plan] = []
    if state.laundry == "waiting":
        now30 = -(-state.minute // 30) * 30
        for s in range(max(now30, 7 * 60), 15 * 60 + 1, 30):
            if not state.is_home(s):
                continue
            end = s + M.WASH_MIN
            if end + 60 <= M.OUTDOOR_END and state.is_home(end):
                out.append(Plan(s, "outdoor"))
                # 雨の前に取り込む計画（取り込む時刻を決めておく）
                for ti in range(max(end + 60, 11 * 60), M.OUTDOOR_END, 60):
                    if state.is_home(ti):
                        out.append(Plan(s, "outdoor", take_in_at=ti))
            # 乾燥機は「洗濯のあとすぐ」か「発電の多い昼（11〜14時）」から選ぶ
            for ds in [None] + [x for x in (11 * 60, 12 * 60, 13 * 60, 14 * 60) if x > end]:
                if ds is None or state.is_home(ds):
                    out.append(Plan(s, "dryer", ds))
    elif state.laundry == "washing":
        out.append(Plan(0, "outdoor"))
        for ti in range(max(now + 60, 11 * 60), M.OUTDOOR_END, 60):
            if state.is_home(ti):
                out.append(Plan(0, "outdoor", take_in_at=ti))
        for ds in [None] + [x for x in (11 * 60, 12 * 60, 13 * 60, 14 * 60) if x > now]:
            if ds is None or state.is_home(ds):
                out.append(Plan(0, "dryer", ds))
    elif state.laundry == "drying_out":
        out.append(Plan(0, "outdoor"))                         # このまま干す
        if state.is_home(state.minute):
            out.append(Plan(0, "dryer", state.minute, take_in_now=True))
        for ti in range(now + 30, M.OUTDOOR_END, 30):          # ○時に取り込む
            if state.is_home(ti):
                out.append(Plan(0, "outdoor", take_in_at=ti))
    elif state.laundry == "waiting_dryer":
        for ds in range(now, 18 * 60 + 1, 30):
            if state.is_home(ds):
                out.append(Plan(0, "dryer", ds))
    return out


def baselines(state: ObservedState, days: list[Day]) -> list[float]:
    """洗濯をしない場合の電気代（比べる基準）。天気ごとに1回だけ計算する。"""
    out = []
    for day in days:
        base = _start_home(state, day, Plan())
        base.laundry = "done"
        base.run_until(M.DAY_MIN)
        out.append(base.cost_yen)
    return out


def evaluate(state: ObservedState, plan: Plan, days: list[Day], base_costs: list[float],
             alert: bool = False) -> dict:
    """1つの候補について、ありえる天気ごとに仮想の家を最後まで走らせる。"""
    scores, yen, mins, wet = [], [], [], 0
    for day, base_cost in zip(days, base_costs):
        vh = _start_home(state, day, plan, alert)
        if plan.take_in_now:
            vh.apply(plan)
        vh.run_until(M.DAY_MIN)
        r = vh.measured()
        extra_yen = r["cost_yen"] - base_cost
        score = vh.score(base_cost)
        scores.append(score)
        yen.append(extra_yen)
        mins.append(r["chore_min"])
        wet += r["got_wet"]
    scores.sort()
    n = len(scores)
    return {
        "score": sum(scores) / n,
        "p10": scores[int(n * 0.1)],
        "p90": scores[min(n - 1, int(n * 0.9))],
        "yen": sum(yen) / n,
        "chore_min": sum(mins) / n,
        "wet_risk": wet / n,
    }


def describe(plan: Plan) -> str:
    def hm(m):
        return f"{m // 60:02d}:{m % 60:02d}"
    if plan.take_in_now:
        return "今すぐ取り込んで乾燥機"
    if plan.take_in_at:
        s0 = f"{hm(plan.wash_start)} に洗濯、" if plan.wash_start else ""
        return s0 + f"外干しして {hm(plan.take_in_at)} に取り込む"
    s = f"{hm(plan.wash_start)} に洗濯、" if plan.wash_start else ""
    if plan.method == "outdoor":
        return s + "外干し"
    return s + "乾燥機" + (f"（{hm(plan.dryer_start)} から）" if plan.dryer_start else "")


def recommend(state: ObservedState, current: Plan | None, seed: int = 0, alert: bool = False) -> dict:
    """候補を比べて、勧める行動を返す。得が小さければ今の計画のままにする。"""
    t0 = time.perf_counter()
    days = _sample_days(state, N_SAMPLES, seed)
    cands = candidates(state)
    base_costs = baselines(state, days)
    results = [(p, evaluate(state, p, days, base_costs, alert)) for p in cands]
    results.sort(key=lambda x: x[1]["score"])
    best_plan, best = results[0] if results else (current, None)
    cur_eval = None
    if current is not None:
        cur_match = [r for p, r in results if _same(p, current, state)]
        cur_eval = cur_match[0] if cur_match else None
    keep = (cur_eval is not None and best is not None
            and cur_eval["score"] - best["score"] < MIN_GAIN_YEN)
    chosen, chosen_eval = (current, cur_eval) if keep else (best_plan, best)
    return {
        "minute": state.minute,
        "plan": chosen,
        "text": describe(chosen) if chosen else "（候補なし）",
        "eval": chosen_eval,
        "current_eval": cur_eval,
        "changed": not keep,
        "n_candidates": len(cands),
        "compute_ms": round((time.perf_counter() - t0) * 1000),
        "top3": [(describe(p), round(r["score"])) for p, r in results[:3]],
    }


def _same(a: Plan, b: Plan, state: ObservedState) -> bool:
    if state.laundry == "waiting":
        return ((a.wash_start, a.method, a.dryer_start, a.take_in_at)
                == (b.wash_start, b.method, b.dryer_start, b.take_in_at))
    if state.laundry == "drying_out":
        return (a.take_in_now == b.take_in_now and a.method == b.method
                and a.take_in_at == b.take_in_at)
    return a.method == b.method and (a.method == "outdoor" or a.dryer_start == b.dryer_start)


# ---------------------------------------------------------------- 見張り役
@dataclass
class Detector:
    """「今の変化で、未来の最適な行動が変わりそうか」を見て、計算し直しの合図を出す。

    ループを防ぐ3点：①入力は観測イベントだけ（エンジンの出力＝未来の表は見ない）
    ②1つの変化に1つの ID、同じ ID では1回だけ ③計算のあと仮想30分は待つ（急ぎの変化は除く）
    """
    cooldown_min: int = 30
    last_run: int = -10_000
    basis_risk: float | None = None
    seen: set = field(default_factory=set)
    log: list = field(default_factory=list)

    def window_risk(self, state: ObservedState, plan: Plan | None) -> float:
        if not state.forecast or plan is None:
            return 0.0
        start = max(state.minute, plan.wash_start or state.minute)
        hours = range(start // 60, M.OUTDOOR_END // 60 + 1)
        return max((state.forecast["rain_p"][h] for h in hours), default=0.0)

    def check(self, ev: dict, state: ObservedState, plan: Plan | None) -> str | None:
        change_id = ev["event_id"]
        if change_id in self.seen:
            return None
        reason, urgent = None, False
        t = ev["event_type"]
        outdoor_open = plan is not None and plan.method == "outdoor" and state.laundry in (
            "waiting", "washing", "drying_out")
        if t == "forecast_issued" and outdoor_open:
            risk = self.window_risk(state, plan)
            if self.basis_risk is None or abs(risk - self.basis_risk) >= 0.15:
                reason = f"予報が変わった（雨の確率 {self.basis_risk} → {risk:.2f}）"
        elif t == "rain_observed" and ev["payload"]["raining"] and state.laundry == "drying_out":
            reason, urgent = "雨が降り出した", True
        elif t == "schedule_updated" and state.laundry not in ("done", "drying_dryer"):
            reason = "家族の予定が変わった"
        elif t == "meter_observed" and state.laundry in ("waiting", "waiting_dryer") and len(state.solar_obs) >= 12:
            r = state.solar_ratio()
            if (r < 0.6 or r > 1.5) and state.minute % 60 == 0:
                reason = f"発電が予報とずれている（{r:.2f} 倍）"
        if reason is None:
            return None
        if not urgent and state.minute - self.last_run < self.cooldown_min:
            self.log.append((state.minute, "skip_cooldown", reason))
            return None
        self.seen.add(change_id)
        return reason

    def mark_run(self, state: ObservedState, plan: Plan | None):
        self.last_run = state.minute
        self.basis_risk = round(self.window_risk(state, plan), 2)

"""Virtual Home（仮想の家）の小さい版：天気・太陽光・家の電気・洗濯だけ。

- 本当の天気（内部の状態）は Home OS からは見えない。Home OS が受け取るのは
  観測（発電量・電力量・雨センサー）と、誤差のある天気予報と、家族の予定だけ。
- 同じ seed なら、天気・予報・予定は毎回同じになる（暮らし方を変えて公平に比べるため）。
"""
from __future__ import annotations

import random
import uuid
from dataclasses import dataclass, field

from . import model as M

SCHEMA_VERSION = 1
DAY_TYPES = [  # (名前, 確率)
    ("sunny", 0.40),
    ("cloudy", 0.25),
    ("afternoon_rain", 0.17),
    ("morning_rain", 0.10),
    ("rainy", 0.08),
]
FORECAST_TIMES = [5 * 60, 9 * 60 + 30, 12 * 60]   # 予報が出る時刻


def _clip(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


@dataclass
class Day:
    """1日分の「本当の世界」（Home OS からは見えない）。"""
    seed: int
    day_type: str
    cloud: list          # 時間ごとの雲の量 0〜1（24個）
    rain: list           # 時間ごとの雨 True/False（24個）
    rain_seen_from: int  # この時刻より前に出た予報は、午後の雨を見落とす
    away: list           # 家に誰もいない時間帯 [(開始分, 終了分)]
    away_known_at: int   # 外出の予定が Home OS に伝わる時刻（急な予定）

    @staticmethod
    def generate(seed: int) -> "Day":
        rng = random.Random(seed * 7919 + 1)
        r, acc = rng.random(), 0.0
        day_type = DAY_TYPES[-1][0]
        for name, p in DAY_TYPES:
            acc += p
            if r < acc:
                day_type = name
                break
        cloud, rain = [], []
        rain_start = rng.randint(12, 15)          # 午後の雨の始まり
        rain_end = rng.randint(9, 11)             # 朝の雨の終わり
        for h in range(24):
            if day_type == "sunny":
                c, w = rng.uniform(0.0, 0.25), False
            elif day_type == "cloudy":
                c, w = rng.uniform(0.45, 0.8), rng.random() < 0.04
            elif day_type == "afternoon_rain":
                w = h >= rain_start
                c = rng.uniform(0.85, 1.0) if w else rng.uniform(0.05, 0.4)
            elif day_type == "morning_rain":
                w = h < rain_end
                c = rng.uniform(0.85, 1.0) if w else rng.uniform(0.15, 0.5)
            else:
                c, w = rng.uniform(0.85, 1.0), rng.random() < 0.8
            cloud.append(round(c, 3))
            rain.append(w)
        # 午後の雨は、朝の予報では見落とされることがある
        rain_seen_from = 0
        if day_type == "afternoon_rain" and rng.random() < 0.6:
            rain_seen_from = rng.choice([9 * 60 + 30, 12 * 60])
        # 外出：たまに急な外出（昼）が入る
        away, away_known_at = [], 0
        if rng.random() < 0.25:
            s = rng.choice([11, 12, 13]) * 60
            away = [(s, s + rng.choice([120, 180]))]
            away_known_at = rng.choice([0, 9 * 60 + 30])
        return Day(seed, day_type, cloud, rain, rain_seen_from, away, away_known_at)

    def is_home(self, minute: int) -> bool:
        if minute < 7 * 60 or minute >= 22 * 60:
            return True   # 夜は家にいる（寝ているので洗濯の作業はしない）
        return not any(s <= minute < e for s, e in self.away)

    def forecast(self, issued_at: int) -> dict:
        """issued_at に出る予報。時間ごとの雲の量と雨の確率（誤差あり）。"""
        rng = random.Random(self.seed * 104729 + issued_at)
        cloud_fc, rain_p = [], []
        for h in range(24):
            lead = max(0.0, h - issued_at / 60)
            noise = 0.08 + 0.02 * lead
            cloud_fc.append(round(_clip(self.cloud[h] + rng.gauss(0, noise)), 3))
            if self.rain[h]:
                missed = (self.day_type == "afternoon_rain"
                          and issued_at < self.rain_seen_from)
                p = rng.uniform(0.05, 0.2) if missed else _clip(0.85 - 0.03 * lead + rng.gauss(0, 0.05))
            else:
                p = _clip(0.05 + abs(rng.gauss(0, 0.05)) + (0.15 if self.cloud[h] > 0.6 else 0))
            rain_p.append(round(p, 3))
        # 見落としている予報では、雲も晴れ寄りにずれる
        if self.day_type == "afternoon_rain" and issued_at < self.rain_seen_from:
            cloud_fc = [round(min(c, 0.35), 3) if self.rain[h] else c
                        for h, c in enumerate(cloud_fc)]
        return {"issued_at": issued_at, "cloud": cloud_fc, "rain_p": rain_p}


@dataclass
class Plan:
    """承認された洗濯の計画。"""
    wash_start: int | None = None      # 洗濯を始める時刻
    method: str = "outdoor"            # outdoor（外干し）/ dryer（乾燥機）
    dryer_start: int | None = None     # 乾燥機を回す時刻（None なら洗濯が終わったらすぐ）
    take_in_now: bool = False          # 外干しを今すぐ取り込んで乾燥機に切り替える
    take_in_at: int | None = None      # 外干しをこの時刻に取り込む（雨の前に取り込む計画）


@dataclass
class VirtualHome:
    day: Day
    household_id: str = "vh-001"
    noise_seed: int = 0
    minute: int = 0
    plan: Plan = field(default_factory=Plan)
    laundry: str = "waiting"   # waiting/washing/drying_out/waiting_dryer/drying_dryer/done
    dry_progress: float = 0.0  # 外干しの進み（分）
    phase_end: int = 0
    got_wet: bool = False
    dryer_used: bool = False
    alert: bool = False        # Home OS が雨の降り出しを通知する（D だけ）
    rain_exposed: int = 0      # 外干し中に雨に当たっている時間（分）
    # 測定（効果測定用。メーターと家事の記録から分かる値）
    cost_yen: float = 0.0
    chore_min: float = 0.0
    laundry_kwh: float = 0.0
    events: list = field(default_factory=list)
    quiet: bool = False        # True のときはイベントを作らない（エンジンの中の試し走り用）

    def __post_init__(self):
        self.rng = random.Random(self.day.seed * 31 + self.noise_seed)

    # ---- イベント ----
    def _emit(self, event_type: str, payload: dict):
        if self.quiet:
            return
        self.events.append({
            "event_id": str(uuid.UUID(int=self.rng.getrandbits(128))),
            "household_id": self.household_id,
            "event_type": event_type,
            "occurred_at": self.minute,          # 仮想の時刻（その日の0時からの分）
            "source": "virtual_home",
            "payload": payload,
            "schema_version": SCHEMA_VERSION,
        })

    def apply(self, plan: Plan):
        """Home OS で承認された行動を反映する。"""
        if plan.take_in_now and self.laundry == "drying_out" and self.day.is_home(self.minute):
            self._take_in("alert")
            return
        if self.laundry == "waiting":
            self.plan = Plan(plan.wash_start, plan.method, plan.dryer_start, take_in_at=plan.take_in_at)
        elif self.laundry == "drying_out":
            self.plan.take_in_at = plan.take_in_at
        elif self.laundry in ("washing", "waiting_dryer") and plan.method == "dryer":
            self.plan.method = "dryer"
            self.plan.dryer_start = plan.dryer_start

    def _take_in(self, reason: str):
        """外干しを取り込む。濡れていれば乾燥機で最初から。乾いていれば完了。"""
        self.chore_min += M.HANG_MIN
        if self.rain_exposed > 10:
            self.got_wet = True
            self.dry_progress = 0.0
            self.chore_min += M.REDRY_EXTRA_MIN
        self.laundry = "done" if self.dry_progress >= M.OUTDOOR_DRY_MIN else "waiting_dryer"
        self.plan.dryer_start = None
        self._emit("laundry_taken_in", {"reason": reason, "wet": self.got_wet,
                                        "dry_progress": round(self.dry_progress)})

    # ---- 1ステップ（仮想の5分）進める ----
    def step(self):
        m, h = self.minute, self.minute // 60
        d = self.day
        if m in FORECAST_TIMES and not self.quiet:
            self._emit("forecast_issued", d.forecast(m))
        if m == d.away_known_at or (m == 0 and d.away_known_at == 0):
            self._emit("schedule_updated", {"away": d.away})
        raining = d.rain[h]
        if m % 60 == 0 or (m > 0 and raining != d.rain[(m - M.STEP_MIN) // 60]):
            self._emit("rain_observed", {"raining": raining})

        appliance_kw = self._laundry_step(m, raining)
        gen = M.solar_kw(m, d.cloud[h])
        load = M.base_load_kw(m) * self.rng.uniform(0.85, 1.15) + appliance_kw
        self.cost_yen += M.energy_cost_yen(load, gen, M.STEP_MIN)
        self.laundry_kwh += appliance_kw * M.STEP_MIN / 60
        self._emit("meter_observed", {
            "solar_kw": round(gen * self.rng.uniform(0.95, 1.05), 3),
            "load_kw": round(load, 3),
            "laundry": self.laundry,
        })
        self.minute += M.STEP_MIN

    def _laundry_step(self, m: int, raining: bool) -> float:
        p, home = self.plan, self.day.is_home(m)
        if self.laundry == "waiting":
            if p.wash_start is not None and m >= p.wash_start and home and 7 * 60 <= m < 21 * 60:
                self.laundry, self.phase_end = "washing", m + M.WASH_MIN
                self._emit("laundry_started", {"method": p.method})
        if self.laundry == "washing":
            if m >= self.phase_end:
                if p.method == "outdoor" and home and not raining and m < M.OUTDOOR_END:
                    self.laundry = "drying_out"
                    self.chore_min += M.HANG_MIN
                    self._emit("laundry_hung_out", {})
                else:
                    self.laundry = "waiting_dryer"
            else:
                return M.WASH_KW
        if self.laundry == "drying_out":
            if raining:
                # 雨。家にいても、すぐ気づくとは限らない（通知があれば気づける）。
                # 10分を超えて雨に当たると濡れて、乾燥機で最初からやり直し。
                self.rain_exposed += M.STEP_MIN
                if home and (self.alert or self.rng.random() < 0.35):
                    self._take_in("rain")
            elif p.take_in_at is not None and m >= p.take_in_at and home:
                self._take_in("plan")
            elif m >= M.OUTDOOR_END and home:
                self._take_in("evening")
            elif self.rain_exposed > 10:
                pass   # 濡れたまま。家の人が取り込むまで乾かない
            else:
                rate = 1.0 if M.clear_sky_kw(m) > 0 else 0.3
                self.dry_progress += M.STEP_MIN * rate * (1.0 - 0.4 * self.day.cloud[m // 60])
                if self.dry_progress >= M.OUTDOOR_DRY_MIN and home:
                    self._take_in("dry")
        if self.laundry == "waiting_dryer":
            start = p.dryer_start if p.dryer_start is not None else m
            if m >= start and home and 7 * 60 <= m < 22 * 60:
                left = 1.0 - min(1.0, self.dry_progress / M.OUTDOOR_DRY_MIN)
                self.laundry = "drying_dryer"
                self.chore_min += M.DRYER_CHORE_MIN
                self.dryer_used = True
                self.phase_end = m + max(M.STEP_MIN, round(M.DRYER_MIN * left / M.STEP_MIN) * M.STEP_MIN)
                self._emit("dryer_started", {})
        if self.laundry == "drying_dryer":
            if m >= self.phase_end:
                self.laundry = "done"
                self._emit("laundry_done", {"method": "dryer"})
            else:
                return M.DRYER_KW
        return 0.0

    def run_until(self, minute: int):
        while self.minute < minute:
            self.step()

    def score(self, base_cost: float = 0.0) -> float:
        """家族の方針で重み付けした点数（小さいほど良い）。"""
        return (self.cost_yen - base_cost + M.YEN_PER_MIN * self.chore_min
                + (M.DRYER_PREF_YEN if self.dryer_used else 0)
                + (500 if self.laundry != "done" else 0))

    def measured(self) -> dict:
        unfinished = self.laundry != "done"
        return {
            "cost_yen": round(self.cost_yen, 1),
            "chore_min": self.chore_min,
            "laundry_kwh": round(self.laundry_kwh, 3),
            "got_wet": self.got_wet,
            "dryer_used": self.dryer_used,
            "unfinished": unfinished,
        }

"""手元の仮想の家（ライブの1日用）。

  1. 前の日までは、手元のエンジンで早送りする（homeos.year.run と同じ。Fabric は使わない）
  2. ライブの日は、5分ごとに家を進め、出たイベントを送る（Fabric では Eventstream へ）
     - 家の出来事（予報・連絡・冷蔵庫の見た目・特売のレシート・洗濯・買い物）… homeos の House(record=True) のイベント
     - house_state … 見えていることが出た5分の終わりに、家の状態の写し（snapshot.py）。その5分のイベントの数も入れる
     - meter … 15分ごとの電気（発電・使用・買電・蓄電池の残り）。Power BI のライブの画面用
  3. recommendations_live に届いた勧め（場面・選んだ行動）を、家の操作に直して反映する（家族が選んだとみなす）

家の側にも場面の作り（scenes.Watcher）を持つ。判断はしない。勧めの key（例: now_dryer）を
実際の操作（取り込んで乾燥機）に直すための「操作の一覧」と、勧めを待つかどうか（時計を止めるか）にだけ使う。
"""
from __future__ import annotations

from datetime import datetime, timezone

from homeos.engine import recommend
from homeos.house import House
from homeos.scenes import Watcher
from homeos.year import run as year_run

from . import snapshot
from .family_policy import menu
from .triggers import OBS_TYPES

METER_EVERY = 15


def household_of(cfg) -> str:
    """family（共働き＋子2人）／single（独身）／elderly（老夫婦）。"""
    return cfg.get("household", "family")


def make_watcher(cfg) -> Watcher:
    """year.run と同じ: 蓄電池のない家（独身・老夫婦）は「今日の段取り」を出さない。"""
    return Watcher(cfg, daily=cfg.energy.battery_kwh > 0)


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


class LiveHome:
    def __init__(self, cfg, world, seed: int, day0: int, ndays: int, run_id: str):
        self.cfg, self.world, self.seed = cfg, world, seed
        self.day0, self.ndays, self.run_id = day0, ndays, run_id
        self.seq = 0
        self.applied = []            # 反映した勧め（行）
        self.menus = {}              # (scene, day, minute) -> Scene（操作の一覧）
        self.pending = []            # このステップで出た場面（勧めが来るのを待つ）

    # ------------------------------------------------------------ 準備
    def warm_up(self):
        """前の日まで、手元のエンジンで早送りする（year.run と同じ）。"""
        if self.cfg.ideal.elec_month_yen_baseline is None:
            hb, _ = year_run(self.cfg, self.world, "baseline", len(self.world) - 3, daily=False)
            rows = hb.day_rows
            self.cfg["ideal"]["elec_month_yen_baseline"] = sum(r["elec_yen"] for r in rows) / len(rows) * 365 / 12
        if self.day0 > 0:
            self.h, self.warm_log = year_run(self.cfg, self.world, "homeos", self.day0)
        else:
            self.h, self.warm_log = House(self.cfg, self.world, "homeos"), []
        self.h.record = True
        self.cursor = len(self.h.events)
        self.watcher = make_watcher(self.cfg)  # 操作の一覧を作るだけ
        return self.event("run_start", {"seed": self.seed, "day0": self.day0, "ndays": self.ndays,
                                        "household_id": self.cfg.household_id,
                                        "household": household_of(self.cfg),
                                        "elec_month_yen_baseline": self.cfg.ideal.elec_month_yen_baseline},
                          t=-1)

    @property
    def finished(self):
        return self.h.d >= self.day0 + self.ndays

    def t_of(self, day, minute):
        return (day - self.day0) * 1440 + minute

    def event(self, kind, payload, t, base=None) -> dict:
        self.seq += 1
        e = {"run_id": self.run_id, "event_id": f"{self.run_id}-{self.seq:06d}", "event_type": kind,
             "occurred_at": t, "payload": payload, "ingested_at": now_utc(),
             "household_id": self.cfg.household_id, "source": "virtual_home", "schema_version": 3}
        if base:
            e["day"] = base.get("day")
        return e

    def after_step(self):
        """本物の天気の家（clock_home.py）が、今見えている天気を入れるところ。"""

    def found(self, sc):
        """場面が出た。勧めが来るのを待つ。"""
        self.menus[(sc.kind, sc.day, sc.minute)] = sc
        self.pending.append((sc.kind, sc.day, sc.minute))

    # ------------------------------------------------------------ 5分進める
    def step(self) -> list[dict]:
        """5分進めて、送るイベントを返す。場面が出たら self.pending に入る（勧めを待つ）。"""
        h = self.h
        d0, m0 = h.d, h.m
        h.step()
        self.after_step()
        t = self.t_of(d0, m0)
        out = [self.event(e["event_type"], e["payload"], t, e) for e in h.events[self.cursor:]]
        self.cursor = len(h.events)
        obs, h.obs = h.obs, []
        if obs:
            # 操作の一覧（判断はしない）。year.run と同じく、行動を入れる前の家で作る
            for sc in self.watcher.detect(h, obs):
                self.found(sc)
            n_obs = sum(1 for e in out if e["event_type"] in OBS_TYPES)
            out.append(self.event("house_state", {"summary": snapshot.summary(h), "n_events": len(out),
                                                  "n_obs": n_obs, "state": snapshot.house_state(h)}, t))
        if (m0 + h.dt) % METER_EVERY == 0:
            met = h.met          # 日の終わりのステップでも、次の日が始まるまでは今日の分のまま
            out.append(self.event("meter", {"soc": round(h.soc, 2), "solar_kwh": round(met["solar_kwh"], 2),
                                            "load_kwh": round(met["load_kwh"], 2), "buy_kwh": round(met["buy_kwh"], 2),
                                            "sell_kwh": round(met["sell_kwh"], 2), "elec_yen": round(met["elec_yen"], 1),
                                            "laundry": h.ls}, t))
        return out

    # ------------------------------------------------------------ 勧めを反映
    def apply(self, rec: dict, seen_utc: str | None = None):
        key = (rec["scene"], int(rec["day"]), int(rec["minute"]))
        sc = self.menus.get(key)
        if sc is None:
            raise KeyError(f"家の側に場面がない: {key}")
        act = next(a for a in menu(sc, rec["chosen"]).actions if a.key == rec["chosen"])
        act.apply(self.h)
        self.h._presence()
        if key in self.pending:
            self.pending.remove(key)
        self.applied.append({**rec, "applied_day": self.h.d, "applied_minute": self.h.m,
                             "seen_utc": seen_utc or now_utc()})

    def local_recommend_pending(self):
        """（比べる用）家の側で、手元のエンジンで決める。year.run と同じ。"""
        for key in list(self.pending):
            sc = self.menus[key]
            rec = recommend(self.h, sc, seed=0)
            self.apply({"scene": sc.kind, "day": sc.day, "minute": sc.minute, "chosen": rec["chosen"]})

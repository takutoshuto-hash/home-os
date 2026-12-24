"""D（家全体＋選び直す）の家。6つの家の D と同じ家・同じ暦・同じ習慣で、ライブの日の前までは six_homes.life と同じに早送りする。

ライブの日は、5分ごとに家を進めてイベントを送り、D が選び直す場面（d_choice.in_scope）だけ勧めを待つ。
勧めは司令塔（手元なら LiveController、Fabric なら nb_homeos_live_d）が、家の写しから plan_family で選ぶ。
終わったら check_six で、6つの家の本番の同じ日（out/six_homes の結果）と、選んだ行動と毎日の数を比べる。
"""
from __future__ import annotations

import hashlib
import math
import pickle

from explore import six_homes as S

from . import _HOMEOS, d_choice
from .home import LiveHome, now_utc


class DHome(LiveHome):
    def __init__(self, cal: str, seed: int, price: int, day0: int, ndays: int, run_id: str):
        cfg, world, rule, a, b = d_choice.setup(cal, seed, price)
        super().__init__(cfg, world, seed, day0, ndays, run_id)
        self.cal, self.price, self.rule, self.a, self.b = cal, price, rule, a, b

    def warm_up(self):
        """ライブの日の前まで、six_homes.life と同じに進める（D の選び方もその場で使う）。"""
        h, w = d_choice.new_house(self.cfg, self.world), d_choice.watcher(self.cfg)
        while h.d < self.day0:
            h.step()
            o, h.obs = h.obs, []
            if h.d < S.WARM:
                w.detect(h, o)
                continue
            for sc in w.detect(h, o):
                if d_choice.in_scope(h, sc, self.a, self.b):
                    d_choice.apply(h, d_choice.decide(h, sc, self.rule)["chosen"])
        self.h, self.watcher = h, w
        h.record = True
        self.cursor = len(h.events)
        return self.event("run_start", {"seed": self.seed, "day0": self.day0, "ndays": self.ndays, "household_id": self.cfg.household_id,
                                        "household": "family", "d": {"cal": self.cal, "seed": self.seed, "price": self.price}}, t=-1)

    def found(self, sc):
        if d_choice.in_scope(self.h, sc, self.a, self.b):
            super().found(sc)

    def apply(self, rec: dict, seen_utc: str | None = None):
        key = (rec["scene"], int(rec["day"]), int(rec["minute"]))
        if key not in self.menus:
            raise KeyError(f"家の側に場面がない: {key}")
        d_choice.apply(self.h, rec["chosen"])          # six_homes.life と同じ（_presence は呼ばない）
        if key in self.pending:
            self.pending.remove(key)
        self.applied.append({**rec, "applied_day": self.h.d, "applied_minute": self.h.m, "seen_utc": seen_utc or now_utc()})


def _close(x, y):
    if isinstance(x, (int, float)) and isinstance(y, (int, float)) and not isinstance(x, bool):
        return math.isclose(x, y, rel_tol=1e-9, abs_tol=1e-9)
    return x == y


def check_six(home: DHome) -> dict:
    """6つの家の本番の D（同じ暦・同じ種）の同じ日と比べる。選んだ行動と、毎日の記録の全部の欄。"""
    hb, rule = S.homes("family")[d_choice.NAME.format(home.price)]
    job = S.J("family", (home.cal, home.seed), hb, rule, 365, True)
    f = _HOMEOS / "out" / "six_homes" / "_cache" / (hashlib.sha1(S.jid(job).encode()).hexdigest() + ".pkl")   # 6つの家の本番の結果
    r = pickle.loads(f.read_bytes()) if f.exists() else S.life(job)
    days = range(home.day0, home.day0 + home.ndays)
    theirs = [(x["day"], x["minute"], x["chosen"] or "keep") for x in r["log"] if x["day"] in days]
    mine = [(int(x["applied_day"]), int(x["applied_minute"]), x["chosen"]) for x in home.applied]      # 6つの家の記録は、5分進めたあとの時刻（勧めを入れた時刻）
    bad = {}
    for d in days:
        a, b = home.h.day_rows[d], r["days"][d]
        for k, v in a.items():
            if k != "eve" and k in b and not _close(v, b[k]):
                bad.setdefault(d, {})[k] = (v, b[k])
    return {"six_from": "out/six_homes/_cache" if f.exists() else "手元で計算", "actions_six": theirs, "actions_live": mine, "actions_match": mine == theirs, "days_match": not bad, "days_diff": bad}

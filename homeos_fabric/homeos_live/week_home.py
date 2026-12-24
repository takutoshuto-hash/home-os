"""仮想の時計で1週間を通す家（live_day.py --plan）。早送りの家（home.LiveHome）に、本物の時計の家（clock_home.ClockHome）と同じ
「家族会議の方針」「ボタン」「答え合わせ」の口を足したもの。エンジン（固定した版）の計算は変えない。

  - 方針: 筋書きの日時に会議の方針を受け取り（family_policy.check → compact）、使い始める日の0時から使う。家の写しに入るので、司令塔は写しを読むだけ。
  - ボタン: 筋書きの日時に「今起きたことにする」。暦の書きかえは、本物の時計の家と同じ LiveWeather.press を使う（late・late_mama・fever）。
    特売（sale）は ClockHome.press と同じく、割引の野菜を買ったことにする。
  - 答え合わせ: 場面が出たときの家の写しを取り、勧めを入れたら Ledger に載せ、0時に済んだ分の行を出す（ClockHome と同じ）。
"""
from __future__ import annotations

from types import SimpleNamespace

from homeos.ledger import Ledger
from homeos.live_weather import LiveWeather

from . import family_policy, snapshot
from .clock_home import NOTICE, WHY, ClockHome
from .home import LiveHome, household_of


class WeekHome(LiveHome):
    def __init__(self, cfg, world, seed: int, day0: int, ndays: int, run_id: str):
        super().__init__(cfg, world, seed, day0, ndays, run_id)
        self.ledger = Ledger(run_id, household_of(cfg))
        self.snaps = {}
        self.spent = []
        self.policies = []
        self.rows_out = []
        self.notes = []            # 方針・ボタンの結果（筋書きの記録用）

    use_policy = ClockHome.use_policy
    week_state = ClockHome.week_state

    def step(self) -> list[dict]:
        if self.h.m == 0:
            self.use_policy()
            self.h.week_state = self.week_state()
        out = super().step()
        if self.h.m == 0:
            self.rows_out += self.ledger.due(self.h)
        return out

    def found(self, sc):
        super().found(sc)
        self.snaps[(sc.kind, sc.day, sc.minute)] = self.h.clone(self.h.world, dt=self.h.dt, noise=False)

    def apply(self, rec: dict, seen_utc: str | None = None):
        key = (rec["scene"], int(rec["day"]), int(rec["minute"]))
        snap = self.snaps.pop(key, None)
        if snap is not None and key in self.menus:
            sc = family_policy.menu(self.menus[key], rec["chosen"])
            self.ledger.seq = int(rec["seq"])
            self.ledger.open(snap, sc, rec)
        super().apply(rec, seen_utc)
        if ":" in rec["chosen"]:
            ctx = rec.get("context") or {}
            if isinstance(ctx, str):
                import json
                ctx = json.loads(ctx)
            self.spent.append((key[1], float(((ctx.get("five") or {}).get("effect") or {}).get("yen") or 0)))
            self.h.week_state = self.week_state()

    def _t_between(self) -> int:
        """直前の5分の区切りの1分後（ClockHome.press と同じ。次の5分の house_state と同じ時刻にしない）。"""
        return self.t_of(self.h.d, self.h.m) - self.h.dt + 1

    # ------------------------------------------------------------ 会議
    def meeting(self, p: dict, policy_id: str) -> list[dict]:
        """会議の方針を受け取る。→ 送るイベント（policy_changed と policy_result）。"""
        today = self.world.day(self.h.d).date
        t = self._t_between()
        out = [self.event("policy_changed", {**p, "decided_at": "meeting"}, t)]
        why = family_policy.check(p, today)
        res = {"policy_id": policy_id, "ok": why is None, "why": why}
        if why is None:
            no = len(self.policies) + 1
            day = self.h.d + (__import__("datetime").date.fromisoformat(str(p["from_date"])[:10]) - today).days
            self.policies.append((day, family_policy.compact(p, policy_id, no)))
            self.use_policy()
            res.update(policy_no=no, from_day=day)
        out.append(self.event("policy_result", res, t))
        self.notes.append({"what": "meeting", "day": self.h.d, "minute": self.h.m, **res})
        return out

    # ------------------------------------------------------------ ボタン
    def press(self, button: str, press_id: str) -> list[dict]:
        """今起きたことにする。場面が出たら self.pending に入る。→ 送るイベント。"""
        h, wd = self.h, self.h.wd
        t = self._t_between()
        why, ev = None, None
        if button == "sale":
            f, cat, g, disc = h.cfg.food, "veg", 900, 0.3
            ppg = f.yen_per_g[cat] * (1 - disc)
            lot = h._add_lot(cat, g, ppg, h.d + f.shelf_days[cat] - 1)
            h._food("grocery_yen", g * ppg)
            ev = ("sale_bought", {"lot": lot.id, "cat": cat, "g": g, "discount": disc})
        elif button not in ("late", "late_mama", "fever"):
            why = "このボタンは使えません"
        elif ((button == "late" and wd.late_notice is not None) or (button == "late_mama" and wd.wife_late_notice is not None)
              or (button == "fever" and wd.fever)):
            why = "今日はもう同じ連絡が来ています"
        else:
            try:
                LiveWeather.press(SimpleNamespace(cfg=self.cfg), h, button)      # 本物の時計の家と同じ暦の書きかえ
            except ValueError:
                why = WHY.get(button, "今は押せません")
            else:
                if button == "fever":
                    h.done.add("call")
                    ev = ("school_call", {"child": wd.fever["child"], "carer": wd.fever["carer"]})
                else:
                    mark, kind, payload = NOTICE[button]
                    h.done.add(mark)
                    ev = (kind, payload)
        out, eid = [], None
        if ev:
            h._presence()
            e = self.event(ev[0], ev[1], t, {"day": h.d})
            eid = e["event_id"]
            scenes = self.watcher.detect(h, [{"type": ev[0], "day": h.d, "minute": t - self.t_of(h.d, 0), **ev[1]}])      # ClockHome と同じく、区切りの1分後の時刻
            for sc in scenes:
                self.found(sc)
            out += [e, self.event("house_state", {"summary": snapshot.summary(h), "n_events": 1, "n_obs": 1,
                                                  "state": snapshot.house_state(h)}, t)]
            why = None if scenes else "段取りは変わりません（比べるほどの行動がありません）"
        out.append(self.event("button_result", {"press_id": press_id, "button": button, "ok": why is None, "why": why,
                                                "trigger_event_id": eid}, t))
        self.notes.append({"what": "press", "button": button, "day": h.d, "minute": h.m, "ok": why is None, "why": why})
        return out

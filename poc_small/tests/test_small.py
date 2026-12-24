"""小さい版のテスト。  python -m unittest discover -s tests -t ."""
import dataclasses
import time
import unittest

from homeos_small import model as M
from homeos_small.engine import Detector, ObservedState, recommend
from homeos_small.loop import run_day
from homeos_small.sim import Day, Plan, VirtualHome


class TestVirtualHome(unittest.TestCase):
    def test_same_seed_same_world(self):
        a, b = Day.generate(5), Day.generate(5)
        self.assertEqual(a, b)
        self.assertEqual(a.forecast(300), b.forecast(300))

    def test_same_seed_same_events(self):
        def run():
            vh = VirtualHome(day=Day.generate(7))
            vh.plan = Plan(10 * 60, "outdoor")
            vh.run_until(M.DAY_MIN)
            return vh.events
        self.assertEqual(run(), run())

    def test_event_schema(self):
        vh = VirtualHome(day=Day.generate(1))
        vh.run_until(8 * 60)
        keys = {"event_id", "household_id", "event_type", "occurred_at", "source", "payload", "schema_version"}
        for ev in vh.events:
            self.assertEqual(set(ev), keys)
        ids = [e["event_id"] for e in vh.events]
        self.assertEqual(len(ids), len(set(ids)))

    def test_energy_balance(self):
        """洗濯機・乾燥機の電力量が、運転時間 × 消費電力と合う。"""
        vh = VirtualHome(day=Day.generate(3))
        vh.plan = Plan(9 * 60, "dryer")
        vh.run_until(M.DAY_MIN)
        expect = M.WASH_KW * M.WASH_MIN / 60 + M.DRYER_KW * M.DRYER_MIN / 60
        self.assertAlmostEqual(vh.laundry_kwh, expect, places=6)
        self.assertEqual(vh.laundry, "done")

    def test_rain_while_away_gets_wet(self):
        day = Day.generate(0)
        day = dataclasses.replace(day, rain=[h >= 12 for h in range(24)], away=[(11 * 60, 15 * 60)])
        vh = VirtualHome(day=day)
        vh.plan = Plan(8 * 60, "outdoor")
        vh.run_until(M.DAY_MIN)
        self.assertTrue(vh.got_wet)
        self.assertEqual(vh.laundry, "done")


class TestEngine(unittest.TestCase):
    def _state(self, seed=29, until=7 * 60):
        vh = VirtualHome(day=Day.generate(seed))
        vh.run_until(until)
        st = ObservedState()
        for ev in vh.events:
            st.ingest(ev)
        return st

    def test_engine_sees_only_observations(self):
        """ObservedState は本当の天気（Day）を持たない。"""
        st = self._state()
        for f in dataclasses.fields(st):
            self.assertNotIsInstance(getattr(st, f.name), Day)

    def test_recommend_fast_enough(self):
        st = self._state()
        t0 = time.perf_counter()
        rec = recommend(st, None)
        self.assertLess(time.perf_counter() - t0, 60)   # 合格の目安 60 秒
        self.assertIsNotNone(rec["plan"])
        self.assertGreater(rec["n_candidates"], 10)

    def test_keeps_plan_when_gain_small(self):
        st = self._state()
        first = recommend(st, None, seed=1)
        again = recommend(st, first["plan"], seed=1)
        self.assertFalse(again["changed"])


class TestDetector(unittest.TestCase):
    def test_same_change_only_once_and_cooldown(self):
        st = ObservedState(minute=13 * 60, laundry="drying_out")
        det = Detector()
        plan = Plan(9 * 60, "outdoor")
        ev = {"event_id": "x1", "event_type": "schedule_updated", "occurred_at": 13 * 60,
              "payload": {"away": []}}
        self.assertIsNotNone(det.check(ev, st, plan))
        det.mark_run(st, plan)
        self.assertIsNone(det.check(ev, st, plan))                    # 同じ ID は1回だけ
        ev2 = dict(ev, event_id="x2")
        self.assertIsNone(det.check(ev2, st, plan))                   # 30分以内は待つ
        rain = {"event_id": "x3", "event_type": "rain_observed", "occurred_at": 13 * 60,
                "payload": {"raining": True}}
        self.assertIsNotNone(det.check(rain, st, plan))               # 急ぎの変化は待たない

    def test_no_runaway_recompute(self):
        for seed in range(15):
            r = run_day(seed, "D")
            self.assertLessEqual(r["runs"], 6, seed)


class TestLoop(unittest.TestCase):
    def test_all_policies_finish_laundry(self):
        for seed in range(8):
            for pol in "ABCNDO":
                self.assertFalse(run_day(seed, pol)["unfinished"], (seed, pol))


if __name__ == "__main__":
    unittest.main()


class TestController(unittest.TestCase):
    """Fabric のノートブックで動かす司令塔が、遅れゼロなら手元の D と同じ判断をする。"""

    def test_same_as_loop_D(self):
        from homeos_small.controller import LocalStore, RunController, plan_from
        from homeos_small.loop import run_day
        from homeos_small.sim import Day, VirtualHome
        for seed in (149, 25):
            r = f"live-s{seed}-test"
            vh, store, ctrl, cur = VirtualHome(day=Day.generate(seed), alert=True), LocalStore(), RunController(r), 0
            while vh.minute < 1440:
                vh.step()
                store.add(r, [dict(e, run_id=r) for e in vh.events[cur:]])
                cur = len(vh.events)
                for row in ctrl.poll(store):
                    if row["apply"]:
                        vh.apply(plan_from(row))
            self.assertAlmostEqual(vh.score(), run_day(seed, "D")["score"], places=6)

"""本物の時計の家（homeos_live/clock_home.py）のテスト。過去の天気で時計だけ早く回す。Fabric もネットも使わない。

  python -m unittest tests.test_clock
"""
import datetime as dt
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path

import cloudpickle

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import homeos_live  # noqa: E402,F401
from homeos import real_weather as rw  # noqa: E402
from homeos.live_weather import LiveWeather, NotYet  # noqa: E402
from homeos.replay import ReplayWeather  # noqa: E402
from homeos.world import DAY_AHEAD, TWO_AHEAD  # noqa: E402
from homeos_live import family_policy  # noqa: E402
from homeos_live.clock_home import ClockHome  # noqa: E402
from homeos_live.controller import LiveController, LocalStore  # noqa: E402
from homeos_live.outcomes import ledger_rows  # noqa: E402

START = dt.datetime(2026, 6, 15, 4, 0)
WEATHER_FROM = dt.date(2025, 6, 9)      # 流す天気のはじめの日
DAYS = 5


class Store(LocalStore):
    def add(self, run_id, evs):
        have = {e["event_id"] for e in self.ev.get(run_id, [])}
        super().add(run_id, [e for e in evs if e["event_id"] not in have])      # KQL と同じく、番号で重なりを除く


def live(crash: float, presses=(), policy=None, ndays=DAYS, start=START, past=WEATHER_FROM):
    """crash: 5分ごとに、家と司令塔が止まって保存から動き直す割合。"""
    rng = random.Random(3)
    cfg = rw.load_real("family")
    cfg["ideal"]["elec_month_yen_baseline"] = 9000
    home = ClockHome(cfg, ReplayWeather(cfg, start, past, ndays=ndays + 10), "home-s1-d165-clock-t", ndays)
    home.warm_up()
    home.at = start
    home.lw._see(home.clock(), start)
    store, ctrl, rows, n_crash = Store(), LiveController(home.run_id), [], 0
    at, todo = start, list(presses)
    if policy:
        home.receive_policy(policy, "policy-1", "t")
    while not home.finished:
        at += dt.timedelta(minutes=5)
        acts = [lambda h: h.tick(at)]
        if todo and at >= todo[0][0]:
            b = todo.pop(0)[1]
            acts.append(lambda h: h.press(b, "press-" + b, "t"))
        for act in acts:
            while act(home) and act is acts[0] or act is not acts[0]:
                saved = cloudpickle.dumps(home)
                store.add(home.run_id, home.outbox)
                if rng.random() < crash:                      # 送った直後、保存の前に止まった
                    home, n_crash = cloudpickle.loads(saved), n_crash + 1
                    store.add(home.run_id, home.outbox)
                    ctrl = LiveController(home.run_id, store.recs)
                home.outbox = []
                rows += home.rows_out
                home.rows_out = []
                ctrl.poll(store)
                for r in store.recs_for(home.run_id, home.next_rec):
                    assert home.take(r) == "入れた"
                assert not home.pending, home.pending
                if act is not acts[0]:
                    break
    return home, store, rows, n_crash


def key(r):
    return (r["seq"], r["day"], r["minute"], r["scene"], r["chosen"], r["gain_yen"])


class TestClock(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.presses = [(START + dt.timedelta(hours=13), "late"), (START + dt.timedelta(days=1, hours=14), "sale"), (START + dt.timedelta(days=2, hours=7), "fever")]
        cls.home, cls.store, cls.rows, _ = live(0, cls.presses)

    def test_restart_changes_nothing(self):
        home, store, rows, n = live(0.05, self.presses)
        self.assertGreater(n, 20)
        self.assertEqual([key(r) for r in store.recs], [key(r) for r in self.store.recs])
        self.assertEqual(rows, self.rows)
        self.assertEqual(home.h.day_rows, self.home.h.day_rows)

    def test_buttons(self):
        res = [e["payload"] for e in self.store.ev[self.home.run_id] if e["event_type"] == "button_result"]
        self.assertEqual([r["ok"] for r in res], [True, True, True], res)
        for r in res:
            self.assertEqual(sum(x["trigger_event_id"] == r["trigger_event_id"] for x in self.store.recs), 1)

    def test_mama_and_unknown_buttons(self):
        """ママの「遅くなる」を直接送っても落ちない。連絡は1回だけ出て、2回目と画面にないボタンは断る。"""
        at = START.replace(hour=13)
        home, store, _, _ = live(0, [(at, "late_mama"), (at + dt.timedelta(minutes=15), "late_mama"),
                                     (at + dt.timedelta(minutes=30), "drink")], ndays=1)
        ev = store.ev[home.run_id]
        res = [e["payload"] for e in ev if e["event_type"] == "button_result"]
        self.assertEqual(len(res), 3, res)
        self.assertIsNotNone(res[0]["trigger_event_id"])
        self.assertEqual([r["why"] for r in res[1:]], ["今日はもう同じ連絡が来ています", "このボタンは使えません"])
        self.assertEqual(sum(e["event_type"] == "late_notice_mama" for e in ev), 1)
        errors = [e for e in ev if e["event_type"] == "error"]
        self.assertEqual(errors, [])

    def test_ledger(self):
        self.assertGreater(len(self.rows), 3)
        recs = {r["seq"]: r for r in self.store.recs}
        for r in self.rows:
            self.assertEqual((r["scene"], r["chosen"]), (recs[r["seq"]]["scene"], recs[r["seq"]]["chosen"]))

    def test_replays_the_past(self):
        """流した天気は、決めた日の観測と同じ。予報は仮想の印つきで、先の天気は読めない。"""
        lw, n = self.home.lw, 0
        for i in range(DAYS):
            o = rw.obs()[WEATHER_FROM + dt.timedelta(days=i)]
            self.assertEqual(list(lw.world.day(lw.d0 + i).rain), [x >= rw.RAIN_MM for x in o["rain_mm"]])
            n += sum(lw.world.day(lw.d0 + i).rain)
        self.assertGreater(n, 0)
        ev = self.store.ev[self.home.run_id]
        self.assertEqual(ev[0]["payload"]["weather_from"], WEATHER_FROM.isoformat())
        fc = [e["payload"] for e in ev if e["event_type"].startswith("forecast")]
        self.assertTrue(fc and all(p["virtual"] and "jma" not in p for p in fc))
        fresh = ReplayWeather(self.home.cfg, START, WEATHER_FROM)
        fresh._see(START, START)
        self.assertIsNotNone(fresh.today.rain[4])
        with self.assertRaises(NotYet):
            fresh.today.rain[5]
        self.assertEqual(list(fresh.today.fc), [TWO_AHEAD, DAY_AHEAD])   # 5時より前は、昨日までに出た予報だけ
        d0 = fresh.today.d
        self.assertEqual([list(fresh.world.day(d0 + i).fc) for i in (1, 2)], [[TWO_AHEAD], []])
        fresh._see(START.replace(hour=17), START)
        self.assertEqual([list(fresh.world.day(d0 + i).fc) for i in (1, 2, 3)], [[TWO_AHEAD, DAY_AHEAD], [TWO_AHEAD], []])

    def test_late_answer_is_not_applied(self):
        home = cloudpickle.loads(cloudpickle.dumps(self.home))
        key0 = next(iter(home.menus))
        home.snaps[key0] = home.h.clone(home.h.world, dt=5, noise=False)
        rec = next(r for r in self.store.recs if (r["scene"], r["day"], r["minute"]) == key0)
        self.assertEqual(home.take({**rec, "seq": 999}), "遅れて届いたので入れない")


class TestPolicy(unittest.TestCase):
    """家族会議の方針: 次の日から使い、選んだ習慣が家と司令塔の両方に入り、止めて動かし直しても変わらない。"""
    P = {"from_date": "2026-06-16", "priority": {"what": "family_time"}, "habits": {"shop": 2}, "allow": {"max": 1000}}

    def test_habit_reaches_both_sides(self):
        home, store, _, n = live(0.05, [(START + dt.timedelta(days=1, hours=13), "late")], self.P)
        self.assertGreater(n, 10)
        ev = {e["event_id"]: e["payload"] for e in store.ev[home.run_id] if e["event_type"] in ("policy_result", "day_result")}.values()
        res = [p for p in ev if "policy_id" in p]
        self.assertEqual([(r["ok"], r["policy_no"], r["applied_t"]) for r in res], [(True, 1, 1440)])
        days = [p for p in ev if "warm" in p]
        self.assertEqual([p["policy_no"] for p in days if not p["warm"]], [None] + [1] * (DAYS - 1))
        self.assertEqual([p["weekday"] for p in days if not p["warm"] and p["shopping_min"] > 0 and p["policy_no"]], [2])     # 火〜金のうち、買い物は水だけ
        ws = home.week_state()                                # 土曜の0時: 月〜金の合計
        self.assertAlmostEqual(ws["spent"], sum(r["context"]["five"]["effect"]["yen"] for r in store.recs if ":" in r["chosen"]), places=1)
        late = next(r for r in store.recs if r["scene"] == "late")
        self.assertEqual(late["context"]["policy"]["priority"], "family_time")
        self.assertEqual(late["context"]["policy"]["habits"], {"shop": 2})
        five = late["context"]["five"]
        self.assertTrue(all(five[k] for k in ("what", "do", "why", "life")) and five["effect"]["plan"], five)      # 方針で選ぶと、5つとも埋まる
        self.assertEqual(set(late["context"]["by_policy"]), set(family_policy.PRIORITY))
        self.assertTrue(any(":" in r["chosen"] for r in store.recs), [r["chosen"] for r in store.recs])          # 一覧にない組み合わせが、家に入った
        st = next(e for e in reversed(store.ev[home.run_id]) if e["event_type"] == "house_state")
        ctrl = LiveController(home.run_id)
        ctrl._setup(store)
        ctrl._decide_step(st["occurred_at"], [], st, set(), store)
        self.assertTrue({"week_state", "track", "clog", "defer", "carry", "family_policy"} <= st["payload"]["state"].keys())
        self.assertEqual(ctrl.cfg["weekly"], home.cfg["weekly"])
        self.assertEqual(ctrl.cfg["habits"], home.cfg["habits"])

    def test_ledger_of_a_policy_choice(self):
        """方針で選んだ提案も、週が終わったら、本当の天気で走らせ直した値と並ぶ。"""
        _, store, rows, _ = live(0, [(START + dt.timedelta(days=1, hours=13), "late")], self.P, ndays=7)
        rec = next(r for r in store.recs if r["scene"] == "late")
        self.assertIn(":", rec["chosen"])
        row = next(r for r in rows if r["seq"] == rec["seq"])
        self.assertEqual((row["chosen"], row["applied"], row["end_day"] - row["day"]), (rec["chosen"], rec["chosen"], 5))       # 火曜 → 日曜の0時
        self.assertNotEqual(row["sim_chosen_chore_min"], row["sim_keep_chore_min"])

    def test_changed_forecast(self):
        """雨・雨なしが入れ替わった予報（前日17時・当日5時）で、明日か今日の段取りを方針で選び、明日の分は次の朝に家に入る。"""
        for start, past, nxt in ((dt.datetime(2026, 7, 12, 4), dt.date(2025, 7, 13), True), (dt.datetime(2026, 5, 23, 4), dt.date(2025, 5, 24), False)):
            home, store, _, _ = live(0.02, policy={**self.P, "from_date": start.date().isoformat(), "habits": {}}, ndays=2, start=start, past=past)
            ev = [e for e in store.ev[home.run_id] if (e["payload"] or {}).get("changed")]
            recs = [r for r in store.recs if r["scene"] == "forecast_change"]
            self.assertTrue(recs and len(recs) == len({e["event_id"] for e in ev}), (len(recs), len(ev)))
            self.assertIn(nxt, [r["context"]["next"] for r in recs])
            self.assertTrue(all("予報が" in r["context"]["five"]["what"] and r["context"]["five"]["effect"]["plan"] for r in recs))
            self.assertEqual(home.h.ahead, {})
        _, store, _, _ = live(0, ndays=1, start=dt.datetime(2026, 7, 12, 4), past=dt.date(2025, 7, 13))
        self.assertTrue(any(e["payload"].get("changed") for e in store.ev["home-s1-d165-clock-t"]))
        self.assertFalse([r for r in store.recs if r["scene"] == "forecast_change"])            # 方針のない家には出さない

    def test_five_takes_the_names_of_the_policy_engine(self):
        from types import SimpleNamespace as N
        from homeos_live.controller import five_of
        rec = {"chosen": "a", "changed": True, "options": [{"key": "a", "delta": {"elec_yen": 10, "food_yen": -30, "chore_min": 5}}]}
        sc, act = N(title="場面"), N(label="行動")
        old = five_of(sc, act, rec)
        self.assertEqual((old["do"], old["why"], old["life"], old["effect"]), ("行動", None, None, {"yen": -20, "time_min": 5, "plan": None, "days": None}))
        new = five_of(sc, act, {**rec, "what_changed": "w", "do": "d", "why": "y", "d_yen": 0, "d_time_min": -3, "d_schedule": "s", "ideal_link": "l", "same_for_all": True})
        self.assertEqual(new, {"what": "w", "do": "d", "why": "y", "effect": {"yen": 0, "time_min": -3, "plan": "s", "days": None}, "life": "l", "same_for_all": True})

    def test_calls_on_easy_dinner_days(self):
        """夕食が惣菜か簡単な料理の日も、発熱・パパ・ママの連絡が司令塔まで届いて場面になり、選んだ行動が家に入る（監査38の条件）。方針のない家は前のまま。"""
        def until_11(policy):
            cfg = rw.load_real("family")
            cfg["ideal"]["elec_month_yen_baseline"] = 9000
            home, store = ClockHome(cfg, ReplayWeather(cfg, START, WEATHER_FROM, ndays=12), "home-s1-d165-clock-t", 2), Store()
            home.warm_up()
            home.lw._see(home.clock(), START)
            if policy:
                home.receive_policy({**self.P, "from_date": START.date().isoformat(), "habits": {}}, "policy-1", "t")
            ctrl, at = LiveController(home.run_id), START
            while home.h.m < 660:
                at += dt.timedelta(minutes=5)
                step(home, store, ctrl, at)
            return cloudpickle.dumps((home, store, at))

        def step(home, store, ctrl, at, choose=None):
            n = len(store.recs)
            while home.tick(at):
                store.add(home.run_id, home.outbox)
                home.outbox = []
                ctrl.poll(store)
                for r in store.recs_for(home.run_id, home.next_rec):
                    self.assertEqual(home.take({**r, "chosen": choose} if choose else r), "入れた")
                self.assertFalse(home.pending)
            return store.recs[n:]

        for policy in (True, False):
            saved = until_11(policy)
            for dinner in ("quick", "simple"):
                for kind in ("fever", "late", "late_mama"):
                    for choose in (None, "dinner:full") if policy else (None,):
                        with self.subTest(policy=policy, dinner=dinner, kind=kind, choose=choose):
                            home, store, at = cloudpickle.loads(saved)
                            home.h.plan.dinner = dinner
                            home.lw.press(home.h, kind)
                            recs = step(home, store, LiveController(home.run_id, store.recs), at + dt.timedelta(minutes=5), choose)
                            got = [r["scene"] for r in recs if r["scene"] in ("fever", "late", "late_mama")]
                            self.assertEqual(got, [kind] if policy else [])
                            if choose:
                                self.assertEqual((home.h.plan.dinner, home.h.plan.late_cook), ("stock", True))
                            elif policy and "dinner:" in recs[-1]["chosen"]:
                                self.assertNotEqual((home.h.plan.dinner, home.h.plan.late_cook, home.h.plan.portions), (dinner, False, home.h.persons))

    def test_easy_dinners_of_the_meeting(self):
        """簡単な料理の日数: 会議で選んだ日数も「決めない」も、そのまま選び方に届く。今週もう使った日数は、家の写しに入る。"""
        from homeos_live import snapshot
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "live_clock"))
        import meeting
        today = dt.date(2026, 6, 15)
        form = {"priority": "family_time", "extra": "1000", "from_date": "2026-06-16"}
        for picked, want in (("3", 3.0), ("0", 0.0), ("", None)):
            p, why = meeting.policy({**form, "easy": picked}, today)
            self.assertIsNone(why)
            self.assertEqual(family_policy.compact(json.loads(json.dumps(p)), "policy-x", 1)["keep"]["easy_dinners"], want)
            row = {"ok": True, "from_date": "2026-06-16", "keep": p["keep"]}
            self.assertEqual((meeting.keep_of([row], "2026-06-20")["easy_dinners"], meeting.keep_of([row], "2026-06-15")["easy_dinners"]), (want, 2))
        self.assertIsNotNone(meeting.policy(form, today)[1])                                     # 日数が届かなければ送らない
        self.assertIsNotNone(family_policy.check({**self.P, "keep": [{"what": "late_days", "max": None}]}, today))
        home = cloudpickle.loads(cloudpickle.dumps(TestClock.home if hasattr(TestClock, "home") else live(0)[0]))
        self.assertIn("easy", home.h.week_used)
        home.h.week_used["easy"] = 2
        self.assertEqual(json.loads(json.dumps(snapshot.house_state(home.h)))["week_used"]["easy"], 2)

    def test_bad_policy_is_refused(self):
        home = cloudpickle.loads(cloudpickle.dumps(TestClock.home if hasattr(TestClock, "home") else live(0)[0]))
        for bad in ({**self.P, "priority": {"what": "x"}}, {**self.P, "habits": {"shop": 9}}, {**self.P, "from_date": "2020-01-01"}, {}):
            home.outbox = []
            home.receive_policy(bad, "policy-x", "t")
            self.assertFalse(home.outbox[0]["payload"]["ok"])
            self.assertTrue(home.outbox[0]["payload"]["why"])
        self.assertEqual(home.policies, [])


class Jma:
    """気象庁の発表のまね: いつもくもり10%。13時台に、予報になかった雨が降る。"""
    issues_known = True

    def forecast(self, at):
        from homeos.jma import to_fc
        x = {"issued": dt.datetime.combine(at.date(), dt.time(5)), "text": {}, "pop": {}, "wx": {}}
        for k in range(48):
            t = dt.datetime.combine(at.date(), dt.time()) + dt.timedelta(hours=k)
            x["text"][t.date()] = "くもり"
            x["wx"].update({t: "くもり"} if k % 3 == 0 else {})
            x["pop"].update({t: 10} if k % 6 == 0 else {})
        return {at.date() + dt.timedelta(days=i): to_fc(at.date() + dt.timedelta(days=i), [x]) for i in (0, 1)}

    def ten_min(self, date, upto):
        t0 = dt.datetime.combine(date, dt.time())
        return {t: (1.0 if t.hour == 13 else 0.0, 5) for t in (t0 + dt.timedelta(minutes=10 * k) for k in range(1, 145)) if t <= upto}


class TestJmaHome(unittest.TestCase):
    """気象庁の予報で動く家: 画面用に発表そのものを付け、降り出しは「予報」と言わない。"""

    def test_events_and_message(self):
        cfg = rw.load_real("family")
        cfg["ideal"]["elec_month_yen_baseline"] = 9000
        at = dt.datetime(2026, 6, 15, 0, 5)                   # 月曜。外に干す日
        home = ClockHome(cfg, LiveWeather(cfg, at, source=Jma(), ndays=12), "home-s1-d165-clock-j", 1)
        home.warm_up()
        home.at = at
        home.lw._see(home.clock(), at)
        store, ctrl = Store(), LiveController(home.run_id)
        while not home.finished and home.h.m < 1080:
            at += dt.timedelta(minutes=5)
            home.tick(at)
            store.add(home.run_id, home.outbox)
            home.outbox = []
            ctrl.poll(store)
            for r in store.recs_for(home.run_id, home.next_rec):
                home.take(r)
        fc = [e["payload"] for e in store.ev[home.run_id] if e["event_type"].startswith("forecast")]
        self.assertTrue(all("nowcast" not in p and p["jma"]["text"] == "くもり" and p["jma"]["pop"][0] == [0, 6, 10] for p in fc))
        self.assertEqual(sum(p["observed"] for p in fc), 1)
        raw = [e["payload"] for e in store.ev[home.run_id] if e["event_type"] == "observation"]
        self.assertEqual([p["observed_at"] for p in raw], [f"2026-06-15T{k // 6:02d}:{k % 6 * 10:02d}:00+09:00" for k in range(1, 109)])    # 18:00 まで、1回ずつ
        self.assertTrue(all(p["observed_at"] <= p["seen_at"] for p in raw))
        self.assertEqual(sum(p["rain_mm_10m"] > 0 for p in raw), 6)
        rain = [r for r in store.recs if r["scene"] == "rain"]
        self.assertEqual(len(rain), 1)
        self.assertTrue(rain[0]["message"].startswith("予報になかった雨が降り出した。"), rain[0]["message"])


class TestSchedule(unittest.TestCase):
    """予定で起動されたとき、終わった家のあとに新しい家を始めない。読めない保存を捨てて始め直さない。"""

    def _run(self, folder):
        from homeos_live.clock_home import Runner, Saver
        logs = []

        class K:
            def mgmt(self, csl):
                logs.append(csl)

            def query(self, csl):
                return []
        r = Runner(K(), None, Saver(folder, cloudpickle))
        r.turn.sleep = lambda s: None
        r.run(lambda: self.fail("新しい家を始めてしまった"), 1)
        return "".join(logs)

    def test_finished_home_is_not_restarted(self):
        with tempfile.TemporaryDirectory() as d:
            home = cloudpickle.loads(cloudpickle.dumps(TestClock.home if hasattr(TestClock, "home") else live(0)[0]))
            home.outbox, home.rows_out = [], []
            (Path(d) / "home_1.pkl").write_bytes(cloudpickle.dumps(home))
            self.assertIn("もう終わっている", self._run(d))

    def test_unreadable_save_stops(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "home_0.pkl").write_bytes(b"broken")
            with self.assertRaises(RuntimeError):
                self._run(d)


class TestReplay(unittest.TestCase):
    def test_ledger_of_fake_weather_run(self):
        from tests.test_live import live_run
        _, store, _ = live_run(247, 1)
        rows = ledger_rows("home-family-s1-d247-test", {(r["scene"], r["day"], r["minute"]): r for r in store.recs})
        self.assertEqual([r["seq"] for r in sorted(rows, key=lambda r: r["seq"])], [r["seq"] for r in store.recs])


if __name__ == "__main__":
    unittest.main()

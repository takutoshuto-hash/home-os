"""ライブの1日（homeos_live）のテスト。Fabric は使わない。

  cd E:\\claude\\career\\02_作業中\\fabric-contest\\homeos_fabric
  python -m unittest discover -s tests -t .
"""
import base64
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import homeos_live  # noqa: E402,F401
from homeos.config import load, load_household  # noqa: E402
from homeos.engine import recommend  # noqa: E402
from homeos.house import score_of  # noqa: E402
from homeos.world import World  # noqa: E402
from homeos.year import run as year_run  # noqa: E402

from homeos_live import snapshot  # noqa: E402
from homeos_live.controller import LiveController, LocalStore  # noqa: E402
from homeos_live.home import LiveHome  # noqa: E402
from homeos_live.triggers import local_triggers  # noqa: E402

CFG = load()
WORLD = World.generate(CFG, seed=1, ndays=365)


def live_run(day0, ndays, store_cls=LocalStore, seed=1, world=WORLD, household="family"):
    cfg = load_household(household)
    if household != "family":
        world = World.generate(cfg, seed=seed, ndays=365)
    home = LiveHome(cfg, world, seed, day0, ndays, f"home-{household}-s{seed}-d{day0}-test")
    store = store_cls()
    ctrl = LiveController(home.run_id)
    store.add(home.run_id, [home.warm_up()])
    evs_all = []
    while not home.finished:
        evs = home.step()
        evs_all.extend(evs)
        store.add(home.run_id, evs)
        for _ in range(3):                 # 遅れて届く置き場でも、そろうまで待てば同じになる
            for row in ctrl.poll(store):
                home.apply(row)
            if not home.pending:
                break
            store.release()
        assert not home.pending, home.pending
    return home, store, evs_all


class DelayedStore(LocalStore):
    """届く順番がばらばらで、house_state だけ先に届く置き場（Eventstream → Eventhouse の遅れのまね）。"""

    def __init__(self):
        super().__init__()
        self.held = []
        self.rng = random.Random(7)

    def add(self, run_id, evs):
        evs = list(evs)
        self.rng.shuffle(evs)
        now, later = [], []
        for e in evs:
            (later if e["event_type"] not in ("house_state", "run_start", "meter") and self.rng.random() < 0.5 else now).append(e)
        super().add(run_id, now)
        self.held.extend((run_id, e) for e in later)

    def release(self):
        for run_id, e in self.held:
            super().add(run_id, [e])
        self.held = []


class TestSnapshot(unittest.TestCase):
    def test_same_recommendation_from_snapshot(self):
        """写し（見えていることだけ）から戻した家でも、元の家と同じ勧め・同じ点数の並びになる（40日分の全場面）。"""
        n = [0]

        def on_rec(h, sc, rec):
            st = json.loads(json.dumps(snapshot.house_state(h), ensure_ascii=False))
            r2 = recommend(snapshot.restore(st, CFG), sc, seed=0)
            self.assertEqual((r2["chosen"], r2["gain_yen"], r2["win_rate"]), (rec["chosen"], rec["gain_yen"], rec["win_rate"]))
            self.assertEqual([o["score"] for o in r2["options"]], [o["score"] for o in rec["options"]])
            n[0] += 1
        year_run(CFG, WORLD, "homeos", 40, on_rec=on_rec)
        self.assertGreater(n[0], 40)

    def test_snapshot_hides_truth(self):
        """写しには、まだ起きていない本当のこと（先の天気・帰宅時刻・まだ呼ばれていない発熱・日持ち）が入らない。"""
        d = next(i for i in range(365) if WORLD.day(i).fever and WORLD.day(i).fever["first"])
        fv = WORLD.day(d).fever
        h, _ = year_run(CFG, WORLD, "baseline", d, daily=False)
        h.run_until(d, fv["call"] - 60)
        st = snapshot.house_state(h)
        today = snapshot.dec(st["world"]["days"][str(d)])
        self.assertIsNone(today["fever"])                                   # 呼び出しの前
        self.assertTrue(all(x is None for x in today["rain"][h.m // 60 + 1:]))
        self.assertTrue(all(k <= h.m for k in today["fc"]))
        self.assertIsNone(today["surprise"])
        self.assertIsNone(today["spoil"])
        self.assertIsNone(today["kind"])                                    # 今日の天気の種類（12/15 エンジン修正後は渡さない）
        if WORLD.day(d).husband_return > h.m:
            self.assertEqual(today["husband_return"], snapshot.FUTURE)
        tomorrow = snapshot.dec(st["world"]["days"][str(d + 1)])
        self.assertIsNone(tomorrow["cloud"])
        self.assertEqual(tomorrow["fc"], {})                                # 17時より前
        self.assertNotIn("tot", st)
        json.dumps(st)


class TestLiveDay(unittest.TestCase):
    def test_live_matches_year_run(self):
        """ライブの流れ（家 → イベント → 見張り役 → 司令塔 → 勧め → 家）で、1年を回す道具と同じ点数・同じ行動になる。"""
        home, store, _ = live_run(240, 10)
        ref, log = year_run(CFG, WORLD, "homeos", 250)
        for d in range(240, 250):
            self.assertAlmostEqual(score_of(CFG, home.h.day_rows[d]), score_of(CFG, ref.day_rows[d]), places=6)
        mine = [(r["day"], r["minute"], r["scene"], r["chosen"]) for r in home.applied]
        theirs = [(e["day"], int(e["time"][:2]) * 60 + int(e["time"][3:]), e["scene"], e["action"]) for e in log if e["day"] >= 240]
        self.assertEqual(mine, theirs)
        self.assertGreaterEqual(len({r["scene"] for r in home.applied}), 3)
        self.assertTrue(all(r["message"] and len(r["options"]) >= 2 for r in store.recs))

    def test_single_and_elderly(self):
        """独身・老夫婦でも、ライブの流れが year.run と同じ点数・同じ行動になる（その家だけの場面: 飲み会・来客）。"""
        for hh, d0, scene in (("single", 288, "drink"), ("elderly", 210, "guests")):
            home, store, evs = live_run(d0, 8, household=hh)
            cfg = load_household(hh)
            ref, log = year_run(cfg, World.generate(cfg, seed=1, ndays=365), "homeos", d0 + 8)
            for d in range(d0, d0 + 8):
                self.assertAlmostEqual(score_of(cfg, home.h.day_rows[d]), score_of(cfg, ref.day_rows[d]), places=6, msg=(hh, d))
            mine = [(r["day"], r["minute"], r["scene"], r["chosen"]) for r in home.applied]
            theirs = [(e["day"], int(e["time"][:2]) * 60 + int(e["time"][3:]), e["scene"], e["action"])
                      for e in log if e["day"] >= d0]
            self.assertEqual(mine, theirs, hh)
            self.assertIn(scene, {r["scene"] for r in home.applied}, hh)
            self.assertNotIn("daily", {r["scene"] for r in home.applied}, hh)     # 蓄電池がない家は「今日の段取り」なし
            self.assertEqual(store.run_info(home.run_id)["household"], hh)

    def test_out_of_order_arrival(self):
        """イベントの届く順番がばらばらで、一部が遅れても、そろうまで待つので同じ判断になる。"""
        home_a, _, _ = live_run(245, 4)
        home_b, _, _ = live_run(245, 4, DelayedStore)
        self.assertEqual([(r["day"], r["minute"], r["chosen"]) for r in home_a.applied],
                         [(r["day"], r["minute"], r["chosen"]) for r in home_b.applied])
        self.assertEqual(home_a.h.day_rows[-1], home_b.h.day_rows[-1])

    def test_triggers_cover_scenes(self):
        """KQL と同じ規則のきっかけの候補が、場面になった5分をすべて含む（候補にない5分は見なくてよい）。"""
        home, store, evs = live_run(0, 30)
        trig_t = {r["t"] for r in local_triggers(evs)}
        for r in home.applied:
            self.assertIn(home.t_of(r["day"], r["minute"]), trig_t)
        # 候補は絞れている（見えていることが出た5分のうち一部だけ）
        steps = {e["occurred_at"] for e in evs if e["event_type"] == "house_state"}
        self.assertLess(len(trig_t), len(steps))

    def test_events_shape(self):
        """送るイベントは小さい版の表 events の列（run_id・event_id・event_type・occurred_at・payload・ingested_at）を持つ。"""
        _, _, evs = live_run(247, 1)
        for e in evs:
            for k in ("run_id", "event_id", "event_type", "occurred_at", "payload", "ingested_at"):
                self.assertIn(k, e)
            self.assertLess(len(json.dumps(e, ensure_ascii=False).encode()), 200_000)   # Event Hubs の1件の上限（1MB）より十分小さい
        ids = [e["event_id"] for e in evs]
        self.assertEqual(ids, sorted(ids))
        self.assertTrue(any(e["event_type"] == "meter" for e in evs))


class TestNotebook(unittest.TestCase):
    def test_notebook_package_runs_alone(self):
        """ノートブックに埋め込んだ中身だけで（../homeos なしで）司令塔が動く。"""
        sys.path.insert(0, str(ROOT / "notebook"))
        from build import build
        nb = build("https://example.invalid")
        src = "".join(nb["cells"][1]["source"])
        files = json.loads(src.split("FILES = ", 1)[1].split("\n", 1)[0])
        self.assertIn("homeos/family.json", files)
        self.assertIn("homeos_live/controller.py", files)
        for c in nb["cells"]:
            compile("".join(c["source"]), "cell", "exec")
        with tempfile.TemporaryDirectory() as tmp:
            for name, b in files.items():
                p = Path(tmp, "hl", name)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(base64.b64decode(b))
            code = ("import sys; sys.path.insert(0, sys.argv[1]);"
                    "from homeos_live.controller import LiveController, LocalStore;"
                    "from homeos_live.home import LiveHome;"
                    "from homeos.config import load; from homeos.world import World;"
                    "import homeos; assert all(p.startswith(sys.argv[1]) for p in homeos.__path__), list(homeos.__path__);"
                    "cfg=load(); w=World.generate(cfg, seed=1, ndays=365);"
                    "h=LiveHome(cfg, w, 1, 16, 1, 'home-s1-d16-nb'); s=LocalStore(); c=LiveController(h.run_id);"
                    "s.add(h.run_id,[h.warm_up()])\n"
                    "while not h.finished:\n"
                    "    s.add(h.run_id, h.step())\n"
                    "    [h.apply(r) for r in c.poll(s)]\n"
                    "print(len(s.recs))")
            env = dict(os.environ, PYTHONIOENCODING="utf-8")
            r = subprocess.run([sys.executable, "-I", "-c", code, str(Path(tmp, "hl"))],
                               capture_output=True, text=True, encoding="utf-8", env=env, cwd=tmp)
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            self.assertGreaterEqual(int(r.stdout.strip().splitlines()[-1]), 3)


class TestPlan(unittest.TestCase):
    """筋書き（家族会議・ボタン）どおりに通す口（live_day.py --plan、homeos_live/week_home.py）。Fabric は使わない。"""

    def test_meeting_and_button(self):
        import json
        import tempfile
        import live_day
        plan = {"household": "family", "seed": 5, "day": 52, "days": 2,
                "meetings": [{"day": 0, "time": "10:00", "from_in_days": 1, "form": {"priority": "family_time", "habit": "", "extra": "1000", "easy": "2"}}],
                "press": [{"day": 1, "time": "16:00", "button": "sale"}, {"day": 1, "time": "16:10", "button": "drink"}]}
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "plan.json"
            p.write_text(json.dumps(plan), encoding="utf-8")
            live_day.main(["--plan", str(p), "--local", "--tag", "t", "--out", d])
            out = json.loads((Path(d) / "local_family_s5_d52_t.json").read_text(encoding="utf-8"))
        self.assertEqual([n["what"] for n in out["notes"]], ["meeting", "press", "press"])
        self.assertTrue(out["notes"][0]["ok"])
        self.assertEqual(out["notes"][0]["from_day"], 53)
        self.assertEqual(out["notes"][2]["why"], "このボタンは使えません")
        scenes = [(r["day"], r["scene"]) for r in out["recs"]]
        self.assertIn((53, "food_sale"), scenes)                         # 押した特売の場面に、勧めが来て家に入った
        self.assertIn((53, "late_mama"), scenes)
        after = [r for r in out["recs"] if r["day"] == 53 and r["scene"] in ("late", "late_mama")]
        self.assertTrue(after and all((r["context"].get("policy") or {}).get("priority") == "family_time" for r in after))
        self.assertTrue(all((r["context"].get("policy") is None) for r in out["recs"] if r["day"] == 52))
        self.assertEqual(len(out["applied"]), len(out["recs"]))


if __name__ == "__main__":
    unittest.main()

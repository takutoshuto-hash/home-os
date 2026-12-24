"""知識の表（lakehouse/knowledge.py）: 同じ天気・予定どうしの差か、言い切ってよいときだけ言い切るか。"""
import sys
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lakehouse"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "homeos"))
import knowledge as k  # noqa: E402

JA = {"shop": ("買い物（週）", {"4": "4回", "2": "2回"})}


def runs(food_diff, chore=0.0, seeds=10):
    rows = []
    for s in range(seeds):
        u = {"study": "one_habit", "weather": "2025", "seed": s, "shop": 4, "habit": "usual", "value": "", "food_yen_month": 100000 + 5000 * s, "chore_min_day": 240.0}
        rows += [u, {**u, "habit": "shop", "value": "2", "shop": 2, "food_yen_month": u["food_yen_month"] + food_diff[s], "chore_min_day": 240.0 + chore}]
    return pd.DataFrame(rows)


class TestKnowledge(unittest.TestCase):
    def effect(self, *a):
        return {r["item"]: r for r in k.one_habit(runs(*a), JA)}

    def test_pairs_and_both_signs(self):
        r = self.effect([-3000 - i for i in range(10)], 5)
        self.assertEqual((r["food_yen_month"]["diff"], r["food_yen_month"]["effect"], r["food_yen_month"]["n_same"]), (-3004.5, "良くなる", 10))
        self.assertEqual(r["chore_min_day"]["effect"], "悪くなる")          # 悪くなった数字も載る
        self.assertEqual(r["food_yen_month"]["to_ja"], "2回")

    def test_does_not_overclaim(self):
        self.assertEqual(self.effect([-3000] * 9 + [500])["food_yen_month"]["effect"], "良くなる")
        self.assertEqual(self.effect([-3000] * 8 + [500] * 2)["food_yen_month"]["effect"], "はっきりしない")
        self.assertEqual(self.effect([-90] * 10)["food_yen_month"]["effect"], "ほとんど変わらない")

    def test_needs_its_pair(self):
        r = runs([-1] * 10)
        with self.assertRaises(ValueError):
            k.one_habit(r[~((r["habit"] == "usual") & (r["seed"] == 3))], JA)

    def test_same_pick_as_the_engine_side(self):
        """会議で勧める習慣が、担当2の pick_habit と同じになる。お金が増えすぎる習慣は選ばない。"""
        import random
        from homeos.knowledge_runs import TARGETS, pick_habit
        ja = {h: (h, {str(v): str(v) for v in range(9)}) for h in "abcd"}
        n = 0
        for case in range(40):
            rng, rows = random.Random(case), []
            eff = {h: {c: rng.gauss(0, w) for c, w in (("kid_short_min_week", 40), ("no_relaxed_cook_week", 1), ("money_yen_week", 1500), ("after21_min_week", 40))} for h in "abcd"}
            for s in range(10):
                u = {"study": "one_habit", "weather": "2025", "seed": s, "habit": "usual", "value": "", **{h: 0 for h in "abcd"}, **{c: 1000.0 for c in k.TARGETS}}
                rows += [u] + [{**u, "habit": h, "value": "1", **{c: 1000 + d + rng.gauss(0, abs(d) / 2) for c, d in e.items()}} for h, e in eff.items()]
            mine = {r["pick_for"]: r["topic"] for r in k.one_habit(pd.DataFrame(rows), ja) if r["pick_for"]}
            theirs = {p: pick_habit(rows, p)["habit"] for p in TARGETS}
            self.assertEqual(mine, {p: h for p, h in theirs.items() if h})
            n += len(mine)
        self.assertGreater(n, 20)


if __name__ == "__main__":
    unittest.main()

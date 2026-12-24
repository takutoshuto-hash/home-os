"""秒数の集計（live_clock/seconds.py）の決まりのテスト。Fabric は使わない。"""
import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "live_clock"))
import seconds  # noqa: E402

T = dt.datetime(2026, 12, 20, 9, 0)


def at(sec):
    return T + dt.timedelta(seconds=sec)


class TestSeconds(unittest.TestCase):
    def test_percentile_is_a_measured_value(self):
        self.assertIn("まん中 10.5秒　遅いほうの5% 19.0秒　最大 20.0秒　20回", seconds.stats(range(1, 21)))

    def test_reasons(self):
        four = [{"run": "r", "received": at(s), "took": True} for s in (10, 20, 30, 40)]
        beats = [at(60 * i) for i in range(-5, 10)]
        p = {"id": "x", "run": "r", "pressed": at(50), "received": at(301)}
        self.assertEqual(seconds.reason(p, four, beats), "quota")
        self.assertIsNone(seconds.reason(p, four[:3], beats))                                     # 枠が空いていたのに遅い → Fabric の遅れとして残す
        self.assertEqual(seconds.reason(p, four[:3], [b for b in beats if not at(30) < b < at(290)]), "stopped")
        self.assertIsNone(seconds.reason({**p, "received": at(80)}, four, beats))

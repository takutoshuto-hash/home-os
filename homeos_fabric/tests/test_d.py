"""D（家全体＋選び直す）の実演が、6つの家の本番の D と同じになるか。HOMEOS_ENGINE=d のときだけ動く（エンジン 00720da）。

  set HOMEOS_ENGINE=d && python -m unittest tests.test_d
司令塔は手元（LocalStore・遅れゼロ）。家の写しから選んだ勧めが、6つの家（本当の家で選んだもの）と同じか、毎日の記録が同じかを見る。
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import homeos_live  # noqa: E402


@unittest.skipUnless(homeos_live.D, "HOMEOS_ENGINE=d のときだけ")
class TestD(unittest.TestCase):
    def test_two_days_match_six_homes(self):
        import live_day
        from homeos_live.d_home import check_six
        seen = {}
        orig = live_day.report

        def keep(home, world, res, a):
            seen["c"] = check_six(home)
            seen["n"] = len(home.applied)
            return orig(home, world, res, a)
        live_day.report = keep
        try:
            with tempfile.TemporaryDirectory() as out:          # 9/18〜19: 発熱・ママの遅い帰り・予報が変わった（5件）
                live_day.main(["--d", "2025,21,1000", "--day", "260", "--days", "2", "--local", "--tag", "t", "--out", out])
        finally:
            live_day.report = orig
        self.assertGreaterEqual(seen["n"], 4)
        self.assertTrue(seen["c"]["actions_match"], seen["c"])
        self.assertTrue(seen["c"]["days_match"], seen["c"]["days_diff"])


if __name__ == "__main__":
    os.environ.setdefault("HOMEOS_ENGINE", "d")
    unittest.main()

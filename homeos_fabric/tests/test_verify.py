"""一致の確かめ（homeos_live/verify.py）が、違いを見落とさないこと。Fabric は使わない。"""
import copy
import json
import unittest

from tests.test_live import live_run
from homeos_live import verify


class TestVerify(unittest.TestCase):
    def test_finds_every_difference(self):
        home, store, _ = live_run(247, 1)
        live = {(r["scene"], r["day"], r["minute"]): json.loads(json.dumps(r, default=str)) for r in store.recs}
        mine = verify.local_recs(home.run_id, store.ev[home.run_id], as_is=True)
        self.assertGreater(len(live), 2)
        self.assertEqual(verify.compare(live, mine), [])
        k = next(iter(live))
        x = copy.deepcopy(live)
        x[k]["options"][-1]["period"]["food_yen"] += 0.1
        self.assertEqual(verify.compare(x, mine), [(k, ["options"])])
        del x[k]
        self.assertEqual(verify.compare(x, mine), [(k, ["Fabric にない"])])
        self.assertEqual(verify.compare(live, {a: b for a, b in mine.items() if a != k}), [(k, ["手元にない"])])

    def test_old_sum(self):
        self.assertEqual(verify.sum_311([0.1] * 10), 0.1 + 0.1 + 0.1 + 0.1 + 0.1 + 0.1 + 0.1 + 0.1 + 0.1 + 0.1)
        self.assertEqual(verify.sum_311([[1], [2]], []), [1, 2])


class TestToken(unittest.TestCase):
    """鍵が途中で切れても、その場で取り直して1回だけ送り直す。"""

    def _post(self, good):
        from unittest import mock
        from homeos_live import fabric_loop as f
        sent, toks = [], iter(["old", "new", "new2"])

        def post(url, json, headers, timeout):
            sent.append(headers["Authorization"][7:])
            return mock.Mock(status_code=200 if sent[-1] in good else 401, text="", json=lambda: {"ok": 1})
        with mock.patch.object(f.requests, "post", post):
            k = f.KustoRest("https://x", "db", lambda: next(toks))
            try:
                return k._post("/p", "q"), sent
            except RuntimeError:
                return None, sent

    def test_expired_token_is_replaced(self):
        self.assertEqual(self._post({"new"}), ({"ok": 1}, ["old", "new"]))
        self.assertEqual(self._post({"old"}), ({"ok": 1}, ["old"]))
        self.assertEqual(self._post(set()), (None, ["old", "new"]))            # 何度も送り続けない


class TestBusy(unittest.TestCase):
    """429（throttling）は、2・4・8秒あけて3回まで送り直す。ほかの失敗は送り直さない。"""

    def _post(self, codes):
        from unittest import mock
        from homeos_live import fabric_loop as f
        codes, sent, waits = iter(codes), [], []

        def post(url, json, headers, timeout):
            sent.append(1)
            return mock.Mock(status_code=next(codes), text="busy", json=lambda: {"ok": 1})
        with mock.patch.object(f.requests, "post", post), mock.patch.object(f.time, "sleep", waits.append):
            k = f.KustoRest("https://x", "db", lambda: "tok")
            try:
                return k._post("/p", "q"), len(sent), waits
            except RuntimeError as e:
                return str(e)[:7], len(sent), waits

    def test_retry_on_429(self):
        self.assertEqual(self._post([429, 429, 200]), ({"ok": 1}, 3, [2, 4]))
        self.assertEqual(self._post([429] * 5), ("/p 429:", 4, [2, 4, 8]))     # 断られ続けたら、4回で上げる
        self.assertEqual(self._post([500, 200]), ("/p 500:", 1, []))
        self.assertEqual(self._post([401, 429, 200]), ({"ok": 1}, 3, [2]))


class TestEngine(unittest.TestCase):
    """ライブと照合は、固定した版のエンジン（homeos_live.ENGINE）を使う。作業中の ../homeos の変更は入らない。"""

    def test_pinned_engine_is_used_and_packed(self):
        import base64
        import subprocess
        import sys
        from pathlib import Path
        import homeos
        import homeos_live
        sys.path.insert(0, str(Path(homeos_live.__file__).resolve().parents[1] / "notebook"))
        from build import packed
        pin = homeos_live.engine_dir()
        self.assertEqual([Path(p) for p in homeos.__path__][0], pin / "homeos")
        repo = Path(homeos_live.__file__).resolve().parents[2]
        files = packed()
        names = [n for n in subprocess.run(["git", "ls-tree", "-z", "--name-only", homeos_live.ENGINE, "homeos/homeos/"], cwd=repo,
                                           capture_output=True, text=True, encoding="utf-8", check=True).stdout.split("\0") if n.endswith((".py", ".json"))]
        self.assertEqual(sorted(k for k in files if k.startswith("homeos/")), sorted("homeos/" + Path(n).name for n in names))
        for n in names:
            want = subprocess.run(["git", "show", f"{homeos_live.ENGINE}:./{n}"], cwd=repo, capture_output=True, check=True).stdout
            self.assertEqual(base64.b64decode(files["homeos/" + Path(n).name]), want, n)
        from homeos import real_weather
        self.assertTrue(real_weather.OBS.exists())             # 天気の CSV は、いつもの research/data を読む

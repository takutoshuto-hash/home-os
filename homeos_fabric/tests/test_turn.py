"""同じ役目のノートブックが二重に動かないこと（homeos_live/turn.py）と、家の Runner の順番。Fabric は使わない。

時計を手で進め、いくつものノートブックを1つの時間の上で混ぜて動かす。
"""
import heapq
import random
import unittest

from homeos_live.turn import STALE, Lost, Turn


class World:
    """印の表と時計。put は、書いてから見えるまでに lag 秒かかる。"""

    def __init__(self, seed=0, fail=0.0):
        self.t, self.rows_, self.rng, self.fail = 1e6, [], random.Random(seed), fail

    def busy(self):
        """fail の割合で、Eventhouse が throttling で断ったことにする。"""
        if self.fail and self.rng.random() < self.fail:
            raise RuntimeError("/v1/rest/mgmt 429: Request is denied due to throttling")

    def board(self):
        w = self

        class B:
            def put(self, kind, me):
                w.busy()
                w.rows_.append((w.t, w.t + w.rng.uniform(0.1, 3), kind, me))

            def rows(self):
                w.busy()
                out = {}
                for at, vis, kind, me in sorted(w.rows_):
                    if vis <= w.t:
                        f = out[me]["first"] if me in out else at
                        out[me] = {"me": me, "kind_": kind, "at": at, "first": f}
                return [{"me": r["me"], "kind_": r["kind_"], "age": w.t - r["at"], "first_age": w.t - r["first"]} for r in out.values()]
        return B()


def simulate(starts, crash=None, freeze=None, end=4000, seed=0, fail=0.0, beats=None):
    """starts: 起動の秒。crash: {番号: 秒} そこで黙って止まる。freeze: {番号: (秒, 長さ)} 固まってから戻る。→ [(番号, 動き始め, 終わり)]
    greenlet の代わりに、1つずつスレッドで動かし、眠るところで交代する。"""
    import threading
    w = World(seed, fail)
    base, crash, freeze = w.t, crash or {}, freeze or {}
    q, spans, go, back = [], {}, {}, threading.Semaphore(0)
    n = [0]

    class Dead(BaseException):
        pass

    def body(i):
        go[i].acquire()

        def sleep(s):
            wake = w.t + s
            if i in freeze and w.t <= base + freeze[i][0] < wake:
                wake = base + sum(freeze[i])
            n[0] += 1
            heapq.heappush(q, (wake, n[0], i))
            back.release()
            go[i].acquire()
            if i in crash and w.t >= base + crash[i] or w.t >= base + end:
                if i in spans and spans[i][1] is None:
                    spans[i][1] = w.t - base
                raise Dead
        try:
            turn = Turn(w.board(), clock=lambda: w.t, sleep=sleep)
            turn.me = f"n{i}"
            if turn.take():
                spans[i] = [w.t - base, None]
                while True:
                    try:
                        turn.hold()
                    except Lost:
                        spans[i][1] = w.t - base
                        break
                    except RuntimeError:
                        pass                          # 動いている間の失敗は、家・司令塔のループが記録して続ける
                    if beats is not None:
                        beats.setdefault(i, []).append(turn.last)
                    sleep(2)
        except Dead:
            pass
        done.add(i)
        back.release()
    done = set()
    for i, s in enumerate(starts):
        go[i] = threading.Semaphore(0)
        threading.Thread(target=body, args=(i,), daemon=True).start()
        n[0] += 1
        heapq.heappush(q, (base + s, n[0], i))
    while q:
        t, _, i = heapq.heappop(q)
        w.t = max(w.t, t)
        go[i].release()
        back.acquire()
    return [(i, *v) for i, v in sorted(spans.items())]


class TestTurn(unittest.TestCase):
    def test_schedule_does_nothing_while_running(self):
        self.assertEqual([s[0] for s in simulate([0, 1800, 3600], end=5000)], [0])

    def test_started_together_only_one_runs(self):
        for seed in range(30):
            r = simulate([0, random.Random(seed).uniform(0, 4), 1], end=600, seed=seed)
            self.assertEqual(len(r), 1, r)

    def test_takes_over_after_crash(self):
        r = simulate([0, 1800, 3600], crash={0: 1000}, end=5000)
        self.assertEqual([s[0] for s in r], [0, 1])
        self.assertLess(r[1][1], 1800 + 30)                  # 止まって STALE 秒を過ぎていれば、すぐ引き継ぐ

    def test_crash_just_before_schedule(self):
        r = simulate([0, 1800], crash={0: 1795}, end=5000)
        self.assertEqual([s[0] for s in r], [0, 1])
        self.assertGreater(r[1][1], 1795 + STALE - 70)
        self.assertLess(r[1][1], 1800 + STALE + 30)

    def test_frozen_one_gives_way(self):
        """固まっている間に引き継がれたら、戻ってきた古い方が終わる。重なるのは、戻った直後の確かめの間だけ。"""
        r = simulate([0, 1800], freeze={0: (1500, 900)}, end=5000)
        self.assertEqual([s[0] for s in r], [0, 1])
        self.assertAlmostEqual(r[0][2], 2400, delta=3)
        self.assertEqual(r[1][2], 5000)

    def test_frozen_without_successor_goes_on(self):
        r = simulate([0], freeze={0: (1000, 900)}, end=3000)
        self.assertEqual(r[0][2], 3000)


class TestBusy(unittest.TestCase):
    """Eventhouse が印の読み書きを断っても（throttling）、起動したばかりのノートブックが落ちない。12/21 に司令塔が30分止まった件。"""

    def test_take_survives_errors_at_start(self):
        class B:
            def __init__(self):
                self.n, self.rows_ = 0, []

            def put(self, kind, me):
                self.n += 1
                if self.n <= 2:
                    raise RuntimeError("429")
                self.rows_.append(kind)

            def rows(self):
                self.n += 1
                if self.n == 4:
                    raise RuntimeError("429")
                return []
        t = [0.0]
        turn = Turn(B(), clock=lambda: t[0], sleep=lambda s: t.__setitem__(0, t[0] + s))
        self.assertTrue(turn.take())
        self.assertEqual(turn.errors, 3)
        self.assertIn("claim", turn.b.rows_)

    def test_one_runs_and_takes_over_when_often_refused(self):
        for seed in range(10):
            r = simulate([0, 1800, 3600], crash={0: 1000}, end=5000, seed=seed, fail=0.3)
            self.assertEqual([s[0] for s in r], [0, 1], (seed, r))
            self.assertLess(r[1][1], 1800 + 120, (seed, r))       # 断られても、次の予定で引き継ぐ（前は落ちて30分あいた）

    def test_started_together_only_one_runs_when_refused(self):
        for seed in range(20):
            r = simulate([0, random.Random(seed).uniform(0, 4), 1], end=600, seed=seed, fail=0.3)
            self.assertEqual(len(r), 1, (seed, r))


class TestPhase(unittest.TestCase):
    """1分ごとの印は、役目ごとの秒（phase〜phase+30秒）に書く。家（0）と司令塔（30）がぶつからない。"""

    def beats(self, phase):
        class B:
            def put(self, kind, me):
                pass

            def rows(self):
                return []
        t = [1000.0 + phase * 0.37]
        turn = Turn(B(), clock=lambda: t[0], sleep=lambda s: t.__setitem__(0, t[0] + s), phase=phase)
        turn.take()
        out = []
        for _ in range(3000):
            t[0] += 1.3
            last = turn.last
            turn.hold()
            if turn.last != last:
                out.append(turn.last)
        return out

    def test_beats_in_own_half_minute(self):
        for phase in (0, 30):
            b = self.beats(phase)
            gaps = [y - x for x, y in zip(b, b[1:])]
            self.assertGreater(len(b), 40)
            self.assertTrue(all((x - phase) % 60 < 30 for x in b[1:]), phase)
            self.assertLessEqual(max(gaps), 90 + 1.3)        # 90秒＋見る間隔まで。STALE（150秒）より十分短い
            self.assertGreaterEqual(min(gaps), 60)


if __name__ == "__main__":
    unittest.main()

"""同じ役目のノートブックを、いつも1つだけ動かすための順番の決まり。

予定で30分ごとに起動されても、動いているものがあれば、あとから来た方が何もせずに終わる。記録の表（home_log・controller_log）に残す印だけで決める。
  claim … 起動した。順番を待っている　　beat … 動いている（1分ごと）　　stop … 終わった
  1 動いているものの新しい印が増えたら、生きているので、あとから来た方が終わる。
  2 印が STALE 秒とだえたら、止まったとみなして引き継ぐ。
  3 同時に起動したら、先に claim を書いた方だけが動く。
  4 動いている間も1分ごとに見る。もう1つ動いていたら、あとから来た方が終わる。
  5 自分が STALE 秒近く固まっていて、その間に引き継がれていたら、自分が終わる（古い家で上書きしないため）。
  6 起動したばかりで印の読み書きに失敗しても、落ちずに10秒あけて見直す（12/21 に、引き継ぐはずの司令塔が throttling で落ち、30分止まった）。
  7 1分ごとの印は、役目ごとに書く秒をずらす（phase）。家と司令塔の印がぶつからないように。
"""
from __future__ import annotations

import time
import uuid

STALE = 150


class Lost(Exception):
    """ほかのノートブックに順番を渡した。何も書かずに終わること。"""


class KustoBoard:
    """印を書く表。時刻はどれも Eventhouse の時計。"""

    def __init__(self, k, table: str):
        self.k, self.table = k, table

    def put(self, kind: str, me: str):
        self.k.mgmt(f".set-or-append {self.table} <| print at_utc = now(), log_kind = '{kind}', detail = '{me}'")

    def rows(self) -> list[dict]:
        """ノートブックごとに: 最後の印・その古さ（秒）・最初の印の古さ（秒）。"""
        return self.k.query(f"{self.table} | where at_utc > ago(2d) and log_kind in ('claim', 'beat', 'stop')"
                            " | summarize t_first = min(at_utc), arg_max(at_utc, log_kind) by me = detail | where at_utc > ago(10m)"
                            " | project me, kind_ = log_kind, age = (now() - at_utc) / 1s, first_age = (now() - t_first) / 1s")


class Turn:
    def __init__(self, board, clock=time.time, sleep=time.sleep, phase: float = 0.0):
        """phase: 1分ごとの印を書く秒（分の中の phase〜phase+30秒に書く）。家は0、司令塔は30。"""
        self.b, self.clock, self.sleep, self.phase = board, clock, sleep, phase
        self.me, self.last = uuid.uuid4().hex[:8], 0.0
        self.errors = 0                               # take() の中で失敗して見直した回数

    def _try(self, f, *a):
        """印の読み書きを1回試す。→ (できたか, 返したもの)。失敗しても上げない（起動したばかりで落ちないため）。"""
        try:
            return True, f(*a)
        except Exception:
            self.errors += 1
            return False, None

    def _look(self):
        rows = {r["me"]: r for r in self.b.rows()}
        mine = rows.pop(self.me, {"first_age": 0.0})
        live = [r for r in rows.values() if r["kind_"] != "stop" and r["age"] < STALE]
        return [r for r in live if r["kind_"] == "beat"], [r for r in live if r["kind_"] == "claim"], mine["first_age"]

    def _older(self, r, my_age) -> bool:
        return (r["first_age"], r["me"]) > (my_age, self.me)

    def take(self) -> bool:
        """動いてよければ True。ほかが生きていれば、印を消して False。"""
        claimed = self._try(self.b.put, "claim", self.me)[0]
        self.sleep(8)                                 # 同時に起動した相手の claim が見えるのを待つ
        seen = None                                   # 動いているものの、最後の印の時刻（自分の時計に直したもの）
        t_claim = t0 = self.clock()
        while self.clock() - t0 < STALE + 120:
            if not claimed:                           # claim が書けていなければ、ほかから見えないので先に書く
                claimed = self._try(self.b.put, "claim", self.me)[0]
                t_claim = self.clock()
                self.sleep(10)
                continue
            ok, looked = self._try(self._look)
            if not ok:
                self.sleep(10)
                continue
            running, claims, my_age = looked
            if running:
                newest = self.clock() - min(r["age"] for r in running)
                if seen is not None and newest > seen + 5:
                    break                             # 印が増えた。生きている
                seen = newest if seen is None else seen
            elif not any(self._older(r, my_age) for r in claims):
                if self._try(self.b.put, "beat", self.me)[0]:
                    self.last = self.clock()
                    return True
            if self.clock() - t_claim > 60:
                self._try(self.b.put, "claim", self.me)
                t_claim = self.clock()
            self.sleep(10)
        self._try(self.b.put, "stop", self.me)
        return False

    def hold(self):
        """動いている間、何かを書く前に呼ぶ。1分ごとに印を残す。順番を失っていたら Lost。"""
        gap = self.clock() - self.last
        if gap < 60 or gap < 90 and (self.clock() - self.phase) % 60 >= 30:
            return                                    # 1分たっても、自分の秒（phase〜+30秒）まで待つ。90秒を超えたら待たない
        running, _, my_age = self._look()
        if running and (gap > STALE - 20 or any(self._older(r, my_age) for r in running)):
            self.b.put("stop", self.me)
            raise Lost(self.me)
        self.b.put("beat", self.me)
        self.last = self.clock()

    def done(self):
        self.b.put("stop", self.me)

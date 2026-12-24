"""Fabric のノートブックで動かす司令塔のループ（手元の PC からも動かせる）。

小さい版（poc_small/homeos_small/fabric_loop.py）と同じ作り。Eventhouse を REST で読み書きする
（requests だけで動く。ノートブックに追加のライブラリは要らない）。
  - 新しい実行（run_id が home- で始まる）を見つけたら、LiveController を1つ作る
  - 2秒ごとに、各実行の SceneTriggers（KQL）を見て、そろった5分から勧めを recommendations_live に書く
  - すべての実行が終わり、新しい実行が来なくなったら終わる（最長 max_min 分）
"""
from __future__ import annotations

import json
import time
import traceback
from datetime import datetime, timezone

import requests

from .controller import LiveController
from .turn import KustoBoard, Lost, Turn

RUN_PREFIX = "home-"
REC_TABLE = "recommendations_live"


class KustoRest:
    def __init__(self, uri: str, db: str, token_fn):
        self.uri, self.db, self.token_fn = uri.rstrip("/"), db, token_fn
        self._tok, self._tok_at = None, 0.0

    BUSY_WAIT = (2, 4, 8)            # 429 のときに待つ秒（3回まで送り直す）

    def _post(self, path: str, csl: str) -> dict:
        """Fabric の getToken は、残りの短い鍵を返すことがある（12/15 に、30分ごとの取り直しの合間に切れて約4分止まった）。
        5分ごとに取り直し、それでも 401 なら、その場で取り直して1回だけ送り直す（401 は受け付けられていないので、二重にはならない）。
        429（throttling）は、数秒あけて送り直す。ライブ（12/20〜）では、試用の容量の Eventhouse が取り込みを同時に1つしか受けず、
        家と司令塔の1分ごとの印がぶつかって断られていた。429 も受け付けられていないので、送り直しても二重にはならない。"""
        waits = iter(self.BUSY_WAIT)
        renewed = False
        while True:
            if self._tok is None or time.time() - self._tok_at > 300:
                self._tok, self._tok_at = self.token_fn(), time.time()
            r = requests.post(self.uri + path, json={"db": self.db, "csl": csl},
                              headers={"Authorization": f"Bearer {self._tok}"}, timeout=60)
            if r.status_code == 401 and not renewed:
                renewed, self._tok = True, None
                continue
            if r.status_code == 429:
                w = next(waits, None)
                if w is not None:
                    time.sleep(w)
                    continue
            break
        if r.status_code >= 400:
            raise RuntimeError(f"{path} {r.status_code}: {r.text[:400]}")
        return r.json()

    def query(self, csl: str) -> list[dict]:
        t = self._post("/v1/rest/query", csl)["Tables"][0]
        cols = [c["ColumnName"] for c in t["Columns"]]
        return [dict(zip(cols, row)) for row in t["Rows"]]

    def mgmt(self, csl: str):
        return self._post("/v1/rest/mgmt", csl)


def _lit(s: str) -> str:
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n").replace("\r", "") + "'"


def _dyn(v):
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


class FabricStore:
    def __init__(self, k: KustoRest, turn: Turn | None = None):
        self.k, self.turn = k, turn

    def run_info(self, run_id):
        rows = self.k.query(f"events | where run_id == {_lit(run_id)} and event_type == 'run_start' "
                            "| take 1 | project payload")
        return _dyn(rows[0]["payload"]) if rows else None

    def triggers(self, run_id, after_t=-1):
        return self.k.query(f"SceneTriggers({_lit(run_id)}) | where t > {int(after_t)} | project t, event_id, scene")

    def step_events(self, run_id, t):
        rows = self.k.query(f"events | where run_id == {_lit(run_id)} and occurred_at == {int(t)} "
                            "| summarize take_any(event_type, occurred_at, payload, ingested_at) by event_id")
        for r in rows:
            r["payload"] = _dyn(r["payload"])
            r["ingested_at"] = str(r["ingested_at"]) if r["ingested_at"] is not None else None
        return rows

    def ended(self, run_id):
        return self.k.query(f"events | where run_id == {_lit(run_id)} and event_type == 'run_end' | count")[0]["Count"] > 0

    def write(self, row):
        if self.turn:
            self.turn.hold()              # ほかの司令塔に引き継がれていたら、書かずに終わる
        j = json.dumps(row, ensure_ascii=False, default=str).replace("'", "''")
        self.k.mgmt(
            f".set-or-append {REC_TABLE} <| print d = parse_json(@'" + j + "') "
            "| project run_id = tostring(d.run_id), seq = tolong(d.seq), t = tolong(d.t), day = tolong(d.day), "
            "minute = tolong(d.minute), scene = tostring(d.scene), no = tolong(d.no), ['title'] = tostring(d['title']), "
            "trigger_event_id = tostring(d.trigger_event_id), trigger_sent_utc = todatetime(d.trigger_sent_utc), "
            "chosen = tostring(d.chosen), chosen_label = tostring(d.chosen_label), changed = tobool(d.changed), "
            "gain_yen = toreal(d.gain_yen), win_rate = toreal(d.win_rate), message = tostring(d.message), "
            "options = d.options, context = d.context, horizon_days = toreal(d.horizon_days), futures = tolong(d.futures), "
            "compute_ms = tolong(d.compute_ms), decided_utc = todatetime(d.decided_utc), written_utc = now()")

    def log(self, kind, detail=""):
        self.k.mgmt(".set-or-append controller_log <| print at_utc = now(), log_kind = " + _lit(kind)
                    + ", detail = " + _lit(str(detail)[:2000]))


def run_forever(k: KustoRest, max_min: float = 50, idle_min: float = 15, poll_sec: float = 2.0):
    """途中で止まっても、動かし直せば続きから始まる。もう書いた勧めは表 recommendations_live から読む。"""
    turn = Turn(KustoBoard(k, "controller_log"), phase=30)
    store = FabricStore(k, turn)
    if not turn.take():
        store.log("skip", "別の司令塔が動いている")
        return
    t0 = time.time()
    ctrls: dict[str, LiveController] = {}
    last_new = time.time()
    store.log("start", "homeos_live " + datetime.now(timezone.utc).isoformat())
    while time.time() - t0 < max_min * 60:
        r = None
        try:
            turn.hold()
            found = [r["run_id"] for r in k.query(
                f"events | where ingestion_time() > ago(30m) and run_id startswith '{RUN_PREFIX}' | distinct run_id")]
            for r in found:
                if r not in ctrls:
                    written = k.query(f"{REC_TABLE} | where run_id == {_lit(r)} | project seq, scene, day, minute, chosen")
                    ctrls[r] = LiveController(r, written)
                    last_new = time.time()
                    store.log("resume" if written else "run", r)
            for r, c in list(ctrls.items()):
                if not c.finished:
                    for row in c.poll(store):
                        print(r, row["day"], row["minute"], row["scene"], "->", row["chosen"],
                              f"{row['compute_ms']}ms", flush=True)
                    if c.finished:
                        store.log("finished", r)
        except Lost:
            store.log("yield", "別の司令塔に引き継がれていた")
            return
        except Exception:
            err = traceback.format_exc()
            print(err, flush=True)
            ctrls.pop(r, None)            # 途中まで進んだ見張り役は捨て、次の回に表から続きを作り直す（勧めを落とさない）
            time.sleep(5)
            try:
                store.log("error", err)
            except Exception:
                pass
        if ctrls and all(c.finished for c in ctrls.values()) and time.time() - last_new > 120:
            break
        if not ctrls and time.time() - t0 > idle_min * 60:
            break
        time.sleep(poll_sec)
    turn.done()

"""Fabric のノートブックで動かす司令塔のループ（手元の PC からも動かせる）。

Eventhouse を REST で読み書きする（requests だけで動く。ノートブックに追加のライブラリは要らない）。
  - 新しい実行（run_id が live- で始まる）を見つけたら、RunController を1つ作る
  - 2秒ごとに、各実行の新しいイベントと KQL の DetectorTriggers を読み、推奨を recommendations に書く
  - すべての実行が1日の終わりまで進み、新しい実行が来なくなったら終わる（最長 max_min 分）
"""
from __future__ import annotations

import json
import time
import traceback
from datetime import datetime, timezone

import requests

from .controller import RunController


class KustoRest:
    def __init__(self, uri: str, db: str, token_fn):
        self.uri, self.db, self.token_fn = uri.rstrip("/"), db, token_fn
        self._tok, self._tok_at = None, 0.0

    def _post(self, path: str, csl: str) -> dict:
        if self._tok is None or time.time() - self._tok_at > 1800:
            self._tok, self._tok_at = self.token_fn(), time.time()
        r = requests.post(self.uri + path, json={"db": self.db, "csl": csl},
                          headers={"Authorization": f"Bearer {self._tok}"}, timeout=60)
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
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _dyn(v):
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


class FabricStore:
    def __init__(self, k: KustoRest):
        self.k = k

    def events(self, run_id, after=-1):
        rows = self.k.query(f"events | where run_id == {_lit(run_id)} and occurred_at > {int(after)} "
                            "| project event_id, event_type, occurred_at, payload, ingested_at")
        for r in rows:
            r["payload"] = _dyn(r["payload"])
        return rows

    def candidates(self, run_id):
        return {r["event_id"] for r in self.k.query(f"DetectorTriggers({_lit(run_id)}) | project event_id")}

    def write(self, row):
        j = json.dumps(row, ensure_ascii=False, default=str).replace("'", "''")
        self.k.mgmt(
            ".set-or-append recommendations <| print d = parse_json(@'" + j + "') "
            "| project run_id = tostring(d.run_id), seq = tolong(d.seq), minute = tolong(d.minute), "
            "reason = tostring(d.reason), trigger_event_id = tostring(d.trigger_event_id), "
            "trigger_sent_utc = todatetime(d.trigger_sent_utc), apply = tobool(d.apply), plan = d.plan, "
            "text = tostring(d.text), changed = tobool(d.changed), compute_ms = tolong(d.compute_ms), "
            "top3 = d.top3, decided_utc = todatetime(d.decided_utc), written_utc = now()")

    def log(self, kind, detail=""):
        self.k.mgmt(".set-or-append controller_log <| print at_utc = now(), log_kind = " + _lit(kind)
                    + ", detail = " + _lit(str(detail)[:2000]))


def run_forever(k: KustoRest, max_min: float = 50, idle_min: float = 15, poll_sec: float = 2.0):
    store = FabricStore(k)
    t0 = time.time()
    ctrls: dict[str, RunController] = {}
    skip: set[str] = set()
    last_new = time.time()
    store.log("start", datetime.now(timezone.utc).isoformat())
    while time.time() - t0 < max_min * 60:
        try:
            found = [r["run_id"] for r in k.query(
                "events | where ingestion_time() > ago(15m) and run_id startswith 'live-' | distinct run_id")]
            for r in found:
                if r in ctrls or r in skip:
                    continue
                if k.query(f"recommendations | where run_id == {_lit(r)} | count")[0]["Count"] > 0:
                    skip.add(r)       # 前に処理した実行（ノートブックを動かし直した場合）
                    continue
                ctrls[r] = RunController(r)
                last_new = time.time()
                store.log("run", r)
            for r, c in ctrls.items():
                if not c.finished:
                    for row in c.poll(store):
                        print(r, row["minute"], row["reason"], "->", row["text"], flush=True)
                    if c.finished:
                        store.log("finished", r)
        except Exception:
            store.log("error", traceback.format_exc())
            time.sleep(5)
        if ctrls and all(c.finished for c in ctrls.values()) and time.time() - last_new > 120:
            break
        if not ctrls and time.time() - t0 > idle_min * 60:
            break
        time.sleep(poll_sec)
    store.log("stop", f"runs={list(ctrls)}")

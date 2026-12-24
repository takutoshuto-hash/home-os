"""ライブの勧めが、手元の計算と一致するか。何件中何件かを出す。1件でも違えば終了コード1。

  python -m homeos_live.verify                       # 本物の時計の実行のうち、いちばん新しいもの
  python -m homeos_live.verify <実行の名前> ...

Eventhouse に残っている変化と家の写し（Fabric の司令塔が読んだのと同じ入力）を読み、手元の PC で同じ司令塔に計算させて、勧め1件ずつを比べる。
  - 一致 = 選んだ行動・得・勝った割合・家族への一言・比べた全部の行動のすべての数字が同じ（丸めの違いも許さない。計算にかかった時間と時刻は比べない）。
  - Fabric の Python は 3.11、手元は 3.12。小数の sum() の足し方が 3.12 で変わり、丸めた最後の1桁が違うことがある。
    手元の計算は 3.11 までの足し方でする（--as-is を付けると、手元の Python のまま比べる）。
  - 数えるのは、Fabric の司令塔が計算した勧めだけ。試しに PC で司令塔を動かした時間の分は、ノートブックの実行の記録を見て外す。
  - 手元にだけある勧め・Fabric にだけある勧めも「不一致」に数える。
  - 先に、Fabric のノートブックに入っているプログラムが手元と同じかを確かめる。違えば、違うファイルの名前を出す。
分かるのは「同じ入力なら、Fabric でも手元でも同じ答えになる」ことまで。入力（家の進み方）が正しいことは、作りものの天気の日を year.run と比べて確かめる（live_day.py）。
"""
from __future__ import annotations

import base64
import builtins
import json
import re
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[1] / "notebook")]
import homeos_live  # noqa: E402,F401
from homeos_live.controller import LiveController, LocalStore  # noqa: E402

SAME = ("chosen", "chosen_label", "changed", "gain_yen", "win_rate", "message", "horizon_days", "futures", "options", "context")


_sum = builtins.sum


def sum_311(xs, start=0):
    """Python 3.11 までの sum()。前から順に足すだけ。"""
    for x in xs:
        start = start + x
    return start


def _js(v):
    return json.loads(v) if isinstance(v, str) else v


def local_recs(run_id: str, events: list[dict], as_is: bool = False) -> dict:
    store, ctrl = LocalStore(), LiveController(run_id)
    store.add(run_id, events)
    if not as_is:
        builtins.sum = sum_311
    try:
        ctrl.poll(store)
    finally:
        builtins.sum = _sum
    return {(r["scene"], r["day"], r["minute"]): json.loads(json.dumps(r, default=str)) for r in store.recs}


def same(a, b) -> bool:
    """数字は int と float の書き方の違い（3 と 3.0）だけを同じとみなす。"""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


def compare(live: dict, mine: dict) -> list[tuple]:
    """[(勧めの鍵, 違う項目の名前)]。空なら全部一致。"""
    bad = []
    for k in sorted(live.keys() | mine.keys(), key=lambda k: (k[1], k[2], k[0])):
        if k not in mine:
            bad.append((k, ["手元にない"]))
        elif k not in live:
            bad.append((k, ["Fabric にない"]))
        else:
            d = [c for c in SAME if not same(live[k][c], mine[k][c])]
            if d:
                bad.append((k, d))
    return bad


def code_diff(fi) -> list[str]:
    """Fabric の司令塔ノートブックに入っているファイルと、手元のファイルの違い。"""
    from build import NB_NAME, packed
    nb = json.loads(next(iter(v for k, v in fi.definition("notebooks", fi.find("Notebook", NB_NAME), "ipynb").items() if k.endswith(".ipynb"))))
    text = next(s for s in ("".join(c["source"]) for c in nb["cells"]) if "FILES = " in s)
    there = json.loads(re.search(r"^FILES = (\{.*\})$", text, re.M)[1])
    norm = lambda b: base64.b64decode(b).replace(b"\r\n", b"\n")                  # noqa: E731
    here = packed()
    return sorted(n for n in there if n not in here or norm(there[n]) != norm(here[n]))      # 手元にだけあるファイルは、Fabric では使われていない


def fabric_spans(fi) -> list[tuple[str, str]]:
    """Fabric の司令塔ノートブックが動いていた時間（UTC の文字列）。"""
    from build import NB_NAME
    js = fi.ft.api("GET", f"/workspaces/{fi.ft.workspace_id()}/items/{fi.find('Notebook', NB_NAME)}/jobs/instances").json()["value"]
    return [(j["startTimeUtc"][:19], (j.get("endTimeUtc") or "9999")[:19]) for j in js]


def main(runs):
    import fabric_items as fi
    as_is, runs = "--as-is" in runs, [r for r in runs if r != "--as-is"]
    if not runs:
        runs = [fi.ft.kql("recommendations_live | where run_id has '-clock-' | summarize arg_max(written_utc, run_id)")[1][0][1]]
    diff = code_diff(fi)
    print("プログラム: Fabric と手元は" + ("同じ" if not diff else "違う → " + "、".join(diff)))
    total = n_bad = 0
    spans = fabric_spans(fi)
    for run in runs:
        ev = [dict(zip(("event_id", "event_type", "occurred_at", "payload", "ingested_at"), r)) for r in fi.ft.kql(
            f"events | where run_id == '{run}' | summarize take_any(event_type, occurred_at, payload, ingested_at) by event_id | order by occurred_at asc, event_id asc")[1]]
        for e in ev:
            e["payload"], e["ingested_at"] = _js(e["payload"]), str(e["ingested_at"])
        live, again = {}, 0
        cols, rows = fi.ft.kql(f"recommendations_live | where run_id == '{run}' | order by seq asc")
        for r in (dict(zip(cols, x)) for x in rows):
            r["options"], r["context"] = _js(r["options"]), _js(r["context"])
            k = (r["scene"], int(r["day"]), int(r["minute"]))
            again += k in live
            live[k] = r
        pc = {k for k, x in live.items() if not any(a <= x["written_utc"].isoformat()[:19] <= b for a, b in spans)}
        mine = local_recs(run, ev, as_is)
        live, mine = ({k: x for k, x in d.items() if k not in pc} for d in (live, mine))
        bad = compare(live, mine)
        n = len(live) + sum("Fabric にない" in d for _, d in bad)
        total, n_bad = total + n, n_bad + len(bad)
        print(f"{run}: {n}件中 {n - len(bad)}件が一致" + (f"（同じ勧めが2回書かれたもの {again}件）" if again else "")
              + (f"（ほかに、Fabric の司令塔が動いていない時間に手元の PC で計算した {len(pc)}件は、比べる対象から外した）" if pc else ""))
        for k, d in bad:
            print("   違う:", *k, "→", "・".join(d))
    print(f"合計 {total}件中 {total - n_bad}件が一致")
    return n_bad


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(1 if main(sys.argv[1:]) else 0)

"""手元の PC から Fabric を操作する道具（本番のライブの1日用）。

サインインと接続先は小さい版のもの（poc_small/fabric_auth.py・poc_small/fabric_local.json）をそのまま使う。
中身はここでは読まない・写さない。小さい版の道具（poc_small/fabric_tools.py）を import して呼ぶ。

  python tools.py capacity status|pause|resume   # 有料の容量 F2（止め忘れ防止。小さい版と同じ）
  python tools.py eventstream resume             # 容量の再開のあと、Eventstream の宛先を「今から」動かし直す
  python tools.py info                           # ワークスペースの項目と Eventhouse の URI
  python tools.py schema                         # 表 events の列が、本番で使う列をそろえているか
  python tools.py kql "events | count"
  python tools.py kqlfile kql/setup.kql          # 関数 SceneTriggers など・表 recommendations_live を作る
  python tools.py notebook deploy|run|status|cancel   # 司令塔のノートブック nb_homeos_live
  python tools.py notebook deploy 960            # 最長の分数を決めて送る（既定60。止まっても run すれば続きから）
  python tools.py controller-local [分]          # 予備: 司令塔をノートブックではなく手元で動かす（Eventhouse は使う）
  python tools.py check-triggers <run_id>        # KQL の SceneTriggers と Python の規則（triggers.py）が同じか
  python tools.py timeline <run_id>              # きっかけ → 勧め の秒数（LiveTimeline）
"""
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
POC = HERE.parent / "poc_small"
sys.path.insert(0, str(HERE))
sys.path.insert(1, str(POC))
sys.stdout.reconfigure(encoding="utf-8")

import homeos_live  # noqa: E402,F401
import fabric_tools as ft  # noqa: E402  （小さい版の道具。サインイン・接続先はそちら）

NEED_COLS = {"run_id", "event_id", "event_type", "occurred_at", "payload", "ingested_at"}


def notebook(action: str):
    sys.path.insert(0, str(HERE / "notebook"))
    from build import NB_NAME, build
    import base64
    ws = ft.workspace_id()
    nb = [i for i in ft.items() if i["type"] == "Notebook" and i["displayName"] == NB_NAME]
    last = HERE / "notebook" / "last_job.txt"
    if action == "deploy":
        ipynb = json.dumps(build(ft.kusto_uri(), max_min=float(sys.argv[3]) if len(sys.argv) > 3 else 60), ensure_ascii=False).encode()
        definition = {"format": "ipynb", "parts": [{"path": "notebook-content.ipynb",
                      "payload": base64.b64encode(ipynb).decode(), "payloadType": "InlineBase64"}]}
        if nb:
            r = ft.api("POST", f"/workspaces/{ws}/notebooks/{nb[0]['id']}/updateDefinition", json={"definition": definition})
        else:
            r = ft.api("POST", f"/workspaces/{ws}/notebooks", json={"displayName": NB_NAME, "definition": definition})
        loc = r.headers.get("Location")
        while loc and r.status_code == 202:
            time.sleep(3)
            r = ft.api("GET", loc)
            if r.json().get("status") in ("Succeeded", "Failed"):
                break
        print("deploy:", r.status_code, r.text[:300])
    elif action == "run":
        import fabric_items
        r = fabric_items.start_notebook(nb[0]["id"])
        loc = r.headers.get("Location") or ""
        last.write_text(loc, encoding="utf-8")
        print("run:", r.status_code, "（状態は notebook status。数分「未開始」なら画面から「すべて実行」へ切り替える）")
    elif action == "status":
        j = ft.api("GET", last.read_text(encoding="utf-8").strip()).json()
        print(j.get("status"), j.get("startTimeUtc"), j.get("endTimeUtc"), j.get("failureReason"))
    elif action == "cancel":
        print(ft.api("POST", last.read_text(encoding="utf-8").strip() + "/cancel").status_code)


def check_triggers(run_id: str):
    from homeos_live.triggers import local_triggers
    cols, rows = ft.kql(f"events | where run_id == '{run_id}' | project event_id, event_type, occurred_at, payload")
    evs = []
    for r in rows:
        e = dict(zip(cols, r))
        if isinstance(e["payload"], str):
            e["payload"] = json.loads(e["payload"])
        evs.append(e)
    py = sorted((r["t"], r["event_id"], r["scene"]) for r in local_triggers(evs))
    _, rows = ft.kql(f"SceneTriggers('{run_id}') | project t, event_id, scene")
    kq = sorted((int(r[0]), r[1], r[2]) for r in rows)
    print(f"イベント {len(evs)} 件。きっかけの候補: Python {len(py)} 件 / KQL {len(kq)} 件 → {'一致' if py == kq else '不一致'}")
    for x in sorted(set(py) ^ set(kq)):
        print("   差:", x, "Python にだけある" if x in py else "KQL にだけある")


def main():
    cmd = sys.argv[1]
    if cmd == "notebook":
        notebook(sys.argv[2])
    elif cmd == "controller-local":
        from homeos_live.fabric_loop import KustoRest, run_forever
        uri = ft.kusto_uri()
        k = KustoRest(uri, "eh_homeos", lambda: ft.cred().get_token(uri + "/.default").token)
        run_forever(k, max_min=float(sys.argv[2]) if len(sys.argv) > 2 else 60)
    elif cmd == "check-triggers":
        check_triggers(sys.argv[2])
    elif cmd == "timeline":
        ft.show(*ft.kql(f"LiveTimeline('{sys.argv[2]}')"))
    elif cmd == "schema":
        cols, rows = ft.kql("events | getschema | project ColumnName, ColumnType")
        have = {r[0] for r in rows}
        ft.show(cols, rows)
        miss = NEED_COLS - have
        print("足りない列:", sorted(miss) if miss else "なし（そのまま使える）")
    else:
        # info / kql / kqlfile / capacity / eventstream は小さい版の道具そのもの
        ft.main()


if __name__ == "__main__":
    main()

"""何も無いワークスペースに、Home OS の最小の構成を作る（手順書 作り直しの手順書 の 2〜4 を1つにしたもの）。

  $env:HOMEOS_FABRIC_CONF = "<poc_small>\\fabric_local_<名前>.json"    # workspace_name に新しい名前（手順書の1）
  python rebuild.py                                                     # 作る（あるものは作らずに次へ）
  python rebuild.py check                                               # 作ったものの一覧を出すだけ
  python rebuild.py dashboard                                           # 家庭経営ダッシュボードだけ作り直す

作るもの（名前はコードが使う名前のまま）:
  ワークスペース（試用の容量 FT… の上だけ。無ければ止まる）
  Eventhouse eh_homeos、表 events、kql/setup.kql と kql/clock.kql の表と関数
  Eventstream es_homeos（カスタムエンドポイント → eh_homeos の events）。送り先の名前だけを設定ファイルに書く（鍵は使わない・保存しない）
  Lakehouse lh_homeos（スキーマあり。6つの家の表と Files を置く）
  リアルタイム ダッシュボード「わが家の経営会議」（dashboard/dashboard.py。表を読むだけ。数が出るのは手順書の3・4のあと）
お金のかかる操作はしない: 容量は作らない・変えない。Azure の資源は作らない。
"""
import base64
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import fabric_items as fi  # noqa: E402

ft = fi.ft
EVENTS = ("event_id:string, household_id:string, event_type:string, occurred_at:long, source:string, payload:dynamic, schema_version:long, "
          "run_id:string, ingested_at:string, EventProcessedUtcTime:datetime, PartitionId:long, EventEnqueuedUtcTime:datetime")


def say(*a):
    print(*a, flush=True)


def trial_capacity() -> str:
    cap = [c for c in ft.api("GET", "/capacities").json()["value"] if c["sku"].startswith("FT") and c["state"] == "Active"]
    if len(cap) != 1:
        raise SystemExit(f"試用の容量（FT…・Active）が1つではない: {[(c['sku'], c['state']) for c in cap]}。止まる")
    return cap[0]["id"]


def workspace():
    name = ft.CONF.get("workspace_name")
    if not name or name == "HomeOS":
        raise SystemExit("設定ファイルの workspace_name に、新しいワークスペースの名前を入れる（HomeOS は使わない）")
    cap = trial_capacity()
    ws = [w for w in ft.api("GET", "/workspaces").json()["value"] if w["displayName"] == name]
    if not ws:
        ft.api("POST", "/workspaces", json={"displayName": name, "capacityId": cap})
        say("ワークスペースを作った:", name)
    else:
        say("ワークスペースはもうある:", name)
    ws_id = ft.workspace_id()
    got = ft.api("GET", f"/workspaces/{ws_id}").json().get("capacityId")
    if got != cap:
        raise SystemExit("ワークスペースが試用の容量に載っていない。止まる")
    return ws_id


def wait_item(kind, name, every=5, limit=180):
    t0 = time.time()
    while time.time() - t0 < limit:
        iid = fi.find(kind, name)
        if iid:
            return iid
        time.sleep(every)
    raise TimeoutError(f"{kind} {name} ができない")


def eventhouse(ws):
    if not fi.find("Eventhouse", "eh_homeos"):
        fi.wait(ft.api("POST", f"/workspaces/{ws}/eventhouses", json={"displayName": "eh_homeos"}))
        say("Eventhouse eh_homeos を作った")
    db = wait_item("KQLDatabase", "eh_homeos")
    ft.kql(f".create-merge table events ({EVENTS})")
    # すぐ取り込む設定。元のワークスペースの eh_homeos と同じ（どこにも書いていなかった。12/23 に作り直して、届くまでが 9〜27秒に遅くなって分かった）
    ft.kql(".alter database eh_homeos policy streamingingestion enable")
    ft.kql('.alter database eh_homeos policy ingestionbatching ```{"MaximumBatchingTimeSpan": "00:00:20", "MaximumNumberOfItems": 500, "MaximumRawDataSizeMB": 300}```')
    for f in ("kql/setup.kql", "kql/clock.kql"):
        for n in range(4):  # 作りたての Eventhouse は、始めに一時的なエラー（@permanent: false）を返すことがある（12/23 HomeOS6）
            r = subprocess.run([sys.executable, str(HERE.parent / "poc_small" / "fabric_tools.py"), "kqlfile", str(HERE / f)], capture_output=True, text=True, encoding="utf-8")
            if not r.returncode or '"@permanent": false' not in r.stderr:
                break
            say(f, "が一時的なエラー。30秒待ってやり直す")
            time.sleep(30)
        if r.returncode:
            raise SystemExit(f"{f} が入らない:\n{r.stderr[-1500:]}")
        say(f, "を入れた")
    return db


def eventstream(ws, db):
    if not fi.find("Eventstream", "es_homeos"):
        es = {"sources": [{"id": str(uuid.uuid4()), "name": "virtual-home", "type": "CustomEndpoint", "properties": {}}],
              "destinations": [{"id": str(uuid.uuid4()), "name": "Eventhouse", "type": "Eventhouse",
                                "properties": {"dataIngestionMode": "ProcessedIngestion", "workspaceId": ws, "itemId": db, "databaseName": "eh_homeos",
                                               "tableName": "events", "inputSerialization": {"type": "Json", "properties": {"encoding": "UTF8"}}},
                                "inputNodes": [{"name": "es_homeos-stream"}]}],
              "streams": [{"id": str(uuid.uuid4()), "name": "es_homeos-stream", "type": "DefaultStream", "properties": {}, "inputNodes": [{"name": "virtual-home"}]}],
              "operators": [], "compatibilityLevel": "1.1"}
        b = lambda o: base64.b64encode(json.dumps(o).encode()).decode()      # noqa: E731
        parts = [{"path": "eventstream.json", "payload": b(es), "payloadType": "InlineBase64"},
                 {"path": "eventstreamProperties.json", "payload": b({"retentionTimeInDays": 1, "eventThroughputLevel": "Low"}), "payloadType": "InlineBase64"}]
        fi.wait(ft.api("POST", f"/workspaces/{ws}/eventstreams", json={"displayName": "es_homeos", "definition": {"parts": parts}}))
        say("Eventstream es_homeos を作った")
    es = wait_item("Eventstream", "es_homeos")
    for _ in range(36):
        t = ft.api("GET", f"/workspaces/{ws}/eventstreams/{es}/topology").json()
        st = [x.get("status") for x in t.get("sources", []) + t.get("destinations", [])]
        if st and all(s == "Running" for s in st):
            break
        time.sleep(10)
    else:
        raise SystemExit(f"Eventstream が動き出さない: {st}")
    c = ft.api("GET", f"/workspaces/{ws}/eventstreams/{es}/sources/{t['sources'][0]['id']}/connection").json()
    conf = json.loads(ft.CONF_PATH.read_text(encoding="utf-8"))
    conf["eventhub_namespace"], conf["eventhub_name"] = c["fullyQualifiedNamespace"], c["eventHubName"]      # 鍵（c の中の accessKeys）は使わない・保存しない
    ft.CONF_PATH.write_text(json.dumps(conf, ensure_ascii=False, indent=1), encoding="utf-8")
    say("Eventstream が動いている。送り先の名前を設定ファイルに書いた（鍵は保存していない）")


def lakehouse(ws):
    if not fi.find("Lakehouse", "lh_homeos"):
        fi.wait(ft.api("POST", f"/workspaces/{ws}/lakehouses", json={"displayName": "lh_homeos", "creationPayload": {"enableSchemas": True}}))
        say("Lakehouse lh_homeos を作った（スキーマあり）")
    wait_item("Lakehouse", "lh_homeos")


def check():
    say("ワークスペース:", ft.CONF.get("workspace_name"), "容量:", fi.trial_only())
    for i in sorted(ft.items(), key=lambda i: (i["type"], i["displayName"])):
        say(" ", i["type"], i["displayName"])
    say("表:", [r[0] for r in ft.kql(".show tables | project TableName")[1]])
    say("関数:", [r[0] for r in ft.kql(".show functions | project Name")[1]])


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:] == ["check"]:
        check()
    elif sys.argv[1:] == ["dashboard"]:
        sys.path.insert(0, str(HERE / "dashboard"))
        import dashboard
        dashboard.build()
        dashboard.show()
    else:
        ws = workspace()
        eventstream(ws, eventhouse(ws))
        lakehouse(ws)
        sys.path.insert(0, str(HERE / "dashboard"))
        import dashboard
        dashboard.build()
        check()

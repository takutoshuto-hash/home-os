"""手元の PC から Fabric を操作する道具（REST API と KQL）。

  python fabric_tools.py info                 # ワークスペースの項目と Eventhouse の URI を表示
  python fabric_tools.py kql "events | count" # KQL を実行
  python fabric_tools.py kqlfile kql/setup.kql   # KQL のファイルを実行（.create-or-alter など、空行区切りで1つずつ）
  python fabric_tools.py notebook deploy|run|status   # 司令塔のノートブックを送る・動かす・状態を見る
  python fabric_tools.py controller-local    # 予備: 司令塔をノートブックではなく手元で動かす（Eventhouse は使う）
  python fabric_tools.py eventstream resume  # 容量を再開したあと、止まった Eventstream を「今から」動かし直す（未検証）
  python fabric_tools.py capacity status|pause|resume   # 有料の容量 F2 の状態・一時停止・再開（止め忘れ防止）

認証は Microsoft のサインイン（Entra ID）。キーは使わない。接続先は fabric_local.json（git に入れない）。
"""
import json
import sys
from pathlib import Path

import requests
from fabric_auth import CONF, CONF_PATH, credential  # noqa: F401

sys.stdout.reconfigure(encoding="utf-8")
HERE = Path(__file__).parent
API = "https://api.fabric.microsoft.com/v1"
def cred():
    return credential()


def api(method, path, **kw):
    tok = cred().get_token("https://api.fabric.microsoft.com/.default").token
    r = requests.request(method, path if path.startswith("http") else API + path, headers={"Authorization": f"Bearer {tok}"}, **kw)
    if r.status_code >= 400:
        raise RuntimeError(f"{method} {path} -> {r.status_code} {r.text[:500]}")
    return r


def workspace_id():
    if "workspace_id" not in CONF:
        name = CONF.get("workspace_name", "HomeOS")             # 作り直したワークスペースは、設定ファイルの workspace_name で指す
        ws = [w for w in api("GET", "/workspaces").json()["value"] if w["displayName"] == name]
        CONF["workspace_id"] = ws[0]["id"]
    return CONF["workspace_id"]


def items():
    return api("GET", f"/workspaces/{workspace_id()}/items").json()["value"]


def kusto_uri():
    if "kusto_uri" not in CONF:
        eh = api("GET", f"/workspaces/{workspace_id()}/eventhouses").json()["value"][0]
        CONF["kusto_uri"] = eh["properties"]["queryServiceUri"]
    return CONF["kusto_uri"]


def kql(query: str, db: str = "eh_homeos"):
    from azure.kusto.data import KustoClient, KustoConnectionStringBuilder
    kcsb = KustoConnectionStringBuilder.with_azure_token_credential(kusto_uri(), cred())
    client = KustoClient(kcsb)
    query = "\n".join(l for l in query.splitlines() if not l.strip().startswith("//"))
    if query.lstrip().startswith("."):
        res = client.execute_mgmt(db, query)
    else:
        res = client.execute(db, query)
    t = res.primary_results[0]
    cols = [c.column_name for c in t.columns]
    return cols, [list(r) for r in t]


CAPACITY = ("https://management.azure.com/subscriptions/{sub}/resourceGroups/rg-homeos"
            "/providers/Microsoft.Fabric/capacities/homeosf2")


def capacity(action: str):
    tok = cred().get_token("https://management.azure.com/.default").token
    url = CAPACITY.format(sub=CONF["subscription_id"])
    h = {"Authorization": f"Bearer {tok}"}
    q = {"api-version": "2023-11-01"}
    if action in ("pause", "resume"):
        r = requests.post(url + ("/suspend" if action == "pause" else "/resume"), headers=h, params=q)
        if r.status_code >= 400:
            raise RuntimeError(f"{action} -> {r.status_code} {r.text[:300]}")
        print(f"{action} を受け付けました（反映まで1〜2分）")
    r = requests.get(url, headers=h, params=q).json()
    print("容量 homeosf2:", r["properties"]["state"], r["sku"]["name"])


NB_NAME = "nb_homeos_controller"


def notebook(action: str):
    import base64
    import time
    sys.path.insert(0, str(HERE / "notebook"))
    from build import build
    ws = workspace_id()
    nb = [i for i in items() if i["type"] == "Notebook" and i["displayName"] == NB_NAME]
    if action == "deploy":
        ipynb = json.dumps(build(kusto_uri()), ensure_ascii=False).encode()
        definition = {"format": "ipynb", "parts": [{"path": "notebook-content.ipynb",
                      "payload": base64.b64encode(ipynb).decode(), "payloadType": "InlineBase64"}]}
        if nb:
            r = api("POST", f"/workspaces/{ws}/notebooks/{nb[0]['id']}/updateDefinition", json={"definition": definition})
        else:
            r = api("POST", f"/workspaces/{ws}/notebooks", json={"displayName": NB_NAME, "definition": definition})
        loc = r.headers.get("Location")
        while loc and r.status_code == 202:
            time.sleep(3)
            r = api("GET", loc)
            if r.json().get("status") in ("Succeeded", "Failed"):
                break
        print("deploy:", r.status_code, r.text[:300])
    elif action == "run":
        r = api("POST", f"/workspaces/{ws}/items/{nb[0]['id']}/jobs/instances?jobType=RunNotebook")
        CONF["job_location"] = r.headers.get("Location")
        (HERE / "notebook" / "last_job.txt").write_text(CONF["job_location"] or "", encoding="utf-8")
        print("run:", r.status_code, CONF["job_location"])
    elif action == "status":
        loc = (HERE / "notebook" / "last_job.txt").read_text(encoding="utf-8").strip()
        j = api("GET", loc).json()
        print(j.get("status"), j.get("startTimeUtc"), j.get("endTimeUtc"), j.get("failureReason"))
    elif action == "cancel":
        loc = (HERE / "notebook" / "last_job.txt").read_text(encoding="utf-8").strip()
        print(api("POST", loc + "/cancel").status_code)


def show(cols, rows, limit=50):
    print("\t".join(cols))
    for r in rows[:limit]:
        print("\t".join(str(v) for v in r))
    if len(rows) > limit:
        print(f"... {len(rows)} 行")


def main():
    cmd = sys.argv[1]
    if cmd == "info":
        for it in items():
            print(it["type"], it["displayName"], it["id"])
        print("kusto:", kusto_uri())
    elif cmd == "kql":
        show(*kql(sys.argv[2]))
    elif cmd == "controller-local":
        from homeos_small.fabric_loop import KustoRest, run_forever
        uri = kusto_uri()
        k = KustoRest(uri, "eh_homeos", lambda: cred().get_token(uri + "/.default").token)
        run_forever(k, max_min=float(sys.argv[2]) if len(sys.argv) > 2 else 50)
    elif cmd == "notebook":
        notebook(sys.argv[2])
    elif cmd == "eventstream":
        # 12/14: 容量の一時停止→再開のあと、Eventhouse への宛先が「非アクティブ」のままで、何も届かなかった。
        # 画面では宛先の「状態」をオンにして「今すぐ」を選ぶと直った。これを API でやる（まだ F2 で試していない）。
        es = [i for i in items() if i["type"] == "Eventstream" and i["displayName"] == "es_homeos"][0]
        r = api("POST", f"/workspaces/{workspace_id()}/eventstreams/{es['id']}/resume", json={"startType": "Now"})
        print("eventstream resume:", r.status_code, r.text[:200])
    elif cmd == "capacity":
        capacity(sys.argv[2])
    elif cmd == "kqlfile":
        text = Path(sys.argv[2]).read_text(encoding="utf-8")
        for block in [b.strip() for b in text.split("\n\n") if b.strip()]:
            if all(l.strip().startswith("//") for l in block.splitlines()):
                continue
            first = next(l for l in block.splitlines() if not l.strip().startswith("//"))
            print(">>", first[:80])
            show(*kql(block), limit=5)


if __name__ == "__main__":
    main()

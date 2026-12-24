"""1日動かし続けられるかの確認（ノートブック nb_homeos_probe）。1分ごとに1行書き、10分ごとに天気を取る。最長 HOURS 時間で終わる。

  python live_clock/probe.py start 16    # 送って動かす（待たない）
  python live_clock/probe.py status      # 途切れ・失敗の数
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fabric_items as fi  # noqa: E402

NB = "nb_homeos_probe"
MAIN = '''import json, time, datetime as dt, notebookutils
from types import SimpleNamespace
START, HOURS = time.time(), {hours}
state = SimpleNamespace(tok=None, at=0, n=0)

def mgmt(csl):
    if time.time() - state.at > 1800:
        state.tok, state.at = notebookutils.credentials.getToken("kusto"), time.time()
    r = requests.post({uri!r} + "/v1/rest/mgmt", json={{"db": "eh_homeos", "csl": csl}}, headers={{"Authorization": "Bearer " + state.tok}}, timeout=60)
    r.raise_for_status()

def put(kind, d):
    mgmt(".set-or-append probe_log <| print at_utc=now(), log_kind='" + kind + "', detail=parse_json(@'" + json.dumps(d).replace("'", "''") + "')")

while time.time() - START < HOURS * 3600:
    t0 = time.time()
    try:
        put("beat", {{"n": state.n, "up_min": round((time.time() - START) / 60, 1)}})
        if state.n % 10 == 0:
            o, f = now_obs(), forecast(2)
            put("weather", {{"obs": o, "fc_first": f["time"][0], "fc_hours": len(f["time"]), "sec": round(time.time() - t0, 2)}})
    except Exception as e:
        try:
            put("error", {{"n": state.n, "what": repr(e)[:300]}})
        except Exception as e2:
            print(dt.datetime.now(), repr(e)[:200], repr(e2)[:200], flush=True)
    state.n += 1
    time.sleep(max(1, 60 - (time.time() - t0)))
put("end", {{"n": state.n}})
'''

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1] == "start":
        fi.ft.kql(".create-merge table probe_log (at_utc:datetime, log_kind:string, detail:dynamic)")
        lib = (Path(__file__).parent / "weather_now.py").read_text(encoding="utf-8")
        iid = fi.deploy("Notebook", "notebooks", NB, [fi.part("notebook-content.ipynb", fi.python_notebook(
            [lib, MAIN.format(hours=float(sys.argv[2]), uri=fi.ft.kusto_uri())], lakehouse=False))], "ipynb")
        fi.start_notebook(iid)
        print("起動を頼んだ")
    else:
        for r in fi.ft.kql("""probe_log | order by at_utc asc | extend gap = iff(log_kind == 'beat', (at_utc - prev(at_utc)) / 1s, real(null))
            | summarize started=min(at_utc), newest=max(at_utc), beats=countif(log_kind=='beat'), weather=countif(log_kind=='weather'),
              errors=countif(log_kind=='error'), longest_gap_sec=max(gap), up_min=max(toreal(detail.up_min))""")[1]:
            print(r)
        iid = fi.find("Notebook", NB)
        for j in fi.ft.api("GET", f"/workspaces/{fi.ft.workspace_id()}/items/{iid}/jobs/instances").json()["value"][:3]:
            print(j["status"], j["startTimeUtc"], j.get("endTimeUtc"), j.get("failureReason"))

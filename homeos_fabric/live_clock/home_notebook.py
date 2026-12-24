"""本物の時計の家を動かすノートブック nb_homeos_home。PC を閉じても動き続ける。

  python live_clock/home_notebook.py start live1220 8 60    # 「live1220」という8日間の家を、最長60分動かす。天気は364日前からの観測を流す
      最後に jma を足すと、気象庁の今の発表とアメダスを読む（差し替えの見本。ライブでは使わない）
      最後に from=2025-12-23 を足すと、364日前ではなくその日からの観測を流す（短い試しで、見たい場面がある日を選ぶとき。ライブでは使わない）
  python live_clock/home_notebook.py put <家の名前> <日数> <分>     # 送るだけ（起動しない）
      同じ名前の家が途中なら続きから、もう終わっていれば何もしない。新しい家を始めるときは、名前を変える
  python live_clock/home_notebook.py status         # 動いているか、最後の印、失敗の数
家の中身は homeos_live/clock_home.py。司令塔 nb_homeos_live も動いていること（python tools.py notebook run）。
"""
import csv
import datetime as dt
import io
import json
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[1] / "notebook")]
import fabric_items as fi  # noqa: E402
import homeos_live  # noqa: E402,F401

NB = "nb_homeos_home"
DAYS_OF_CSV = 60              # 早送りの28日＋ライブの日数＋比べる先の10日が入る
SLACK_DAYS = 7                # 送ってから家が始まるまでの日数の余り
MAIN = '''import datetime as dt, requests, notebookutils
try:
    import cloudpickle
except ImportError:
    from joblib.externals import cloudpickle
from homeos.live_weather import now
from homeos.replay import same_week
from homeos_live.clock_home import EventstreamOut, Runner, Saver, new_home
from homeos_live.fabric_loop import KustoRest

def connection():
    """Eventstream の送り口。鍵はここで受け取るだけで、表示も保存もしない。"""
    r = requests.get("https://api.fabric.microsoft.com/v1/workspaces/{ws}/eventstreams/{es}/sources/{src}/connection",
                     headers={{"Authorization": "Bearer " + notebookutils.credentials.getToken("pbi")}}, timeout=60)
    r.raise_for_status()
    return r.json()

def start():
    """28日前からの暮らしを早送りして、今日の0時から始める。気象庁の今の発表を読むときは、観測のファイルにない日だけ、作りものの天気で早送りする。"""
    return new_home("family", 1, {ndays}, {elec!r}, now(), None if {jma!r} else {weather_from} or same_week(now().date()))

k = KustoRest({uri!r}, "eh_homeos", lambda: notebookutils.credentials.getToken("kusto"))
Runner(k, EventstreamOut(connection), Saver("/lakehouse/default/Files/homeos_home/{key}", cloudpickle)).run(start, {minutes})
'''


def part_csv(path: Path, last: dt.date | None = None) -> str:
    """天気の CSV の、last（なければいちばん新しい日）までの DAYS_OF_CSV 日分だけ（ノートブックに埋め込む）。"""
    rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
    last = last or dt.date.fromisoformat(rows[-1][0][:10])
    first = last - dt.timedelta(days=DAYS_OF_CSV)
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows([rows[0]] + [r for r in rows[1:] if first.isoformat() <= r[0][:10] <= last.isoformat()])
    return "\ufeff" + out.getvalue()


def elec_baseline() -> float:
    """今までどおりの家の、月の電気代の年平均（この1年の本物の天気）。電気代の理想のもと。"""
    from homeos.real_weather import load_real, real_world
    from homeos.year import run
    cfg = load_real("family")
    h, _ = run(cfg, real_world(cfg, "2026"), "baseline", 362, daily=False)
    return round(sum(r["elec_yen"] for r in h.day_rows) / len(h.day_rows) * 365 / 12, 1)


def cells(key, ndays, minutes, jma=False, weather_from: dt.date | None = None):
    from build import build
    from homeos.real_weather import OBS
    ws, es = fi.ft.workspace_id(), fi.find("Eventstream", "es_homeos")
    src = fi.ft.api("GET", f"/workspaces/{ws}/eventstreams/{es}/topology").json()["sources"][0]["id"]
    setup = "".join(build()["cells"][1]["source"])
    # 送る日と、予定で家が始まる日がずれてもよいように、後ろに7日の余りをとる（12/19 に送って 12/20 に始めたら、1日足りずに止まった）。
    # 家は「始める日の364日前」から ndays＋10日、その先の予報の分（数日）まで読む
    first = weather_from or dt.date.today() - dt.timedelta(days=364)
    data = {OBS.name: part_csv(OBS, None if jma else first + dt.timedelta(days=ndays + 12 + SLACK_DAYS))}
    put = ("import os\nos.makedirs('/tmp/research/data', exist_ok=True)\nfor n, s in " + json.dumps(data) + ".items():\n"
           "    open('/tmp/research/data/' + n, 'w', encoding='utf-8', newline='').write(s)\n")
    return [setup, put, MAIN.format(key=key, ws=ws, es=es, src=src, uri=fi.ft.kusto_uri(), ndays=ndays, minutes=minutes, elec=elec_baseline(), jma=jma,
                        weather_from=f"dt.date.fromisoformat({weather_from.isoformat()!r})" if weather_from else None)]


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ws = fi.ft.workspace_id()
    if sys.argv[1] in ("start", "put"):          # put は送るだけ（起動は予定にまかせる）
        iid = fi.deploy("Notebook", "notebooks", NB, [fi.part("notebook-content.ipynb", fi.python_notebook(
            cells(sys.argv[2], int(sys.argv[3]), float(sys.argv[4]), "jma" in sys.argv[5:],
                  next((dt.date.fromisoformat(a[5:]) for a in sys.argv[5:] if a.startswith("from=")), None))))], "ipynb")
        if sys.argv[1] == "start":
            fi.start_notebook(iid)
            print("起動を頼んだ")
    else:
        for r in fi.ft.kql("home_log | where at_utc > ago(1d) and log_kind != 'beat' | order by at_utc desc | take 15"
                           " | project format_datetime(at_utc + 9h, 'MM-dd HH:mm:ss'), log_kind, substring(detail, 0, 300)")[1]:
            print(*r)
        print("最後の印と失敗:", fi.ft.kql("home_log | where at_utc > ago(1d) | summarize max(at_utc), countif(log_kind == 'error')")[1][0])
        iid = fi.find("Notebook", NB)
        for j in fi.ft.api("GET", f"/workspaces/{ws}/items/{iid}/jobs/instances").json()["value"][:3]:
            print(j["status"], j["startTimeUtc"], j.get("endTimeUtc"), j.get("failureReason"))

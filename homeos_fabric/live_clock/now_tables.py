"""画面の1ページ目「今」の表を書き続けるノートブック nb_homeos_now。

  python live_clock/now_tables.py start 30   # 30分動かす（待たない）
2秒ごとに KQL の NowState・NowFeed・NowRecs・NowCompare・NowOutcome を読み、前と変わった表だけ Lakehouse に書く（now_state・now_feed・now_recs・now_compare・now_outcome）。
Power BI（Direct Lake）はこの表を読む。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import compare_cols  # noqa: E402
import fabric_items as fi  # noqa: E402

NB = "nb_homeos_now"
MAIN = '''import time, json, datetime as dt, requests, pandas as pd, notebookutils
from deltalake import write_deltalake
BASE = "abfss://{ws}@onelake.dfs.fabric.microsoft.com/{lh}/Tables/dbo"
KUSTO, MINUTES, START = {uri!r}, {minutes}, time.time()
TYPES = {{"now_state": ("NowState()", "battery_kwh battery_cap solar_kwh elec_yen stock_g rain_max rain_hour", ""),
         "now_feed": ("NowFeed()", "sec", "feed_no"),
         "now_recs": ("NowRecs()", "d_food_yen d_elec_yen d_chore_min d_loss_g sec", "rec_no"),
         "now_compare": ("NowCompare()", "{compare} horizon_days",
                         "opt_no futures"),
         "now_outcome": ("NowOutcome()", "exp_gain act_gain", "out_no")}}
BOOLS = ("changed", "is_chosen", "is_keep")
tok, at = {{}}, 0

def refresh():
    global tok, at
    if time.time() - at > 300:
        tok, at = {{a: notebookutils.credentials.getToken(a) for a in ("kusto", "storage")}}, time.time()

def kql(q):
    r = requests.post(KUSTO + "/v1/rest/query", json={{"db": "eh_homeos", "csl": q}}, headers={{"Authorization": "Bearer " + tok["kusto"]}}, timeout=30)
    r.raise_for_status()
    t = r.json()["Tables"][0]
    return pd.DataFrame(t["Rows"], columns=[c["ColumnName"] for c in t["Columns"]])

old = {{}}
while time.time() - START < MINUTES * 60:
    t0 = time.time()
    try:
        refresh()
        for name, (q, nums, ints) in TYPES.items():
            df = kql(q)
            key = df.to_json()
            if key == old.get(name) or (name == "now_state" and df.empty):
                continue
            df = df.drop(columns=[c for c in ("newest_utc", "written_utc") if c in df])
            for c in df:
                df[c] = (df[c].astype("float64") if c in nums.split() else df[c].astype("int64") if c in ints.split()
                         else df[c].astype(bool) if c in BOOLS else df[c].astype("string"))
            if name == "now_state":
                df["saved_utc"] = dt.datetime.utcnow().isoformat(timespec="milliseconds")
            write_deltalake(f"{{BASE}}/{{name}}", df, mode="overwrite", schema_mode="overwrite",
                            storage_options={{"bearer_token": tok["storage"], "use_fabric_endpoint": "true"}})
            old[name] = key
            print(dt.datetime.utcnow().time(), name, len(df), round(time.time() - t0, 2), flush=True)
    except Exception as e:
        at = 0                                        # 鍵が切れたのかもしれないので、次の回で取り直す
        print(dt.datetime.utcnow().time(), repr(e)[:300], flush=True)
        time.sleep(5)
    time.sleep(max(0, 2 - (time.time() - t0)))
'''

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ws = fi.ft.workspace_id()
    iid = fi.deploy("Notebook", "notebooks", NB, [fi.part("notebook-content.ipynb", fi.python_notebook(
        [MAIN.format(ws=ws, lh=fi.find("Lakehouse", "lh_homeos"), uri=fi.ft.kusto_uri(), compare=" ".join(n for n, _ in compare_cols.fields()), minutes=float(sys.argv[2]))]))], "ipynb")
    fi.start_notebook(iid)
    print("起動を頼んだ")

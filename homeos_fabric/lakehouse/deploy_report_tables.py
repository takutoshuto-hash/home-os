"""画面用の表（rpt_*）を作るノートブック nb_homeos_report を送って動かす。

  python lakehouse/deploy_report_tables.py          # 送って動かす
中身は report_tables.py。読むのは Lakehouse の daily と Eventhouse の recommendations_live。書くのは rpt_ で始まる表だけ。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fabric_items as fi  # noqa: E402

NB = "nb_homeos_report"


def cells():
    ws, lh = fi.ft.workspace_id(), fi.find("Lakehouse", "lh_homeos")
    lib = (Path(__file__).parent / "report_tables.py").read_text(encoding="utf-8")
    main = f'''import requests, notebookutils
from deltalake import DeltaTable, write_deltalake
BASE = "abfss://{ws}@onelake.dfs.fabric.microsoft.com/{lh}/Tables/dbo"
OPT = {{"bearer_token": notebookutils.credentials.getToken("storage"), "use_fabric_endpoint": "true"}}
KUSTO, DB = {fi.ft.kusto_uri()!r}, "eh_homeos"

def kql(q):
    tok = notebookutils.credentials.getToken("kusto")
    r = requests.post(KUSTO + "/v1/rest/query", json={{"db": DB, "csl": q}}, headers={{"Authorization": "Bearer " + tok}}, timeout=60)
    r.raise_for_status()
    t = r.json()["Tables"][0]
    return [dict(zip([c["ColumnName"] for c in t["Columns"]], row)) for row in t["Rows"]]

daily = DeltaTable(BASE + "/daily", storage_options=OPT).to_pandas()
recs, opts = recs_options(kql(RECS_KQL))
now = dict(zip(recs["household"], recs["day"]))
for name, df in (("rpt_household", households(now)), ("rpt_position", position(daily, now)), ("rpt_month", by_month(daily)), ("rpt_recs", recs), ("rpt_options", opts)):
    write_deltalake(f"{{BASE}}/{{name}}", df, mode="overwrite", schema_mode="overwrite", storage_options=OPT)
    print(name, len(df))
'''
    return [lib, main]


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    iid = fi.deploy("Notebook", "notebooks", NB, [fi.part("notebook-content.ipynb", fi.python_notebook(cells()))], "ipynb")
    fi.run_notebook(iid)

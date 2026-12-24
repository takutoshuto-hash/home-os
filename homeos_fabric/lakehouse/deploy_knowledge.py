"""知識の表 knowledge_runs・knowledge を Lakehouse に作る（ノートブック nb_homeos_knowledge を送って動かす）。Eventhouse からも読めるようにする。

  python lakehouse/deploy_knowledge.py                    # 習慣を1つだけ変えた家（knowledge_runs.csv）だけ
  python lakehouse/deploy_knowledge.py --all              # 1,000通り・45家族も入れる（その2つの CSV も、直した計算で回し直してから）
もとの CSV: knowledge_runs.csv（習慣を1つだけ変えた家）・lifestyles.csv（1,000通り）・family_mix.csv（45家族）。
「直す前」の CSV しかないあいだは止まる（--draft を付けると、表の名前を knowledge_draft にして入れる。形の確かめ用）。
"""
import io
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parents[1] / "homeos")]
import pandas as pd  # noqa: E402

import fabric_items as fi  # noqa: E402

NB, OUT = "nb_homeos_knowledge", HERE.parents[1] / "homeos" / "out"


def load(draft: bool, every: bool):
    read = lambda n: pd.read_csv(OUT / n, encoding="utf-8-sig", dtype={"style_id": str, "value": str})      # noqa: E731
    parts = [read("lifestyles.csv").assign(study="lifestyles")] if every else []
    if (OUT / "knowledge_runs.csv").exists():
        parts.insert(0, read("knowledge_runs.csv").assign(study="one_habit"))
    elif not draft:
        raise SystemExit("knowledge_runs.csv（直した計算）がまだない")
    fam = read("family_mix.csv")
    return pd.concat(parts, ignore_index=True), fam if every else fam.iloc[:0]


def cells(runs, fam, ja, usual, suffix):
    ws, lh = fi.ft.workspace_id(), fi.find("Lakehouse", "lh_homeos")
    main = f'''import io, json, notebookutils
from deltalake import write_deltalake
BASE = "abfss://{ws}@onelake.dfs.fabric.microsoft.com/{lh}/Tables/dbo"
OPT = {{"bearer_token": notebookutils.credentials.getToken("storage"), "use_fabric_endpoint": "true"}}
runs = pd.read_csv(io.StringIO({runs.to_csv(index=False)!r}), dtype={{"style_id": str, "value": str}})
fam = pd.read_csv(io.StringIO({fam.to_csv(index=False)!r}))
ja = json.loads({json.dumps(ja, ensure_ascii=False)!r})
df = build(runs, fam, ja, json.loads({json.dumps(usual)!r}))
for c in runs.columns:
    if runs[c].dtype == object:
        runs[c] = runs[c].astype("string")
for name, d in (("knowledge_runs{suffix}", runs), ("knowledge{suffix}", df)):
    write_deltalake(f"{{BASE}}/{{name}}", d, mode="overwrite", schema_mode="overwrite", storage_options=OPT)
    print(name, len(d))
'''
    return [(HERE / "knowledge.py").read_text(encoding="utf-8"), main]


def external(suffix):
    """Eventhouse から、Lakehouse の表をそのまま読む（写しは作らない）。"""
    ws, lh = fi.ft.workspace_id(), fi.find("Lakehouse", "lh_homeos")
    fi.ft.kql(f".create-or-alter external table knowledge{suffix} kind=delta (h@'https://onelake.dfs.fabric.microsoft.com/{ws}/{lh}/Tables/dbo/knowledge{suffix};impersonate')")


if __name__ == "__main__":
    from homeos import lifestyles as L
    sys.stdout.reconfigure(encoding="utf-8")
    draft = "--draft" in sys.argv
    ja = {h: (L.JA[h][0], {str(v): L.JA[h][1](v) for v in L.CHOICES[h]}) for h in L.CHOICES}
    sfx = "_draft" if draft else ""
    iid = fi.deploy("Notebook", "notebooks", NB, [fi.part("notebook-content.ipynb", fi.python_notebook(cells(*load(draft, draft or "--all" in sys.argv), ja, L.USUAL, sfx)))], "ipynb")
    fi.run_notebook(iid)
    external(sfx)
    print(fi.ft.kql(f"external_table('knowledge{sfx}') | summarize count() by study, kind")[1])

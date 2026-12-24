"""司令塔のノートブック（Fabric の Python ノートブック）を作る。

homeos_small の中身をノートブックの最初のセルに埋め込み、ノートブックの中で /tmp に書き出して使う。
（Lakehouse にファイルを置かなくてよいので、手順が少ない）
"""
import base64
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent


def cell(src: str, tags=None) -> dict:
    c = {"cell_type": "code", "source": src.splitlines(keepends=True), "outputs": [],
         "execution_count": None, "metadata": {}}
    if tags:
        c["metadata"]["tags"] = tags
    return c


def build(kusto_uri: str, db: str = "eh_homeos") -> dict:
    files = {}
    for p in sorted((HERE / "homeos_small").glob("*")):
        if p.suffix in (".py", ".json"):
            files[p.name] = base64.b64encode(p.read_bytes()).decode()
    setup = (
        "# 小さい版のコード（homeos_small）を書き出す。手元の poc_small/notebook/build.py が作ったセル\n"
        "import base64, os, sys\n"
        "FILES = " + json.dumps(files) + "\n"
        "os.makedirs('/tmp/hs/homeos_small', exist_ok=True)\n"
        "for name, b in FILES.items():\n"
        "    open('/tmp/hs/homeos_small/' + name, 'wb').write(base64.b64decode(b))\n"
        "sys.path.insert(0, '/tmp/hs')\n"
        "print('files:', sorted(FILES))\n")
    params = f"KUSTO_URI = {kusto_uri!r}\nDB = {db!r}\nMAX_MIN = 50\nIDLE_MIN = 15\n"
    main = (
        "# 司令塔: 新しい実行を見つけ、合図が来たらエンジンで推奨を作って recommendations に書く\n"
        "import notebookutils\n"
        "from homeos_small.fabric_loop import KustoRest, run_forever\n"
        "def token():\n"
        "    for aud in ('kusto', KUSTO_URI, 'https://kusto.kusto.windows.net'):\n"
        "        try:\n"
        "            return notebookutils.credentials.getToken(aud)\n"
        "        except Exception as e:\n"
        "            last = e\n"
        "    raise last\n"
        "k = KustoRest(KUSTO_URI, DB, token)\n"
        "print(k.query('events | count'))\n"
        "run_forever(k, max_min=MAX_MIN, idle_min=IDLE_MIN)\n")
    return {
        "nbformat": 4, "nbformat_minor": 5,
        "metadata": {
            "kernel_info": {"name": "jupyter", "jupyter_kernel_name": "python3.11"},
            "kernelspec": {"name": "jupyter", "display_name": "Jupyter"},
            "language_info": {"name": "python"},
            "microsoft": {"language": "python", "language_group": "jupyter_python"},
            "dependencies": {},
        },
        "cells": [cell(params, ["parameters"]), cell(setup), cell(main)],
    }

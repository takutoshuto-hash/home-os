"""司令塔のノートブック nb_homeos_live（Fabric の Python ノートブック・Spark なし）を作る。

homeos（仮想の家とエンジン・family.json）と homeos_live の中身を、ノートブックの最初のセルに埋め込み、
ノートブックの中で /tmp/hl に書き出して使う（小さい版と同じ。Lakehouse にファイルを置かなくてよい）。

  python notebook/build.py               # notebook/nb_homeos_live.ipynb を書き出す（中身の確認用。手で取り込んでもよい）
  python tools.py notebook deploy        # Fabric に送る（F2 を動かしているときだけ）
"""
import base64
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent                        # homeos_fabric
sys.path.insert(0, str(ROOT))
import homeos_live  # noqa: E402
# 詰めるエンジンは、homeos_live.ENGINE に固定した版（作業中の ../homeos ではない）。HOMEOS_ENGINE=work のときだけ作業中のもの
HOMEOS = (ROOT.parent / "homeos" / "homeos") if os.environ.get("HOMEOS_ENGINE") == "work" else homeos_live.engine_dir() / "homeos"
LIVE = ROOT / "homeos_live"
NB_NAME = "nb_homeos_live_d" if homeos_live.D else "nb_homeos_live"     # D の版（00720da と six_homes）は別の名前。cdf6601 の nb_homeos_live はそのまま残す


def cell(src: str, tags=None) -> dict:
    c = {"cell_type": "code", "source": src.splitlines(keepends=True), "outputs": [],
         "execution_count": None, "metadata": {}}
    if tags:
        c["metadata"]["tags"] = tags
    return c


def packed() -> dict:
    files = {}
    for pkg, d in (("homeos", HOMEOS), ("homeos_live", LIVE)):
        for p in sorted(d.glob("*")):
            if p.suffix in (".py", ".json"):
                files[f"{pkg}/{p.name}"] = base64.b64encode(p.read_bytes()).decode()
    if homeos_live.D:                     # six_homes（ROOT/out/six_homes の決めた習慣）と、暦を作る天気のデータ（homeos/../research/data）
        pin = homeos_live.engine_dir()
        for n in homeos_live.EXTRA:
            q = n.removeprefix("homeos/")
            files[q] = base64.b64encode((pin / q).read_bytes()).decode()
        from homeos import real_weather
        files["../research/data/" + real_weather.OBS.name] = base64.b64encode(real_weather.OBS.read_bytes()).decode()
    return files


def build(kusto_uri: str = "<Eventhouse の問い合わせ URI（tools.py が入れる）>", db: str = "eh_homeos",
          max_min: int = 60, idle_min: int = 15) -> dict:
    files = packed()
    setup = (
        "# homeos（仮想の家とエンジン）と homeos_live（司令塔）を書き出す。手元の homeos_fabric/notebook/build.py が作ったセル\n"
        "import base64, os, sys\n"
        "FILES = " + json.dumps(files) + "\n"
        "for name, b in FILES.items():\n"
        "    p = '/tmp/hl/' + name\n"
        "    os.makedirs(os.path.dirname(p), exist_ok=True)\n"
        "    open(p, 'wb').write(base64.b64decode(b))\n"
        "sys.path.insert(0, '/tmp/hl')\n"
        "for m in [m for m in sys.modules if m.split('.')[0] in ('homeos', 'homeos_live')]:\n"
        "    del sys.modules[m]          # 2回目の実行でも新しい中身を読む\n"
        "print('files:', len(FILES))\n")
    params = (f"KUSTO_URI = {kusto_uri!r}\nDB = {db!r}\n"
              f"MAX_MIN = {max_min}      # この分数で必ず終わる（容量の使いすぎ防止）\n"
              f"IDLE_MIN = {idle_min}      # 実行が1つも来なければ、この分数で終わる\n")
    main = (
        "# 司令塔: 新しい実行（home-）を見つけ、場面のきっかけが来たらエンジンで勧めを作って recommendations_live に書く\n"
        "import notebookutils\n"
        "from homeos_live.fabric_loop import KustoRest, run_forever\n"
        "def token():\n"
        "    last = None\n"
        "    for aud in ('kusto', KUSTO_URI, 'https://kusto.kusto.windows.net'):\n"
        "        try:\n"
        "            return notebookutils.credentials.getToken(aud)\n"
        "        except Exception as e:\n"
        "            last = e\n"
        "    raise last\n"
        "k = KustoRest(KUSTO_URI, DB, token)\n"
        "print(k.query('events | count'), k.query('recommendations_live | count'))\n"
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


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    nb = build()
    p = HERE / f"{NB_NAME}.ipynb"
    p.write_text(json.dumps(nb, ensure_ascii=False, indent=1), encoding="utf-8")
    print(p, f"{p.stat().st_size // 1024} KB", "files:", len(packed()))

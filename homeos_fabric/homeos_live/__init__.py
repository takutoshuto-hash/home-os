"""Home OS 本番の「ライブの1日」を Fabric で流す部品。

homeos（仮想の家とエンジン・../homeos）は書き換えずに import して使う。
ノートブックでは build.py が homeos を一緒に埋め込む。

エンジンの版は ENGINE に固定する（12/18 指揮の決め）。ライブ（12/20〜27）は、12/17 から Fabric に入っている版のまま動かす。
手元でも、テスト・照合（verify）・ノートブックに詰めるときは、作業中の ../homeos ではなく、この版を git から取り出して使う
（取り出した先は homeos_fabric/.engine/。git には入れない）。作業中の ../homeos で試したいときだけ、HOMEOS_ENGINE=work を付ける。
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

ENGINE_LIVE = "cdf66010b64bb0b54476769fe47e4a6979b964fa"     # 12/17 の Fabric の nb_homeos_live・nb_homeos_home と同じ（69ファイルを比べた）
ENGINE_D = "00720daea52b1ec9ba2696c5a451cd41910cf740"        # 6つの家の本番を回した版。D（家全体＋選び直す）の実演は、この版と six_homes を使う（12/22 指揮の決め）
D = os.environ.get("HOMEOS_ENGINE") == "d"                    # HOMEOS_ENGINE=d で D の版。ノートブックは nb_homeos_live_d
ENGINE = ENGINE_D if D else ENGINE_LIVE
_HOMEOS = Path(__file__).resolve().parents[2] / "homeos"   # 作業中の ../homeos（手元だけにある。ノートブックの中では無い）
_PIN = Path(__file__).resolve().parents[1] / ".engine" / ENGINE[:7]
BUNDLE = Path(__file__).resolve().parents[1] / "engine" / ENGINE[:7]   # 同梱した版（engine/bundle.py。git の履歴が無くても動く）。あればこちらを読む
EXTRA = ["homeos/explore/__init__.py", "homeos/explore/six_homes.py", "homeos/out/six_homes/決めた習慣.json"] if D else []   # D の版だけ一緒に取り出す（_PIN の下に同じ並びで置く）


def engine_dir() -> Path:
    """固定した版の homeos を入れたフォルダ（中に homeos/ がある）。同梱した版があればそれ。無ければ git から取り出す。"""
    if (BUNDLE / "homeos" / "homeos").is_dir():
        return BUNDLE / "homeos"
    pkg = _PIN / "homeos"
    if not (_PIN / "done").exists():                       # homeos には __init__.py がない（名前空間のパッケージ）ので、取り出し終わりの印を置く
        repo = _HOMEOS.parent
        names = subprocess.run(["git", "ls-tree", "-z", "--name-only", ENGINE, "homeos/homeos/"], cwd=repo,
                               capture_output=True, text=True, encoding="utf-8", check=True).stdout.split("\0")
        tmp = _PIN / "homeos.tmp"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        for n in names:
            if n.endswith((".py", ".json")):
                body = subprocess.run(["git", "show", f"{ENGINE}:./{n}"], cwd=repo, capture_output=True, check=True).stdout
                (tmp / Path(n).name).write_bytes(body)
        if pkg.exists():
            shutil.rmtree(pkg)
        tmp.rename(pkg)
        for n in EXTRA:                                      # explore/six_homes.py と 決めた習慣.json（six_homes は ROOT/out/six_homes を読む）
            q = _PIN / Path(n).relative_to("homeos")
            q.parent.mkdir(parents=True, exist_ok=True)
            q.write_bytes(subprocess.run(["git", "show", f"{ENGINE}:./{n}"], cwd=repo, capture_output=True, check=True).stdout)
        (_PIN / "done").write_text(ENGINE, encoding="utf-8")
    return _PIN


def _use(path: Path):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))


_BUNDLED = (BUNDLE / "homeos" / "homeos").is_dir()
if os.environ.get("HOMEOS_ENGINE") == "work" and _HOMEOS.is_dir():
    _use(_HOMEOS)
elif _BUNDLED or _HOMEOS.is_dir():
    _use(engine_dir())
    from homeos import real_weather as _rw                    # 天気の CSV: 同梱した版なら engine/<版>/research/data、git から取り出したならいつもの research/data
    _rw.DATA = (BUNDLE if _BUNDLED else _HOMEOS.parent) / "research" / "data"
    _rw.OBS, _rw.FC = _rw.DATA / _rw.OBS.name, _rw.DATA / _rw.FC.name

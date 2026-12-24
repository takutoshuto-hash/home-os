"""Fabric の品目を REST API（定義ファイルの送信）で作る・直す共通の道具。

サインインと接続先は小さい版のもの（poc_small/fabric_tools.py）を使う。ID は名前から引き、ファイルには書かない。
"""
import base64
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(1, str(HERE.parent / "poc_small"))
import fabric_tools as ft  # noqa: E402


def wait(r, every=3, limit=600):
    """202（長い処理）なら終わるまで待って、結果の JSON を返す。失敗は例外。"""
    if r.status_code != 202:
        return r.json() if r.text else {}
    loc, t0 = r.headers.get("Location"), time.time()
    while time.time() - t0 < limit:
        time.sleep(every)
        j = ft.api("GET", loc).json()
        if j.get("status") == "Failed":
            raise RuntimeError(json.dumps(j.get("error"), ensure_ascii=False)[:1500])
        if j.get("status") == "Succeeded":
            try:
                return ft.api("GET", loc + "/result").json()
            except RuntimeError:
                return {}
    raise TimeoutError("終わらない")


def find(kind, name):
    return next((i["id"] for i in ft.items() if i["type"] == kind and i["displayName"] == name), None)


def part(path, content):
    if not isinstance(content, (str, bytes)):
        content = json.dumps(content, ensure_ascii=False, indent=2)
    if isinstance(content, str):
        content = content.encode("utf-8")
    return {"path": path, "payload": base64.b64encode(content).decode(), "payloadType": "InlineBase64"}


def deploy(kind, coll, name, parts, fmt=None):
    """同じ名前があれば定義を差し替え、なければ作る。ID を返す。"""
    d = {"parts": parts, **({"format": fmt} if fmt else {})}
    ws, iid = ft.workspace_id(), find(kind, name)
    if iid:
        wait(ft.api("POST", f"/workspaces/{ws}/{coll}/{iid}/updateDefinition", json={"definition": d}))
        print(f"{kind} {name}: 差し替えた")
    else:
        wait(ft.api("POST", f"/workspaces/{ws}/{coll}", json={"displayName": name, "definition": d}))
        iid = find(kind, name)
        print(f"{kind} {name}: 作った")
    return iid


def definition(coll, iid, fmt=None):
    q = f"?format={fmt}" if fmt else ""
    j = wait(ft.api("POST", f"/workspaces/{ft.workspace_id()}/{coll}/{iid}/getDefinition{q}"))
    return {p["path"]: base64.b64decode(p["payload"]).decode("utf-8") for p in j["definition"]["parts"]}


def trial_only() -> str:
    """ワークスペースが無料の試用の容量（SKU が FT で始まる）に載っているか。違えば止まる（本人の指示 2026-12-16）。"""
    cid = ft.api("GET", f"/workspaces/{ft.workspace_id()}").json().get("capacityId")
    sku = next((c["sku"] for c in ft.api("GET", "/capacities").json()["value"] if c["id"].lower() == (cid or "").lower()), None)
    if not (sku or "").startswith("FT"):
        raise SystemExit(f"試用の容量ではない（{sku}）。何も動かさない")
    return sku


def start_notebook(iid):
    """ノートブックを起動する。起動はどれもここを通す（試用の容量のときだけ動く）。"""
    print("容量:", trial_only())
    return ft.api("POST", f"/workspaces/{ft.workspace_id()}/items/{iid}/jobs/instances?jobType=RunNotebook")


def run_notebook(iid, limit=900):
    """ノートブックをジョブで動かして終わるまで待つ。"""
    r = start_notebook(iid)
    loc, t0, last = r.headers["Location"], time.time(), None
    while time.time() - t0 < limit:
        time.sleep(5)
        j = ft.api("GET", loc).json()
        if j.get("status") != last:
            last = j.get("status")
            print(f"  {time.time() - t0:.0f}秒 {last}", flush=True)
        if last in ("Completed", "Failed", "Cancelled", "Deduped"):
            if last != "Completed":
                raise RuntimeError(json.dumps(j.get("failureReason"), ensure_ascii=False))
            return j
    raise TimeoutError(f"{limit}秒たっても終わらない（{last}）")


def python_notebook(cells, lakehouse=True):
    """Spark なしの Python ノートブックの中身。lh_homeos を既定の Lakehouse にする。"""
    dep = {}
    if lakehouse:
        dep = {"lakehouse": {"default_lakehouse": find("Lakehouse", "lh_homeos"), "default_lakehouse_name": "lh_homeos",
                             "default_lakehouse_workspace_id": ft.workspace_id()}}
    return {"nbformat": 4, "nbformat_minor": 5,
            "metadata": {"kernel_info": {"name": "jupyter", "jupyter_kernel_name": "python3.11"},
                         "kernelspec": {"name": "jupyter", "display_name": "Jupyter"},
                         "language_info": {"name": "python"},
                         "microsoft": {"language": "python", "language_group": "jupyter_python"},
                         "dependencies": dep},
            "cells": [{"cell_type": "code", "source": c.splitlines(keepends=True), "outputs": [],
                       "execution_count": None, "metadata": {}} for c in cells]}

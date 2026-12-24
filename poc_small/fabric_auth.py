"""Fabric へのサインイン（Entra ID）。キーは使わない。

初回だけブラウザでサインインし、「誰がサインインしたか」の記録（fabric_auth_record.json）を
手元に保存する。2回目からはその記録と Windows に暗号化して保存されたトークンを使うので、
ブラウザは開かない（トークンの期限切れなど、まれに再サインインを求められる）。
記録ファイルにはパスワードもキーも入っていないが、git には入れない。
"""
import json
import os
from pathlib import Path

from azure.identity import (AuthenticationRecord, InteractiveBrowserCredential,
                            TokenCachePersistenceOptions)

HERE = Path(__file__).parent
# 接続先の設定。別のワークスペース（作り直し）を使うときは、環境変数 HOMEOS_FABRIC_CONF に別の設定ファイル（fabric_local_<名前>.json）を指す
CONF_PATH = Path(os.environ.get("HOMEOS_FABRIC_CONF") or HERE / "fabric_local.json")
CONF = json.loads(CONF_PATH.read_text(encoding="utf-8"))
RECORD = HERE / "fabric_auth_record.json"
_cred = None


def credential():
    global _cred
    if _cred is None:
        rec = AuthenticationRecord.deserialize(RECORD.read_text(encoding="utf-8")) if RECORD.exists() else None
        _cred = InteractiveBrowserCredential(
            tenant_id=CONF["tenant_id"],
            login_hint=CONF.get("login_hint"),
            authentication_record=rec,
            cache_persistence_options=TokenCachePersistenceOptions(name="homeos_small"))
        if rec is None:
            rec = _cred.authenticate(scopes=["https://api.fabric.microsoft.com/.default"])
            RECORD.write_text(rec.serialize(), encoding="utf-8")
    return _cred

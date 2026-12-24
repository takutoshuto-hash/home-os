"""知らせ（Activator）ac_homeos_recs・ac_homeos_landing を REST API で作る。

  python activator/deploy.py recs|landing              # 止めたまま置く（shouldRun=false）
  python activator/deploy.py recs|landing start|stop   # 動かす／止める
  python activator/deploy.py recs|landing history      # 発火の記録（何回送ろうとしたか）
宛先は「いま Fabric に入っている本人」だけ。アドレスはサインインの情報から読み、ファイルにも画面にも出さない。
Activator のメールは同じテナントのアドレスにしか送れない（社外・ゲストは不可）。
"""
import base64
import datetime as dt
import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fabric_items as fi  # noqa: E402

V = "1.2.4"
EVERY = 60  # 秒
RULES = {
    "recs": {"name": "ac_homeos_recs", "fn": "NotifyRecs", "rule": "Home OS の勧めが入った",
             "subject": ["Home OS 今日の勧め: ", "@title"], "headline": ["@clock", " ", "@title"], "body": ["@message"]},
    "landing": {"name": "ac_homeos_landing", "fn": "NotifyLanding", "rule": "月末の着地が予算を超える見込み",
                "subject": ["Home OS ", "@month_label", "の家計: 予算を超える見込み"],
                "headline": ["@household_ja", " ", "@month_label", ": このままだと予算を超えます"],
                "body": ["@detail", "。見込みの出し方: ", "@method"]},
}


def me():
    t = fi.ft.cred().get_token("https://api.fabric.microsoft.com/.default").token.split(".")[1]
    c = json.loads(base64.urlsafe_b64decode(t + "=="))
    return c.get("upn") or c["unique_name"]


def ref(kind, guid):
    return {"kind": kind, "type": "complex", "arguments": [{"name": "entityId", "type": "string", "value": guid}]}


def words(parts):
    """'@列' は勧めの行の値、それ以外は固定の文字。"""
    return [{"kind": "EventFieldReference", "type": "complex", "arguments": [{"name": "fieldName", "type": "string", "value": p[1:]}]}
            if p.startswith("@") else {"name": "string", "type": "string", "value": p} for p in parts]


def entities(key, run, since=None):
    r, ws = RULES[key], fi.ft.workspace_id()
    g = lambda n: str(uuid.uuid5(uuid.NAMESPACE_URL, f"homeos/{key}/{n}"))  # noqa: E731  作り直しても同じ番号
    inbox = {"targetUniqueIdentifier": g("container")}
    since = since or dt.datetime.now(dt.timezone.utc)
    iso = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    source = {"templateId": "SourceEvent", "templateVersion": V, "steps": [{"name": "SourceEventStep", "id": g("s1"), "rows": [
        {"name": "SourceSelector", **{k: v for k, v in ref("SourceReference", g("source")).items() if k != "type"}}]}]}
    arr = lambda n, v: {"name": n, "type": "array", "values": v}  # noqa: E731
    rule = {"templateId": "EventTrigger", "templateVersion": V, "steps": [
        {"name": "FieldsDefaultsStep", "id": g("r1"), "rows": [
            {"name": "EventSelector", "kind": "Event", "arguments": [{"name": "event", **ref("EventReference", g("event"))}]}]},
        {"name": "EventDetectStep", "id": g("r2"), "rows": [{"name": "OnEveryValue", "kind": "OnEveryValue", "arguments": []}]},
        {"name": "ActStep", "id": g("r3"), "rows": [{"name": "EmailBinding", "kind": "EmailMessage", "arguments": [
            {"name": "messageLocale", "type": "string", "value": "ja-jp"},
            arr("sentTo", [{"type": "string", "value": me()}]), arr("copyTo", []), arr("bCCTo", []),
            arr("subject", words(r["subject"])), arr("headline", words(r["headline"])), arr("optionalMessage", words(r["body"])),
            arr("additionalInformation", [])]}]}]}
    view = lambda n, name, kind, inst, **kw: {"uniqueIdentifier": g(n), "type": "timeSeriesView-v1", "payload": {  # noqa: E731
        "name": name, "parentContainer": inbox, "definition": {"type": kind, "instance": json.dumps(inst, ensure_ascii=False), **kw}}}
    return [
        {"uniqueIdentifier": g("container"), "type": "container-v1", "payload": {"name": r["name"], "type": "kqlQueries"}},
        {"uniqueIdentifier": g("source"), "type": "kqlSource-v1", "payload": {
            "name": r["fn"], "runSettings": {"executionIntervalInSeconds": EVERY},
            "query": {"queryString": f"declare query_parameters(startTime:datetime, endTime:datetime);\n{r['fn']}(startTime, endTime)"},
            "eventhouseItem": {"itemId": fi.find("KQLDatabase", "eh_homeos"), "workspaceId": ws, "itemType": "KustoDatabase"},
            "queryParameters": [{"name": "startTime", "type": "DURATION_START", "value": iso(since)},
                                {"name": "endTime", "type": "DURATION_END", "value": iso(dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=1))}],
            "eventTimeSettings": {"timeFieldName": "written_utc", "ingestionDelayInSeconds": 0, "timeZone": "UTC"},
            "metadata": {"workspaceId": ws, "measureName": "", "querySetId": "", "queryId": ""}, "parentContainer": inbox}},
        view("event", r["fn"] + " の行", "Event", source),
        view("rule", r["rule"], "Rule", rule, settings={"shouldRun": run, "shouldApplyRuleOnUpdate": False}),
    ]


def put(key, run, since=None):
    return fi.deploy("Reflex", "reflexes", RULES[key]["name"], [fi.part("ReflexEntities.json", entities(key, run, since))])


def switch(key, run):
    """動かす・止めるだけを変える（読み取りの続きの位置は、いまの定義のものをそのまま使う）。"""
    iid = fi.find("Reflex", RULES[key]["name"])
    ents = json.loads(fi.definition("reflexes", iid)["ReflexEntities.json"])
    for e in ents:
        if e["type"] == "kqlSource-v1":
            e["payload"]["runSettings"]["isStopped"] = not run  # ルールだけ止めても、問い合わせは毎分走り続ける
        if e["payload"].get("definition", {}).get("type") == "Rule":
            e["payload"]["definition"]["settings"]["shouldRun"] = run
    fi.deploy("Reflex", "reflexes", RULES[key]["name"], [fi.part("ReflexEntities.json", ents)])


def history(key):
    iid = fi.find("Reflex", RULES[key]["name"])
    q = lambda s: fi.ft.api("POST", f"/workspaces/{fi.ft.workspace_id()}/reflexes/{iid}/queryActivations", json={"query": s}).json()["tables"][0]  # noqa: E731
    out = []
    for row in q(".show tables")["rows"]:
        t = q(f"{row[0]} | take 100")  # 時刻の列 ___time は、1回も発火していない間は無い（並べ替えに使うとエラー）
        cols = [c["columnName"] for c in t["columns"]]
        out.append((row[3], cols, t["rows"]))
    return out


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    key, act = sys.argv[1], (sys.argv[2:] or ["put"])[0]
    if act == "put":
        put(key, False)
    elif act in ("start", "stop"):
        switch(key, act == "start")
    else:
        for name, cols, rows in history(key):
            print(name, "発火", len(rows), "回")
            for r in rows:
                d = {c: v for c, v in zip(cols, r) if v not in (None, "")}
                print("  ", {k: ("（本人）" if "@" in str(v) else v) for k, v in d.items()})

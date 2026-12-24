"""セマンティックモデル sm_homeos（Direct Lake・Lakehouse lh_homeos の rpt_* 表）を REST API で作る。

  python powerbi/model.py            # 作る／差し替える → 読み直し（refresh）→ DAX で確かめる
見出しの数字はすべてメジャーで作り、Lakehouse の表には手を入れない。
"""
import json
import sys
import time
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[1] / "live_clock")]
import requests  # noqa: E402

import compare_cols  # noqa: E402
import fabric_items as fi  # noqa: E402

NAME = "sm_homeos"
S, I, D, B, T = "string", "int64", "double", "boolean", "dateTime"
K = {"household": S, "household_ja": S, "seed": I, "mode": S, "mode_ja": S}
TABLES = {
    "rpt_household": {"household": S, "household_ja": S, "household_no": I, "now_label": S},
    "rpt_position": {**K, "as_of": T, "is_now": B, "item_no": I, "item": S, "unit": S, "actual_day": D, "ideal_day": D, "gap_day": D,
                     "mtd": D, "budget_month": D, "landing_keep": D, "landing_act": D, "over_keep": D, "landing_method": S},
    "rpt_month": {**K, "month": S, "value": D, "ideal": D, "item_no": I, "item": S, "unit": S},
    # 画面1「今」。ノートブック nb_homeos_now（live_clock/now_tables.py）が、変わったときだけ書く
    "now_state": {"run_id": S, "household": S, "day_label": S, "clock": S, "laundry": S, "dinner": S, "battery_kwh": D, "battery_cap": D,
                  "solar_kwh": D, "elec_yen": D, "stock_g": D, "rain_max": D, "rain_hour": D, "saved_utc": S},
    "now_feed": {"feed_no": I, "clock": S, "what": S, "sec": D},
    "now_recs": {"rec_no": I, "clock": S, "title": S, "chosen_label": S, "changed": B, "keep_text": S, "act_text": S, "d_food_yen": D,
                 "d_elec_yen": D, "d_chore_min": D, "d_loss_g": D, "sec": D},
    "now_compare": {"opt_no": I, "label": S, "is_chosen": B, "is_keep": B, **{n: D for n, _ in compare_cols.fields()}, "horizon_days": D, "futures": I},
    "now_outcome": {"out_no": I, "at_label": S, "title": S, "exp_gain": D, "act_gain": D, "result": S},
}


def _pos(item, col):
    return f'CALCULATE(AVERAGE(rpt_position[{col}]), rpt_position[item] = "{item}")'


def _unit(expr, fmt="#,0"):
    return (f'VAR x = {expr} RETURN IF(ISBLANK(x), "－", FORMAT(x, IF(SELECTEDVALUE(rpt_position[unit]) = "g", "0.0", "{fmt}"))'
            f' & SELECTEDVALUE(rpt_position[unit]))')


def _year(expr, sign=""):
    """月の平均を日数で重みづけして1年の平均にし、単位を付ける。"""
    f = "+#,0.0;-#,0.0;0" if sign else "#,0.0"
    return ('VAR x = AVERAGEX(ADDCOLUMNS(VALUES(rpt_month[month]), "v", ' + expr + ', "n", DAY(EOMONTH(DATEVALUE(rpt_month[month] & "-01"), 0))), [v] * [n])'
            ' / AVERAGEX(VALUES(rpt_month[month]), DAY(EOMONTH(DATEVALUE(rpt_month[month] & "-01"), 0)))'
            f' RETURN IF(ISBLANK(x), BLANK(), FORMAT(x, "{f}") & SUBSTITUTE(SELECTEDVALUE(rpt_month[unit]), "/日", ""))')


def _rec(expr):
    return f"CALCULATE({expr}, now_recs[rec_no] = 1)"


def _of_now(m):
    """いま動いている家族（now_state）の分だけにする。ライブの日と見込みの日が違うときは、別の日の数字を見せないように空にする。"""
    return (f'CALCULATE(IF(FORMAT(MAX(rpt_position[as_of]), "M月d日") = MAX(now_state[day_label]), [{m}]),'
            ' TREATAS(VALUES(now_state[household]), rpt_household[household]))')


MEASURES = {
    "rpt_household": [
        ("会議の日", 'SELECTEDVALUE(rpt_household[household_ja]) & "　" & SELECTEDVALUE(rpt_household[now_label])', None),
    ],
    "rpt_position": [
        ("理想", "AVERAGE(rpt_position[ideal_day])", "#,0"),
        ("現在地", "AVERAGE(rpt_position[actual_day])", "#,0"),
        ("理想との差", "AVERAGE(rpt_position[gap_day])", "+#,0;-#,0;0"),
        ("家族が決めた理想（1日）", _unit("[理想]"), None),
        ("今月ここまで（1日平均）", _unit("[現在地]"), None),
        ("差", 'VAR x = [理想との差] RETURN IF(ISBLANK(x), BLANK(), FORMAT(x, IF(SELECTEDVALUE(rpt_position[unit]) = "g",'
              ' "+0.0;-0.0;0", "+#,0;-#,0;0")) & SELECTEDVALUE(rpt_position[unit]))', None),
        ("今月の予算", _unit("AVERAGE(rpt_position[budget_month])"), None),
        ("月末の着地（このままだと）", _unit("AVERAGE(rpt_position[landing_keep])"), None),
        ("月末の着地（こうすると）", 'VAR x = AVERAGE(rpt_position[landing_act]) RETURN IF(ISBLANK(x), IF(ISBLANK(AVERAGE('
                          'rpt_position[budget_month])), "－", "見込みを作成中"), FORMAT(x, "#,0") & SELECTEDVALUE(rpt_position[unit]))', None),
        ("いまの理想", _of_now("家族が決めた理想（1日）"), None),
        ("いまの平均", _of_now("今月ここまで（1日平均）"), None),
        ("いまの予算", _of_now("今月の予算"), None),
        ("いまの着地", _of_now("月末の着地（このままだと）"), None),
        ("いまの着地（こうすると）", _of_now("月末の着地（こうすると）"), None),
        ("いまの一言", f'COALESCE({_of_now("経営の一言")}, "この日の月末の見込みは、まだありません")', None),
        ("食費の予算", _pos("食費", "budget_month"), "#,0円"),
        ("食費の今月ここまで", _pos("食費", "mtd"), "#,0円"),
        ("食費の着地（このままだと）", _pos("食費", "landing_keep"), "#,0円"),
        ("食費の着地（こうすると）", _pos("食費", "landing_act"), "#,0円"),
        ("食費の予算との差", _pos("食費", "over_keep"), "+#,0円;-#,0円;0円"),
        ("電気代の予算", _pos("電気代", "budget_month"), "#,0円"),
        ("電気代の着地（このままだと）", _pos("電気代", "landing_keep"), "#,0円"),
        ("電気代の予算との差", _pos("電気代", "over_keep"), "+#,0円;-#,0円;0円"),
        ("経営の一言", 'VAR x = [食費の予算との差] RETURN IF(ISBLANK(x), BLANK(), "このままだと、今月の食費は予算を" & '
                  'FORMAT(ABS(x), "#,0") & IF(x > 0, "円 超える見込み", "円 下回る見込み"))', None),
    ],
    "rpt_month": [
        ("月の値", "AVERAGE(rpt_month[value])", "#,0.0"),
        ("月の理想", "AVERAGE(rpt_month[ideal])", "#,0.0"),
        ("今までどおり", 'CALCULATE([月の値], rpt_month[mode] = "baseline")', "#,0.0"),
        ("Home OS", 'CALCULATE([月の値], rpt_month[mode] = "homeos")', "#,0.0"),
        ("理想（年）", _year("[月の理想]"), None),
        ("今までどおり（年）", _year("[今までどおり]"), None),
        ("Home OS（年）", _year("[Home OS]"), None),
        ("変わった分（年）", _year("[Home OS] - [今までどおり]", "+"), None),
    ],
    "now_state": [
        ("いまの時刻", 'SWITCH(MAX(now_state[household]), "single", "独身", "elderly", "老夫婦", "ファミリー") & "　" & MAX(now_state[day_label])'
                  ' & "　いま " & MAX(now_state[clock])', None),
        ("今日の雨", 'VAR r = MAX(now_state[rain_max]) VAR h = MAX(now_state[rain_hour]) RETURN IF(ISBLANK(r), "－", FORMAT(r, "0%") & IF(ISBLANK(h), "", "（" & h & "時ごろ）"))', None),
        ("洗濯物", "MAX(now_state[laundry])", None),
        ("今夜の夕食", "MAX(now_state[dinner])", None),
        ("蓄電池", 'VAR c = MAX(now_state[battery_cap]) RETURN IF(c > 0, FORMAT(MAX(now_state[battery_kwh]) / c, "0%"), "なし")', None),
        ("今日の発電", 'FORMAT(MAX(now_state[solar_kwh]), "0.0") & "kWh"', None),
        ("冷蔵庫の中身", 'FORMAT(MAX(now_state[stock_g]) / 1000, "0.0") & "kg"', None),
        ("書いた時刻", "MAX(now_state[saved_utc])", None),
    ],
    "now_feed": [("勧めまでの秒", 'IF(ISEMPTY(now_feed), BLANK(), IF(ISBLANK(MAX(now_feed[sec])), "－", FORMAT(MAX(now_feed[sec]), "0.0") & "秒"))', None)],
    "now_recs": [
        ("いま起きたこと", _rec('MAX(now_recs[clock]) & "　" & MAX(now_recs[title])'), None),
        ("このままだと", _rec("MAX(now_recs[keep_text])"), None),
        ("今の勧め", _rec("MAX(now_recs[chosen_label])"), None),
        ("こうすると", _rec('VAR t = MAX(now_recs[act_text]) VAR p = SEARCH("と、", t, 1, 0) RETURN IF(p > 0, MID(t, p + 2, 200), t)'), None),
        ("返答の秒", _rec('FORMAT(MAX(now_recs[sec]), "0.0") & "秒"'), None),
        ("勧めの差", _rec('"食費 " & FORMAT(SUM(now_recs[d_food_yen]), "+#,0;-#,0;0") & "円　　電気代 " & FORMAT(SUM(now_recs[d_elec_yen]), "+#,0;-#,0;0")'
                     ' & "円　　家事 " & FORMAT(SUM(now_recs[d_chore_min]), "+#,0;-#,0;0") & "分　　捨てる食材 " & FORMAT(SUM(now_recs[d_loss_g]), "+#,0;-#,0;0") & "g"'), None),
    ],
    "now_compare": [
        ("行動", 'IF(ISEMPTY(now_compare), BLANK(), IF(COUNTROWS(FILTER(now_compare, now_compare[is_chosen])) > 0, "◎ ", "　 ") & MAX(now_compare[label]))', None),
        *[("比べた" + c["head"], compare_cols.dax(c), None) for c in compare_cols.COLS],
        ("行の色", 'IF(COUNTROWS(FILTER(now_compare, now_compare[is_chosen])) > 0, "#DCEBFA", "#FFFFFF")', None),
        ("比べ方", '"この先" & FORMAT(MAX(now_compare[horizon_days]), "0.0") & "日を、ありえる未来" & MAX(now_compare[futures]) & "通りで動かした平均。'
                + compare_cols.NOTE + '"', None),
    ],
    "now_outcome": [
        ("見込みの得", 'IF(ISEMPTY(now_outcome), BLANK(), FORMAT(MAX(now_outcome[exp_gain]), "+#,0;-#,0;0"))', None),
        ("実際の得", 'IF(ISEMPTY(now_outcome), BLANK(), IF(ISBLANK(MAX(now_outcome[act_gain])), "－", FORMAT(MAX(now_outcome[act_gain]), "+#,0;-#,0;0")))', None),
    ],
}
SORT = {("rpt_household", "household_ja"): "household_no", ("rpt_position", "item"): "item_no", ("rpt_month", "item"): "item_no"}


def bim():
    ws, lh = fi.ft.workspace_id(), fi.find("Lakehouse", "lh_homeos")
    tables = []
    for t, cols in TABLES.items():
        tables.append({
            "name": t,
            "columns": [{"name": c, "dataType": ty, "sourceColumn": c, "lineageTag": f"{t}-{c}", "summarizeBy": "none",
                         **({"formatString": "yyyy-mm-dd"} if ty == T else {}),
                         **({"sortByColumn": SORT[(t, c)]} if (t, c) in SORT else {})} for c, ty in cols.items()],
            "partitions": [{"name": t, "mode": "directLake",
                            "source": {"type": "entity", "entityName": t, "schemaName": "dbo", "expressionSource": "DL"}}],
            "measures": [{"name": n, "expression": e, **({"formatString": f} if f else {})} for n, e, f in MEASURES.get(t, [])],
        })
    return {"compatibilityLevel": 1604, "model": {
        "culture": "ja-JP", "defaultPowerBIDataSourceVersion": "powerBI_V3", "discourageImplicitMeasures": True,
        "expressions": [{"name": "DL", "kind": "m", "expression": [
            "let", f'    Source = AzureStorage.DataLake("https://onelake.dfs.fabric.microsoft.com/{ws}/{lh}", [HierarchicalNavigation=true])',
            "in", "    Source"]}],
        "tables": tables,
        "relationships": [{"name": f"{t}-household", "fromTable": t, "fromColumn": "household",
                           "toTable": "rpt_household", "toColumn": "household"} for t in TABLES if t in ("rpt_position", "rpt_month")]}}


def pbi(method, path, **kw):
    tok = fi.ft.cred().get_token("https://analysis.windows.net/powerbi/api/.default").token
    r = requests.request(method, f"https://api.powerbi.com/v1.0/myorg/groups/{fi.ft.workspace_id()}{path}",
                         headers={"Authorization": "Bearer " + tok}, timeout=120, **kw)
    if r.status_code >= 400:
        raise RuntimeError(f"{method} {path} -> {r.status_code} {r.text[:800]}")
    return r


def refresh(mid, tries=8):
    """Delta の今の版を読ませる。Lakehouse に新しく作った表は、モデルから見えるまで数分かかることがある
    （12/15 は約4分。その間は「表がないか、権限がない」で失敗する）ので、間を空けてやり直す。"""
    for i in range(tries):
        pbi("POST", f"/datasets/{mid}/refreshes", json={"type": "full"})
        j = {"status": "Unknown"}
        while j["status"] == "Unknown":
            time.sleep(3)
            j = pbi("GET", f"/datasets/{mid}/refreshes?$top=1").json()["value"][0]
        print("refresh:", j["status"], (j.get("serviceExceptionJson") or "")[:300])
        if j["status"] == "Completed":
            return
        if "not exist" not in (j.get("serviceExceptionJson") or ""):
            break
        time.sleep(45)
    raise RuntimeError("読み直しに失敗")


def dax(mid, q):
    r = pbi("POST", f"/datasets/{mid}/executeQueries", json={"queries": [{"query": q}]})
    return r.json()["results"][0]["tables"][0]["rows"]


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    mid = fi.deploy("SemanticModel", "semanticModels", NAME, [
        fi.part("definition.pbism", {"version": "4.0", "settings": {}}), fi.part("model.bim", bim())])
    refresh(mid)
    print(json.dumps(dax(mid, """EVALUATE SUMMARIZECOLUMNS(rpt_household[household_ja], rpt_position[item],
      TREATAS({1}, rpt_position[seed]), TREATAS({"homeos"}, rpt_position[mode]), TREATAS({TRUE}, rpt_position[is_now]),
      "会議の日", [会議の日], "理想", [家族が決めた理想（1日）], "いま", [今月ここまで（1日平均）], "差", [差], "予算", [今月の予算],
      "着地", [月末の着地（このままだと）])"""), ensure_ascii=False, indent=0))
    print(json.dumps(dax(mid, """EVALUATE SUMMARIZECOLUMNS(rpt_household[household_ja], rpt_month[item], TREATAS({1}, rpt_month[seed]),
      "理想", [理想（年）], "今までどおり", [今までどおり（年）], "Home OS", [Home OS（年）], "変化", [変わった分（年）])"""), ensure_ascii=False, indent=0))

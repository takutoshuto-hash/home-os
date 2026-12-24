"""家庭経営ダッシュボード（Fabric のリアルタイム ダッシュボード、品目 KQLDashboard）を作る・差し替える。

  python dashboard/dashboard.py          # 今のワークスペース（HOMEOS_FABRIC_CONF）に「わが家の経営会議」を作る
  python dashboard/dashboard.py --show   # 送った定義を読み戻して、タイルの数を見る

Power BI の品目ではないので、Pro なしで作れて見られる（12/23 に試用の容量の上で確かめた。手順書）。
自動の更新は入れない（予定を作らない）。ID は実行のときに引き、ファイルには書かない。
4ページ: 1 わが家の経営ダッシュボード／2 リアルタイム経営判断／3 家庭の経営シミュレーション／4 経営判断の検証
"""
import json
import sys
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import fabric_items as fi  # noqa: E402
from queries import Q  # noqa: E402

NAME = "わが家の経営会議"
NS = uuid.UUID("6f1c2b1e-0000-4000-8000-000000000000")       # タイルの ID を名前から決める（作り直しても同じ定義になる）


def uid(name):
    return str(uuid.uuid5(NS, name))


PAGES = ["わが家の経営ダッシュボード", "リアルタイム経営判断", "家庭の経営シミュレーション", "経営判断の検証"]
SIM = "仮想の家庭のシミュレーション結果です。"

MD = {
    "p1_head": f"**わが家の経営ダッシュボード**　｜　{SIM}4人家族の1週間（2025年9月15日〜21日）を、今までどおりの家と比べました。",
    "p2_head": f"**リアルタイム経営判断**\n\n{SIM}家族から連絡が届くたびに、その場で行動を比べて、いちばん良いものを提案しました。",
    "p2_flow": ("**Fabric の中のデータの流れ**\n\n"
                "家族からの連絡 → **Eventstream**（受ける）→ **Eventhouse**（ためる・場面に気づく）→ "
                "**ノートブック**（選択肢を比べて選ぶ）→ **Eventhouse の勧めの表**（残す）→ 家に届く\n\n"
                "**Lakehouse** は、1年のシミュレーション結果（3ページと4ページの元）の置き場です。"),
    "p2_note": "右の4列は、提案の時刻までに家から届いていた家の写し（冷蔵庫・夕食の予定・洗濯）と、最新の予報（その予報の中で、いちばん高い1時間の雨の確率）です。家にいる人や家族の予定は、写しの要約に入っていないので出していません。",
    "p3_head": (f"**家庭の経営シミュレーション**\n\n{SIM}上の「家庭」で、4人家族・単身・老夫婦を切り替えられます。"
                "数は1週間あたり、10年の平均。時間は家事と買い物の分、お金は食費と電気代の円。決まりを破った回数は、家で決めた守る条件を破った回数。\n\n"
                "**すべての家庭に共通の正解はありません。** 単身では「時間重視」と「両方」が同じになり、どちらもお金はふえます。"
                "単身と老夫婦には「その場で選び直す」両方の家が無いので、両方は家全体で決める家の数です。"),
    "p4_head": f"**経営判断の検証**\n\n{SIM}提案の見込みが当たったか、Fabric の結果が手元の PC と同じかを確かめました。",
    "p4_check_note": ("**見込み**＝提案のときの「今のままと比べた」見込みの和。**実際**＝同じ習慣で、その場で選び直す家と選び直さない家の差。"
                      "差が実際の1割以内なら「当たり」。\n\n**時間の見込みは当たり、お金の見込みは外れ**（1年では向きが逆）。"
                      "見込みはその週の終わりまでしか数えず、冷蔵庫の在庫を通じて次の週に持ち越す分が入っていない、と見ています（まだ確かめていません）。"),
    "p4_same": ("**Fabric と手元の PC は同じ答えか**（12/23 に手で確かめた数。表からではありません）\n\n"
                "- 判断: 7件中7件が手元の計算と一致。毎日の記録も一致\n"
                "- 1年のシミュレーション: 380本すべてが手元と同じ\n"
                "- 何も無いワークスペースからの作り直し（git の履歴の無い写しから。この4ページの画面を含む）: 2分38秒。"
                "作りたての Eventhouse の一時的なエラーで1回止まり、やり直した分を含む。そこでも判断 7件中7件が一致\n"
                "- それより前の構成の作り直しは、2分32秒（前の版の画面を含む）と 2分21秒（画面なし）"),
}

BLUE, GREEN, RED = "blue", "green", "red"


def rule(name, column, op, value, color, vt):
    return {"id": uid("rule:" + name), "ruleName": "", "applyTo": "cells", "visualType": vt, "ruleType": "colorByCondition",
            "chainingOperator": "and", "colorStyle": "bold", "applyToColumn": column,
            "conditions": [{"column": column, "operator": op, "values": [value]}],
            "color": color, "tag": "", "icon": None, "hideText": False}


def stat(value_col, label_col, n, color, size="large", orient="horizontal"):
    o = {"multiStat__textSize": size, "multiStat__valueColumn": value_col, "multiStat__labelColumn": label_col,
         "multiStat__displayOrientation": orient, "multiStat__slot": {"width": n if orient == "horizontal" else 1, "height": 1 if orient == "horizontal" else n}}
    if color:
        o |= {"colorRulesDisabled": False, "colorRules": [rule("stat:" + value_col + color, value_col, "!=", "", color, "multistat")]}
    return o


def scatter():
    return {"xColumn": "お金の増減（円／週）", "yColumns": ["時間の余裕（分／週）"], "seriesColumns": ["経営方針"],
            "xColumnTitle": "お金の増減（円／週）　← 節約 ｜ ふえる →", "yColumnTitle": "時間の余裕（分／週）",
            "hideLegend": False, "legendLocation": "bottom", "hideDataLabels": False,
            # 0 の縦線と横線で4つに分ける。凡例は下（右に置くと、右の端の点が凡例に寄る）。横軸の範囲は部品で決められない
            "verticalLine": "0", "xAxisScale": "linear", "forceAxisTicks": True,
            "multipleYAxes": {"base": {"id": "-1", "label": "", "columns": [], "yAxisMaximumValue": None, "yAxisMinimumValue": None,
                                       "yAxisScale": "linear", "horizontalLines": [{"id": str(uid("zero-line")), "value": 0}]},
                              "additional": [], "showMultiplePanels": False}}


def judge_rules():
    return {"colorRulesDisabled": False, "colorRules": [
        rule("t_ok", "時間は", "==", "当たり", GREEN, "table"), rule("t_ng", "時間は", "==", "外れ（改善が必要）", RED, "table"),
        rule("y_ok", "お金は", "==", "当たり", GREEN, "table"), rule("y_ng", "お金は", "==", "外れ（改善が必要）", RED, "table")]}


# (ページ, 名前, 種類, x, y, 幅, 高さ, タイトル, 見た目)
TILES = [
    (0, "p1_head", "markdown", 0, 0, 24, 1, "", None),
    (0, "card_time", "multistat", 0, 1, 12, 4, "時間", stat("値", "説明", 1, BLUE)),
    (0, "card_yen", "multistat", 12, 1, 12, 4, "お金", stat("値", "説明", 1, GREEN)),
    (0, "quadrant", "scatter", 0, 5, 14, 9, "お金と時間の4象限（右＝お金がふえる・上＝時間に余裕。4人家族・10年の平均）", scatter()),
    (0, "best", "multistat", 14, 5, 10, 9, "今週の経営判断（いちばん効いた1件）", stat("内容", "項目", 3, None, "small", "vertical")),
    (0, "counts", "multistat", 0, 14, 24, 3, "", stat("件数", "項目", 3, None, "small")),

    (1, "p2_head", "markdown", 0, 0, 24, 2, "", None),
    (1, "recs", "table", 0, 2, 24, 8, "届いた連絡と提案（見込みは今のままと比べた差。右の4列は、そのとき届いていたデータ）", None),
    (1, "p2_note", "markdown", 0, 10, 24, 2, "", None),
    (1, "p2_flow", "markdown", 0, 12, 14, 6, "", None),
    (1, "latest", "multistat", 14, 12, 10, 6, "記録から", stat("値", "項目", 2, None, "small", "vertical")),

    (2, "p3_head", "markdown", 0, 0, 24, 3, "", None),
    (2, "sim", "table", 0, 3, 14, 6, "経営方針ごとの1週間（余裕と増減は、今までどおりとの差）", None),
    (2, "sim_quadrant", "scatter", 14, 3, 10, 10, "お金と時間の4象限（右＝お金がふえる・上＝時間に余裕）", scatter()),
    (2, "decide", "table", 0, 9, 14, 4, "決め方の比べ（4人家族、1週間あたり。今までどおりとの差）", None),

    (3, "p4_head", "markdown", 0, 0, 24, 2, "", None),
    (3, "check", "table", 0, 2, 24, 4, "答え合わせ（見込みと実際）", judge_rules()),
    (3, "p4_check_note", "markdown", 0, 6, 24, 3, "", None),
    (3, "p4_same", "markdown", 0, 9, 14, 6, "", None),
    (3, "overlap", "multistat", 14, 9, 10, 6, "届いた出来事（記録から）", stat("値", "項目", 2, None, "small", "vertical")),
]


def body(ws, db_id, uri):
    pages = [uid(f"page:{i}") for i in range(len(PAGES))]
    src = uid("eh_homeos")
    tiles, queries = [], []
    for pg, name, kind, x, y, w, h, title, opts in TILES:
        t = {"id": uid("tile:" + name), "title": title, "pageId": pages[pg], "layout": {"x": x, "y": y, "width": w, "height": h}}
        if not title:
            t["hideTitle"] = True
        if kind == "markdown":
            t |= {"visualType": "markdownCard", "markdownText": MD[name], "visualOptions": {}}
        else:
            qid = uid("query:" + name)
            used = ["_household"] if "_household" in Q[name] else []
            queries.append({"id": qid, "dataSource": {"kind": "inline", "dataSourceId": src}, "text": Q[name], "usedVariables": used})
            t |= {"visualType": kind, "queryRef": {"kind": "query", "queryId": qid}, "visualOptions": opts or {}}
        tiles.append(t)
    household = {"kind": "string", "id": uid("param:household"), "displayName": "家庭", "description": "",
                 "variableName": "_household", "selectionType": "scalar", "includeAllOption": False,
                 "defaultValue": {"kind": "value", "value": "family"},
                 "dataSource": {"kind": "static", "values": [{"value": "family", "displayText": "4人家族"},
                                                             {"value": "single", "displayText": "単身"},
                                                             {"value": "elderly", "displayText": "老夫婦"}]},
                 "showOnPages": {"kind": "selection", "pageIds": [pages[2]]}}
    return {
        "schema_version": "52", "title": NAME, "autoRefresh": {"enabled": False},
        "baseQueries": [], "parameters": [household],
        "pages": [{"id": p, "name": n} for p, n in zip(pages, PAGES)],
        "dataSources": [{"id": src, "name": "eh_homeos", "kind": "kusto-trident", "scopeId": "kusto-trident",
                         "clusterUri": uri, "database": db_id, "workspace": ws}],
        "queries": queries, "tiles": tiles,
    }


def build():
    fi.trial_only()
    ws, db_id = fi.ft.workspace_id(), fi.find("KQLDatabase", "eh_homeos")
    d = body(ws, db_id, fi.ft.kusto_uri())
    iid = fi.deploy("KQLDashboard", "kqlDashboards", NAME, [fi.part("RealTimeDashboard.json", d)])
    return iid


def show():
    iid = fi.find("KQLDashboard", NAME)
    d = json.loads(fi.definition("kqlDashboards", iid)["RealTimeDashboard.json"])
    print("ページ", len(d.get("pages", [])), "タイル", len(d.get("tiles", [])), "問い合わせ", len(d.get("queries", [])),
          "データ", len(d.get("dataSources", [])), "切り替え", len(d.get("parameters", [])))
    return d


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if "--show" in sys.argv:
        show()
    else:
        build()
        show()

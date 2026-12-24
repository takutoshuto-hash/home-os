"""レポート「わが家の経営会議」（PBIR・2ページ）を REST API で作る。モデルは model.py の sm_homeos。

  python powerbi/report.py           # 作る／差し替える
  python powerbi/report.py --export  # そのあと PDF に書き出す（powerbi/png/report.pdf）
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import model as m  # noqa: E402
from model import compare_cols  # noqa: E402

fi = m.fi
NAME = "わが家の経営会議"
SCHEMA = "https://developer.microsoft.com/json-schemas/fabric/item/report/"
GRAY, BLUE, GREEN, INK, PALE = "#9AA3AD", "#1F6FB2", "#2E8B57", "#22313F", "#F4F7FA"
REFRESH = True  # 1ページ目を5秒ごとに更新。容量の管理設定（既定は最短5分）の方が長いと、そちらが効く
FONT = "Segoe UI"  # Meiryo UI などを指定すると、サーバー側の書き出しで明朝体に化けた


def lit(v):
    if isinstance(v, bool):
        s = "true" if v else "false"
    elif isinstance(v, int):
        s = f"{v}L"
    elif isinstance(v, float):
        s = f"{v}D"
    else:
        s = "'" + str(v).replace("'", "''") + "'"
    return {"expr": {"Literal": {"Value": s}}}


def color(c):
    return {"solid": {"color": lit(c)}}


def field(ref, src="Entity", alias=None):
    """'表[列]' は列、'表.メジャー' はメジャー。"""
    if "[" in ref:
        t, c = ref[:-1].split("[")
        return {"Column": {"Expression": {"SourceRef": {src: alias or t}}, "Property": c}}
    t, c = ref.split(".", 1)
    return {"Measure": {"Expression": {"SourceRef": {src: alias or t}}, "Property": c}}


def proj(ref, name=None):
    q = ref.replace("[", ".").rstrip("]")
    return {"field": field(ref), "queryRef": q, "nativeQueryRef": q.split(".", 1)[1], **({"displayName": name} if name else {})}


def where(ref, values):
    t = ref.split("[")[0]
    return {"Version": 2, "From": [{"Name": "t", "Entity": t, "Type": 0}], "Where": [{"Condition": {"In": {
        "Expressions": [field(ref, "Source", "t")], "Values": [[lit(v)["expr"]] for v in values]}}}]}


def filt(*pairs):
    return {"filters": [{"name": f"f{i}_{ref.split('[')[1][:-1]}", "field": field(ref), "type": "Categorical",
                         "filter": where(ref, vs), "howCreated": "User"} for i, (ref, vs) in enumerate(pairs)]}


def visual(name, kind, box, roles=None, objects=None, title=None, filters=None, sort=None, bg=True):
    x, y, w, h = box
    v = {"visualType": kind, "drillFilterOtherVisuals": True}
    if roles:
        v["query"] = {"queryState": {r: {"projections": ps} for r, ps in roles.items()}}
        if sort:
            v["query"]["sortDefinition"] = {"sort": [{"field": field(s.lstrip("-")), "direction": "Descending" if s[0] == "-" else "Ascending"} for s in sort]}
    if objects:
        v["objects"] = objects
    vc = {"title": [{"properties": {"show": lit(bool(title)), **({"text": lit(title), "fontSize": lit(12.0), "bold": lit(True),
                                    "fontFamily": lit(FONT), "fontColor": color(INK)} if title else {})}}],
          "background": [{"properties": {"show": lit(bg), "color": color("#FFFFFF"), "transparency": lit(0.0)}}]}
    if bg:
        vc["border"] = [{"properties": {"show": lit(True), "color": color("#DDE3E9"), "radius": lit(6.0)}}]
    v["visualContainerObjects"] = vc
    return name, {"$schema": SCHEMA + "definition/visualContainer/2.9.0/schema.json", "name": name,
                  "position": {"x": x, "y": y, "z": 1000, "width": w, "height": h, "tabOrder": y * 10 + x // 10},
                  "visual": v, **({"filterConfig": filters} if filters else {})}


def text(name, box, runs, size=14):
    paras = [{"textRuns": [{"value": t, "textStyle": {"fontSize": f"{s or size}pt", "fontFamily": FONT, "color": c or INK,
                                                      **({"fontWeight": "bold"} if b else {})}}]} for t, s, c, b in runs]
    return visual(name, "textbox", box, objects={"general": [{"properties": {"paragraphs": paras}}]}, bg=False)


def big(name, box, ref, size, c=INK):
    return visual(name, "card", box, {"Values": [proj(ref)]}, bg=False, objects={
        "labels": [{"properties": {"fontSize": lit(float(size)), "color": color(c), "fontFamily": lit(FONT), "bold": lit(True)}}],
        "categoryLabels": [{"properties": {"show": lit(False)}}], "wordWrap": [{"properties": {"show": lit(True)}}]})


def tile(name, box, ref, title, size, c=INK):
    """見出しつきの1枚。値は文字のメジャー。"""
    n, v = visual(name, "card", box, {"Values": [proj(ref)]}, title=title, objects={
        "labels": [{"properties": {"fontSize": lit(float(size)), "color": color(c), "fontFamily": lit(FONT), "bold": lit(True)}}],
        "categoryLabels": [{"properties": {"show": lit(False)}}], "wordWrap": [{"properties": {"show": lit(True)}}]})
    v["visual"]["visualContainerObjects"]["title"][0]["properties"]["fontSize"] = lit(10.0)
    return n, v


def slicer(name, box):
    ref = "rpt_household[household_ja]"
    return visual(name, "slicer", box, {"Values": [{**proj(ref), "active": True}]}, bg=False, objects={
        "data": [{"properties": {"mode": lit("Dropdown")}}], "header": [{"properties": {"show": lit(False)}}],
        "selection": [{"properties": {"singleSelect": lit(True)}}],
        "general": [{"properties": {"filter": {"filter": where(ref, ["ファミリー"])}}}]})


def table(name, box, cols, title, sort, widths, size=10.5, back=None):
    """back: 行の背景の色を返すメジャー。"""
    obj = {"grid": [{"properties": {"textSize": lit(size), "rowPadding": lit(1.0 if back else 5.0)}}],
           "columnHeaders": [{"properties": {"fontFamily": lit(FONT), "fontSize": lit(size), "bold": lit(True),
                                             "backColor": color(PALE), "wordWrap": lit(not back), "autoSizeColumnWidth": lit(False)}}],
           "values": [{"properties": {"fontFamily": lit(FONT), "fontSize": lit(size), "wordWrap": lit(True)}}],
           "total": [{"properties": {"totals": lit(False)}}],
           "columnWidth": [{"properties": {"value": lit(float(w))}, "selector": {"metadata": proj(c)["queryRef"]}}
                           for (c, _), w in zip(cols, widths)]}
    if back:
        obj["values"] += [{"properties": {"backColor": {"solid": {"color": {"expr": field(back)}}}},
                           "selector": {"data": [{"dataViewWildcard": {"matchingOption": 1}}], "metadata": proj(c)["queryRef"]}} for c, _ in cols]
    return visual(name, "tableEx", box, {"Values": [proj(c, n) for c, n in cols]}, obj, title, sort=sort)


def line(name, box, item, title):
    def s(metadata, c, dash, value=None):
        sel = {"metadata": metadata} if value is None else {"data": [{"scopeId": {"Comparison": {
            "ComparisonKind": 0, "Left": field("rpt_month[mode_ja]"), "Right": lit(value)["expr"]}}}]}
        return {"c": {"properties": {"fill": color(c)}, "selector": sel},
                "l": {"properties": {"lineStyle": lit("dashed" if dash else "solid"), "strokeWidth": lit(2.0 if dash else 3.0)}, "selector": sel}}
    ser = [s("rpt_month.今までどおり", GRAY, False), s("rpt_month.Home OS", BLUE, False), s("rpt_month.月の理想", GREEN, True)]
    return visual(name, "lineChart", box,
                  {"Category": [{**proj("rpt_month[month]", "月"), "active": True}],
                   "Y": [proj("rpt_month.今までどおり"), proj("rpt_month.Home OS"), proj("rpt_month.月の理想", "理想")]},
                  {"dataPoint": [x["c"] for x in ser], "lineStyles": [x["l"] for x in ser],
                   "legend": [{"properties": {"show": lit(True), "position": lit("Top"), "fontFamily": lit(FONT)}}],
                   "categoryAxis": [{"properties": {"showAxisTitle": lit(False)}}],
                   "valueAxis": [{"properties": {"showAxisTitle": lit(False)}}]},
                  title, filt(("rpt_month[item]", [item])), ["rpt_month[month]"])


P, R, F, N = "rpt_position", "now_recs", "now_feed", "now_state"
C, O = "now_compare", "now_outcome"
PAGES = {
    "p1_now": ("いま", filt((P + "[seed]", [1]), (P + "[mode]", ["homeos"]), (P + "[is_now]", [True])), [
        text("title", (24, 0, 306, 60), [(NAME, 15, None, True), ("天気：気象庁の過去の観測を加工して作成。予報は仮想", 7, "#6B7680", False),
                                           ("これから起きる発熱は見込みに入っていません。実際とずれることがあります。", 7, "#6B7680", False)]),
        big("now", (330, 8, 420, 48), N + ".いまの時刻", 17, BLUE),
        big("word", (760, 8, 496, 48), P + ".いまの一言", 12, "#B5452C"),
        *[tile(f"s{i}", (24 + 207 * i, 58, 197, 62), N + "." + x, x, 13) for i, x in enumerate(
            ["今日の雨", "洗濯物", "今夜の夕食", "冷蔵庫の中身", "蓄電池", "今日の発電"])],
        tile("what", (24, 126, 940, 56), R + ".いま起きたこと", "いちばん新しい変化", 14),
        tile("do", (24, 188, 940, 62), R + ".今の勧め", "今の勧め", 17, BLUE),
        tile("sec", (974, 126, 282, 124), R + ".返答の秒", "変化が起きてから勧めが出るまで", 34, GREEN),
        table("compare", (24, 256, 1232, 198),
              [(C + ".行動", "行動（◎ が選んだもの）"), *[(C + ".比べた" + c["head"], c["head"]) for c in compare_cols.COLS], (C + "[opt_no]", "順")],
              "比べた未来　かっこの中は「このまま」との差", [C + "[opt_no]"], [1190 - sum(c["width"] for c in compare_cols.COLS), *[c["width"] for c in compare_cols.COLS], 1], 10.0, C + ".行の色"),
        big("how", (440, 258, 806, 24), C + ".比べ方", 9, "#6B7680"),
        table("feed", (24, 460, 400, 252), [(F + "[clock]", "時刻"), (F + "[what]", "起きたこと"), (F + ".勧めまでの秒", "勧めまで")],
              "直近の変化（新しい順）", ["-" + F + "[clock]"], [50, 256, 62], 9.5),
        table("outcome", (432, 460, 410, 252),
              [(O + "[at_label]", "いつ"), (O + "[title]", "起きたこと"), (O + ".見込みの得", "見込み"), (O + ".実際の得", "実際"), (O + "[result]", "結果"),
               (O + "[out_no]", "順")],
              "前の勧めは当たったか（得、点）", [O + "[out_no]"], [74, 134, 52, 52, 66, 1], 9.5),
        table("position", (850, 460, 406, 252),
              [(P + "[item]", "項目"), (P + ".いまの理想", "理想（1日）"), (P + ".いまの平均", "今月の平均"), (P + ".いまの着地", "月末の着地（仮）")],
              "理想に、届きそうか", [P + "[item]"], [122, 80, 80, 94], 9.5),
    ]),
    "p2_year": ("1年の成績", filt(("rpt_month[seed]", [1])), [
        text("title", (24, 4, 700, 60), [("1年の成績　今までどおり と Home OS", 20, None, True)]),
        slicer("who", (1056, 14, 200, 44)),
        table("year", (24, 66, 1232, 216),
              [("rpt_month[item]", "項目（1日あたり）"), ("rpt_month.理想（年）", "理想"), ("rpt_month.今までどおり（年）", "今までどおり"),
               ("rpt_month.Home OS（年）", "Home OS"), ("rpt_month.変わった分（年）", "変わった分")],
              "1年の平均", ["rpt_month[item]"], [250, 230, 230, 230, 230], 11.5),
        line("food", (24, 290, 612, 204), "食費", "食費（円/日）"),
        line("elec", (644, 290, 612, 204), "電気代", "電気代（円/日）"),
        line("chore", (24, 502, 612, 204), "家事", "家事（分/日）"),
        line("loss", (644, 502, 612, 204), "捨てる食材（1人）", "捨てる食材（g/日・1人）"),
    ]),
}


def parts(mid):
    d = "definition/"
    out = [fi.part("definition.pbir", {"$schema": SCHEMA + "definitionProperties/2.0.0/schema.json", "version": "4.0",
                                       "datasetReference": {"byConnection": {"connectionString": f"semanticmodelid={mid}"}}}),
           fi.part(d + "version.json", {"$schema": SCHEMA + "definition/versionMetadata/1.0.0/schema.json", "version": "2.0.0"}),
           fi.part(d + "report.json", {"$schema": SCHEMA + "definition/report/3.0.0/schema.json", "themeCollection": {}}),
           fi.part(d + "pages/pages.json", {"$schema": SCHEMA + "definition/pagesMetadata/1.0.0/schema.json",
                                            "pageOrder": list(PAGES), "activePageName": next(iter(PAGES))})]
    for p, (title, fc, vs) in PAGES.items():
        out.append(fi.part(f"{d}pages/{p}/page.json", {
            "$schema": SCHEMA + "definition/page/2.0.0/schema.json", "name": p, "displayName": title, "displayOption": "FitToPage",
            "height": 720, "width": 1280, "filterConfig": fc,
            "objects": {**({"pageRefresh": [{"properties": {"show": lit(True), "duration": lit("PT5S")}}]}
                           if REFRESH and p == "p1_now" else {}), "background": [{"properties": {"color": color(PALE), "transparency": lit(0.0)}}]}}))
        out += [fi.part(f"{d}pages/{p}/visuals/{n}/visual.json", v) for n, v in vs]
    return out


def export(rid, fmt="PDF"):
    eid = m.pbi("POST", f"/reports/{rid}/ExportTo", json={"format": fmt}).json()["id"]
    while True:
        time.sleep(5)
        j = m.pbi("GET", f"/reports/{rid}/exports/{eid}").json()
        if j["status"] in ("Succeeded", "Failed"):
            break
    if j["status"] == "Failed":
        raise RuntimeError(str(j)[:600])
    f = Path(__file__).parent / "png" / "report.pdf"
    f.write_bytes(m.pbi("GET", f"/reports/{rid}/exports/{eid}/file").content)
    import pypdfium2
    doc = pypdfium2.PdfDocument(f)
    for i in range(len(doc)):
        doc[i].render(scale=1.5).to_pil().save(f.with_name(f"report_{i + 1}.png"))
    print("書き出した:", f.name, f.stat().st_size)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    rid = fi.deploy("Report", "reports", NAME, parts(fi.find("SemanticModel", "sm_homeos")))
    if "--export" in sys.argv:
        export(rid)

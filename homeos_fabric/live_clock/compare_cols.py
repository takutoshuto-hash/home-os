"""画面1ページ目「比べた未来」の表の列。差し替えるときは COLS だけを書き換える。

  python live_clock/compare_cols.py     # KQL の関数 NowCompare を入れ直す
そのあと now_tables.py（表を書くノートブック）・powerbi/model.py・powerbi/report.py の順に送り直す。列の名前も数もここから決まる。

1列 = id（英数字）・見出し・幅・見せ方と、勧めの選択肢 o（recommendations_live の options の1件。エンジンが返した列が全部入っている）から取る値。
  value だけ … その値　　value と delta … 値（このままとの差）　　delta だけ … 差　　low と high … 幅
  clock=True … 0時からの分を「20:35」の形にする（差は分）
理想から選ぶ形に変わったら、例えば次のように足す（右の名前は、エンジンが options に入れる名前に合わせる）:
  dict(id="kids", head="子どもとの時間", width=140, unit="分", value="o.kid_min", delta="o.delta.kid_min")
  dict(id="end", head="家事の終わる時刻", width=140, clock=True, value="o.end_min", delta="o.delta.end_min")
"""
import sys
from pathlib import Path

COLS = [
    dict(id="elec", head="電気代", width=106, unit="円", value="o.elec_yen", delta="o.delta.elec_yen"),
    dict(id="food", head="食費", width=142, unit="円", value="o.food_yen", delta="o.delta.food_yen"),
    dict(id="chore", head="家事", width=112, unit="分", value="o.chore_min", delta="o.delta.chore_min"),
    dict(id="loss", head="捨てる食材", width=108, unit="g", value="o.loss_g", delta="o.delta.loss_g"),
    dict(id="other", head="買い物・好み", width=92, unit="円", delta="20 * todouble(o.delta.shopping_min) + todouble(o.delta.pref_yen)"),
    dict(id="score", head="点数", width=70, unit="", value="o.score"),
    dict(id="diff", head="このままとの差", width=104, unit="", delta="o.delta.score"),
    dict(id="range", head="点数の幅", width=122, unit="", low="o.p10", high="o.p90"),
]
NOTE = "点数は円に直した合計で、小さいほど良い（家事1分＝20円、捨てる食材1g＝1円）"
PARTS = ("value", "delta", "low", "high")


def fields() -> list[tuple[str, str]]:
    """表 now_compare の数字の列と、その KQL の式。"""
    return [(f"{c['id']}_{p}", c[p]) for c in COLS for p in PARTS if p in c]


def kql() -> str:
    cols = ",\n        ".join(f"{n} = todouble({e})" for n, e in fields())
    return f'''.create-or-alter function with (folder="homeos_now", docstring="いちばん新しい勧めで比べた未来（1行＝1つの行動。このまま も入る）。列は live_clock/compare_cols.py で決める")
NowCompare() {{
    let run = toscalar(NowRun() | project run_id);
    recommendations_live | where run_id == run | top 1 by seq desc
    | mv-expand with_itemindex = i o = options
    | project opt_no = i + 1, label = tostring(o.label), is_chosen = tostring(o.key) == chosen, is_keep = tobool(o['default']),
        {cols},
        horizon_days = todouble(horizon_days), futures = tolong(futures)
}}'''


def dax(c: dict) -> str:
    """その列に出す文字。"""
    col = lambda p: f"MAX(now_compare[{c['id']}_{p}])"                       # noqa: E731
    unit = "分" if c.get("clock") else c["unit"]
    show = (lambda x: f'FORMAT({x} / 1440, "H:mm")') if c.get("clock") else (lambda x: f'FORMAT({x}, "#,0") & "{unit}"')
    diff = f'FORMAT(d, "+#,0;-#,0") & "{unit}"'
    if "low" in c:
        body = f'{show(col("low"))} & "～" & {show(col("high"))}'
    elif "value" not in c:
        body = f'VAR d = ROUND({col("delta")}, 0) RETURN IF(d = 0, "－", {diff})'
    elif "delta" not in c:
        body = show(col("value"))
    else:
        body = f'VAR d = ROUND({col("delta")}, 0) RETURN {show(col("value"))} & IF(d = 0, "", "（" & FORMAT(d, "+#,0;-#,0") & "）")'
    return f"IF(ISEMPTY(now_compare), BLANK(), {body})"


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import fabric_items as fi
    fi.ft.kql(kql())
    print("NowCompare を入れた:", "・".join(c["head"] for c in COLS))

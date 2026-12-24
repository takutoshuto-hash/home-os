"""「わが家の経営会議」の画面用の表を作る（Lakehouse の表 daily・summary と、Eventhouse の勧めから）。

画面（Direct Lake）では計算列を足せないので、画面が読む形までここで作っておく。
ノートブック nb_homeos_report が、このファイルをそのまま埋め込んで動かす（tools.py report-tables deploy）。

  rpt_position  理想と現在地: 家族 × 暦 × 暮らし方 × 日 × 項目（今月の1日平均・理想・今月の累計・予算・月末の着地見込み）
  rpt_month     1年の成績: 家族 × 暦 × 暮らし方 × 月 × 項目
  rpt_recs      今日の勧め: 家族ごとに最後のライブの1日の勧め
  rpt_options   その勧めの「このままだと／こうすると」
  rpt_household 家族（画面の切り替え用）。rpt_position の is_now は、その家族の最後のライブの日＝画面の「いま」

月末の着地見込みは、担当2の見込み（エンジンの未来から出すもの）ができるまでの **仮の値** で、
「今月ここまでの1日平均 × その月の日数」。landing_method に「日割り（仮）」と入れて、画面にもそう出す。
"""
import json

import pandas as pd

PERSONS = {"family": 4, "single": 1, "elderly": 2}
ITEMS = [  # (順, 項目, 単位, 実績の列, 理想の列, 月の予算にするか)
    (1, "食費", "円", "food_yen", "ideal_food_yen", True),
    (2, "電気代", "円", "elec_yen", "ideal_elec_yen", True),
    (3, "家事", "分", "chore_min", "ideal_chore_min", False),
    (4, "捨てる食材（1人）", "g", "loss_g_person", None, False),
]
KEY = ["household", "household_ja", "seed", "mode", "mode_ja"]


def _ideal(df, col):
    return df[col].astype(float) if col else df["ideal_loss_g"].astype(float) / df["household"].map(PERSONS)


def position(daily: pd.DataFrame, now: dict | None = None) -> pd.DataFrame:
    """now: {household: ライブの日（0始まりの通し日）}"""
    d = daily.copy()
    d["date"] = pd.to_datetime(d["date"])
    d = d.sort_values(KEY + ["date"])
    month = d["date"].dt.to_period("M")
    g = [d[k] for k in KEY] + [month]
    dim = d["date"].dt.days_in_month.astype(float)
    n = d.groupby(g).cumcount() + 1
    out = []
    for no, item, unit, col, icol, money in ITEMS:
        mtd = d[col].astype(float).groupby(g).cumsum()
        ideal = _ideal(d, icol)
        o = d[KEY].copy()
        o["as_of"] = d["date"].dt.date
        o["is_now"] = d["day"].astype(int) == d["household"].map(now or {}).fillna(-1).astype(int)
        o["item_no"], o["item"], o["unit"] = no, item, unit
        o["actual_day"] = (mtd / n).round(1)
        o["ideal_day"] = ideal.round(1)
        o["gap_day"] = (mtd / n - ideal).round(1)
        o["mtd"] = mtd.round(0) if money else None
        o["budget_month"] = (ideal * dim).round(0) if money else None
        o["landing_keep"] = (mtd / n * dim).round(0) if money else None
        o["landing_act"] = None                              # 担当2の見込みが入る（こうすると）
        o["over_keep"] = (o["landing_keep"] - o["budget_month"]) if money else None
        o["landing_method"] = "日割り（仮）" if money else ""
        for c in ("mtd", "budget_month", "landing_keep", "landing_act", "over_keep"):
            o[c] = o[c].astype("float64")
        out.append(o)
    return pd.concat(out, ignore_index=True)


def by_month(daily: pd.DataFrame) -> pd.DataFrame:
    d = daily.copy()
    d["month"] = pd.to_datetime(d["date"]).dt.strftime("%Y-%m")
    out = []
    for no, item, unit, col, icol, _ in ITEMS:
        t = d[KEY + ["month"]].copy()
        t["value"], t["ideal"] = d[col].astype(float), _ideal(d, icol)
        o = t.groupby(KEY + ["month"], as_index=False)[["value", "ideal"]].mean().round(1)
        o["item_no"], o["item"], o["unit"] = no, item, unit + "/日"
        out.append(o)
    return pd.concat(out, ignore_index=True)


def recs_options(rows: list[dict]):
    """recommendations_live の行（家族ごとに最後の実行だけ）→ 勧めの表と、行動ごとの表。"""
    ja = {"family": "ファミリー", "single": "独身", "elderly": "老夫婦"}
    recs, opts = [], []
    for r in rows:
        hh = next((h for h in ("single", "elderly") if r["run_id"].startswith(f"home-{h}-")), "family")
        base = {"household": hh, "household_ja": ja[hh], "run_id": r["run_id"], "seq": int(r["seq"]),
                "day": int(r["day"]), "clock": f"{int(r['minute']) // 60:02d}:{int(r['minute']) % 60:02d}",
                "scene": r["scene"], "title": r["title"]}
        o = json.loads(r["options"]) if isinstance(r["options"], str) else r["options"]
        keep, act = next(x for x in o if x["default"]), next(x for x in o if x["key"] == r["chosen"])
        one = lambda t: t.split("。")[0].removeprefix("このままだと、")  # noqa: E731  1文目だけ（差は別の列に出す）
        d = act["delta"]
        recs.append({**base, "chosen_label": r["chosen_label"], "changed": bool(r["changed"]),
                     "gain_yen": float(r["gain_yen"]), "win_rate": float(r["win_rate"]), "message": r["message"],
                     "keep_text": one(keep["text"]), "act_text": one(act["text"]) if r["changed"] else "このままでよい",
                     "d_food_yen": float(d["food_yen"]), "d_elec_yen": float(d["elec_yen"]),
                     "d_chore_min": float(d["chore_min"]), "d_loss_g": float(d["loss_g"])})
        for i, x in enumerate(o):
            dl = x["delta"]
            opts.append({**base, "option_no": i, "side": "このままだと" if x["default"] else "こうすると",
                         "label": x["label"], "chosen": x["key"] == r["chosen"],
                         "chosen_mark": "★" if x["key"] == r["chosen"] else "",
                         "d_food_yen": float(dl["food_yen"]), "d_elec_yen": float(dl["elec_yen"]),
                         "d_chore_min": float(dl["chore_min"]), "d_loss_g": float(dl["loss_g"]),
                         "d_score": float(dl["score"]), "text": x["text"]})
    return pd.DataFrame(recs), pd.DataFrame(opts)


def households(now: dict) -> pd.DataFrame:
    rows = [("family", "ファミリー", 1), ("single", "独身", 2), ("elderly", "老夫婦", 3)]
    out = pd.DataFrame(rows, columns=["household", "household_ja", "household_no"])
    day = pd.Timestamp("2026-01-01") + pd.to_timedelta(out["household"].map(now).fillna(0), unit="D")
    out["now_label"] = day.map(lambda t: f"{t.month}月{t.day}日（{'月火水木金土日'[t.weekday()]}）")
    return out


def landing_command(pos: pd.DataFrame, only=None) -> str:
    """画面の「いま」の着地見込み（暦1・Home OS）を Eventhouse の landing_forecast に足す KQL。Activator がこれを見る。"""
    p = pos[pos["is_now"] & (pos["seed"] == 1) & (pos["mode"] == "homeos") & pos["budget_month"].notna()]
    p = p[p["household"].isin(only)] if only else p
    num = lambda v: "real(null)" if pd.isna(v) else repr(float(v))  # noqa: E731
    rows = [f'"{r.household}","{r.household_ja}",datetime({r.as_of}),"{r.item}",{num(r.budget_month)},{num(r.landing_keep)},'
            f'{num(r.landing_act)},{num(r.over_keep)},"{r.landing_method}"' for r in p.itertuples()]
    return (".set-or-append landing_forecast <| datatable(household:string, household_ja:string, as_of:datetime, item:string, "
            "budget_yen:real, landing_keep_yen:real, landing_act_yen:real, over_yen:real, method:string)[" + ",".join(rows) + "]"
            " | extend written_utc = now() | project written_utc, household, household_ja, as_of, item, budget_yen, landing_keep_yen,"
            " landing_act_yen, over_yen, method")


# 家族ごとに最後のライブの実行だけ
RECS_KQL = """recommendations_live
| where run_id startswith 'home-'
| extend hh = case(run_id startswith 'home-single-', 'single', run_id startswith 'home-elderly-', 'elderly', 'family')
| join kind=inner (recommendations_live | where run_id startswith 'home-'
    | extend hh = case(run_id startswith 'home-single-', 'single', run_id startswith 'home-elderly-', 'elderly', 'family')
    | summarize arg_max(written_utc, run_id) by hh | project run_id) on run_id
| project run_id, seq, day, minute, scene, ['title'], chosen, chosen_label, changed, gain_yen, win_rate, message, options
| order by run_id asc, seq asc"""

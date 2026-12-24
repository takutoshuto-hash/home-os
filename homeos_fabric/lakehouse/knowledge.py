"""仮想の家の検証結果を、家族会議で使う「知識の表」に直す。

  knowledge_runs … 1行 = 1回の1年（担当2の CSV をそのまま縦に積む。study で見分ける）
  knowledge      … 1行 = 「何を・どう変えると・どの数字が・どれだけ変わったか」。良くなった数字も悪くなった数字も全部載せる

study は3つ。混ぜて平均しない。
  one_habit   今の暮らしから習慣を1つだけ変えた家。同じ天気・同じ予定の「今の暮らし」との差（会議で「変えたら」と言えるのは、これだけ）
  lifestyles  8つの習慣をばらばらに変えた1,000通り。その習慣ごとの、まん中の値の差（ほかの習慣も混ざっているので目安）
  families    いろいろな家族45通り。Home OS の勧めに従ったときと、今までどおりとの差

ノートブックにこのファイルをそのまま埋め込む（deploy_knowledge.py）。手元のテストもこの関数を使う。
"""
import pandas as pd

SIM = "仮想の家の検証結果"                 # ほかの2つ（今の状況からの見込み・実際の実績）は、Eventhouse の関数 Knowledge() が足す
ITEMS = [  # (列, 日本語, 単位, 小さいほど良いか, これ以下は「ほとんど変わらない」: 年1,200円・1日1分・1人1日1g。日数と回数は年1 [推測])
    ("elec_yen_month", "電気代（月）", "円", True, 100), ("food_yen_month", "食費（月）", "円", True, 100),
    ("chore_min_day", "家事（1日）", "分", True, 1), ("shopping_min_day", "買い物の時間（1日）", "分", True, 1),
    ("loss_g_person_day", "食品ロス（1人1日）", "g", True, 1), ("wet_days", "洗濯物がぬれた日（年）", "日", True, 1),
    ("quick_dinners", "惣菜の夕食（年）", "回", None, 1),
    ("kid_min_day", "子どもと過ごす時間（平日）", "分", False, 1), ("after21_min_day", "21時より後の家事（平日）", "分", True, 1),
    # 4つの方針の目標（月〜土の1週間）。幅は plan_1216.json の policies と同じ。ここまでの6つは、CSV に列があるときだけ
    ("kid_short_min_week", "子どもと過ごす時間が1日120分に足りない分（週）", "分", True, 15), ("no_relaxed_cook_week", "19:30までに手作りできない平日（週）", "日", True, 0.5),
    ("money_yen_week", "電気代と食費（週）", "円", True, 100), ("after21_min_week", "21時より後の家事（週）", "分", True, 15)]
TARGETS = {"kid_short_min_week": "family_time", "no_relaxed_cook_week": "enjoy_food", "money_yen_week": "save_money", "after21_min_week": "easy_evening"}
EXTRA_YEN = 1000                           # 会議で選ぶ習慣は、電気代と食費の増え方の平均が、週にこの円まで
HABITS = ("shop", "look", "freeze", "sale", "handmade", "late_cook", "dry", "battery")
COLS = ["kind", "study", "household", "topic", "topic_ja", "from_ja", "to_value", "to_ja", "item", "item_ja", "unit",
        "base_value", "new_value", "diff", "diff_low", "diff_high", "effect", "n", "n_same", "note", "pick_for"]


def _effect(diffs, small, less_is_good, agree=0.9):
    """homeos/計画_設定と評価_2026-12-16.md の5章の線。10回のうち9回以上が同じ向きで、平均が small より大きいときだけ言い切る。"""
    d = diffs.mean()
    if abs(d) <= small:
        return "ほとんど変わらない"
    if ((diffs * d) > 0).mean() < agree - 1e-9:
        return "はっきりしない"
    if less_is_good is None:
        return "増える" if d > 0 else "減る"
    return "良くなる" if (d < 0) == less_is_good else "悪くなる"


def have(r):
    return [it for it in ITEMS if it[0] in r and r[it[0]].notna().all()]


def _row(study, household, topic, topic_ja, from_ja, to, to_ja, item, base, new, diffs, note):
    col, ja, unit, good, small = item
    d, lo, hi = float(diffs.mean()), float(diffs.min()), float(diffs.max())
    return dict(zip(COLS, [SIM, study, household, topic, topic_ja, from_ja, str(to), to_ja, col, ja, unit, round(float(base), 1), round(float(new), 1),
                           round(d, 1), round(lo, 1), round(hi, 1), _effect(diffs, small, good), int(len(diffs)), int(((diffs * d) > 0).sum()), note, ""]))


def one_habit(runs: pd.DataFrame, ja: dict) -> list:
    """同じ天気・同じ予定（weather・seed）の「今の暮らし」との差。相手がいない行があれば止まる。"""
    r, out, key = runs[runs["study"] == "one_habit"], [], ["weather", "seed"]
    best = {}                              # 方針 → (目標の差, お金の差, 表の行)
    if r.empty:
        return out
    base = r[r["habit"] == "usual"].set_index(key)
    if not base.index.is_unique:
        raise ValueError("今の暮らしの行が、同じ天気・予定で2つある")
    for (habit, value), g in r[r["habit"] != "usual"].groupby(["habit", "value"], sort=False):
        g = g.set_index(key)
        if not g.index.is_unique or not g.index.isin(base.index).all():
            raise ValueError(f"{habit}={value}: 同じ天気・予定の、今の暮らしの行がない")
        b = base.loc[g.index]
        for it in have(r):
            out.append(_row("one_habit", "family", habit, ja[habit][0], ja[habit][1][str(b[habit].iloc[0])], value, ja[habit][1][str(value)], it,
                            b[it[0]].mean(), g[it[0]].mean(), g[it[0]] - b[it[0]], "今の暮らしから、この習慣だけを変えた"))
            if it[0] in TARGETS and out[-1]["effect"] == "良くなる":
                yen = float((g["money_yen_week"] - b["money_yen_week"]).mean())
                new = (float((g[it[0]] - b[it[0]]).mean()), yen, out[-1])
                if yen <= EXTRA_YEN and new[:2] < best.get(TARGETS[it[0]], new[:1] + (float("inf"),))[:2]:
                    best[TARGETS[it[0]]] = new
    for p, (_, _, row) in best.items():
        row["pick_for"] = p                # その方針の会議で勧める習慣（homeos/knowledge_runs.py の pick_habit と同じ決まり）
    return out


def lifestyles(runs: pd.DataFrame, ja: dict, usual: dict) -> list:
    r, out = runs[(runs["study"] == "lifestyles") & (runs["who"] == "none") & (runs["style_id"].astype(str) != "usual")], []
    for habit in HABITS if len(r) else ():
        b = r[r[habit].astype(str) == str(usual[habit])]
        for value, g in r.groupby(r[habit].astype(str), sort=True):
            if value == str(usual[habit]):
                continue
            for it in have(r):
                d = pd.Series([g[it[0]].median() - b[it[0]].median()])
                row = _row("lifestyles", "family", habit, ja[habit][0], ja[habit][1][str(usual[habit])], value, ja[habit][1][value], it,
                           b[it[0]].median(), g[it[0]].median(), d, "まん中の値どうしの差。ほかの7つの習慣も混ざっている")
                out.append({**row, "diff_low": None, "diff_high": None, "effect": "目安", "n": int(len(g)), "n_same": 0})
    return out


def families(fam: pd.DataFrame) -> list:
    out = []
    for (f, f_ja, home), g in fam[fam["dog"].astype(str) == "False"].groupby(["family", "family_ja", "home"], sort=False):
        for dcol, bcol, it in (("d_elec_month", "base_elec_month", ITEMS[0]), ("d_food_month", "base_food_month", ITEMS[1]), ("d_chore_day", None, ITEMS[2]),
                               ("d_shopping_day", None, ITEMS[3]), ("d_loss_g", "base_loss_g", ITEMS[4])):
            base = g[bcol].mean() if bcol else float("nan")
            out.append({**_row("families", f, "homeos", f"{f_ja}・{home}", "今までどおり", "homeos", "Home OS の勧めに従う", it, base, base + g[dcol].mean(), g[dcol], "家族の予定を3通り変えた平均。回数が少ないので目安"), "effect": "目安"})
    return out


def build(runs: pd.DataFrame, fam: pd.DataFrame, ja: dict, usual: dict) -> pd.DataFrame:
    """ja: {習慣: (名前, {値: 日本語})}。"""
    df = pd.DataFrame(one_habit(runs, ja) + lifestyles(runs, ja, usual) + families(fam), columns=COLS)
    for c in ("base_value", "new_value", "diff", "diff_low", "diff_high"):
        df[c] = df[c].astype("float64")
    df[["n", "n_same"]] = df[["n", "n_same"]].astype("int64")
    return df

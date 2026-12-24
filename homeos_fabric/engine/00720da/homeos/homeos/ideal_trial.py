"""試作: 同じ家・同じ日・同じ冷蔵庫・同じ10通りの未来で、家族の理想だけを変えたら、勧めは変わるか。

  python -m homeos.ideal_trial            → out/ideal_trial.md・out/ideal_trial.csv

ファミリーの提案なしの1年（暦3つ）で、「今日は遅くなる」の連絡が来た日を全部試す（夕食がまだの日だけ）。
"""
from __future__ import annotations

import argparse
import statistics as st
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from . import evening, ideals
from .config import load
from .house import House
from .ideals import IDEALS, choose, evaluate, play
from .world import World, hm
from .year import write_csv

WHO = {"late_notice": "husband", "late_notice_mama": "wife"}
WHO_JA = {"husband": "パパ", "wife": "ママ"}
WK = "月火水木金土日"
SENS = [("もとの設定", {}), ("夕食のあとの掃除・雑事 30分（もとは60分）", {"tidy": 30}), ("同 90分", {"tidy": 90}),
        ("子どもとの時間の目標 90分（もとは120分）", {"target": 90}), ("同 150分", {"target": 150}),
        ("譲れる範囲 1回2,500円（もとは1,000円）", {"extra": 2500}),
        ("時間の「ほぼ同じ」の幅 10分（もとは5分）", {"eps": 10})]


def one_year(a):
    seed, s = a
    evening.TIDY["before"] = s.get("tidy", 60)
    evening.TIDY["after"] = min(30, 118 - evening.TIDY["before"])
    ideals.KID_TARGET, ideals.EXTRA_YEN = s.get("target", 120), s.get("extra", 1000)
    for i in IDEALS:
        if i.unit == "分":
            i.eps = s.get("eps", ideals.EPS_MIN)
    cfg = load()
    world = World.generate(cfg, seed=seed)
    h = House(cfg, world)
    h.track = True
    cases = []
    while h.d < 365:
        h.step()
        obs, h.obs = h.obs, []
        for o in obs:
            who = WHO.get(o["type"])
            if not who or "dinner" in h.done:
                continue
            ev = evaluate(h, who)
            picks = {i.key: choose(ev["rows"], i) for i in IDEALS}
            by = {c.key: c for c in ev["combos"]}
            real = {k: real_play(h, by[k]) for k in {"keep"} | {p["pick"]["key"] for p in picks.values()}}
            cases.append({"seed": seed, "day": h.d, "date": h.wd.date.isoformat(), "weekday": h.wd.weekday, "who": who, "minute": h.m,
                          "type": (who, h.plan.dinner, h.plan.shop is not None and "shop" not in h.done),
                          "rows": ev["rows"], "compute_s": ev["compute_s"], "real": real,
                          "truth": (h.wd.wife_return, h.wd.husband_return),
                          "pick": {k: p["pick"]["key"] for k, p in picks.items()},
                          "ask": {k: p["ask"]["key"] if p["ask"] else "" for k, p in picks.items()}})
    return cases, [(r["eve"], r["chore_min"]) for r in h.day_rows]


def real_play(h, combo):
    """本当の天気・本当の帰りの時刻で動かした結果（見込みではない）。食材の本当の日持ちもそのまま。"""
    from .ideals import summary
    return {k: v for k, v in summary(combo, [play(h, combo, h.world, 3, dt=5, blind=False)]).items() if k not in ("parts", "ask")}


def run(seeds):
    with ProcessPoolExecutor() as ex:
        res = list(ex.map(one_year, [(s, v) for _, v in SENS for s in seeds]))
    n = len(seeds)
    return [(name, res[i * n:(i + 1) * n]) for i, (name, _) in enumerate(SENS)]


def d(x, unit="", nd=0):
    return "±0" if round(x, nd) == 0 else f"{x:+,.{nd}f}{unit}"


def same_stats(cases):
    n = len(cases)
    four = [i.key for i in IDEALS if i.key != "efficient"]
    kinds = Counter(len(set(c["pick"].values())) for c in cases)
    return {"n": n, "kinds": kinds, "all_same": kinds[1] / n,
            "vs_eff": {k: sum(c["pick"][k] != c["pick"]["efficient"] for c in cases) / n for k in four}}


def write(res, out):
    cases = [c for r, _ in res[0][1] for c in r]
    eves = [e for _, es in res[0][1] for e, _ in es if e["workday"]]
    chores = [g for _, es in res[0][1] for e, g in es if e["workday"]]
    name = {i.key: i.name for i in IDEALS}
    md = ["# 試作: 望みが違うと、勧めは変わるか（「今日は遅くなる」の場面）", "",
          "同じ家（ファミリー）・同じ日・同じ冷蔵庫・同じ10通りの未来で、**家族の理想だけ**を変えて5通りの勧めを出した。"
          "数字は仮想の家の計算。家は提案なしの1年（暦3つ）で、連絡が来た時点の写しから始めている。", ""]
    # 1 今の暮らし
    k = sorted(e["kid_min"] for e in eves)
    q = lambda p: k[int((len(k) - 1) * p)]
    late = [c["real"]["keep"]["kid_today"] for c in cases]
    md += ["## 1. 今の暮らしで、子どもとの時間は何分あるか", "",
           "平日の17〜21時に、親のどちらかが家にいて家事をしておらず、子どもも家にいる時間（いっしょの夕食30分もふくむ）。提案なし・平日"
           f"{len(k)}日。", "", "| | 分 |", "|---|--:|", f"| 平均 | {st.mean(k):.0f} |", f"| まん中の日 | {q(.5)} |",
           f"| 短い日（下から1割） | {q(.1)} |", f"| 長い日（上から1割） | {q(.9)} |", f"| いちばん短い／長い日 | {k[0]}／{k[-1]} |",
           f"| 「遅くなる」の連絡が来た日の平均 | {st.mean(late):.0f} |", "",
           "**仮の目標は120分にした**（平日の平均とほぼ同じ。「遅い帰りの日も、ふだん並みに」という意味）。決めるのは家族。", "",
           f"- 夕方からの家事は ママ {st.mean(e['eve_wife'] for e in eves):.0f}分・パパ {st.mean(e['eve_husband'] for e in eves):.0f}分"
           f"（21時より後もふくむ）。1日の合計は平日 {st.mean(chores):.0f}分で、記録を足す前と変わらない（統計は夫24＋妻206＝230分）。",
           "- 時刻への割り振りは [推測]（`homeos/evening.py` の先頭に決まりを書いた）。割り振りを変えた場合は5章。", ""]
    # 2 見本
    fri = [c for c in cases if c["weekday"] == 4]          # 見本は、勧めの結果を見ずに、起きたことの型だけで選ぶ
    kind, nk = Counter(c["type"] for c in fri).most_common(1)[0]
    ex = next(c for c in fri if c["type"] == kind)
    rows = {r["key"]: r for r in ex["rows"]}
    b = rows["keep"]
    md += [f"## 2. 見本: {ex['date']}（金）{hm(ex['minute'])}、{WHO_JA[ex['who']]}から「今日は遅くなる」", "",
           f"見本の選び方: 金曜の連絡{len(fri)}回を「だれが遅いか・夕食の予定・買い物が済んだか」の型に分け、**いちばん多い型（{nk}回）の、暦1で最初の日**。勧めの結果は選ぶときに使っていない。段取りは{len(rows)}通りを比べた（計算{ex['compute_s']}秒）。", "",
           "| 家族の理想 | 夕食 | 家事 | 買い物 | 電気 | 家族に聞くこと |", "|---|---|---|---|---|---|"]
    for i in IDEALS:
        r, a = rows[ex["pick"][i.key]], ex["ask"][i.key]
        mark = lambda f: ("**" + r["parts"][f] + "**") if r["parts"][f] != b["parts"][f] else r["parts"][f]
        ask = ""
        if a:
            x = rows[a]
            ask = (x["ask"] or f"お金が{x['yen'] - b['yen']:+,.0f}円になるが、よいか") + f"（{'・'.join(v for f, v in x['parts'].items() if v != b['parts'].get(f))}）"
        md.append(f"| {i.name} | " + " | ".join(mark(f) for f in ("夕食", "家事", "買い物", "電気")) + f" | {ask} |")
    md += ["", "太字が、このままから変わったところ。このままなら: " + "／".join(f"{f}＝{v}" for f, v in b["parts"].items()) + "。", "",
           "増えたもの・使ったもの（このままとの差。10通りの平均。お金と家事は3日分の合計）:", "",
           "| 家族の理想 | 今夜の子どもとの時間 | 明日の分 | 今夜の家事が終わる時刻 | 今夜、品数のそろった手作りになる見込み | お金 | 家事＋買い物 | 食品ロス |",
           "|---|--:|--:|--:|--:|--:|--:|--:|",
           f"| （このまま） | {b['kid_today']:.0f}分 | {b['kid_tomorrow']:.0f}分 | {hm(round(b['end_today']))} | {b['home_cook']:.0%} | {b['yen']:,.0f}円 | {b['time_min']:.0f}分 | {b['loss_g']:.0f}g |"]
    for i in IDEALS:
        r = rows[ex["pick"][i.key]]
        md.append(f"| {i.name} | {d(r['kid_today'] - b['kid_today'], '分')} | {d(r['kid_tomorrow'] - b['kid_tomorrow'], '分')} | {hm(round(r['end_today']))} | {r['home_cook']:.0%} "
                  f"| {d(r['yen'] - b['yen'], '円')} | {d(r['time_min'] - b['time_min'], '分')} | {d(r['loss_g'] - b['loss_g'], 'g')} |")
    tr = ex["truth"]
    md += ["", f"本当の帰りは、ママ {hm(tr[0])}・パパ {hm(tr[1])}（勧めを出すときは使っていない）。", "",
           "<details><summary>比べた段取り全部</summary>", "", "| 段取り | 子ども今夜 | 家事の終わり | お金 | 家事＋買い物 | 今までの点数 | 守る条件を破る見込み |", "|---|--:|--:|--:|--:|--:|--:|"]
    for r in ex["rows"]:
        md.append(f"| {r['key']} | {r['kid_today']:.0f}分 | {hm(round(r['end_today']))} | {r['yen']:,.0f}円 | {r['time_min']:.0f}分 | {r['score']:,.0f} | {r['broken']:.0%} |")
    md += ["", "</details>", ""]
    # 3 全部の日
    s = same_stats(cases)
    nw = Counter(c["who"] for c in cases)
    md += ["## 3. 年の中の「遅い帰り」を全部試した", "",
           f"暦3つの1年で{s['n']}回（ママ{nw['wife']}回・パパ{nw['husband']}回）。", "",
           "| 5つの理想で、違う勧めが何種類出たか | 回数 | 割合 |", "|---|--:|--:|"]
    for x in range(1, 6):
        md.append(f"| {x}種類{'（全部同じ）' if x == 1 else '（全部違う）' if x == 5 else ''} | {s['kinds'][x]} | {s['kinds'][x] / s['n']:.0%} |")
    ks = [i.key for i in IDEALS]
    md += ["", "2つの理想で勧めが違った割合:", "", "| | " + " | ".join(name[x] for x in ks) + " |", "|---|" + "--:|" * len(ks)]
    for x in ks:
        md.append(f"| {name[x]} | " + " | ".join("—" if x == y else f"{sum(c['pick'][x] != c['pick'][y] for c in cases) / s['n']:.0%}" for y in ks) + " |")
    md += ["", "理想ごとに多かった勧め（夕食＋家事＋買い物）と、家族に聞いた割合:", "", "| 家族の理想 | 多い順に3つ | 家族に聞く段取りがあった |", "|---|---|--:|"]
    for x in ks:
        top = Counter(c["pick"][x] for c in cases).most_common(3)
        md.append(f"| {name[x]} | " + "、".join(f"{ja(a)} {n / s['n']:.0%}" for a, n in top) + f" | {sum(bool(c['ask'][x]) for c in cases) / s['n']:.0%} |")
    md += ["", "連絡した人と曜日で分けると:", "", "| | 回数 | 4種類以上に分かれた | 子どもとの時間と効率重視が違う | 本当の世界で増えた子どもとの時間（子どもとの時間を選んだとき） |", "|---|--:|--:|--:|--:|"]
    for nm, f in (("ママが遅い", lambda c: c["who"] == "wife"), ("パパが遅い", lambda c: c["who"] == "husband"),
                  ("金曜だけ", lambda c: c["weekday"] == 4), ("月〜木", lambda c: c["weekday"] < 4)):
        cs = [c for c in cases if f(c)]
        md.append(f"| {nm} | {len(cs)} | {sum(len(set(c['pick'].values())) >= 4 for c in cs) / len(cs):.0%} | "
                  f"{sum(c['pick']['kids'] != c['pick']['efficient'] for c in cs) / len(cs):.0%} | "
                  f"{st.mean(c['real'][c['pick']['kids']]['kid_today'] - c['real']['keep']['kid_today'] for c in cs):+.0f}分 |")
    # 4 本当の結果
    md += ["", "## 4. 本当の天気と帰りの時刻で動かした結果", "",
           f"見込みではなく、選んだ段取りを本当の世界で3日動かした値（{s['n']}回の平均。「明日」は翌日が休みの日もふくむ）。**太字は、その理想が目指したもの。**", "",
           "| 家族の理想 | 今夜の子どもとの時間 | 明日の分 | 今夜の家事の終わり | 今夜が品数のそろった手作り | お金（3日） | 家事＋買い物（3日） | 食品ロス（3日） |",
           "|---|--:|--:|--:|--:|--:|--:|--:|"]
    m = lambda key, f: st.mean(c["real"][key(c)][f] for c in cases)
    kp = lambda c: "keep"
    md.append(f"| （このまま） | {m(kp, 'kid_today'):.0f}分 | {m(kp, 'kid_tomorrow'):.0f}分 | {hm(round(m(kp, 'end_today')))} | {m(kp, 'home_cook'):.0%} | {m(kp, 'yen'):,.0f}円 | {m(kp, 'time_min'):.0f}分 | {m(kp, 'loss_g'):.0f}g |")
    goal = {"kids": 0, "night": 2, "cooking": 3, "trip": 4}
    for x in ks:
        f = lambda c, x=x: c["pick"][x]
        cell = [f"{d(m(f, 'kid_today') - m(kp, 'kid_today'), '分')}", d(m(f, "kid_tomorrow") - m(kp, "kid_tomorrow"), "分"), hm(round(m(f, "end_today"))),
                f"{m(f, 'home_cook'):.0%}", d(m(f, "yen") - m(kp, "yen"), "円"), d(m(f, "time_min") - m(kp, "time_min"), "分"), d(m(f, "loss_g") - m(kp, "loss_g"), "g")]
        if x in goal:
            cell[goal[x]] = f"**{cell[goal[x]]}**"
        md.append(f"| {name[x]} | " + " | ".join(cell) + " |")
    # 5 感度
    md += ["", "## 5. 決めた数字を変えると、違いは残るか", "", "| 変えたもの | 平日の平均（今の暮らし） | 5つとも同じ勧め | 効率重視と違う: " + " | ".join(name[x] for x in ks[:-1]) + " |",
           "|---|--:|--:|" + "--:|" * 4]
    for nm, rs in res:
        cs = [c for r, _ in rs for c in r]
        t = same_stats(cs)
        base = st.mean(e["kid_min"] for _, es in rs for e, _ in es if e["workday"])
        md.append(f"| {nm} | {base:.0f}分 | {t['all_same']:.0%} | " + " | ".join(f"{t['vs_eff'][x]:.0%}" for x in ks[:-1]) + " |")
    notes = Path(__file__).with_name("ideal_trial_notes.md")
    if notes.exists():
        md += ["", notes.read_text(encoding="utf-8").rstrip()]
    (out / "ideal_trial.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    flat = []
    for c in cases:
        for x in ks:
            r = c["real"][c["pick"][x]]
            flat.append({k: c[k] for k in ("seed", "date", "weekday", "who", "minute")} | {"ideal": x, "pick": c["pick"][x], "ask": c["ask"][x]}
                        | {f"actual_{k}": round(r[k], 1) for k in ("kid_today", "kid_tomorrow", "end_today", "home_cook", "yen", "time_min", "loss_g")}
                        | {f"actual_keep_{k}": round(c["real"]["keep"][k], 1) for k in ("kid_today", "kid_tomorrow", "end_today", "home_cook", "yen", "time_min", "loss_g")})
    write_csv(out / "ideal_trial.csv", flat)
    return md


DJ = {"keep": "このまま", "plan": "夕食はこのまま", "bento": "パパの分は弁当に", "full": "手作り", "simple": "簡単な料理", "quick": "惣菜", "usual": "", "night": "家事は21時より後",
      "tomorrow": "家事は明日", "net": "ネットスーパー", "papa": "パパが早く帰る"}


def ja(key):
    return "「" + "＋".join(x for x in (DJ[k] for k in key.split("+")) if x) + "」"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    a = ap.parse_args(argv)
    print("\n".join(write(run(a.seeds), Path(__file__).resolve().parents[1] / "out")))


if __name__ == "__main__":
    main()

"""記事の候補に使う「場面の見本」: 22時の決まりを入れて、4つの方針の勧めと、比べた段取り全部の見込みを出す。

  python -m homeos.scene_samples          → out/scene_samples.md・.csv（約10秒）

見本を出すだけの道具。ふだんの勧め・週の試し（week_trial2）・前の見本（ideal_trial）の動きと出力は変えない。

■ どう出すか（2026-12-16、走らせる前に書いた）
場面（article/27 の場面1〜3。日も時刻も変えない。勧めが同じになっても選び直さない）
  1 暦1・2026-02-20（金）ママから「今日は遅くなる」／2 暦1・2026-01-08（木）パパから「遅くなる、夕飯はいらない」
  3 暦2・2026-01-26（月）学校からお迎えの電話（「子どもとの時間」だけ）
家
  1年のはじめから「今までどおり」（提案なし・会議なし）で暮らし、連絡が来た時点の写しを使う。week_trial2 の「今までどおり」と同じ家（PromiseHouse、late_days=1）。
  冷蔵庫・電池・予定が前の見本の家と同じことは、動かすたびに確かめる（違えば止まる）。
未来の数
  10通り・3日先の0時まで。未来の作り方も種も前の見本（ideals.evaluate）と同じ。だから前の見本との違いは、22時の決まりから来る。
  明日からは「いつもどおり」に動くとみなす（今週の会議の計画や約束は入れない）。
段取り
  場面1・2は前の見本と同じ（ideals.combos）。場面3は、週の試しの「変化のたび」と同じ（promise.day_options）。
22時の決まり（数え方は week_trial_plan2.md と同じ。家のほうで効く）
  - 22時を過ぎてよいのは「片付けなどを21時より後に」を選んだ日で、23:30まで。ほかの平日は22時でやめ、残りは次の日へ回る。夕食作りと片付けだけは途中でやめず、片付けが22時を過ぎたらその日も1日に数える。
  - だれも21:10までに帰れない「避けられない日」は数えない（「21時より後に」を選んでいたら数える）。
  - 「まだ使っていない」＝その週に過ぎた日が0日。「もう使った」＝1日。もう使った週は「21時より後に」を選んでもいつもどおりに戻るので、その段取りは並べない。
選ぶ順
  1 22時の決まり: 破る見込みがいちばん少ない段取り＋0.1日まで残す（promise.pick と同じ幅。10通りの未来の合計で、いちばん少ないもの＋1日まで）。
    守れる段取りが無い日でも、いちばん破らないものに合わせて選ぶ。比べる日は、3日の中の平日（木曜なら木・金）。
  2 夕食が20:30より後に始まる見込み: 同じく、いちばん少ないもの＋0.1日まで（promise.pick → policy.choose と同じ）。
  3 方針の目標にいちばん近いもの → ほぼ同じなら、お金100円 → 時間5分 → 変える分野が少ない順。譲れる範囲は1回1,000円。前の見本（ideals）と同じ。
  4 もう1人の親の仕事を動かす段取り（18時に帰る）は勧めに選ばず、勧めより目標に近いときだけ「家族に聞く」に出す。
  「家事は23:30でやめる」は、家のほうで効く。食費の週25,000円は、前の見本にも無いので選ぶ条件に足さず、超える段取りがあれば書く。
見込みと結果
  見込み＝10通りの平均。結果＝同じ段取りを本当の天気と帰りで動かした1回。表を分け、結果は選ぶときに使わない。
注意
  暦1・2は使い終わった暦。これは見本で、効き目の証拠ではない。
"""
from __future__ import annotations

import random
from dataclasses import replace
from pathlib import Path

from . import ideals
from .config import load
from .engine import _blind_lots, period_of, sample_future
from .house import House
from .ideals import EXTRA_YEN, IDEALS, Combo, _near_best, combos
from .policy import Policy
from .promise import day_options
from .shift import make_house
from .world import World, hm
from .year import write_csv

N, HORIZON, MARGIN = 10, 3, 0.1
SCENES = [
    {"no": 1, "seed": 1, "date": "2026-02-20", "obs": "late_notice_mama", "who": "wife", "ideals": ("kids", "cooking", "trip", "night"),
     "title": "先に帰る親（ママ）から「今日は遅くなる」"},
    {"no": 2, "seed": 1, "date": "2026-01-08", "obs": "late_notice", "who": "husband", "ideals": ("kids", "cooking", "trip", "night"),
     "title": "パパから「遅くなる、夕飯はいらない」"},
    {"no": 3, "seed": 2, "date": "2026-01-26", "obs": "school_call", "who": None, "ideals": ("kids",), "title": "学校から、お迎えの電話"}]
WK = "月火水木金土日"
NAME = {i.key: i.name for i in IDEALS}
MEAN = ("yen", "time_min", "loss_g")


def stop_at(h, sc):
    """連絡が来た時点まで動かす。"""
    while h.d < 365:
        h.step()
        obs, h.obs = h.obs, []
        if h.wd.date.isoformat() == sc["date"] and any(o["type"] == sc["obs"] for o in obs):
            return h
    raise LookupError(sc)


def houses(sc):
    """(前の見本の家, 22時の決まりのある家)。連絡の時点で、中身が同じことを確かめる。"""
    cfg = load()
    old = House(cfg, World.generate(cfg, seed=sc["seed"]))
    old.track = True
    new = make_house(sc["seed"])
    new.policy = replace(Policy(), sunday=False, late_days=1)
    new.obey = False
    stop_at(old, sc), stop_at(new, sc)
    att = lambda o: {k: getattr(o, k) for k in getattr(o, "__slots__", None) or vars(o)}
    state = lambda h: (h.d, h.m, [att(l) for l in h.inv], h.soc, att(h.plan), h.done, h.ls, h.wd.wife_return, h.wd.husband_return)
    if state(old) != state(new):
        raise AssertionError("前の見本の家と中身が違う")
    return old, new


JA = {"plan": "手作り（いつもどおり）", "full": "手作り（遅くなっても作る）", "simple": "簡単な料理（同じ材料を1皿に）", "quick": "惣菜",
      "usual": "いつもどおり夕食のあとに", "night": "片付け・洗濯物・掃除は21時より後に", "tomorrow": "洗濯物と掃除は明日に回す"}


def fever_combos(h):
    """場面3: promise.day_options の段取りを、ideals と同じ形にする。"""
    out = []
    for k in day_options(h, h.d):
        a, b, *net = k.split("+")

        def f(x, k=k):
            x.set_key(k)
        shop = "ネットスーパー（18:30に届く）" if net else "いつもどおり"
        out.append(Combo("keep" if k == "plan+usual" else k, {"夕食": JA[a], "家事": JA[b], "買い物": shop}, f))
    return out


def futures(h, seed=0):
    """前の見本（ideals.evaluate）と同じ未来。"""
    rng = random.Random(seed * 7919 + h.d * 1440 + h.m)
    return [sample_future(h, rng, HORIZON) for _ in range(N)]


def play(h, combo, world, used, dt=15, blind=True):
    x = h.clone(world, dt=dt, noise=False)
    if blind:
        _blind_lots(x, h.d)
    x.late_used = used
    combo.apply(x)
    x._presence()
    x.run_until(h.d + HORIZON, 0)
    r, monday = period_of(h.cfg, x), h.d - h.wd.weekday
    r["yen"], r["time_min"] = r["elec_yen"] + r["food_yen"], r["chore_min"] + r["shopping_min"]
    r["eve"] = [d["eve"] for d in x.day_rows]
    work = [d for d in x.day_rows if d["weekday"] < 5]
    r["late_dinner"] = sum((d["eve"]["dinner_at"] or 0) > h.policy.dinner_by for d in work)
    r["broken"] = sum(d["broken"] for d in work)
    r["food_week"] = sum(d["food_yen"] for d in x.day_rows if d["weekday"] < 6) + sum(d["food_yen"] for d in h.day_rows if d["day"] >= monday)
    r["today"] = x.day_rows[0]
    return r


def summary(c, rs):
    avg = lambda f: sum(f(r) for r in rs) / len(rs)
    eve = lambda k: avg(lambda r: r["eve"][0][k])
    return {"key": c.key, "parts": c.parts, "ask": c.ask, **{k: avg(lambda r: r[k]) for k in MEAN}, "kid_today": eve("kid_min"), "kid_tomorrow": avg(lambda r: r["eve"][1]["kid_min"]), "end_today": eve("end"),
            "home_cook": avg(lambda r: r["eve"][0]["dinner"] in ("handmade", "stock")), "over22": avg(lambda r: r["today"]["over22"]),
            "forced": avg(lambda r: r["today"]["forced"]), "to_next": avg(lambda r: r["today"]["carry_out"]), "broken": avg(lambda r: r["broken"]),
            "late_dinner": avg(lambda r: r["late_dinner"]), "food_week": avg(lambda r: r["food_week"]), "gap": {i.key: avg(i.gap) for i in IDEALS}}


def table(h, cs, worlds, used, **kw):
    """段取りごとの平均。もう使った週は「21時より後に」を並べない。"""
    cs = [c for c in cs if not (used and "night" in c.key.split("+"))]
    return [summary(c, [play(h, c, w, used, **kw) for w in worlds]) for c in cs]


def choose(rows, ideal):
    """守る条件（22時 → 夕食20:30）→ ideals と同じ選び方。rows の先頭は「このまま」。"""
    base, ok, cut = rows[0], rows, {}
    for k in ("broken", "late_dinner"):
        low = min(r[k] for r in ok if not r["ask"])
        keep = [r for r in ok if r[k] <= low + MARGIN + 1e-9]
        cut[k] = [r["key"] for r in ok if r not in keep]
        ok = keep
    inside = [r for r in ok if not r["ask"] and r["yen"] <= base["yen"] + EXTRA_YEN] or [min((r for r in ok if not r["ask"]), key=lambda r: r["yen"])]
    pick, top = _near_best(inside, ideal, base), _near_best(ok, ideal, base)
    return {"pick": pick, "ask": top if top["gap"][ideal.key] < pick["gap"][ideal.key] - ideal.eps else None, "cut": cut}


def run(sc):
    old, h = houses(sc)
    cs = combos(h, sc["who"]) if sc["who"] else fever_combos(h)
    fws = futures(h)
    out = {"sc": sc, "minute": h.m, "weekday": h.wd.weekday, "carry": h.carry, "really_used": h.late_used, "truth": (h.wd.wife_return, h.wd.husband_return),
           "carer": (h.wd.fever or {}).get("carer"), "weeks": {}, "before": None}
    if sc["who"]:                                  # 前の見本（22時の決まりなし）
        ev = ideals.evaluate(old, sc["who"], N, HORIZON)
        out["before"] = {"rows": ev["rows"], "pick": {k: ideals.choose(ev["rows"], i) for i in IDEALS for k in [i.key] if k in sc["ideals"]}}
    for used in (0, 1):
        rows = table(h, cs, fws, used)
        picks = {i.key: choose(rows, i) for i in IDEALS if i.key in sc["ideals"]}
        real = {r["key"]: r for r in table(h, cs, [h.world], used, dt=5, blind=False)}
        out["weeks"][used] = {"rows": rows, "pick": picks, "real": real}
    return out


def ja(parts):
    return " ／ ".join(v for k, v in parts.items() if k != "電気")


def diff(a, b, unit):
    return "±0" if round(a - b) == 0 else f"{a - b:+,.0f}{unit}"


HEAD = ["今夜、子どもと過ごせる時間", "明日の分", "今夜の家事の終わり", "22時を過ぎる", "品数のそろった手作り", "お金（3日、このままとの差）", "家事＋買い物（3日、同）", "捨てる量（3日）", "翌日へ回る家事"]


def cells(r, b, real=False):
    p = (lambda x: "はい" if x else "いいえ") if real else "{:.0%}".format
    return [f"{r['kid_today']:.0f}分", f"{r['kid_tomorrow']:.0f}分", hm(round(r["end_today"])), p(r["over22"]) + (f"（うち避けられない日{p(r['forced'])}）" if r["forced"] else ""), p(r["home_cook"]),
            diff(r["yen"], b["yen"], "円"), diff(r["time_min"], b["time_min"], "分"), f"{r['loss_g']:.0f}g", f"{r['to_next']:.0f}分"]


def report(res):
    md = ["# 場面の見本（22時の決まりを入れて）", "",
          "**これは見本で、効き目の証拠ではない。** 暦1・2は使い終わった暦（作るときに何度も見た）。家族も数字もすべて仮想の家の計算。",
          "見込みは同じ10通りの未来の平均、結果は本当の天気と帰りで動かした1回。出し方は `homeos/scene_samples.py` の先頭に、走らせる前に書いた。",
          "「明日の分」は明日の17〜21時に子どもと過ごせる時間。「子どもとの時間」の方針は、今夜だけでなく3日分の足りない分で選ぶ（前の見本と同じ）。",
          "「翌日へ回る家事」は、今夜やらずに残る分。家事の終わりが早い段取りは、ここが増えていることがある。簡単な料理は「品数のそろった手作り」に数えない。",
          "「22時を過ぎてよいのは週1日まで」を、その週の1日を**まだ使っていない**ときと**もう使った**ときの両方で出す。"]
    W = {0: "まだ使っていない週", 1: "もう使った週"}
    for o in res:
        sc, t = o["sc"], o["truth"]
        md += ["", f"## 場面{sc['no']}. 暦{sc['seed']}・{sc['date']}（{WK[o['weekday']]}）{hm(o['minute'])}、{sc['title']}", "",
               f"連絡の時点で前の日から回っている家事は{o['carry']:.0f}分。実際のこの週は「{W[min(1, o['really_used'])]}」。"
               + (f"看る人は家の設定で先に決まる（この日は{'ママ' if o['carer'] == 'wife' else 'パパ'}）。「だれが迎えに行くか」は選べない。" if o["carer"] else "")]
        for used, w in o["weeks"].items():
            rows = {r["key"]: r for r in w["rows"]}
            b = w["rows"][0]
            md += ["", f"### {W[used]}: 勧め（見込み）", "", "| 方針 | 勧める段取り | " + " | ".join(HEAD) + " | 家族に聞くこと |", "|---|---|" + "--:|" * len(HEAD) + "---|",
                   f"| （このまま） | {ja(b['parts'])} | " + " | ".join(cells(b, b)) + " | |"]
            for k, p in w["pick"].items():
                a = p["ask"]
                ask = f"{a['ask'] or 'お金が' + diff(a['yen'], b['yen'], '円') + 'になるが、よいか'}（`{a['key']}`。今夜{a['kid_today']:.0f}分・明日{a['kid_tomorrow']:.0f}分・{hm(round(a['end_today']))}）" if a else ""
                md.append(f"| {NAME[k]} | `{p['pick']['key']}` {ja(p['pick']['parts'])} | " + " | ".join(cells(p["pick"], b)) + f" | {ask} |")
            kinds = len({p["pick"]["key"] for p in w["pick"].values()})
            if len(w["pick"]) > 1:
                md += ["", f"4つの方針で、勧めは{kinds}種類。" + ("**4つとも同じ。**" if kinds == 1 else "")]
            cut = next(iter(w["pick"].values()))["cut"]
            md += ["", "守る条件で外した段取り: " + "、".join(f"{n}＝" + ("・".join(f"`{x}`" for x in cut[k]) or "なし") for k, n in (("broken", "22時"), ("late_dinner", "夕食20:30"))) + "。"]
            over = [r["key"] for r in w["rows"] if r["food_week"] > Policy().food_week]
            md += ["", "食費（月〜土）の見込みが25,000円を超える段取り: " + ("、".join(f"`{x}`" for x in over) or "なし") + "。"]
            md += ["", f"### {W[used]}: 比べた段取り全部（見込み、{len(rows)}通り）", "", "| 段取り | | " + " | ".join(HEAD) + " | 22時の決まりを破る日（3日） | 夕食が20:30より後の日（3日） |", "|---|---|" + "--:|" * (len(HEAD) + 2)]
            md += [f"| `{r['key']}` | {ja(r['parts'])} | " + " | ".join(cells(r, b)) + f" | {r['broken']:.1f}日 | {r['late_dinner']:.1f}日 |" for r in w["rows"]]
        md += ["", "### 本当に起きた結果（見込みではない。選ぶときに使っていない）", "", f"本当の帰りは、ママ {hm(t[0])}・パパ {hm(t[1])}。", "",
               "| 週 | 段取り | 選んだ方針 | " + " | ".join(HEAD) + " |", "|---|---|---|" + "--:|" * len(HEAD)]
        for used, w in o["weeks"].items():
            by = {"keep": ["（このまま）"]}
            for k, p in w["pick"].items():
                by.setdefault(p["pick"]["key"], []).append(NAME[k])
                if p["ask"]:
                    by.setdefault(p["ask"]["key"], []).append(NAME[k] + "（家族に聞く）")
            for k, who in by.items():
                md.append(f"| {W[used]} | `{k}` | {'・'.join(who)} | " + " | ".join(cells(w["real"][k], w["real"]["keep"], True)) + " |")
        if o["before"]:
            q, br = o["before"]["pick"], {r["key"]: r for r in o["before"]["rows"]}
            md += ["", "### 前の見本（22時の決まりなし）との違い（見込み）", "", *(["前の日（平日）も22時でやめているので、前の見本には無かった持ち越しの家事が" + f"{o['carry']:.0f}分ある。「このまま」の子どもとの時間が減ったのは、そのため。", ""] if o["carry"] else []), "| 方針 | 前の勧め | 子ども・家事の終わり | まだ使っていない週 | 子ども・家事の終わり | もう使った週 | 子ども・家事の終わり |", "|---|---|--:|---|--:|---|--:|"]
            s = lambda r: f"{r['kid_today']:.0f}分・{hm(round(r['end_today']))}"
            md.append(f"| （このまま） | `keep` | {s(br['keep'])} | " + " | ".join(f"`keep` | {s(o['weeks'][u]['rows'][0])}" for u in (0, 1)) + " |")
            for k in sc["ideals"]:
                md.append(f"| {NAME[k]} | `{q[k]['pick']['key']}`" + (f"（聞く `{q[k]['ask']['key']}`）" if q[k]["ask"] else "") + f" | {s(q[k]['pick'])} | "
                          + " | ".join(f"`{p['pick']['key']}`" + (f"（聞く `{p['ask']['key']}`）" if p["ask"] else "") + f" | {s(p['pick'])}" for p in (o["weeks"][u]["pick"][k] for u in (0, 1))) + " |")
    return md


def flat(res):
    for o in res:
        for used, w in o["weeks"].items():
            for kind, rows in (("見込み", w["rows"]), ("結果", w["real"].values())):
                for r in rows:
                    yield {"scene": o["sc"]["no"], "seed": o["sc"]["seed"], "date": o["sc"]["date"], "week_used": used, "kind": kind, "key": r["key"],
                           "picked_by": " ".join(k for k, p in w["pick"].items() if p["pick"]["key"] == r["key"]),
                           "ask_by": " ".join(k for k, p in w["pick"].items() if p["ask"] and p["ask"]["key"] == r["key"]),
                           **{k: round(r[k], 2) for k in ("kid_today", "kid_tomorrow", "end_today", "over22", "forced", "home_cook", "yen", "time_min", "loss_g", "to_next", "broken", "late_dinner", "food_week")}}


def main():
    res = [run(sc) for sc in SCENES]
    out = Path(__file__).resolve().parents[1] / "out"
    (out / "scene_samples.md").write_text("\n".join(report(res)) + "\n", encoding="utf-8")
    write_csv(out / "scene_samples.csv", list(flat(res)))
    return res


if __name__ == "__main__":
    main()

"""4つの家で同じ1年を暮らし、週ごとに並べる（計画_設定と評価_2026-12-16.md の6章）。

  usual    今までどおり
  meeting  会議だけ（知識の表で選んだ習慣だけ。平日の提案なし）
  promise  会議＋約束（習慣と、「起きたらこうする」を種類ごとに1つ。平日に計算しない）
  homeos   Home OS（習慣と、場面のたびに計算し直す提案）
リアルタイムの効き目 ＝ homeos − promise。習慣の効き目 ＝ meeting − usual。

  python -m homeos.four_homes pick                      見せる週を、暦の出来事だけで選ぶ → out/week_pick.json（家は動かさない）
  python -m homeos.four_homes promises                  約束を決める（開発用の種11〜14の家が出会った場面から）→ out/promises.json
  python -m homeos.four_homes run                       本番の10年分 → out/four_homes.csv・out/four_homes.md・out/week_shown.json
  python -m homeos.four_homes run --seeds 11 --dev DIR  開発用
"""
from __future__ import annotations

import argparse
import csv
import itertools
import json
import subprocess
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .compare_easy import CALS, DAYS, OUT, SEEDS, WARM, week_row
from .engine import _blind_lots, fly
from .house import House
from .knowledge_runs import info, pick_habit, read, style_for, verdict
from .lifestyles import JA, USUAL, apply_style
from .propose import KINDS, NAME, PARTS, PLAN, Table, action_of, choices, choices_next, choose, key_of, label_of, parse, recommend_by_policy
from .real_weather import load_real, real_world
from .scenes import Watcher
from .world import DAY_AHEAD, TWO_AHEAD, hm, said

W = json.loads((Path(__file__).parent / "plan_1216.json").read_text(encoding="utf-8"))["week"]
HOMES = {"usual": "今までどおり", "meeting": "会議だけ", "promise": "会議＋約束", "homeos": "Home OS"}
EVENT = {"rain_tomorrow": "前日17時に、明日の予報が雨に変わった", "gone_tomorrow": "前日17時に、明日の予報の雨が消えた", "rain_today": "朝5時に、今日の予報が雨に変わった",
         "gone_today": "朝5時に、今日の予報の雨が消えた", "rain": "外に干している日に雨が降り出した", "fever": "子どもが熱を出した", "late": "パパが遅くなると連絡した", "late_mama": "ママが遅くなると連絡した"}


def event_of(sc) -> str:
    if sc.kind != "forecast_change":
        return sc.kind
    return ("rain" if sc.context["to"]["rain"] else "gone") + ("_tomorrow" if sc.context.get("next") else "_today")


# ---------------------------------------------------------------- 見せる週（暦だけ）
def events(world, d) -> dict:
    """その日の平日の出来事。暦と予報だけで分かるもの。"""
    t, out = world.day(d), {}
    if not t.workday:
        return out
    if said(t.fc[DAY_AHEAD])["rain"] != said(t.fc[300])["rain"]:
        out["change"] = [(300, "今日の予報が" + ("雨に変わった" if said(t.fc[300])["rain"] else "雨なしに変わった"))]
    n = world.day(d + 1)
    if said(n.fc[TWO_AHEAD])["rain"] != said(n.fc[DAY_AHEAD])["rain"]:
        out.setdefault("change", []).append((1020, "明日の予報が" + ("雨に変わった" if said(n.fc[DAY_AHEAD])["rain"] else "雨なしに変わった")))
    if t.fever and t.fever.get("first") is not False and t.fever["call"] is not None:
        out["fever"] = [(t.fever["call"], "子どもの発熱の呼び出し")]
    late = [(x, f"{who}が遅くなる連絡") for who, x in (("パパ", t.late_notice), ("ママ", t.wife_late_notice)) if x is not None]
    if late:
        out["late"] = late
    return out


def pick_week(order) -> dict:
    """3つ（予報が変わった・発熱・遅くなる連絡）が月〜金にそろう最初の週。なければ2つの週＋足りない場面は、その週より後の最初の日。"""
    weeks, cfg = [], load_real("family")
    for cal, seed in order:
        w = real_world(cfg, cal, seed)
        start = next(d for d in range(WARM, WARM + 7) if w.day(d).weekday == 0)
        for d in range(start, DAYS - 6, 7):
            E = [(x, k, *v) for x in range(d, d + 5) for k, vs in events(w, x).items() for v in vs]
            weeks.append({"calendar": cal, "seed": seed, "day": d, "from": w.day(d).date.isoformat(), "to": w.day(d + 5).date.isoformat(), "kinds": sorted({k for _, k, _, _ in E}),
                          "events": [{"day": x, "date": w.day(x).date.isoformat(), "time": hm(m), "kind": k, "what": t} for x, k, m, t in sorted(E, key=lambda e: (e[0], e[2]))]})
    n3 = [x for x in weeks if len(x["kinds"]) == 3]
    i = weeks.index(n3[0]) if n3 else next(i for i, x in enumerate(weeks) if len(x["kinds"]) == 2)
    lack = [k for k in ("change", "fever", "late") if k not in weeks[i]["kinds"]]
    extra = [next(({**{a: y[a] for a in ("calendar", "seed")}, **e} for y in weeks[i + 1:] for e in y["events"] if e["kind"] == k), None) for k in lack]
    w0, rain = weeks[i], None
    if not any("雨に変わった" in e["what"] for e in w0["events"]):      # 見せる週に「雨に変わった」がなければ、同じ暦・同じ種で、その週のあとの最初の平日を「別の日の例」にする
        w = real_world(cfg, w0["calendar"], w0["seed"])
        rain = next(({"calendar": w0["calendar"], "seed": w0["seed"], "day": d, "date": w.day(d).date.isoformat(), "time": hm(m), "kind": "change", "what": t}
                     for d in range(w0["day"] + 7, DAYS) for m, t in events(w, d).get("change", []) if "雨に変わった" in t), None)
    return {"rain_example": rain, "rule": "計画の6章。暦の出来事だけで選んだ（家は動かしていない）", "week": weeks[i], "extra_days": extra, "weeks_seen": len(weeks), "weeks_with_3": len(n3), "position": i + 1}


NOTE = "これから起きる発熱は見込みに入っていない（平日の提案や約束も入れていない）。実際とずれることがある"


# ---------------------------------------------------------------- 約束
def _scenes_of(job):
    """開発用の家（今までどおり）が1年に出会った場面ごとに、選べる組み合わせを全部試した表。"""
    cal, seed = job
    cfg = load_real("family")
    h = House(cfg, real_world(cfg, cal, seed))
    h.track, w, out = True, Watcher(cfg, daily=False, changed=True), []
    while h.d < DAYS:
        h.step()
        obs, h.obs = h.obs, []
        for sc in w.detect(h, obs) if obs else []:
            if sc.kind not in KINDS or h.d < WARM:
                continue
            nxt = bool(sc.context.get("next"))
            ch, tb = (choices_next if nxt else choices)(h), Table(h, PLAN["futures"], 0, PLAN["keep"], nxt)
            for vs in itertools.product(*[[None] + [v for v, _ in ch[k]] for k in PARTS]):
                tb.get({k: v for k, v in zip(PARTS, vs) if v})
            out.append({"event": event_of(sc), "parts": {k: [v for v, _ in ch[k]] for k in PARTS}, "words": {f"{k}:{v}": t for k in PARTS for v, t in ch[k]},
                        "rows": {k.removeprefix("next+"): {a: b for a, b in r.items() if a not in ("raw", "c")} for k, r in tb.rows.items()}})
    return out


def make_promises(S) -> dict:
    """種類ごとに、約束を1つ選ぶ。選べる行動・守る条件・方針の順・使えるお金は Home OS と同じ（propose.choose）。その場でできない部分は飛ばすとみなす。"""
    out = {p: {} for p in NAME}
    for ev in EVENT:
        X = [s for s in S if s["event"] == ev]
        if not X:
            continue
        vals = [[None] + sorted({v for s in X for v in s["parts"][k]}) for k in PARTS]
        rows = []
        for vs in itertools.product(*vals):
            c = {k: v for k, v in zip(PARTS, vs) if v}
            R = [s["rows"][key_of({k: v for k, v in c.items() if v in s["parts"][k]})] for s in X]
            m = {k: sum(r[k] for r in R) / len(R) for k in ("broken", "yen", "time", *NAME)}
            rows.append({"key": key_of(c), "c": c, "n": len(c), **m})
        base = next(r for r in rows if r["key"] == "keep")
        words = {k: t for s in X for k, t in s["words"].items()}
        for p in NAME:
            r = choose(rows, base, p, PLAN["extra_week_yen"], PLAN["stay_unless"]["others_ok"])
            out[p][ev] = {"key": r["key"], "yen": round(r["yen"] - base["yen"]), "scenes": len(X), "label": "。".join(words.get(f"{k}:{v}", v) for k, v in r["c"].items()) or "今のまま"}
    return out


def by_promise(h, sc, pr):
    """約束どおりに動く。できない部分と、家族が自分で数えられる上限（22時過ぎ・簡単な料理の日数・お金）を超える部分は飛ばす。"""
    x, nxt, keep = pr.get(event_of(sc)), bool(sc.context.get("next")), PLAN["keep"]
    if not x or x["key"] == "keep":
        return None, 0
    ch, u = (choices_next if nxt else choices)(h), h.week_used
    fresh = nxt and h.wd.weekday == 6                    # 日曜に月曜の分を決めるときは、新しい週
    used = (lambda k: 0 if fresh else u.get(k, 0))
    c = {k: v for k, v in parse(x["key"]).items() if v in [a for a, _ in ch[k]]}
    if c.get("dinner") in ("simple", "quick") and keep.get("easy_dinners") is not None:
        day = h.d + nxt
        rest = [h.world.day(i) for i in range(day + 1, day + 6 - h.world.day(day).weekday)] if h.world.day(day).weekday < 5 else []
        if used("easy") + 1 + sum(h.cfg.weekly.dinner[t.weekday] == "quick" for t in rest if t.workday) > keep["easy_dinners"]:
            c.pop("dinner")                              # 金曜の惣菜の分は、はじめから取っておく
    if c.get("chores") == "night" and used("late") >= keep["late_days"]:
        c.pop("chores")
    if not c or used("extra") + x["yen"] > PLAN["extra_week_yen"]:
        return None, 0
    return key_of(c, nxt), x["yen"]


def expect(h, show) -> dict:
    """会議のときの、次の週（月〜土）の見込み。未来20通りの平均で、実際と同じ数え方（week_row）。途中の提案や約束は入れない。出す所には必ず NOTE を付ける。"""
    L = []
    for fw in Table(h, PLAN["meeting_futures"], 0, PLAN["keep"]).fws:
        x = h.clone(fw, dt=5)
        _blind_lots(x, h.d)
        x._presence()
        fly(x, (show + 6, 0), 15)
        L.append(week_row(x, [r for r in x.day_rows if r["day"] >= show]))
    return {k: round(sum(r[k] for r in L) / len(L), 2) for k in L[0]}


# ---------------------------------------------------------------- 1年
def live(job) -> dict:
    """job: {home, policy, calendar, seed, style, promises, show}。show＝見せる週の月曜の日番号（その週の中身を残す）。"""
    t0, home, policy = time.perf_counter(), job["home"], job["policy"]
    cfg = load_real("family")
    apply_style(cfg, USUAL if home == "usual" else job["style"])
    h = House(cfg, real_world(cfg, job["calendar"], job["seed"]))
    h.track, w = True, Watcher(cfg, daily=False, changed=True)
    pol, show, log, plan, also = {"priority": policy, "extra_yen": PLAN["extra_week_yen"], "keep": {}}, job.get("show"), [], None, job.get("also")
    n = changed = 0
    while h.d < DAYS:
        h.step()
        if show is not None and plan is None and (h.d, h.m) == (show - 1, 1200):       # 日曜20時の会議の見込み（未来20通り）
            plan = expect(h, show)
        obs, h.obs = h.obs, []
        for sc in w.detect(h, obs) if obs else []:
            if sc.kind not in KINDS or h.d < WARM:
                continue
            n += 1
            key, yen, rec = None, 0, None
            inside = show is not None and (show - 1 <= h.d <= show + 5 or h.d == also)
            if home == "promise":
                key, yen = by_promise(h, sc, job["promises"])
            elif home == "homeos":
                rec = recommend_by_policy(h, sc, pol, others=inside)
                key, yen = rec["chosen"], rec["d_yen"]
            if inside:
                nxt = bool(sc.context.get("next"))
                lab = rec["do"] if rec else label_of((choices_next if nxt else choices)(h), parse(key)) if key else "いつもどおり"
                log.append({"example": h.d == also, "day": h.d, "date": h.wd.date.isoformat(), "time": hm(h.m), "event": event_of(sc), "event_ja": EVENT[event_of(sc)], "key": key or "keep", "do": lab,
                            **({k: rec[k] for k in ("five", "confirmed", "reason", "same_for_all", "by_policy", "ask", "compute_s")} if rec else {})})
            if key and key != "keep":
                changed += 1
                action_of(key, yen=yen).apply(h)
    rows = h.day_rows
    start = next(d for d in range(WARM, WARM + 7) if rows[d]["eve"]["weekday"] == 0)
    weeks = [{"home": home, "policy": policy, "calendar": job["calendar"], "seed": job["seed"], "week": d, "date": rows[d]["date"],
              **week_row(h, rows[d:d + 6])} for d in range(start, DAYS - 5, 7)]
    out = {"weeks": weeks, "scenes": n, "changed": changed, "compute_s": round(time.perf_counter() - t0)}
    if show is not None:
        days = [{"date": h.world.day(r["day"]).date.isoformat(), "dinner": r["dinner"], "dinner_at": r["eve"]["dinner_at"], "end": r["eve"]["end"], "kid_min": r["eve"]["kid_min"], "after21": r["eve"]["after21"],
                 "dry_at": r["dry_at"], "wet": r["wet"], "food_yen": round(r["food_yen"]), "elec_yen": round(r["elec_yen"])} for r in rows[show:show + 6]]
        out["show"] = {"home": home, "policy": policy, "log": log, "meeting": plan, "days": days, "actual": next(x for x in weeks if x["week"] == show)}
    return out


# ---------------------------------------------------------------- 表
ITEM = [("family_time", "子どもとの時間の不足", "分", 0), ("enjoy_food", "19:30までの手作りでない日", "日", 2), ("save_money", "電気代と食費", "円", 0), ("easy_evening", "21時より後の家事", "分", 0),
        ("kid_min", "子どもと過ごす時間", "分", 0), ("time_min", "家事と買い物", "分", 0), ("shopping_min", "うち買い物", "分", 0), ("easy", "簡単な料理と惣菜", "日", 2), ("broken", "守る条件を破った数", "", 2)]


def md_of(R, pick, picks, promises, commit, shown) -> str:
    G = {}
    for r in R:
        G.setdefault((r["policy"], r["home"]), {})[r["calendar"], r["seed"], r["week"]] = r
    years = sorted({k[:2] for k in G[next(iter(G))]})
    n = len(G[next(iter(G))])
    L = ["# 4つの家: 今までどおり・会議だけ・会議＋約束・Home OS", "",
         f"仮想の家のシミュレーション。同じ天気・同じ出来事の{len(years)}年分（{n}週、月〜土）。決まりは [計画の6章](../homeos/計画_設定と評価_2026-12-16.md)。計算に使ったコードと設定: commit `{commit}`。",
         "数字は1週間あたりで、「子どもと過ごす時間」のほかは小さいほど良い。", ""]
    for p in NAME:
        u, w = G[p, "usual"], PLAN["policies"][p]["width"]
        pk = picks[p]
        L += [f"## 方針「{NAME[p]}」", "", "会議で選んだ習慣: " + (f"{JA[pk['habit']][0]}を{JA[pk['habit']][1](style_for(pk)[pk['habit']])}にする" if pk["habit"] else "なし（決まりに合うものがなかった）") + "。", "",
              "| | " + " | ".join(("**" + ja + "**" if k == p else ja) + (f"（{un}）" if un else "") for k, ja, un, _ in ITEM) + " |", "|---|" + "--:|" * len(ITEM)]
        for hm_ in HOMES:
            g = G[p, hm_].values()
            L.append(f"| {HOMES[hm_]} | " + " | ".join(f"{sum(float(x[k]) for x in g) / n:,.{d}f}" for k, _, _, d in ITEM) + " |")
        L += ["", f"太字がこの方針の目標。週ごとの差（目標。「良い・悪い」は、幅 {w}{'日' if p == 'enjoy_food' else '円' if p == 'save_money' else '分'} より大きい週）:", "",
              "| 比べたもの | 平均 | 年ごとの平均の幅 | 良い向きの年 | 良い週 | ほぼ同じ週 | 悪い週 | いちばん悪い週 | 5章の線 |", "|---|--:|---|--:|--:|--:|--:|--:|---|"]
        d = 2 if p == "enjoy_food" else 0
        for ja, a, b in (("習慣（会議だけ − 今までどおり）", "meeting", "usual"), ("約束（会議＋約束 − 会議だけ）", "promise", "meeting"), ("**リアルタイム（Home OS − 会議＋約束）**", "homeos", "promise"), ("全部（Home OS − 今までどおり）", "homeos", "usual")):
            D = {k: float(G[p, a][k][p]) - float(G[p, b][k][p]) for k in G[p, a]}
            Y = [sum(v for k, v in D.items() if k[:2] == y) / sum(k[:2] == y for k in D) for y in years]
            v = list(D.values())
            L.append(f"| {ja} | {sum(v) / n:+,.{d}f} | {min(Y):+,.{d}f}〜{max(Y):+,.{d}f} | {sum(y < 0 for y in Y)}/{len(Y)} | {sum(x < -w - 1e-9 for x in v)} | {sum(abs(x) <= w + 1e-9 for x in v)} | {sum(x > w + 1e-9 for x in v)} | {max(v):+,.{d}f} | {verdict(Y, w)} |")
        if pick and (k0 := (pick["calendar"], pick["seed"], pick["day"])) in u:
            for ja, a, b in (("リアルタイム", "homeos", "promise"), ("全部", "homeos", "usual")):
                D = {k: float(G[p, a][k][p]) - float(G[p, b][k][p]) for k in G[p, a]}
                x = D[k0]
                L += [""] if ja == "リアルタイム" else []
                L.append(f"- 見せる週（{pick['from']}〜{pick['to']}）の{ja}の差は {x:+,.{d}f}。{n}週のうち、これより良い週が{sum(v < x - 1e-9 for v in D.values())}、同じ週が{sum(abs(v - x) <= 1e-9 for v in D.values()) - 1}、悪い週が{sum(v > x + 1e-9 for v in D.values())}。")
        L += ["", "目標のほかに悪くなるもの（1週間あたり）:", ""]
        A = {x: {k: sum(float(r[k]) for r in G[p, x].values()) / n for k, *_ in ITEM} for x in HOMES}
        for ja, a, b in (("習慣（会議だけ − 今までどおり）", "meeting", "usual"), ("リアルタイム（Home OS − 会議＋約束）", "homeos", "promise"), ("全部（Home OS − 今までどおり）", "homeos", "usual")):
            bad = [f"{name} {'−' if k == 'kid_min' else '+'}{abs(A[a][k] - A[b][k]):,.{d_}f}{un}" for k, name, un, d_ in ITEM
                   if k != p and (A[a][k] - A[b][k]) * (-1 if k == "kid_min" else 1) >= 0.5 * 10 ** -d_]
            L.append(f"- {ja}: {'、'.join(bad) or 'なし'}。")
        L += ["", "約束: " + "／".join(f"{EVENT[e]} → {x['label']}" for e, x in promises[p].items()) + "。", ""]
    L += ["## 読むときの注意", "",
          "- 本番の1回目の結果が良くなかったあとに、発熱と「遅くなる」の連絡が、夕食が惣菜か簡単な料理の日に場面にならない間違いを見つけて直した（2026-12-16）。この表はそのあとの2回目。1回目は four_homes_1回目.md、並べた表は four_homes_1回目と2回目.md。",
          "- 約束は、開発用の種11〜14の家（2つの暦の8年分）が出会った場面から決めた。本番と同じ天気の暦なので、その点では約束の家に有利。",
          "- その場面は「今までどおりの家」が出会ったもの。約束の家と Home OS は、習慣を変えた家で使うので、その点では、その場で計算し直せる Home OS に有利かもしれない。",
          "- 習慣は、この表と同じ10年で作った知識の表から選ぶ。習慣の効き目は、少し良く出るかもしれない。",
          "- 「食を楽しむ」の目標で約束の家に負けていても、そのまま出す。守る条件を目標より先に見る決まりなので、手作りをやめることがある（これが主な原因かは、分けて数えていない）。",
          "- 4つの家は、年のはじめから別々に暮らす。週のはじめの在庫や、残っている家事も違う。", "- 天気は2年分だけ。10年は、天気2年分×予定と予報5通り。", f"- 会議の見込み（week_shown.json の meeting）: {NOTE}。", ""]
    return "\n".join(L)


def run(a):
    x = json.loads((OUT / "week_pick.json").read_text(encoding="utf-8")) if not a.dev else pick_week([(c, s) for c in CALS for s in a.seeds])
    picked, also = x["week"], (x["rain_example"] or {}).get("day")
    out = Path(a.dev) if a.dev else OUT
    know = read(a.knowledge)
    picks = {p: pick_habit(know, p) for p in NAME}
    prom = json.loads((Path(a.promises)).read_text(encoding="utf-8"))["promises"]
    jobs = []
    for c, s in [(c, s) for c, s in W["order"]] if not a.dev else [(c, s) for c in CALS for s in a.seeds]:
        show = picked["day"] if (c, s) == (picked["calendar"], picked["seed"]) else None
        for p in NAME:
            jobs += [{"home": x, "policy": p, "calendar": c, "seed": s, "style": style_for(picks[p]), "promises": prom[p], "show": show, "also": also} for x in HOMES]
    jobs.sort(key=lambda j: j["home"] != "homeos")
    rows, shown = [], []
    with ProcessPoolExecutor(a.workers) as ex:
        for i, (j, r) in enumerate(zip(jobs, ex.map(live, jobs)), 1):
            rows += r["weeks"]
            shown += [r["show"]] if "show" in r else []
            print(i, "/", len(jobs), j["home"], j["policy"], j["calendar"], j["seed"], r["scenes"], r["changed"], r["compute_s"], "秒", flush=True)
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=Path(__file__).parent).stdout.strip()
    with open(out / "four_homes.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    (out / "week_shown.json").write_text(json.dumps({"commit": commit, "meeting_note": NOTE, "dryer_note": "予報の雨が消えた場面で乾燥機か部屋干しを勧めても、「予報の変化に反応して乾燥機にした」とは書かない。干し方を変える理由は、雨ではなく手間の差", "week": picked, "rain_example": x["rain_example"], "habits": {p: {k: picks[p][k] for k in ("habit", "value")} for p in NAME}, "homes": shown}, ensure_ascii=False, indent=1), encoding="utf-8")
    info(out / "four_homes_info.json", years=len(jobs) // 16, promises=prom)
    (out / "four_homes.md").write_text(md_of(rows, picked, picks, prom, commit, shown), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["pick", "promises", "run"])
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3, 4, 5])
    ap.add_argument("--dev", default="")
    ap.add_argument("--knowledge", default=str(OUT / "knowledge_runs.csv"))
    ap.add_argument("--promises", default=str(OUT / "promises.json"))
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    assert not set(a.seeds) & {901, 902, 903, 904, 905}
    if a.what == "pick":
        x = pick_week([tuple(o) for o in W["order"]])
        (OUT / "week_pick.json").write_text(json.dumps(x, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(x, ensure_ascii=False, indent=1))
    elif a.what == "promises":
        with ProcessPoolExecutor(a.workers) as ex:
            S = [s for r in ex.map(_scenes_of, [(c, s) for c in CALS for s in SEEDS]) for s in r]
        x = make_promises(S)
        Path(a.promises).write_text(json.dumps({"from": f"開発用の種{SEEDS} × {CALS} の、今までどおりの家が出会った{len(S)}場面", "promises": x}, ensure_ascii=False, indent=1), encoding="utf-8")
        for p in NAME:
            print(NAME[p], {e: (v["label"], v["yen"], v["scenes"]) for e, v in x[p].items()})
    else:
        run(a)


if __name__ == "__main__":
    main()

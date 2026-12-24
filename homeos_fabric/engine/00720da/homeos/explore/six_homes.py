"""6つの家 A〜F の取り直し（取り直しの設計_2026-12-22.md）。事実だけを出す。

A 今までどおり／B 別々に良くする／C 家全体で決める（1時間の値段ごと）／D C＋出来事のたびに選び直す／E 時間だけ／F お金だけ。
決め方の細かい所は、設計の紙の末尾「六つの家の決め方の細かい所」に、回す前に書いた。

  python -m explore.six_homes check     今までどおりの家が、前からある道具（outcomes_year）と同じ数になるか
  python -m explore.six_homes decide    習慣を決める（種11〜15）→ out/six_homes/決めた習慣.json・.md
  python -m explore.six_homes trial     種11〜15・10週間の試し → out/six_homes/試し/
  python -m explore.six_homes run       種21〜25・暦2つの本番 → out/six_homes/
  python -m explore.six_homes tables    本番の表だけ作り直す
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import itertools
import json
import pickle
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from types import SimpleNamespace

from homeos import outcomes_others as oo
from homeos import propose, variants
from homeos.compare_easy import WARM
from homeos.config import _wrap
from homeos.four_homes import event_of
from homeos.house import REC_COLS, House
from homeos.lifestyles import CHOICES, LOOK, QUICK_ORDER, SHOP, USUAL
from homeos.outcomes import _r, expected
from homeos.outcomes_table import EPS
from homeos.outcomes_year import weeks_of
from homeos.propose import PLAN, TOL, Table, action_of, key_of, parse, try_all
from homeos.real_weather import load_real, real_world
from homeos.scenes import Watcher
from homeos.world import DAY_AHEAD, FC_TIMES, said

ROOT = Path(__file__).resolve().parent.parent
DIR = ROOT / "out" / "six_homes"
CACHE = DIR / "_cache"
VER = "S1"                                                # 計算を変えたら上げる
KINDS = ("family", "single", "elderly")
KJ = {"family": "よくある4人家族", "single": "単身", "elderly": "老夫婦"}
CALS = ("2025", "2026")
DECIDE, TRIAL, FINAL = (11, 12, 13, 14, 15), (11, 12, 13, 14, 15), (21, 22, 23, 24, 25)
NEVER = set(range(901, 906)) | set(range(1, 6))
PRICES = (500, 1000, 1500, 2000)
WID = {"time": 15, "paid": 100, "loss_g": 100, "broken": 0.5}
HB = ("freeze", "sale", "late_cook", "dry", "battery")
TOP = 30
DOMAIN = {"買い物": (("shop", "look", "sale", "freeze"), "food"), "洗濯": (("dry",), "elec"), "料理": (("handmade", "late_cook"), "food"), "電気（蓄電池）": (("battery",), "elec")}
OTHER_LEVERS = {"shop": [1, 2, 4, 5, 6, 7], "look": ["guess", "count"], "freeze": ["sale", "meat"], "sale": ["skip", "buy_less"], "late_cook": [True], "dry": ["indoor"]}
HJ = {"shop": "買い物の回数（週）", "look": "買う前に冷蔵庫を見るか", "freeze": "冷凍", "sale": "特売", "handmade": "手作りの夕食（週）", "late_cook": "帰りが遅い日も作る", "dry": "洗濯物", "battery": "蓄電池"}
VJ = {"guess": "ほとんど見ない", "count": "全部数える", "sale": "特売の半分だけ冷凍", "meat": "使い切れない肉も冷凍", "skip": "買わない", "buy_less": "買って次を減らす", True: "はい",
      "indoor": "いつも部屋干し", "dryer": "いつも乾燥機", "no_night": "夜中は使わない", "evening": "夕方だけ使う", "night_full": "毎晩満タンに買う"}


# ---------------------------------------------------------------- 家を作る
def levers(kind):
    if kind == "family":
        return [(k, v) for k, vs in CHOICES.items() for v in vs if v != USUAL[k]]
    return [(k, v) for k, vs in OTHER_LEVERS.items() for v in vs]


def make(kind, cal, seed, habit=()):
    """家と暦。暦（天気・出来事）は習慣を入れる前の設定で作るので、同じ種なら A〜F で同じ。"""
    assert seed not in NEVER, seed
    cfg, world = variants.make("base", cal, seed)          # ほかの道具がこのプロセスで差し替えた決まりを、元に戻す
    if kind != "family":
        cfg = load_real(kind)
        if kind == "elderly":
            cfg["chores"]["dinner_simple"] = oo.SIMPLE_ELDERLY
        world = real_world(cfg, cal, seed)
    habit = dict(habit)
    for k, v in habit.items():
        if k == "shop":
            cfg["weekly"]["shop_days"] = SHOP[v]
        elif k == "handmade":
            assert kind == "family"
            quick = QUICK_ORDER[:max(0, 6 - v)]
            cfg["weekly"]["dinner"] = ["out" if d == 5 else "quick" if d in quick else "handmade" for d in range(7)]
        elif k == "look":
            cfg["food"]["shop_visibility"] = LOOK[v]
    if any(k in habit for k in HB):
        cfg["habits"] = _wrap({k: habit.get(k, USUAL[k]) for k in HB})
        cfg["prefs_yen"].setdefault("late_dinner", 150)   # 好みの円（時間とお金には入らない）。無い家で止まらないように
    return cfg, world


def span(world, days):
    a = next(d for d in range(WARM, WARM + 7) if world.day(d).weekday == 0)
    return a, a + (days - a) // 7 * 7


# ---------------------------------------------------------------- その場で選ぶ
def rank_key(rule, d):
    """rule: ("price", 円) ＝ お金＋値段×時間／("time",) ＝ 時間だけ／("money",) ＝ お金だけ。d: 今のままとの見込みの差。"""
    if rule[0] == "price":
        return (round(d["yen"] + rule[1] * d["time"] / 60, 6),)
    if rule[0] == "time":
        return (round(d["time"], 6), round(d["yen"], 6))
    return (round(d["yen"], 6), round(d["time"], 6))


def pick(E, rule):
    """E: {行動: 見込み（yen・time・broken）}。守る条件を破る見込みが増えるものは除き、物差しがいちばん小さいもの。"""
    e0 = E["keep"]
    d = {k: {c: _r(v[c] - e0[c]) for c in ("yen", "time", "broken")} for k, v in E.items()}
    ok = [k for k, v in d.items() if not v["broken"] > TOL + EPS]
    best = min(ok, key=lambda k: (*rank_key(rule, d[k]), 0 if k == "keep" else len(parse(k)), k.removeprefix("next+")))
    return best, d[best], len(ok)


def plan_family(h, sc, rule):
    nxt = bool(sc.context.get("next"))
    tb = Table(h, PLAN["futures"], 0, PLAN["keep"], nxt)
    try_all(tb, (propose.choices_next if nxt else propose.choices)(h))
    return pick({k: expected(r) for k, r in tb.rows.items()}, rule)


def actions_other(h, sc, kind, nxt):
    """独身・老夫婦がその場で取れる行動（outcomes_year.other と同じ作り）。"""
    if sc.kind in ("drink", "cook", "guests"):
        return {"keep" if x.key == "keep" else "act:" + x.key: x.apply for x in sc.actions}
    ch = oo.old_choices(h, nxt) if kind == "elderly" else {k: [v for v, _ in vs] for k, vs in (propose.choices_next if nxt else propose.choices)(h).items()}
    keys = [key_of({k: v for k, v in zip(propose.PARTS, vs) if v}, nxt) for vs in itertools.product(*[[None] + ch[k] for k in propose.PARTS])]
    return {k: oo.old(k) if kind == "elderly" else action_of(k).apply for k in keys}


def plan_other(h, A, kind, nxt, rule):
    tb = Table(h, PLAN["futures"], 0, PLAN["keep"], nxt)
    past = [r for r in h.day_rows[-7:] if tb.first == h.d and h.d - h.wd.weekday <= r["day"] < h.d and r["eve"]["weekday"] != 6]
    E = {}
    for k, fn in A.items():
        ms = []
        for fw in tb.fws:
            x = h.clone(fw, dt=5)
            propose._blind_lots(x, h.d)
            fn(x)
            x._presence()
            propose.fly(x, (tb.sun, 0), 15)
            ms.append(oo.measure(x, kind, tb.first, past))
        E[k] = {c: sum(m[c] for m in ms) / len(ms) for c in ("yen", "time", "broken")}
    return pick(E, rule)


# ---------------------------------------------------------------- 1つの家の1年
def truth(world, d):
    """その日の本当の天気・予報・出来事（家の動きとは別に、暦から写すだけ）。"""
    t = world.day(d)
    day_rain = [h for h in range(8, 18) if t.rain[h]]
    o = {"weekday": t.weekday, "workday": int(bool(t.workday)), "wx_kind": t.kind, "rain_hours": sum(t.rain), "rain_hours_8_18": len(day_rain), "rain_first_hour_8_18": day_rain[0] if day_rain else "",
         "cloud_mean": round(sum(t.cloud) / 24, 3), "fc_dayahead_rain_p": said(t.fc[DAY_AHEAD])["p"], **{f"fc{x // 60}_rain_p": said(t.fc[x])["p"] for x in FC_TIMES},
         "husband_return": t.husband_return if t.workday else "", "husband_eats_out": int(bool(t.husband_eats_out)), "late_notice_at": "" if t.late_notice is None else t.late_notice,
         "wife_return": t.wife_return if t.workday else "", "wife_late_notice_at": "" if t.wife_late_notice is None else t.wife_late_notice,
         "fever": "" if not t.fever else "first" if t.fever["first"] else "second", "fever_call_at": t.fever["call"] if t.fever and t.fever["first"] else "", "fever_carer": t.fever["carer"] if t.fever else "",
         "spoil": "" if not t.spoil else f"{t.spoil[0]}:{t.spoil[1]}", "sale": "" if not t.sale else f"{t.sale[0]}:{t.sale[1]}g:{t.sale[2]}",
         "drink_notice_at": "" if t.drink is None else t.drink, "guests_notice_at": t.guests[0] if t.guests else "", "guests_n": t.guests[1] if t.guests else ""}
    return o


def life(job) -> dict:
    """job: kind・cal・seed・habit（(習慣, 値) の並び）・rule（その場の選び方。None なら選び直さない）・days。"""
    kind, cal, seed, rule, days = job["kind"], job["cal"], job["seed"], job.get("rule"), job.get("days", 365)
    cfg, world = make(kind, cal, seed, job.get("habit", ()))
    h = (House if kind == "family" else oo.Home)(cfg, world)
    h.track, h.cook_choice = True, kind == "single"
    a, b = span(world, days)
    w, log, stock = Watcher(cfg, daily=False, changed=True), [], {}
    kinds = propose.KINDS if kind == "family" else oo.KINDS
    while h.d < days:
        h.step()
        if h.m == 0:
            stock[h.d] = sum(l.g * l.ppg for l in h.inv)
        o_, h.obs = h.obs, []
        if h.d < WARM:
            w.detect(h, o_)
            continue
        for sc in [s for s in w.detect(h, o_) if s.kind in kinds]:
            nxt, ev = bool(sc.context.get("next")), event_of(sc)
            if not a <= h.d + nxt < b:
                continue
            if kind == "family":
                ch = (propose.choices_next if nxt else propose.choices)(h)
                n, A = 1, None
                for k in propose.PARTS:
                    n *= 1 + len(ch[k])
            else:
                A = actions_other(h, sc, kind, nxt)
                n = len(A)
            x = {"day": h.d, "date": h.wd.date.isoformat(), "minute": h.m, "event": ev, "for_tomorrow": int(nxt), "n_choices": n, "chosen": "", "n_ok": "", "exp_d_yen": "", "exp_d_time": "", "exp_d_broken": ""}
            if rule and n >= 2:
                key, d, ok = plan_family(h, sc, rule) if kind == "family" else plan_other(h, A, kind, nxt, rule)
                x.update(chosen=key, n_ok=ok, exp_d_yen=d["yen"], exp_d_time=d["time"], exp_d_broken=d["broken"])
                if key != "keep":
                    if kind == "family":
                        action_of(key).apply(h)
                    else:
                        A[key](h)
                        h._presence()
            log.append(x)
    R = h.day_rows
    if kind == "family":
        BR = [x["broken"] for x in weeks_of(h, a, b)]
    else:
        BR = [oo.measure(SimpleNamespace(day_rows=R[d:d + 7], inv=[]), kind, d, [])["broken"] for d in range(a, b, 7)]
    by = {}
    for x in log:
        by.setdefault(x["day"], []).append(x)
    W, D = [], []
    for i, d in enumerate(range(a, b, 7)):
        wk = Counter()
        for r in R[d:d + 7]:
            wk.update({k: v for k, v in r.items() if isinstance(v, (int, float)) and k not in ("day", "dry_at", "soc_end", "stock_g", "stock_yen", "stock_frozen_g")})
        wk = {k: wk.get(k, 0) for k in (*REC_COLS, *wk)}
        wk.update(time=wk["chore_min"] + wk["shopping_min"], food=wk["food_yen"], elec=wk["elec_yen"], paid=wk["food_yen"] + wk["elec_yen"], loss_g=wk["loss_direct_g"] + wk["loss_leftover_g"], broken=BR[i],
                  scenes=sum(len(by.get(x, ())) for x in range(d, d + 7)), applied=sum(q["chosen"] not in ("", "keep") for x in range(d, d + 7) for q in by.get(x, ())))
        W.append(wk)
    if job.get("detail", True):
        for r in R[:days]:
            e, q = r.get("eve") or {}, by.get(r["day"], ())
            D.append({**{k: v for k, v in r.items() if k != "eve"}, "dinner_at": e.get("dinner_at"), "chores_end": e.get("end"), "after21_min": e.get("after21"), "kid_min": e.get("kid_min"),
                      "in_weeks": int(a <= r["day"] < b), **truth(world, r["day"]), "scenes": ";".join(f"{x['event']}@{x['minute']}" for x in q), "n_choices": ";".join(str(x["n_choices"]) for x in q),
                      "advice": ";".join(x["chosen"] for x in q), "exp_d_yen": ";".join(str(x["exp_d_yen"]) for x in q), "exp_d_time": ";".join(str(x["exp_d_time"]) for x in q)})
    variants.make("base", cal, seed)
    return {"weeks": W, "days": D, "log": log, "stock": stock[b] - stock[a], "a": a, "b": b}


def jid(j):
    return repr((VER, sorted((k, repr(v)) for k, v in j.items())))


def run1(job):
    f = CACHE / (hashlib.sha1(jid(job).encode()).hexdigest() + ".pkl")
    if f.exists():
        return pickle.loads(f.read_bytes())
    t0 = time.perf_counter()
    r = life(job)
    r["sec"] = round(time.perf_counter() - t0, 1)
    f.write_bytes(pickle.dumps(r))
    return r


def pool(jobs, n=12, tag=""):
    CACHE.mkdir(parents=True, exist_ok=True)
    (CACHE / ".gitignore").write_text("*\n")
    todo = list({jid(j): j for j in jobs}.values())
    todo.sort(key=lambda j: (-bool(j.get("rule")), -(j["kind"] == "family")))      # 重いものを先に
    t0, R = time.time(), {}
    with ProcessPoolExecutor(n) as ex:
        for i, (j, r) in enumerate(zip(todo, ex.map(run1, todo)), 1):
            R[jid(j)] = r
            if i % 100 == 0 or i == len(todo):
                print(tag, i, "/", len(todo), round(time.time() - t0), "秒", flush=True)
    return R


def J(kind, y, habit=(), rule=None, days=365, detail=False):
    j = {"kind": kind, "cal": y[0], "seed": y[1], "habit": tuple(sorted(habit, key=str)), "days": days}
    if rule:
        j["rule"] = tuple(rule)
    if detail:
        j["detail"] = True
    else:
        j["detail"] = False
    return j


def agg(rs):
    """何年かの結果 → 1週間あたりの数。"""
    n, S = sum(len(r["weeks"]) for r in rs), Counter()
    keys = dict.fromkeys(k for r in rs for w in r["weeks"] for k in w)
    for r in rs:
        for w in r["weeks"]:
            S.update(w)
    o = {k: S.get(k, 0) / n for k in keys}
    o["stock"] = sum(r["stock"] for r in rs) / n
    o["weeks"] = n
    return o


def name(habit):
    return "、".join(f"{HJ[k]}＝{val(k, v)}" for k, v in habit) or "変えない"


def val(k, v):
    return f"{v}回" if k in ("shop", "handmade") else VJ.get(v, v)


# ---------------------------------------------------------------- 習慣を決める（種11〜15だけ）
def goal_key(goal, x):
    if goal[0] == "price":
        return (round(x["paid"] + goal[1] * x["time"] / 60, 6),)
    if goal[0] == "time":
        return (round(x["time"], 6), round(x["paid"], 6))
    return (round(x["paid"], 6), round(x["time"], 6))


GOALS = {**{f"C{p}": (("price", p), True) for p in PRICES}, "E": (("time",), True), "F": (("money",), True), "E条件なし": (("time",), False), "F条件なし": (("money",), False)}


def decide(n=12):
    DIR.mkdir(parents=True, exist_ok=True)
    Y = [(c, s) for c in CALS for s in DECIDE]
    out, t0 = {"years": [f"{c}-{s}" for c, s in Y], "top": TOP, "width_broken": WID["broken"], "homes": {}}, time.time()
    for kind in KINDS:
        L = levers(kind)
        R = pool([J(kind, y, h) for y in Y for h in [(), *[(l,) for l in L]]], n, f"決める {kind} 単品")
        A = lambda h: agg([R[jid(J(kind, y, h))] for y in Y])      # noqa: E731, B023
        u = A(())
        d1 = {l: {c: A((l,))[c] - u[c] for c in ("time", "paid", "food", "elec", "loss_g", "broken")} for l in L}
        res = {"今までどおり": {c: round(u[c], 2) for c in ("time", "paid", "food", "elec", "loss_g", "broken")},
               "単品": [{"習慣": k, "値": v, **{c: round(x, 2) for c, x in d1[k, v].items()}} for k, v in L], "決めた": {}}
        if kind == "family":                               # B: 分野ごとに、自分の物差しだけで
            b = []
            for dom, (keys, m) in DOMAIN.items():
                for k in keys:
                    opts = [l for l in L if l[0] == k]
                    best = min(opts, key=lambda l: (round(d1[l][m], 6), str(l[1])))
                    if d1[best][m] < -1e-9:
                        b.append(best)
            res["決めた"]["B"] = {"habit": [list(x) for x in b], "how": "分野ごとに、その分野の物差し（買い物と料理は食費、洗濯と蓄電池は電気代）がいちばん小さい値"}
        kinds = list(dict.fromkeys(k for k, _ in L))
        C = []
        for vs in itertools.product(*[[None] + [v for k2, v in L if k2 == k] for k in kinds]):
            c = tuple((k, v) for k, v in zip(kinds, vs) if v is not None)
            C.append((c, {m: u[m] + sum(d1[l][m] for l in c) for m in ("time", "paid", "broken")}))
        short = {}
        for g, (goal, keep) in GOALS.items():
            ok = [x for x in C if not keep or x[1]["broken"] <= u["broken"] + WID["broken"] + 1e-9]
            ok.sort(key=lambda x: (*goal_key(goal, x[1]), len(x[0]), name(x[0])))      # noqa: B023
            short[g] = ok[:TOP]
        R.update(pool([J(kind, y, c) for S in short.values() for c, _ in S for y in Y], n, f"決める {kind} 上位"))
        for g, (goal, keep) in GOALS.items():
            act = [(c, A(c), p) for c, p in short[g]]
            ok = [x for x in act if not keep or x[1]["broken"] <= u["broken"] + WID["broken"] + 1e-9] or [((), u, u)]
            c, x, p = min(ok, key=lambda x: (*goal_key(goal, x[1]), len(x[0]), name(x[0])))      # noqa: B023
            res["決めた"][g] = {"habit": [list(q) for q in c], "決める年の見込み（足し算）": {m: round(p[m] - u[m], 2) for m in ("time", "paid", "broken")},
                             "決める年の実際": {m: round(x[m] - u[m], 2) for m in ("time", "paid", "food", "elec", "loss_g", "broken")}, "条件に合った上位の数": len(ok), "全部の組の数": len(C)}
        out["homes"][kind] = res
    out["sec"] = round(time.time() - t0)
    out["commit"] = git("rev-parse", "--short", "HEAD")
    (DIR / "決めた習慣.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    md = ["# 6つの家: 決めた習慣（本番を回す前に保存）", "", f"決めるのに使ったのは、種11〜15 × 暦2つ（のべ10年、1年49週）だけ。本番（種21〜25）は見ていない。数字は「今までどおり」との差（1週間あたり）。時間＝家事＋買い物（分）、お金＝食費＋電気代（円）。", ""]
    for kind in KINDS:
        res = out["homes"][kind]
        md += [f"## {KJ[kind]}", "", "今までどおり: " + "、".join(f"{c} {v:,}" for c, v in res["今までどおり"].items()), "", "| 家 | 決めた習慣 | 決める年の時間（分/週） | 決める年のお金（円/週） | 守る条件を破った数（回/週） |", "|---|---|--:|--:|--:|"]
        for g, x in res["決めた"].items():
            a = x.get("決める年の実際")
            md.append(f"| {g} | {name([tuple(q) for q in x['habit']])} | {a['time']:+.1f} | {a['paid']:+,.0f} | {a['broken']:+.2f} |" if a else f"| {g} | {name([tuple(q) for q in x['habit']])} | — | — | — |")
        md += ["", "習慣を1つだけ変えたときの差（決める年）:", "", "| 習慣 | 値 | 時間 | お金 | 食費 | 電気代 | 捨てた食材(g) | 守る条件 |", "|---|---|--:|--:|--:|--:|--:|--:|"]
        md += [f"| {HJ[r['習慣']]} | {val(r['習慣'], r['値'])} | {r['time']:+.1f} | {r['paid']:+,.0f} | {r['food']:+,.0f} | {r['elec']:+,.0f} | {r['loss_g']:+,.0f} | {r['broken']:+.2f} |" for r in res["単品"]]
        md.append("")
    (DIR / "決めた習慣.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))


def git(*a):
    return subprocess.run(["git", *a], capture_output=True, text=True, encoding="utf-8", cwd=ROOT).stdout.strip()


# ---------------------------------------------------------------- 6つの家を回す
def homes(kind):
    """名前 → (習慣, その場の選び方)。決めた習慣.json から。"""
    P = json.loads((DIR / "決めた習慣.json").read_text(encoding="utf-8"))["homes"][kind]["決めた"]
    hb = lambda g: tuple(tuple(q) for q in P[g]["habit"])      # noqa: E731
    H = {"A 今までどおり": ((), None)}
    if kind == "family":
        H["B 別々に良くする"] = (hb("B"), None)
    for p in PRICES:
        H[f"C 家全体（1時間{p:,}円）"] = (hb(f"C{p}"), None)
    if kind == "family":
        for p in PRICES:
            H[f"D 家全体＋選び直す（1時間{p:,}円）"] = (hb(f"C{p}"), ("price", p))
    H["E 時間だけ（選び直す）"] = (hb("E"), ("time",))
    H["E 時間だけ（習慣だけ）"] = (hb("E"), None)
    H["F お金だけ（選び直す）"] = (hb("F"), ("money",))
    H["F お金だけ（習慣だけ）"] = (hb("F"), None)
    H["参考: E 守る条件なし（習慣だけ）"] = (hb("E条件なし"), None)
    H["参考: F 守る条件なし（習慣だけ）"] = (hb("F条件なし"), None)
    return H


def write(path, rows):
    cols = list(dict.fromkeys(k for r in rows for k in r))
    with (gzip.open(path, "wt", encoding="utf-8-sig", newline="") if path.suffix == ".gz" else open(path, "w", encoding="utf-8-sig", newline="")) as f:
        w = csv.DictWriter(f, cols, restval="")
        w.writeheader()
        w.writerows({k: (round(v, 3) if isinstance(v, float) else v) for k, v in r.items()} for r in rows)


def run(seeds, days, out, n=12, tag="本番"):
    out.mkdir(parents=True, exist_ok=True)
    Y, t0 = [(c, s) for c in CALS for s in seeds], time.time()
    jobs = [J(kind, y, hb, rule, days, True) for kind in KINDS for hb, rule in homes(kind).values() for y in Y]
    R = pool(jobs, n, tag)
    wall = round(time.time() - t0)
    rows, checks = [], Counter()
    for kind in KINDS:
        D, L = [], []
        for nm, (hb, rule) in homes(kind).items():
            for y in Y:
                r = R[jid(J(kind, y, hb, rule, days, True))]
                x = agg([r])
                rows.append({"household": kind, "home": nm, "calendar": y[0], "seed": y[1], "weeks": x["weeks"], **{k: v for k, v in x.items() if k != "weeks"}, "compute_s": r.get("sec", "")})
                D += [{"household": kind, "home": nm, "calendar": y[0], "seed": y[1], **d} for d in r["days"]]
                L += [{"household": kind, "home": nm, "calendar": y[0], "seed": y[1], **d} for d in r["log"]]
                for d in r["days"]:                       # 記録の足し算が合うか
                    checks["日"] += 1
                    checks["家事の内訳の和が合わない"] += abs(sum(d[k] for k in ("min_cook", "min_cleanup", "min_laundry", "min_tidy", "min_other")) - d["chore_min"]) > 1e-6
                    checks["食費の内訳の和が合わない"] += abs(d["grocery_yen"] + d["quick_yen"] + d["out_yen"] + d["extra_yen"] - d["food_yen"]) > 1e-6
                    checks["電気代の内訳の和が合わない"] += abs(d["elec_buy_yen"] - d["elec_sell_yen"] + d["elec_basic_yen"] - d["elec_yen"]) > 1e-6
        write(out / f"1日ごとの記録_{kind}.csv.gz", D)
        write(out / f"出来事と勧め_{kind}.csv.gz", L)
    write(out / "年ごと.csv", rows)
    info = {"seeds": list(seeds), "calendars": list(CALS), "days": days, "wall_s": wall, "cpu_s": round(sum(r.get("sec", 0) for r in R.values())), "jobs": len(R), "workers": n, "commit": git("rev-parse", "--short", "HEAD"),
            "changed_files": git("status", "--porcelain", "-uno", "--", ".").splitlines(), "finished": time.strftime("%Y-%m-%d %H:%M"), "checks": dict(checks), "ver": VER}
    (out / "info.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(info, ensure_ascii=False))
    from .six_homes_tables import tables
    tables(out, tag)


def check():
    """今までどおりの家が、前からある道具と同じか（4人家族は outcomes_year.family、独身・老夫婦は other）。"""
    from homeos.outcomes_year import family, other
    CACHE.mkdir(parents=True, exist_ok=True)
    bad = 0
    for kind in KINDS:
        y = ("2025", 11)
        a = life(J(kind, y))
        b = family({"cal": y[0], "seed": y[1]}) if kind == "family" else other({"kind": kind, "cal": y[0], "seed": y[1]})
        for ka, kb in (("time", "time"), ("food", "food"), ("elec", "elec"), ("loss_g", "loss_g"), ("broken", "broken")):
            x, z = sum(w[ka] for w in a["weeks"]), sum(w[kb] for w in b["weeks"])
            same = abs(x - z) < 1e-6
            bad += not same
            print(kind, ka, "同じ" if same else "違う", round(x, 3), round(z, 3), "週", len(a["weeks"]), len(b["weeks"]))
        print(kind, "在庫の差", round(a["stock"], 3), round(b["stock"], 3))
    return bad


def main():
    what = sys.argv[1] if len(sys.argv) > 1 else "check"
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 12
    if what == "check":
        sys.exit(1 if check() else 0)
    if what == "decide":
        decide(n)
    if what == "trial":
        run(TRIAL, WARM + 7 + 70, DIR / "試し", n, "試し")
    if what == "run":
        run(FINAL, 365, DIR, n, "本番")
    if what == "tables":
        from .six_homes_tables import tables
        tables(DIR, "本番")
    if what == "tables_trial":
        from .six_homes_tables import tables
        tables(DIR / "試し", "試し")


if __name__ == "__main__":
    main()

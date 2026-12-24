"""次の測定: 会議＋約束 と 変化のたび の差（条件は week_trial_plan2.md）。

  python -m homeos.week_trial2 --late-days N           → out/week_trial2.md・.csv（暦201〜203、48週）
  python -m homeos.week_trial2 --late-days N --shift   → out/week_trial2_shift.md・.csv（ずらした家、12週）
  python -m homeos.week_trial2 --late-days N --final   → 暦901〜905。最後に1回だけ

N（22時を過ぎてよい日数）は本人が決める。渡さなければ動かない。
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path

from .policy import Policy
from .promise import KINDS, meeting, rain_news, redecide
from .shift import SHIFTS, make_house
from .week_trial import EVENTS, first_monday
from .world import hm
from .year import write_csv

ARMS = [("usual", "今までどおり"), ("meeting", "会議だけ"), ("promise", "会議＋約束"), ("event", "変化のたび"), ("god", "神さま")]
SEEDS, FINAL = (201, 202, 203), (901, 902, 903, 904, 905)
SHIFT_MONTH = {201: 2, 202: 6, 203: 10}
TARGET = 120


def day_events(wd):
    """その平日に起きた出来事。本当の予定と予報だけで決まるので、どの暮らし方でも同じ日になる（特売と傷みかけは暮らし方で変わるので入れない）。"""
    return tuple(k for k, x in (("papa", wd.late_notice is not None), ("mama", wd.wife_late_notice is not None),
                                ("fever", wd.fever), ("rain", rain_news(wd) is not None)) if x)


def run_arm(job):
    """(暮らし方, 種, 始める月, 週, 22時の上限, ずらし方) → 日ごとの行"""
    arm, seed, month, weeks, late_days, shift = job
    h = make_house(seed, shift)
    h.policy = replace(Policy(), sunday=False, late_days=late_days)
    h.obey = arm == "promise"
    start = first_monday(h.world, month)
    end = min(start + 7 * weeks, 364)
    while h.d < end:
        h.step()
        obs, h.obs = h.obs, []
        if arm == "usual" or h.d < start - 1:
            continue
        if h.wd.weekday == 6 and h.m == 1200 and h.d + 7 <= end:
            mt = meeting(h.view())
            h.week.update(mt["plan"] if arm == "meeting" else mt["week"])
            if arm != "meeting":
                h.promises, h.spent = mt["promises"], mt["spent"]
        elif arm in ("event", "god") and h.started and h.wd.workday and h.d >= start and "dinner" not in h.done \
                and (h.m == 305 or (h.m > 305 and any(o["type"] in EVENTS for o in obs))):
            key, extra = redecide(h if arm == "god" else h.view(), truth=arm == "god")
            h.spent += extra
            h.week[h.d] = key
            h.set_key(key)
            h._presence()
    rows = []
    for r in h.day_rows:
        if r["day"] < start:
            continue
        e, wd = r["eve"], h.world.day(r["day"])
        rows.append({"arm": arm, "seed": seed, "shift": shift, "week": (r["day"] - start) // 7 + 1, "day": r["day"], "date": r["date"],
                     "weekday": r["weekday"], "events": " ".join(day_events(wd)) if wd.workday else "", "key": r["key"], "kid_min": e["kid_min"],
                     "end": round(e["end"]), "over22": int(r["over22"]), "forced": int(r["forced"]), "broken": int(r["broken"]),
                     "late_dinner": int((e["dinner_at"] or 0) > h.policy.dinner_by),
                     "carry_out": round(r["carry_out"], 1), "weekend_extra": round(r["weekend_extra"], 1), "dinner": e["dinner"],
                     "yen": round(r["elec_yen"] + r["food_yen"], 1), "time_min": round(r["chore_min"] + r["shopping_min"], 1),
                     "ledger": round(r["ledger"]), "promise": " ".join(f"{k}={v}" for k, v in r["kept"])})
    return rows


def measure(rows):
    wk = [r for r in rows if r["weekday"] < 5]
    ev, n = [r for r in wk if r["events"]], len(rows) / 7
    m = lambda f, rs: sum(f(r) for r in rs) / len(rs) if rs else 0.0
    short = lambda r: max(0, TARGET - r["kid_min"])
    return {"ev_short": m(short, ev), "end": m(lambda r: r["end"], wk), "ev_end": m(lambda r: r["end"], ev), "short": m(short, wk),
            "hit": m(lambda r: r["kid_min"] >= TARGET, wk), "ev_hit": m(lambda r: r["kid_min"] >= TARGET, ev), "ev_days": len(ev),
            "over22": sum(r["over22"] for r in wk) / n, "forced": sum(r["forced"] for r in wk) / n, "broken": sum(r["broken"] for r in wk) / n,
            "late_dinner": m(lambda r: r["late_dinner"], wk), "weekend": sum(r["weekend_extra"] for r in rows) / n,
            "yen": sum(r["yen"] for r in rows) / n, "time": sum(r["time_min"] for r in rows) / n}


def verdict(promise, event):
    """先に決めた線。暦ごとの measure を同じ順に並べて渡す。→ "a" / "b" / ""（差がない）"""
    ds = [e["ev_short"] - p["ev_short"] for p, e in zip(promise, event)]
    de = [e["end"] - p["end"] for p, e in zip(promise, event)]
    mean = lambda v: sum(v) / len(v)
    if all(x < 0 for x in ds) and mean(ds) <= -10:
        return "a"
    # (b) の歯止め: 家事を週末へ回したり、22時の上限を破ったりして早く終わった分は、差と数えない
    more = lambda k: mean([e[k] - p[k] for p, e in zip(promise, event)])
    guard = more("weekend") <= 10 and more("broken") <= 1e-9
    return "b" if all(x < 0 for x in de) and mean(de) <= -15 and abs(mean(ds)) <= 5 and guard else ""


COLS = [("出来事の日に足りなかった分", "ev_short", "{:.1f}分"), ("平日の家事が終わる時刻", "end", "t"), ("出来事の日の終わる時刻", "ev_end", "t"),
        ("足りない分（平日全部）", "short", "{:.1f}分"), ("120分に届いた平日", "hit", "{:.0%}"), ("同（出来事の日）", "ev_hit", "{:.0%}"),
        ("22時を過ぎた日（週）", "over22", "{:.1f}日"), ("うち避けられない日", "forced", "{:.1f}日"), ("上限を破った日（週）", "broken", "{:.2f}日"),
        ("夕食が20:30より後", "late_dinner", "{:.0%}"), ("週末に回った家事（週）", "weekend", "{:.0f}分"),
        ("電気代＋食費（週）", "yen", "{:,.0f}円"), ("家事＋買い物（週）", "time", "{:,.0f}分")]


def table(M):
    """{名前: [暦ごとの measure]} → 表。"""
    md = ["| | " + " | ".join(c for c, *_ in COLS) + " |", "|---|" + "--:|" * len(COLS)]
    for name, ms in M.items():
        cells = []
        for _, k, f in COLS:
            v, g = [m[k] for m in ms], (lambda x: hm(round(x))) if f == "t" else f.format
            cells.append(f"**{g(sum(v) / len(v))}**（{g(min(v))}〜{g(max(v))}）")
        md.append(f"| {name} | " + " | ".join(cells) + " |")
    return md


JUDGE = {"a": "差がある（a: 出来事の日に足りない分が10分以上減った）", "b": "差がある（b: 足りない分は同じくらいで、家事が15分以上早く終わった。週末へ回した分と上限を破った日は増えていない）", "": "差がない"}


def promise_counts(rows):
    """約束が起きた回数を、種類ごとに どうしたか で数える。→ {種類: {used, money, keep, late}}"""
    out = {}
    for r in rows:
        for x in r["promise"].split():
            k, v = x.split("=")
            out.setdefault(k, {"used": 0, "money": 0, "keep": 0, "late": 0})[v] += 1
    return out


def report(O, seeds, shifts, late_days):
    """O: {(暮らし方, 種, ずらし方): 行}"""
    md = ["# 会議＋約束 と、変化のたび", "", f"22時を過ぎてよいのは週{late_days}日まで。暦 {seeds[0]}〜{seeds[-1]}。条件は homeos/week_trial_plan2.md に先に書いた。"]
    for sh in shifts:
        M = {name: [measure(O[a, s, sh]) for s in seeds] for a, name in ARMS if (a, seeds[0], sh) in O}
        md += ["", f"## {SHIFTS[sh][0]}", "", f"**判定: {JUDGE[verdict(M['会議＋約束'], M['変化のたび'])]}**", ""] + table(M)
        C = promise_counts([r for s in seeds for r in O["promise", s, sh]])
        md += ["", "約束が起きたとき（会議＋約束の家。全部の暦の合計）", "", "| | 使った | お金で止まった | 計画のまま | 夕食のあと |", "|---|--:|--:|--:|--:|"]
        md += [f"| {KINDS[k]} | {C[k]['used']} | {C[k]['money']} | {C[k]['keep']} | {C[k]['late']} |" for k in KINDS if k in C]
    return md


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--late-days", type=int)
    ap.add_argument("--shift", action="store_true")
    ap.add_argument("--final", action="store_true")
    a = ap.parse_args(argv)
    if a.late_days is None:
        ap.error("22時を過ぎてよい日数（--late-days）が決まっていません。本人の返事を待ってください")
    if a.shift and a.final:
        ap.error("--shift と --final は別々に走らせてください")
    seeds = FINAL if a.final else SEEDS
    if a.shift:
        shifts, jobs = list(SHIFTS), [(x, s, SHIFT_MONTH[s], 12, a.late_days, sh) for sh in SHIFTS for s in seeds for x in ("usual", "promise", "event")]
    else:
        shifts, jobs = ["none"], [(x, s, 1, 48, a.late_days, "none") for s in seeds for x, _ in ARMS]
    with ProcessPoolExecutor(max_workers=12) as ex:
        O = {(j[0], j[1], j[5]): rows for j, rows in zip(jobs, ex.map(run_arm, jobs))}
    out = Path(__file__).resolve().parents[1] / "out"
    name = "week_trial2" + ("_final" if a.final else "_shift" if a.shift else "")
    (out / f"{name}.md").write_text("\n".join(report(O, seeds, shifts, a.late_days)) + "\n", encoding="utf-8")
    write_csv(out / f"{name}.csv", [r for rows in O.values() for r in rows])


if __name__ == "__main__":
    main()

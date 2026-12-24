"""問い1の小さな試し: 会議だけ／朝1回／変化のたび で、家族が決めたことをどれだけ守れるか（条件は week_trial_plan.md）。

  python -m homeos.week_trial            → out/week_trial.md・out/week_trial.csv（4週間 × 暦3つと、補足の48週。長いので裏で）
  python -m homeos.week_trial --short    → 4週間だけ（約3分）
"""
from __future__ import annotations

import argparse
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path

from .config import load
from .policy import DEFAULT, Policy, WeekHouse, meeting, redecide
from .world import World, hm
from .year import write_csv

ARMS = [("usual", "今までどおり"), ("meeting", "会議だけ"), ("morning", "朝1回"), ("event", "変化のたび"), ("god", "神さま")]
MONTH = {1: 2, 2: 6, 3: 10}                       # 種 → 始める月（その月の最初の月曜から）
EVENTS = {"forecast", "late_notice", "late_notice_mama", "school_call", "fever_continues", "sale_bought", "food_spoiling"}


def first_monday(world, month):
    return next(d for d in range(len(world)) if world.day(d).month == month and world.day(d).weekday == 0)


def run_arm(job):
    """1つの暮らし方を weeks 週。→ 日ごとの行"""
    arm, seed, month, weeks, opt = job
    cfg = load()
    world = World.generate(cfg, seed=seed)
    h = WeekHouse(cfg, world)
    h.policy = replace(Policy(), **opt.get("policy", {}))
    start = first_monday(world, month)
    end = min(start + 7 * weeks, 364)
    used, decisions, secs = 0.0, 0, []
    today_extra = 0.0
    truth = arm == "god"
    while h.d < end:
        h.step()
        obs, h.obs = h.obs, []
        if arm == "usual" or h.d < start - 1:
            continue
        t0 = time.perf_counter()
        if arm.startswith("rule:"):                   # 参考: 計算せず、毎日同じ段取り（例 rule:simple+night）
            if h.d + 1 < end:
                h.week[h.d + 1] = arm[5:]
            continue
        if h.wd.weekday == 6 and h.m == 1200 and h.d + 7 <= end:             # 日曜20時の会議
            h.week.update(meeting(h, seed=opt.get("seed", 0), truth=truth))
            used = today_extra = 0.0
        elif arm != "meeting" and h.started and h.wd.workday and h.d >= start and "dinner" not in h.done:
            morning = h.m == 305
            event = arm in ("event", "god") and h.m > 305 and any(o["type"] in EVENTS for o in obs)
            if not (morning or event):
                continue
            if morning:
                used, today_extra = used + today_extra, 0.0
            key, today_extra = redecide(h, used, seed=opt.get("seed", 0), truth=truth)
            h.week[h.d] = key
            h.set_key(key)
            h._presence()
        else:
            continue
        decisions += 1
        secs.append(time.perf_counter() - t0)
    rows = []
    for r in h.day_rows:
        if r["day"] < start:
            continue
        e = r["eve"]
        rows.append({"arm": arm, "seed": seed, "week": (r["day"] - start) // 7 + 1, "day": r["day"], "date": r["date"], "weekday": r["weekday"],
                     "key": r["key"], "kid_min": e["kid_min"], "end": e["end"], "over": round(e["over"], 1), "dinner": e["dinner"], "dinner_at": e["dinner_at"],
                     "yen": round(r["elec_yen"] + r["food_yen"], 1), "food_yen": round(r["food_yen"], 1), "time_min": round(r["chore_min"] + r["shopping_min"], 1),
                     "loss_g": round(r["loss_direct_g"] + r["loss_leftover_g"], 1), "weekend_extra": round(r["weekend_extra"], 1),
                     "sunday_left": round(r["sunday_left"], 1), "sunday_8": round(r["sunday_8"], 1), "laundry_late": r["laundry_late"]})
    return {"arm": arm, "seed": seed, "rows": rows, "decisions": decisions, "max_s": max(secs, default=0), "opt": opt}


def measure(rows, base, target=120):
    """1つの暮らし方の数字。base: 同じ日の「今までどおり」の行。"""
    wk, b = [r for r in rows if r["weekday"] < 5], {r["day"]: r for r in base}
    sun = [r for r in rows if r["weekday"] == 6]
    n = len(rows) / 7
    m = lambda f, rs: sum(f(r) for r in rs) / len(rs)
    return {"hit": m(lambda r: r["kid_min"] >= target, wk), "kid": m(lambda r: r["kid_min"], wk),
            "sunday": m(lambda r: r["sunday_left"] <= 0 and not r["laundry_late"], sun), "strict": m(lambda r: r["sunday_8"] <= 0 and not r["laundry_late"], sun),
            "yen": sum(r["yen"] for r in rows) / n, "time": sum(r["time_min"] for r in rows) / n, "end": m(lambda r: r["end"], wk),
            "weekend": sum(r["weekend_extra"] for r in rows) / n, "loss": sum(r["loss_g"] for r in rows) / n,
            "short": m(lambda r: max(0, target - r["kid_min"]), wk), "worse": m(lambda r: r["kid_min"] <= b[r["day"]]["kid_min"] - 5, wk), "better": m(lambda r: r["kid_min"] >= b[r["day"]]["kid_min"] + 5, wk)}


def run_all(seeds, weeks, opt=None, arms=None, months=None):
    jobs = [(a, s, (months or MONTH)[s], weeks, opt or {}) for s in seeds for a, _ in ARMS if not arms or a in arms]
    with ProcessPoolExecutor() as ex:
        return list(ex.map(run_arm, jobs))


RULES = [("rule:simple+usual", "参考: 毎日、簡単な料理"), ("rule:plan+night", "参考: 毎日、家事は21時より後"),
         ("rule:simple+night", "参考: 毎日、簡単な料理＋家事は21時より後")]
COLS = [("120分に届いた平日", "hit", "{:.0%}"), ("子どもとの時間（平日の平均）", "kid", "{:.0f}分"), ("足りない分（平日1日あたり）", "short", "{:.1f}分"),
        ("日曜を守れた週", "sunday", "{:.0%}"), ("同（きびしい数え方）", "strict", "{:.0%}"), ("電気代＋食費（週）", "yen", "{:,.0f}円"),
        ("家事＋買い物（週）", "time", "{:,.0f}分"), ("平日の家事が終わる時刻", "end", "t"), ("悪くなった平日", "worse", "{:.0%}")]


def jobs(long=True):
    """(何の表か, 暮らし方, 種) → run_arm の引数。補足は、条件を先に書いた48週・目標90/150分と、乱数だけ変えたもの。"""
    J = {}
    arms, rules = [a for a, _ in ARMS], [a for a, _ in RULES]
    for s in (1, 2, 3):
        for a in arms + rules:
            J[("main", a, s)] = (a, s, MONTH[s], 4, {})
            if long:
                J[("long", a, s)] = (a, s, 1, 48, {})
        if long:
            for t in (90, 150):
                for a in arms:
                    J[(f"t{t}", a, s)] = (a, s, MONTH[s], 4, {"policy": {"kid_target": t}})
            for sd in (1, 2):
                for a in ("meeting", "morning", "event"):
                    J[(f"seed{sd}", a, s)] = (a, s, MONTH[s], 4, {"seed": sd})
    return J


def table(O, part, target=120, arms=ARMS):
    """表の行と、暮らし方 → 暦ごとの数字。"""
    usual = part if (part, "usual", 1) in O else "main"
    M = {a: [measure(O[part, a, s]["rows"], O[usual, "usual", s]["rows"], target) for s in (1, 2, 3)] for a, _ in arms if (part, a, 1) in O}
    md = ["| | " + " | ".join(c for c, *_ in COLS) + " |", "|---|" + "--:|" * len(COLS)]
    for a, name in arms:
        if a not in M:
            continue
        cells = []
        for _, k, f in COLS:
            v = [m[k] for m in M[a]]
            g = (lambda x: hm(round(x))) if f == "t" else f.format
            cells.append(f"**{g(sum(v) / 3)}**（{g(min(v))}〜{g(max(v))}）" if max(v) > min(v) else f"**{g(v[0])}**")
        md.append(f"| {name} | " + " | ".join(cells) + " |")
    return md, M


def blocks(O):
    """48週を4週間ずつに分け、会議だけと変化のたびの差（届いた平日の割合、足りない分）を出す。"""
    out = []
    for s in (1, 2, 3):
        a, b = ([r for r in O["long", x, s]["rows"] if r["weekday"] < 5] for x in ("meeting", "event"))
        for i in range(0, len(a), 20):
            x, y = a[i:i + 20], b[i:i + 20]
            hit = lambda rs: sum(r["kid_min"] >= 120 for r in rs) / len(rs)
            sh = lambda rs: sum(max(0, 120 - r["kid_min"]) for r in rs) / len(rs)
            out.append((s, i // 20 + 1, hit(y) - hit(x), sh(y) - sh(x)))
    return out


def write(O, out: Path):
    long = ("long", "usual", 1) in O
    world = {s: World.generate(load(), seed=s) for s in (1, 2, 3)}
    t, M = table(O, "main")
    starts = "、".join(f"種{s} {O['main', 'usual', s]['rows'][0]['date']}〜" for s in (1, 2, 3))
    md = ["# 問い1の小さな試し: 会議だけと、変化のたび", "",
          "家族会議で決めたこと（最優先＝日曜は家族で出かける、続ける目標＝平日の子どもとの時間120分）を、どれだけ守れたか。"
          "同じ家・同じ天気・同じ出来事で、仮想の家の計算。条件と数え方は、結果を見る前に書いた（付録）。", "",
          f"4週間 × 暦3つ（{starts}）。平日60日・日曜12回。太字が3つの暦の平均、かっこの中が暦ごとの幅。", "", "## 1. 結果", ""] + t
    notes = Path(__file__).with_name("week_trial_notes.md")
    if notes.exists():
        md += ["", notes.read_text(encoding="utf-8").rstrip()]
    md += ["", "## 3. 会議の計画と、変化のたびの違い", "", "平日60日に選ばれた段取り（多い順）:", "", "| | 選ばれた段取り |", "|---|---|"]
    from collections import Counter
    for a, name in ARMS[1:]:
        c = Counter(r["key"] for s in (1, 2, 3) for r in O["main", a, s]["rows"] if r["weekday"] < 5)
        md.append(f"| {name} | " + "、".join(f"{key_ja(k)} {n}日" for k, n in c.most_common(5)) + " |")
    md += ["", "帰りが遅い連絡か、子の発熱があった平日（全部）:", "", "| 暦 | 日 | 起きたこと | 本当の帰り（ママ／パパ） | 今までどおり | 会議だけ | 変化のたび |", "|--:|---|---|---|--:|--:|--:|"]
    for s in (1, 2, 3):
        rs = {a: {r["day"]: r for r in O["main", a, s]["rows"]} for a in ("usual", "meeting", "event")}
        for d, r in rs["usual"].items():
            w = world[s].day(d)
            ev = [n for n, x in (("パパが遅い", w.late_notice), ("ママが遅い", w.wife_late_notice), ("子の発熱", w.fever)) if x]
            if r["weekday"] < 5 and ev:
                cell = lambda a: f"{rs[a][d]['kid_min']}分" + ("" if a == "usual" else f"（{key_ja(rs[a][d]['key'])}）")
                md.append(f"| {s} | {r['date']} | {'・'.join(ev)} | {hm(w.wife_return)}／{hm(w.husband_return)} | " + " | ".join(cell(a) for a in rs) + " |")
    if long:
        t, _ = table(O, "long", arms=ARMS + RULES)
        b = blocks(O)
        hs = sorted(x[2] for x in b)
        md += ["", "## 4. 補足", "", "### 48週で見る（同じ3つの暦、年の最初の月曜から）", ""] + t
        md += ["", f"4週間ごとに区切った{len(b)}区間で、「変化のたび」から「会議だけ」を引いた差（120分に届いた平日の割合）: "
               f"まん中 {hs[len(hs) // 2] * 100:+.0f}ポイント、いちばん悪い区間 {hs[0] * 100:+.0f}、いちばん良い区間 {hs[-1] * 100:+.0f}。"
               f"変化のたびが上 {sum(x > 0 for x in hs)}、同じ {sum(x == 0 for x in hs)}、下 {sum(x < 0 for x in hs)}。", "",
               "### 4週間で、計算せずに毎日同じ段取りにした家", ""] + table(O, "main", arms=RULES)[0]
        for tg in (90, 150):
            md += ["", f"### 子どもとの時間の目標を{tg}分にしたとき（4週間。会議もその目標で計画する）", ""] + [
                x.replace("120分に届いた", f"{tg}分に届いた") for x in table(O, f"t{tg}", tg)[0]]
        md += ["", "### 未来を引く乱数だけを変えたとき（4週間、120分に届いた平日）", "", "| | もとの乱数 | 別の乱数1 | 別の乱数2 |", "|---|--:|--:|--:|"]
        for a, name in ARMS[1:4]:
            md.append(f"| {name} | " + " | ".join(f"{sum(m['hit'] for m in table(O, p)[1][a]) / 3:.0%}" for p in ("main", "seed1", "seed2")) + " |")
    md += ["", "---", "", "# 付録: 測り方と条件", ""] + Path(__file__).with_name("week_trial_plan.md").read_text(encoding="utf-8").split("\n")[1:]
    (out / "week_trial.md").write_text("\n".join(md).rstrip() + "\n", encoding="utf-8")
    write_csv(out / "week_trial.csv", [{"part": k[0], **r} for k, v in O.items() if k[0] in ("main", "long") for r in v["rows"]])
    return md


KJ = {"plan": "夕食はいつもどおり", "full": "手作り", "full3": "手作り3人分", "simple": "簡単な料理", "simple3": "簡単な料理3人分", "quick": "惣菜", "bento": "パパの分は弁当に",
      "usual": "", "night": "家事は21時より後", "tomorrow": "家事は明日", "net": "ネットスーパー"}


def key_ja(k):
    return "いつもどおり" if k == DEFAULT else "＋".join(x for x in (KJ[p] for p in k.split("+")) if x)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--short", action="store_true", help="4週間だけ（補足を回さない。約3分）")
    a = ap.parse_args(argv)
    J = jobs(not a.short)
    order = sorted(J, key=lambda k: -J[k][3])
    with ProcessPoolExecutor() as ex:
        O = dict(zip(order, ex.map(run_arm, [J[k] for k in order])))
    write(O, Path(__file__).resolve().parents[1] / "out")


if __name__ == "__main__":
    main()

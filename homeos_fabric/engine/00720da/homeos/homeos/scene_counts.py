"""観測の回数と、場面になった回数を並べる（開発用の種だけ。計画の8章「2回目」）。ほかに止まっている場面がないかを見る。

  python -m homeos.scene_counts            → out/scene_counts.md
"""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ProcessPoolExecutor

from .compare_easy import CALS, DAYS, OUT, SEEDS, WARM
from .house import House
from .knowledge_runs import pick_habit, read, style_for
from .lifestyles import USUAL, apply_style
from .propose import KINDS, NAME, PLAN, action_of, recommend_by_policy
from .real_weather import load_real, real_world
from .scenes import Watcher

CALL = {"school_call": ("fever", "発熱の呼び出し"), "fever_continues": ("fever", "発熱の2日目の朝"), "late_notice": ("late", "パパの「遅くなる」"), "late_notice_mama": ("late_mama", "ママの「遅くなる」")}
OTHER = {"food_spoiling": "食材が傷みかけ", "sale_bought": "特売で買った"}


def classify(h, o, kinds, before) -> list:
    """この観測が、どの行の、どの列に入るか。kinds: 今の見張り役が出した場面。before: 前の見張り役が出した場面。"""
    t, L = o["type"], []
    if t in CALL:
        k, ja = CALL[t]
        L.append((ja, "場面になった" if k in kinds else "選べるものがない", "" if k in before else "前の決まりでは出ない"))
    if o.get("changed"):
        L.append(("予報が変わった（" + ("前日17時" if t == "forecast_tomorrow" else "当日5時") + "）", "場面になった" if "forecast_change" in kinds else "選べるものがない", ""))
    if t == "forecast" and any(x >= 0.5 for x in o["rain_p"][h.m // 60:17]):        # 雨の場面の条件は変えない。出ない理由だけ数える
        out = h.ls == "out" or (h.ls in ("none", "wash") and h.plan.method == "outdoor")
        why = "場面になった" if "rain" in kinds else "外に干していない" if not out else "同じ日にもう出した" if h.d in h.rain_seen else "打つ手がない（家にだれもいない）"
        L.append(("17時までに雨の予報・降り出し", why, ""))
        if "rain" in kinds:
            h.rain_seen.add(h.d)
    if t in OTHER:
        L.append((OTHER[t], "方針で選ぶ家では扱わない", ""))
    if t == "forecast_tomorrow" and "battery" in kinds:
        L.append(("蓄電池が足りなくなりそう", "方針で選ぶ家では扱わない", ""))
    return L


def one(job) -> Counter:
    home, style, cal, seed = job
    cfg = load_real("family")
    apply_style(cfg, style)
    h = House(cfg, real_world(cfg, cal, seed))
    h.track, w, old, C = True, Watcher(cfg, daily=False, changed=True), Watcher(cfg, daily=False), Counter()
    h.rain_seen = set()
    while h.d < DAYS:
        h.step()
        obs, h.obs = h.obs, []
        for o in obs:
            S = w.detect(h, [o])
            was = {s.kind for s in old.detect(h, [o])}
            if h.d < WARM:
                continue
            C.update((home, *x) for x in classify(h, o, {s.kind for s in S}, was))
            for sc in S:
                if home != "usual" and sc.kind in KINDS:
                    r = recommend_by_policy(h, sc, {"priority": home, "extra_yen": PLAN["extra_week_yen"], "keep": {}}, others=False)
                    action_of(r["chosen"], yen=r["d_yen"]).apply(h)
    return C


def md(C) -> str:
    homes = {"usual": "今までどおりの家", **{p: f"Home OS「{ja}」" for p, ja in NAME.items()}}
    L = ["# 観測の回数と、場面になった回数", "", f"開発用の種{SEEDS[0]}〜{SEEDS[-1]} × 2つの暦の{len(SEEDS) * len(CALS)}年（最初の{WARM}日を除く）。本番の種は使っていない。",
         "「前の決まりでは出ない」は、今は場面になったもののうち、直す前の見張り役なら出さなかった数。", ""]
    for hm_, ja in homes.items():
        L += [f"## {ja}", "", "| 観測 | 回数 | 場面になった | うち、前の決まりでは出ない | 場面にならなかった理由 |", "|---|--:|--:|--:|---|"]
        for ev in [x[1] for x in CALL.values()] + ["予報が変わった（前日17時）", "予報が変わった（当日5時）", "17時までに雨の予報・降り出し", *OTHER.values(), "蓄電池が足りなくなりそう"]:
            X = Counter()
            for (a, e, res, was), n in C.items():
                if (a, e) == (hm_, ev):
                    X[res] += n
                    X["new"] += n * (res == "場面になった" and bool(was))
            new, yes = X.pop("new", 0), X.pop("場面になった", 0)
            L.append(f"| {ev} | {sum(X.values()) + yes} | {yes} | {new} | {'、'.join(f'{k} {v}' for k, v in X.most_common() if v) or '—'} |")
        L.append("")
    return "\n".join(L)


def main():
    R = read(OUT / "knowledge_runs.csv")
    jobs = [(p, style_for(pick_habit(R, p)), c, s) for p in NAME for c in CALS for s in SEEDS] + [("usual", USUAL, c, s) for c in CALS for s in SEEDS]
    C = Counter()
    with ProcessPoolExecutor(8) as ex:
        for x in ex.map(one, jobs):
            C += x
    (OUT / "scene_counts.md").write_text(md(C), encoding="utf-8")
    print(md(C))


if __name__ == "__main__":
    main()

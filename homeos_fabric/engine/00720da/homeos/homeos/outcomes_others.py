"""独身と老夫婦の台帳（計画の8章「台帳をさらに広げる」の K）。守る条件と目標を、その家に合わせて置き直した版。どれが良いかは決めない。

  python -m homeos.outcomes_others run single   → out/outcomes_K/single/
  python -m homeos.outcomes_others run elderly  → out/outcomes_K/elderly/
形は outcomes.py の台帳と同じ（d_week_＝実際の「今のまま」との差、d_exp_＝見込みの差）。
"""
from __future__ import annotations

import argparse
import itertools
import json
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

from . import propose
from .compare_easy import CALS, DAYS, OUT, WARM
from .four_homes import event_of
from .house import House
from .outcomes import DEV, quiet, state, write
from .propose import PLAN, Table, _blind_lots, _fever, action_of, fly, key_of, parse
from .real_weather import load_real, real_world
from .scenes import Scene, Watcher

# 守る条件と目標 [推測]。理由は計画の8章
RULE = {"single": {"dinner_by": 1320, "stop_at": 1440, "food_week": 9500, "easy": 4, "days": "work"},
        "elderly": {"dinner_by": 1170, "stop_at": 9999, "food_week": 16500, "easy": 2, "days": "all"}}
GOALS = {"single": {"yen": 100, "no_cook": 0.5, "time": 15, "after22": 15}, "elderly": {"yen": 100, "trips": 0.5, "carry_kg": 1.0, "loss_g": 100, "no_handmade": 0.5, "time": 15}}
GJ = {"yen": ("お金", "円"), "no_cook": ("自炊しない平日", "日"), "time": ("家事と買い物の時間", "分"), "after22": ("22時より後の家事", "分"), "trips": ("買い物に出る回数", "回"), "carry_kg": ("歩いて運ぶ重さ", "kg"),
      "loss_g": ("食品ロス", "g"), "no_handmade": ("手作りでない日（月〜土）", "日")}
KINDS = ("forecast_change", "rain", "drink", "cook", "guests")
SIMPLE_ELDERLY = 40                                       # 老夫婦の簡単な料理（片付けも入れて）。手作り80分の半分 [推測]


class Home(House):
    """買い物に出た回数と、歩いて運んだ重さを数える家。老夫婦の次の日の段取りも、自分で覚えておく。"""
    ahead2 = {}

    def clone(self, world, dt=None, noise=False):
        x = super().clone(world, dt, noise)
        x.__class__, x.ahead2 = Home, dict(self.ahead2)
        return x

    def _more(self, **kw):
        for k, v in kw.items():
            self.met[k] = self.met.get(k, 0) + v

    def _shop(self, who, visibility, via_netsuper=False):
        n = self.lot_seq
        super()._shop(who, visibility, via_netsuper)
        if not via_netsuper:
            self._more(trips=1, carry_kg=sum(l.g for l in self.inv if l.id > n) / 1000)

    def _fix_shortage(self, short, need_total, allow_frac):
        a = self.met["shopping_min"]
        super()._fix_shortage(short, need_total, allow_frac)
        if self.met["shopping_min"] > a:                   # 足りなくてコンビニへ
            self._more(trips=1, carry_kg=short / 1000)

    def _start_day(self):
        super()._start_day()
        if self.d in self.ahead2:
            a = dict(self.ahead2)
            old(a.pop(self.d))(self)
            self.ahead2 = a
            self._presence()


# ---------------------------------------------------------------- 老夫婦の行動（「仕事のある日だけ」の制限を外したもの）
def old_choices(h, nxt):
    o = (propose.choices_next if nxt else propose.choices)(h)
    p, t = h.plan, h.world.day(h.d + nxt)
    wk = h.cfg.weekly
    shop = (t.weekday in wk.shop_days or t.d in h.shop_add) and t.d not in h.shop_skip if nxt else p.shop is not None and not h.done & {"shop", "netsuper"}
    S = ([("net", "ネットスーパーに頼む（17:00に届く）")] if nxt or h.m <= 960 else []) + ([("tomorrow", "買い物は次の日にする")] if t.weekday < 5 else [])
    din = wk.dinner[t.weekday] if nxt else p.dinner if "dinner" not in h.done else ""
    D = [("stock", "冷蔵庫にあるもので作る"), ("simple", "簡単な料理にする"), ("quick", "惣菜にする")]
    return {"laundry": [v for v, _ in o["laundry"]], "shop": [v for v, _ in S] if shop else [], "dinner": [v for v, _ in D if v != din] if din in ("handmade", "stock", "simple", "quick") else [], "chores": []}


def old(key):
    nxt, c = key.startswith("next+"), parse(key)

    def now(x):
        for k, v in c.items():
            if k == "laundry":
                propose._laundry(x, v)
            elif k == "dinner":
                x.plan.dinner = v
            elif v == "net":
                x.plan.shop, x.plan.netsuper = None, 1020
            else:
                x.plan.shop = None
                x.shop_add = set(x.shop_add) | {x.d + 1}

    def f(x):
        if nxt:
            x.ahead2 = {**x.ahead2, x.d + 1: key.removeprefix("next+")}
        else:
            now(x)
        x._presence()
    return f


# ---------------------------------------------------------------- 結果
def measure(x, kind, first, past) -> dict:
    """x は日付が変わった0時に止まっていること。past: その週の、場面の日より前の日の記録。"""
    R, rule = x.day_rows, RULE[kind]
    week = [r for r in R if r["eve"]["weekday"] != 6 and r["day"] >= first]
    W = [r for r in week if rule["days"] == "all" or r["eve"]["workday"]]
    P = [r for r in past if rule["days"] == "all" or r["eve"]["workday"]]
    easy = lambda rs: sum(r["dinner"] in ("simple", "quick") for r in rs)      # noqa: E731
    v = {"v_dinner": sum((r["eve"]["dinner_at"] or 0) > rule["dinner_by"] for r in W), "v_stop": sum(r["eve"]["end"] > rule["stop_at"] for r in W),
         "v_food": int(sum(r["food_yen"] for r in week + past) > rule["food_week"]), "v_easy": max(0, easy(W) + easy(P) - rule["easy"])}
    S = lambda c: sum(r.get(c, 0) for r in R)      # noqa: E731
    return {"yen": S("elec_yen") + S("food_yen") - sum(l.g * l.ppg for l in x.inv), "no_cook": sum(r["dinner"] not in ("handmade", "stock", "simple", "recipe") for r in W),
            "time": S("chore_min") + S("shopping_min"), "after22": sum(r["eve"]["after22"] for r in W), "trips": S("trips"), "carry_kg": S("carry_kg"), "loss_g": S("loss_direct_g") + S("loss_leftover_g"),
            "no_handmade": sum(r["dinner"] not in ("handmade", "stock") for r in W), "food": S("food_yen"), "elec": S("elec_yen"), "wet": S("wet"), "broken": sum(v.values()), **v}


def live(job):
    kind, cal, seed = job["kind"], job["cal"], job["seed"]
    cfg = load_real(kind)
    if kind == "elderly":
        cfg["chores"]["dinner_simple"] = SIMPLE_ELDERLY
    h = Home(cfg, real_world(cfg, cal, seed))
    h.track, h.cook_choice = True, kind == "single"
    w, changed, S, L, keeps, n = Watcher(cfg, daily=False, changed=True), set(), [], [], [], 0
    while h.d < DAYS:
        h.step()
        o_, h.obs = h.obs, []
        if h.d < WARM:
            w.detect(h, o_)
            continue
        found = [s for s in w.detect(h, o_) if s.kind in KINDS]
        changed |= {s.context["day"] for s in found if s.kind == "forecast_change"}
        q = next((q for q in (quiet(h, o, any(s.kind == "forecast_change" for s in found) or h.d in changed) for o in o_) if q), None)
        if h.m == 1265 and h.world.day(h.d + 1).weekday < 5 and h.d + 1 not in changed and not _fever(h):
            q = Scene("quiet_evening", h.d, 1260, {"next": True})
        if q and h.d % job["quiet"]:
            q = None
        for sc in found + ([q] if q else []):
            n += 1
            if n % job["sample"]:
                continue
            nxt, ev = bool(sc.context.get("next")), sc.kind if sc is q else event_of(sc)
            target = h.d + nxt
            if sc.kind in ("drink", "cook", "guests"):      # 前からある場面の行動の並び
                A = {"keep" if a.key == "keep" else "act:" + a.key: a.apply for a in sc.actions}
            else:
                ch = old_choices(h, nxt) if kind == "elderly" else {k: [v for v, _ in vs] for k, vs in (propose.choices_next if nxt else propose.choices)(h).items()}
                keys = [key_of({k: v for k, v in zip(propose.PARTS, vs) if v}, nxt) for vs in itertools.product(*[[None] + ch[k] for k in propose.PARTS])]
                A = {k: old(k) if kind == "elderly" else action_of(k).apply for k in keys}
            if len(A) < 2:
                continue
            tb = Table(h, PLAN["futures"], 0, PLAN["keep"], nxt)
            past = [r for r in h.day_rows[-7:] if tb.first == h.d and h.d - h.wd.weekday <= r["day"] < h.d and r["eve"]["weekday"] != 6]
            E, R = {}, {}
            for k, fn in A.items():
                ms = []
                for fw in tb.fws:
                    x = h.clone(fw, dt=5)
                    _blind_lots(x, h.d)
                    fn(x)
                    x._presence()
                    fly(x, (tb.sun, 0), 15)
                    ms.append(measure(x, kind, tb.first, past))
                E[k] = {c: sum(m[c] for m in ms) / len(ms) for c in ms[0]}
                x = h.clone(h.world, dt=5, noise=True)
                x.rng.setstate(h.rng.getstate())
                fn(x)
                x._presence()
                x.run_until(tb.sun, 0)
                R[k] = measure(x, kind, tb.first, past)
                if k == "keep":
                    keeps.append(x.day_rows)
            sid = f"{kind}-{cal}-{seed}-{n:04d}"
            S.append({"scene": sid, "family": kind, "calendar": cal, "seed": seed, **state(h, sc, ev, target, tb.sun), "n_actions": len(A)})
            for k in A:
                L.append({"scene": sid, "event": ev, "action": k, **{"week_" + c: v for c, v in R[k].items()}, **{"d_week_" + c: v - R["keep"][c] for c, v in R[k].items()},
                          **{"exp_" + c: v for c, v in E[k].items()}, **{"d_exp_" + c: v - E["keep"][c] for c, v in E[k].items()}})
    h.run_until(DAYS + 2, 0)
    same = Counter("同じ" if all(abs(h.day_rows[r["day"]][k] - r[k]) < 1e-6 for r in rs for k in ("food_yen", "elec_yen", "chore_min", "shopping_min", "wet")) else "違う" for rs in keeps if max(r["day"] for r in rs) < len(h.day_rows))
    W = [r for r in h.day_rows[WARM:DAYS]]
    return S, L, dict(same), {"dinner": dict(Counter(r["dinner"] for r in W)), "trips": sum(r.get("trips", 0) for r in W), "carry_kg": sum(r.get("carry_kg", 0) for r in W), "loss_g": sum(r["loss_direct_g"] + r["loss_leftover_g"] for r in W),
                              "food_yen": sum(r["food_yen"] for r in W), "elec_yen": sum(r["elec_yen"] for r in W), "time": sum(r["chore_min"] + r["shopping_min"] for r in W), "days": len(W)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["run"])
    ap.add_argument("kind", choices=list(RULE))
    ap.add_argument("--sample", type=int, default=1)
    ap.add_argument("--quiet", type=int, default=4)
    ap.add_argument("--jobs", type=int, default=10)
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    out = OUT / "outcomes_K" / a.kind if not a.out else OUT.__class__(a.out)
    out.mkdir(parents=True, exist_ok=True)
    years, t0 = [(c, s) for c in CALS for s in DEV], time.perf_counter()
    with ProcessPoolExecutor(a.jobs) as ex:
        R = list(ex.map(live, [{"kind": a.kind, "cal": c, "seed": s, "quiet": a.quiet, "sample": a.sample} for c, s in years]))
    same = Counter()
    for (c, s), (S, L, sm, _) in zip(years, R):
        write(out / f"rows-{c}-{s}.csv.gz", L)
        same.update(sm)
    write(out / "scenes.csv", [x for S, *_ in R for x in S])
    info = {"kind": a.kind, "rule": RULE[a.kind], "goals": GOALS[a.kind], "years": [f"{c}-{s}" for c, s in years], "quiet": a.quiet, "sample": a.sample, "wall_s": round(time.perf_counter() - t0), "scenes": sum(len(r[0]) for r in R), "rows": sum(len(r[1]) for r in R),
            "branch_check": dict(same), "usual_year": {f"{c}-{s}": r[3] for (c, s), r in zip(years, R)}}
    (out / "info.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in info.items() if k != "usual_year"}, ensure_ascii=False), Counter(x["event"] for S, *_ in R for x in S))
    print(info["usual_year"]["2026-12"])


if __name__ == "__main__":
    main()

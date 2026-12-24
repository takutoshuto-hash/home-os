"""家族会議の方針5項目で、平日の段取りを上から順に選ぶ（問い1の試し。条件は week_trial_plan.md に先に書いた）。

段取りは「夕食+家事+買い物」の名前（例 simple+night+net）。どの日のものも名前で持てるので、1週間の計画 {日: 名前} が作れる。
ふだんの勧め（engine.recommend）と家（House）の動きは変えていない。
"""
from __future__ import annotations

import random
from dataclasses import dataclass

from .engine import _blind_lots, period_of, sample_future
from .house import House

DEFAULT = "plan+usual"


@dataclass(frozen=True)
class Policy:
    dinner_by: int = 1230          # 守る条件: 夕食は20:30までに作り始める
    stop_at: int = 1410            # 守る条件: 家事は23:30でやめる（残りは次の日へ）
    food_week: int = 25000         # 守る条件: 食費（月〜土）
    sunday: bool = True            # 今週の最優先: 日曜は家族で出かける
    kid_target: int = 120          # 続ける目標: 平日の子どもとの時間
    extra_week: int = 1000         # 譲れる範囲: 今までどおりより週に増えてよいお金
    eps_min: float = 5
    sat_room: int = 40             # 土曜に片付けられる、持ち越しの家事 [推測]
    sun_room: int = 100            # 日曜の朝8〜10時に片付けられる、持ち越しの家事 [推測]
    late_days: int | None = None   # 守る条件: 平日の家事が22時を過ぎてよい日数（週）。None＝決めていない（promise.py の家だけが見る）


class WeekHouse(House):
    """段取りの計画を持ち、終わらなかった家事を次の日へ持ち越す家。"""
    track = True
    policy = Policy()

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.track, self.week = True, {}
        self.clog, self.defer, self.carry = [], {}, 0.0

    def clone(self, world, dt=None, noise=False):
        x = super().clone(world, dt, noise)
        x.__class__ = WeekHouse
        x.policy, x.week = self.policy, dict(self.week)
        x.base_plan = self.base_plan.copy()
        return x

    def _start_day(self):
        super()._start_day()
        if self.wd.weekday == 6 and self.policy.sunday:
            self.plan.wash_start = 450                # 出かける日曜は、7:30 に洗濯を始める
        self.base_plan = self.plan.copy()
        if self.wd.workday and self.d in self.week:
            self.set_key(self.week[self.d])
            self._presence()

    def _end_day(self):
        pol, wd = self.policy, self.wd
        extra, left, at8 = 0.0, 0.0, self.carry
        if wd.weekday == 5:                           # 土曜: 昼に片付け、残りは日曜の朝へ（夜はしない）
            extra = min(self.carry, pol.sat_room)
            rest, self.carry = self.carry - extra, 0.0
        elif wd.weekday == 6:                         # 日曜: 朝に片付け、残りは夜へ
            extra = min(self.carry, pol.sun_room)
            self.carry -= extra
            left = self.carry
        laundry_late = getattr(self, "laundry_late", False)
        super()._end_day()
        row, e = self.day_rows[-1], self.day_rows[-1]["eve"]
        lim = {w: self._stop(w) for _, _, _, w in e["blocks"]}
        over = sum(b - max(a, lim[w]) for a, b, _, w in e["blocks"] if b > lim[w])
        e["end"], e["over"] = max((min(b, lim[w]) for _, b, _, w in e["blocks"]), default=e["end"]), over
        self.carry += over + (rest if wd.weekday == 5 else 0.0)
        row.update({"weekend_extra": extra, "sunday_left": left, "sunday_8": at8 if wd.weekday == 6 else 0.0,
                    "laundry_late": laundry_late, "weekday": wd.weekday, "key": self.week.get(row["day"], DEFAULT)})

    def _stop(self, what):
        """その家事を何時でやめるか（残りは次の日へ）。"""
        return self.policy.stop_at

    def step(self):
        if self.m == 600 and self.started:
            self.laundry_late = self.wd.weekday == 6 and self.ls in ("none", "wash", "wet_wait", "wet_hold")
        super().step()

    def set_key(self, key):
        """今日の段取りを、いつもどおりに戻してから入れ直す。夕食が済んでいれば何もしない。"""
        if "dinner" in self.done:
            return
        p, b, parts = self.plan, self.base_plan, key.split("+")
        n = self.persons
        p.dinner, p.late_cook, p.portions, p.dish_night = b.dinner, b.late_cook, n, False
        self.carry_leftover_lunch, self.defer = False, {}
        if not self.done & {"shop", "netsuper"}:
            p.shop, p.netsuper = b.shop, None
        dk = parts[0]
        if dk == "bento":
            self.carry_leftover_lunch = True
        elif dk.startswith("full"):
            p.dinner, p.late_cook = "stock" if b.dinner == "quick" else b.dinner, True
        elif dk.startswith("simple"):
            p.dinner = "simple"
        elif dk == "quick":
            p.dinner = "quick"
        if dk.endswith("3"):
            p.portions = n - 1
        if parts[1] == "night":
            self.defer, p.dish_night = {"cleanup": "night", "fold": "night", "tidy": "night"}, True
        elif parts[1] == "tomorrow":
            self.defer = {"fold": "tomorrow", "tidy": "tomorrow"}
        if "net" in parts and not self.done & {"shop", "netsuper"}:
            p.netsuper, p.shop = 1110, None


def options(h, d) -> list[str]:
    """d 日目に選べる段取りの名前。先頭は「いつもどおり」。今日なら、もう分かっていること（パパの夕飯いらない・買い物済み）を使う。"""
    cfg, wkday = h.cfg, (h.wd.weekday + d - h.d) % 7
    today = d == h.d
    out3 = today and h.wd.late_notice is not None and h.wd.late_notice <= h.m and h.wd.husband_eats_out
    quick_day = cfg.weekly.dinner[wkday] == "quick"
    if quick_day:
        ds = ["plan", "full3" if out3 else "full", "simple3" if out3 else "simple"]
    else:
        ds = ["plan", "full3" if out3 else "full", "simple3" if out3 else "simple", "quick"] + (["bento"] if out3 else [])
    ks = [f"{a}+{b}" for a in ds for b in ("usual", "night", "tomorrow")]
    shop = wkday in cfg.weekly.shop_days and not (today and h.done & {"shop", "netsuper"}) and not (today and h.m > 1050)
    if shop:
        ks += [f"{a}+{b}+net" for a in ds for b in ("usual", "night")]
    return ks


def next_sunday(h):
    """今の時刻より後の、次の日曜の日番号（日曜の夜に呼べば、翌週の日曜）。"""
    return h.d + (7 if h.wd.weekday == 6 else 6 - h.wd.weekday)


def futures_for(h, n, seed, truth=False):
    if truth:
        return [h.world]
    rng = random.Random(seed * 7919 + h.d * 1440 + h.m)
    return [sample_future(h, rng, next_sunday(h) - h.d) for _ in range(n)]


def play(h, week, fw, blind):
    """week の計画で、次の日曜の0時まで動かす。"""
    x = h.clone(fw, dt=15)
    if blind:
        _blind_lots(x, h.d)
    x.week = week
    if h.d in week and h.wd.workday:
        x.set_key(week[h.d])
        x._presence()
    sun = next_sunday(h)
    x.run_until(sun, 0)
    t = period_of(h.cfg, x)
    pol = h.policy
    work = [r["eve"] for r in x.day_rows if r["weekday"] < 5]
    return {"yen": t["elec_yen"] + t["food_yen"], "time": t["chore_min"] + t["shopping_min"],
            "food": sum(r["food_yen"] for r in x.day_rows if r["day"] > sun - 7),
            "late_dinner": sum((e["dinner_at"] or 0) > pol.dinner_by for e in work),
            "sunday": max(0.0, x.carry - pol.sun_room), "kid": sum(max(0, pol.kid_target - e["kid_min"]) for e in work)}


def evaluate(h, week, fws, blind=True):
    rs = [play(h, week, fw, blind) for fw in fws]
    out = {k: sum(r[k] for r in rs) / len(rs) for k in rs[0]}
    monday = next_sunday(h) - 6
    out["food"] += sum(r["food_yen"] for r in h.day_rows[-7:] if r["day"] >= monday)      # 今週もう使った分
    out["week"] = week
    out["change"] = sum(a != b for k in week.values() for a, b in zip((k + "+").split("+")[:3], ("plan", "usual", "")))
    return out


def choose(rows, ref_yen, left_yen, pol: Policy):
    """方針の上から順に残していく。rows の先頭は「いつもどおり」。"""
    ok = [r for r in rows if r["late_dinner"] <= min(x["late_dinner"] for x in rows) + 0.1]      # 1 守る条件
    ok = [r for r in ok if r["food"] <= pol.food_week] or ok
    ok = [r for r in ok if r["yen"] <= ref_yen + left_yen] or [min(ok, key=lambda r: r["yen"])]  # 5 譲れる範囲（超えるものは勝手に選ばない）
    for k, eps in ((("sunday", pol.eps_min),) if pol.sunday else ()) + (("kid", pol.eps_min), ("yen", 100), ("time", 5)):
        m = min(r[k] for r in ok)
        ok = [r for r in ok if r[k] <= m + eps]
    return min(ok, key=lambda r: (r["change"], r["kid"]))


def meeting(h, n=20, seed=0, truth=False) -> dict:
    """日曜の夜の会議: 月〜金の段取りを決める。→ {日: 名前}"""
    sun = next_sunday(h)
    days = [d for d in range(sun - 6, sun - 1)]
    fws = futures_for(h, n, seed, truth)
    ev = lambda wk: evaluate(h, wk, fws, not truth)
    ref = ev({d: DEFAULT for d in days})
    ends = [ref]
    for start in (DEFAULT, "plan+night"):
        cur = {d: start for d in days}
        for _ in range(2):
            before = dict(cur)
            for d in days:
                rows = [ev({**cur, d: k}) for k in options(h, d)]
                cur = choose(rows, ref["yen"], h.policy.extra_week, h.policy)["week"]
            if cur == before:
                break
        ends.append(ev(cur))
    return dict(choose(ends, ref["yen"], h.policy.extra_week, h.policy)["week"])


def redecide(h, used, n=10, seed=0, truth=False):
    """今日の段取りを選び直す。残りの日は計画のまま。used: 今週もう使った「増えてよいお金」。→ (名前, 今日増える見込みのお金)"""
    fws = futures_for(h, n, seed, truth)
    rest = {d: k for d, k in h.week.items() if d > h.d}
    rows = [evaluate(h, {**rest, h.d: k}, fws, not truth) for k in options(h, h.d)]
    ref = evaluate(h, {d: DEFAULT for d in h.week if d >= h.d}, fws, not truth)
    best = choose(rows, ref["yen"], max(0.0, h.policy.extra_week - used), h.policy)
    return best["week"][h.d], max(0.0, best["yen"] - rows[0]["yen"])

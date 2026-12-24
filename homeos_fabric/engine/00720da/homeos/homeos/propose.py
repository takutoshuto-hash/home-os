"""方針で選ぶ提案: 場面が起きたとき、洗濯・買い物・夕食・家事の組み合わせを同じ未来で比べ、家族会議の方針の順で1つ選ぶ。

決まりと値は 計画_設定と評価_2026-12-16.md の4章と plan_1216.json。点数は使わない。
方針・守る条件・幅は、結果を見る前に決めた。ただし、簡単な料理の日数（easy_dinners）と「今のまま」の線の直し（others_ok）は除く。この2つは、開発用の結果を見たあとに決めた。
1 守る条件 → 2 譲れる範囲 → 3 方針の目標 → 4 お金 → 時間 → 変える分野が少ないほう。
今の計画より、はっきり良いときだけ変える。でなければ「今のままで大丈夫」。

  rec = recommend_by_policy(h, scene, h.family_policy)     # 形は engine.recommend と同じ＋ five・same_for_all・ask・by_policy
  action_of(rec["chosen"]).apply(h)                        # 名前だけから行動を作れる（家の側でも同じ）

見るのは engine.sample_future が作る未来だけ（本当の天気・帰宅・発熱の続きは見ない）。
仕事を早く切り上げる案は選ばず、良くなるときだけ ask（家族に聞く）に出す。
"""
from __future__ import annotations

import itertools
import json
import random
import time
from pathlib import Path

from .engine import _blind_lots, _summ, fly, option_text, period_of, sample_future
from .house import late_night, score_of
from .scenes import Action, Scene
from .world import hm, latest_forecast, said

PLAN = json.loads((Path(__file__).parent / "plan_1216.json").read_text(encoding="utf-8"))["decide"]
KINDS = ("forecast_change", "rain", "fever", "late", "late_mama")           # この選び方を使う場面
PARTS = ("laundry", "shop", "dinner", "chores")
NAME = {"family_time": "家族の時間", "enjoy_food": "食を楽しむ", "save_money": "お金をためる", "easy_evening": "ゆとり"}
TARGET = {"family_time": ("17〜21時に子どもと過ごす時間が、平日1日120分に足りない分", "分"), "enjoy_food": ("19:30までに作り始めた手作りの夕食でない平日", "日"),
          "save_money": ("電気代と食費（残った食材の分を引く）", "円"), "easy_evening": ("平日の21時より後の家事", "分")}
KID, TOL = 120, 0.1                                      # TOL: 守る条件を破る見込みの差を「同じ」とみなす幅（10通りの未来のうち1通り分）


# ---------------------------------------------------------------- 行動
def _laundry(x, v):
    p = x.plan
    if v in ("outdoor", "indoor", "dryer"):
        p.method = v
    elif v in ("now_indoor", "now_dryer"):
        p.take_in_at, p.take_in_then = x.m, v[4:]
    elif v == "kid":
        p.kid_take_in = max(x.m, x.cfg.people.kids["return"])
        x.met["pref_yen"] += x.cfg.prefs_yen.kid_task


def _shop(x, v):
    p = x.plan
    p.shop = None
    if v == "before":                                    # 明日の分を、今日のうちに買う（明日は行かない）
        p.shop, p.shop_by = (x.wd.wife_return if x.wd.workday else x.m), "wife"
        x.shop_skip = set(x.shop_skip) | {x.d + 1}
    elif v == "net":
        p.netsuper = 1110
    elif v == "tomorrow":
        x.shop_add = set(x.shop_add) | {x.d + 1}
    elif v == "papa":
        p.husband_shop_at, p.husband_list, p.shop_by = -1, True, "husband"
        x.met["pref_yen"] += x.cfg.prefs_yen.husband_shop


def _papa_out(x):
    t = x.wd
    return t.late_notice is not None and t.late_notice <= x.m and bool(t.husband_eats_out)


def _fever(x):
    """もう分かっている発熱。まだ呼び出しが来ていない発熱は、本当の暦にあっても見ない。"""
    f = x.wd.fever
    return f if f and (f["first"] is False or (f["call"] is not None and f["call"] <= x.m)) else None


def _dinner(x, v):
    p, n = x.plan, x.persons
    x.carry_leftover_lunch, p.portions = False, n
    if v == "full":                                      # 看病で買い物に行けない日と、もともと惣菜の日は、冷蔵庫にあるもので作る
        p.dinner, p.late_cook = "stock" if p.dinner in ("quick", "simple", "stock") or _fever(x) else p.dinner, True
    elif v == "bento":
        p.dinner = "stock" if p.dinner in ("quick", "simple") else p.dinner
        p.late_cook, x.carry_leftover_lunch = True, True
    else:
        p.dinner = v
    if _papa_out(x) and v in ("full", "simple"):
        p.portions = n - 1


def _chores(x, v):
    p = x.plan
    x.defer, p.dish_night = {}, False
    if v == "night":
        x.defer, p.dish_night = {"cleanup": "night", "fold": "night", "tidy": "night"}, True
    elif v == "tomorrow":
        x.defer = {"fold": "tomorrow", "tidy": "tomorrow"}


SET = {"laundry": _laundry, "shop": _shop, "dinner": _dinner, "chores": _chores}


def _early(x, who):
    """家族に聞く案: 仕事を早く切り上げる。"""
    if who == "wife":
        x.plan.wife_early = max(x.m + 60, 900)
        x.met["pref_yen"] += x.cfg.prefs_yen.wife_early
    else:
        x.plan.husband_early = max(x.m + 60, 1080)
        x.met["pref_yen"] += x.cfg.prefs_yen.husband_early


def key_of(c: dict, nxt: bool = False) -> str:
    s = "+".join(f"{k}:{c[k]}" for k in PARTS if c.get(k))
    return ("next+" if nxt else "") + s if s else "keep"


def parse(key: str) -> dict:
    return {} if key == "keep" else dict(x.split(":", 1) for x in key.removeprefix("next+").split("+"))


def action_of(key: str, label: str = "", yen: float = 0.0) -> Action:
    """名前から行動を作る。yen は「今の計画より増える見込みのお金」。今週の譲れる範囲から引く。"""
    c, nxt = parse(key), key.startswith("next+")

    def f(x):
        if nxt:                                          # 明日の段取り: 今日のうちにする買い物だけ今、残りは明日の朝のはじめに入れる
            if c.get("shop") == "before":
                _shop(x, "before")
            rest = {k: v for k, v in c.items() if v != "before"}
            if rest:
                x.ahead = {**x.ahead, x.d + 1: key_of(rest)}
        else:
            for k, v in c.items():
                SET[k](x, v)
        if yen and x.week_used:
            x.week_used["extra"] = x.week_used.get("extra", 0.0) + yen
        x._presence()
    return Action(key, label or key, f, not c)


def _wash_by_forecast(h):
    """まだ干し方を決めていない朝に、家族がいつもどおりなら選ぶ干し方（house._laundry と同じ決まり。今の予報だけを見る）。"""
    risk = max(latest_forecast(h.wd, h.m)["rain_p"][h.plan.wash_start // 60 + 1:18])
    return "outdoor" if risk < 0.5 else "dryer" if h.has_dryer else "indoor"


def choices_next(h) -> dict:
    """明日の段取りで選べるもの。明日の天気・帰り・発熱は見ない（曜日といつもの予定だけ）。"""
    t, cfg, pe = h.world.day(h.d + 1), h.cfg, h.cfg.people
    out = {k: [] for k in PARTS}
    if cfg.weekly.get("wash_days") is None or t.weekday in cfg.weekly.wash_days:
        out["laundry"] = [("outdoor", "明日の洗濯物は外に干す"), ("indoor", "明日の洗濯物は部屋干しにする")] + ([("dryer", "明日の洗濯物は乾燥機にかける")] if h.has_dryer else [])
    if (t.weekday in cfg.weekly.shop_days or t.d in h.shop_add) and t.d not in h.shop_skip:
        if h.plan.shop is None and "netsuper" not in h.done and h.plan.netsuper is None and (not h.wd.workday or not h.home("wife", h.m)):
            out["shop"].append(("before", "明日の買い物は、今日のうちに行く"))
        if t.workday:
            out["shop"] += [("net", "明日の買い物はネットスーパーに頼む（18:30に届く）")] + ([("tomorrow", "明日の買い物は明後日にする")] if t.weekday < 5 else [])
            if "husband" in pe:
                out["shop"].append(("papa", "明日の買い物は、パパにリストを送って帰りに頼む"))
    if t.workday and cfg.weekly.dinner[t.weekday] in ("handmade", "quick"):
        out["dinner"] = [("full", "明日の夕食は帰りが遅くなっても手作りする"), ("simple", "明日の夕食は簡単な料理にする")] + (
            [("quick", "明日の夕食は惣菜にする")] if cfg.weekly.dinner[t.weekday] != "quick" else [])
    if t.workday:
        out["chores"] = [("night", "明日の片付けとほかの家事は、子どもが寝る21時より後にする"), ("tomorrow", "明日の洗濯物をたたむのと掃除は、明後日に回す")]
    return out


def choices(h) -> dict:
    """いま選べるもの（分野 → [(値, 言い方)]）。できないもの・今の計画と同じものは入れない。"""
    p, wd, m, pe = h.plan, h.wd, h.m, h.cfg.people
    out, sick = {k: [] for k in PARTS}, _fever(h)
    carer = sick["carer"] if sick else None
    if p.wash and h.ls in ("none", "wash") and m < 1260:
        L = [("outdoor", "洗濯物は外に干す"), ("indoor", "洗濯物は部屋干しにする")] + ([("dryer", "洗濯物は乾燥機にかける")] if h.has_dryer else [])
        out["laundry"] = [(v, t) for v, t in L if v != (p.method or _wash_by_forecast(h))]
    elif h.ls == "out":
        if h.adult_home(m) or sick:                      # 看病の大人は、呼び出しから30分で帰る
            w = "今すぐ取り込んで" if h.adult_home(m) else "看病で帰ったら、すぐ取り込んで"
            out["laundry"] = [("now_indoor", f"洗濯物を{w}部屋干しにする")] + ([("now_dryer", f"洗濯物を{w}乾燥機にかける")] if h.has_dryer else [])
        elif "kids" in pe and wd.workday and m < 960 and p.kid_take_in is None:
            out["laundry"] = [("kid", f"上の子に、{hm(max(m, pe.kids['return']))}ごろ洗濯物を取り込んで部屋干しするよう頼む")]
    if p.shop is not None and p.shop_by == "wife" and not h.done & {"shop", "netsuper"} and wd.workday:
        if m <= 1050:
            out["shop"].append(("net", "買い物はネットスーパーに頼む（18:30に届く）"))
        if wd.weekday < 5:                               # 土曜に延ばすと、比べる期間の外に出てしまう
            out["shop"].append(("tomorrow", "買い物は明日にする"))
        if "husband" in pe and not h.home("husband", m) and not _papa_out(h) and not (wd.late_notice is not None and wd.late_notice <= m) and carer != "husband":
            out["shop"].append(("papa", "パパに買い物リストを送り、帰りに買ってきてもらう"))
    if "dinner" not in h.done and p.dinner in ("handmade", "stock", "simple", "quick") and wd.workday:
        o3 = _papa_out(h)
        n = f"{h.persons - 1}人分" if o3 else ""
        D = [("full", f"夕食は{n or '帰りが遅くなっても'}手作りする" + ("（冷蔵庫にあるもので）" if sick or p.dinner == "quick" else "")),
             ("simple", f"夕食は{n and n + 'の'}簡単な料理にする"), ("quick", "夕食は惣菜にする")]
        if o3:
            D.append(("bento", "夕食は全員分作り、パパの分を明日の弁当にする"))
        out["dinner"] = [(v, t) for v, t in D if not (v == p.dinner and p.portions == h.persons)]
    if wd.workday and m < 1260:
        now = h.defer.get("tidy") if h.defer else None
        C = [(None, "家事はいつもの時間にする"), ("night", "片付けとほかの家事は、子どもが寝る21時より後にする"), ("tomorrow", "洗濯物をたたむのと掃除は、明日に回す")]
        out["chores"] = [(v or "usual", t) for v, t in C if v != now]
    return out


def label_of(ch: dict, c: dict) -> str:
    words = {(k, v): t for k in PARTS for v, t in ch[k]}
    return "。".join(words[k, c[k]] for k in PARTS if c.get(k)) or "今のまま"


def actions(h, scene=None) -> list[Action]:
    """いま選べる組み合わせの全部（先頭は「今のまま」）。見えていることだけで決まるので、家と司令塔が別々に作っても同じ一覧になる。"""
    nxt = bool(scene and scene.context.get("next"))
    ch = choices_next(h) if nxt else choices(h)
    cs = [{k: v for k, v in zip(PARTS, vs) if v} for vs in itertools.product(*[[None] + [v for v, _ in ch[k]] for k in PARTS])]
    return [action_of(key_of(c, nxt), label_of(ch, c)) for c in cs]


# ---------------------------------------------------------------- 試し走り
def next_sunday(h, nxt=False):
    """比べる期間の終わり（日曜の0時）。日曜の場面と、日曜の段取りを決める土曜の場面は、次の週の日曜。"""
    return h.d + (7 if h.wd.weekday == 6 else 8 if nxt and h.wd.weekday == 5 else 6 - h.wd.weekday)


class Table:
    """同じ未来の束で、組み合わせを試して覚えておく。"""

    def __init__(self, h, n, seed, keep, nxt=False):
        self.h, self.keep, self.sun, self.nxt = h, keep, next_sunday(h, nxt), nxt
        rng = random.Random(seed * 7919 + h.d * 1440 + h.m)
        self.fws = [sample_future(h, rng, self.sun - h.d) for _ in range(n)]
        u = h.week_used or {}
        new = self.sun - h.d >= 7                        # 次の週の段取りは、はじめから数える
        self.first = self.sun - 7 if new else h.d        # この日からの分を、週の条件に数える
        self.used = {k: 0 if new else u.get(k, 0) for k in ("food", "late", "extra", "easy")}
        w = getattr(h, "week_state", None)               # ライブの家は、勧めを入れるたびに使ったお金をここに足す（homeos_fabric）
        if w and not new:
            self.used["extra"] = w.get("spent", 0.0)
        self.rows = {}

    def play(self, fn, fw):
        h, keep = self.h, self.keep
        x = h.clone(fw, dt=5)
        if not x.track:
            x.track, x.clog, x.defer, x.carry = True, [], {}, 0.0
        _blind_lots(x, h.d)
        fn(x)
        x._presence()
        fly(x, (self.sun, 0), 15)
        R = x.day_rows
        T = R[int(self.nxt)]                             # 段取りを決める日（明日の場面なら明日）
        t = x.partial_into_tot()
        t["loss_g"] = t["loss_direct_g"] + t["loss_leftover_g"]
        t["score"] = score_of(h.cfg, t)                  # 前の記録の形に合わせて残すだけ。選ぶのには使わない
        t["period"] = per = period_of(h.cfg, x)
        t["today_quick"], t["today_wet"] = int(T["dinner"] == "quick"), T["wet"]
        week = [r for r in R if r["eve"]["weekday"] != 6 and r["day"] >= self.first]
        work = [r for r in week if r["eve"]["workday"]]
        e = lambda r: r["eve"]                           # noqa: E731
        late = self.used["late"] + sum(late_night(x.world.day(r["day"]), e(r)) for r in work)
        easy = self.used["easy"] + sum(r["dinner"] in ("simple", "quick") for r in work)
        food = self.used["food"] + sum(r["food_yen"] for r in week)
        t.update(yen=per["elec_yen"] + per["food_yen"], time=per["chore_min"] + per["shopping_min"], food_week=food,
                 v_dinner=sum((e(r)["dinner_at"] or 0) > keep["dinner_by"] for r in work), v_late=max(0, late - keep["late_days"]),
                 v_stop=sum(e(r)["end"] > keep["stop_at"] for r in work), v_food=int(food > keep["food_week"]),
                 v_easy=0 if keep.get("easy_dinners") is None else max(0, easy - keep["easy_dinners"]), easy=easy,
                 kid=sum(e(r)["kid_min"] for r in work),
                 family_time=sum(max(0, KID - e(r)["kid_min"]) for r in work),
                 enjoy_food=sum(not (r["dinner"] in ("handmade", "stock") and e(r)["dinner_at"] is not None and e(r)["dinner_at"] <= 1170) for r in work),
                 easy_evening=sum(e(r)["after21"] for r in work), quick=sum(r["dinner"] == "quick" for r in work), wet=sum(r["wet"] for r in R),
                 d_dinner=e(T)["dinner_at"], d_end=e(T)["end"] if e(T)["workday"] else None, d_dry=T["dry_at"], d_kid=e(T)["kid_min"], d_after=e(T)["after21"],
                 stock_yen=sum(l.g * l.ppg for l in x.inv))
        t["yen"] -= t["stock_yen"]                       # 期間の終わりに残った食材の分は引く。買い物を先に延ばしただけのものを、得に見せない
        t["save_money"] = t["yen"]
        t["broken"] = t["v_dinner"] + t["v_late"] + t["v_stop"] + t["v_food"] + t["v_easy"]
        return t

    def mean(self, rows):
        out = {k: sum(r[k] for r in rows) / len(rows) for k in
               ("yen", "time", "broken", "v_dinner", "v_late", "v_stop", "v_food", "v_easy", "easy", "kid", "quick", "wet", "stock_yen", "food_week", *NAME)}
        for k in ("d_dinner", "d_end", "d_dry", "d_kid", "d_after"):
            v = sorted(r[k] for r in rows if r[k] is not None)
            out[k] = v[len(v) // 2] if len(v) * 2 > len(rows) else None        # まんなかの値
        return out

    def get(self, c: dict) -> dict:
        k = key_of(c, self.nxt)
        if k not in self.rows:
            raw = [self.play(action_of(k).apply, fw) for fw in self.fws]
            self.rows[k] = {"key": k, "c": dict(c), "n": sum(1 for v in c.values() if v), "raw": raw, **self.mean(raw)}
        return self.rows[k]


# ---------------------------------------------------------------- 選ぶ
def better(r, base, what, others_ok=False) -> str | None:
    """今の計画から変えてよい理由。なければ None。
    others_ok: お金か時間だけの理由で変えるのは、ほかの3つの方針の目標も、それぞれの幅より悪くならないときだけにする。"""
    S, w = PLAN["stay_unless"], PLAN["policies"][what]["width"]
    if r["broken"] < base["broken"] - TOL - 1e-9:
        return "keep"
    if r["broken"] > base["broken"] + TOL + 1e-9:
        return None
    if r[what] < base[what] - w - 1e-9:
        return "target"
    if r[what] <= base[what] + 1e-9 and not (others_ok and any(r[p] > base[p] + PLAN["policies"][p]["width"] + 1e-9 for p in NAME if p != what)):
        dy, dt = base["yen"] - r["yen"], base["time"] - r["time"]
        if dy >= S["yen"] and dt > -S["min"]:
            return "yen"
        if dt >= S["min"] and dy > -S["yen"]:
            return "time"
    return None


def choose(rows, base, what, left, others_ok=False) -> dict:
    """今の計画と、変えてよい理由のある組み合わせの中から、方針の順で選ぶ。left: 今週まだ増えてよいお金。"""
    ok = [r for r in rows if r is base or (r["yen"] <= base["yen"] + max(0.0, left) + 1e-9 and better(r, base, what, others_ok))]
    for k, eps in (("broken", TOL), (what, PLAN["policies"][what]["width"]), ("yen", PLAN["same"]["yen"]), ("time", PLAN["same"]["min"])):
        m = min(r[k] for r in ok)
        ok = [r for r in ok if r[k] <= m + eps + 1e-9]
    return min(ok, key=lambda r: (r["n"], r[what], r["yen"], r["key"]))


def try_all(tb: Table, ch: dict):
    """いま選べる組み合わせを全部試す。どの方針も、この同じ表から選ぶ。"""
    for vs in itertools.product(*[[None] + [v for v, _ in ch[k]] for k in PARTS]):
        tb.get({k: v for k, v in zip(PARTS, vs) if v})


# ---------------------------------------------------------------- 文
def _t(m):
    return "—" if m is None else hm(int(m)) if m < 1440 else f"翌{hm(int(m) - 1440)}"


def _d(x, unit, less="減る", more="増える"):
    return f"{abs(round(x)):,}{unit}{less if x < 0 else more}"


def schedule(r, base) -> str:
    """段取りを決める日（今日か明日）の予定の変わり方（未来10通りのまんなか）。"""
    P = [f"{ja} {_t(base[k])}→{_t(r[k])}" for k, ja in (("d_dry", "洗濯物が乾く"), ("d_dinner", "夕食を作り始める"), ("d_end", "家事が終わる"))
         if base[k] != r[k] and (base[k] is None or r[k] is None or abs(base[k] - r[k]) >= 5)]
    return "、".join(P) or "予定の時刻は、ほとんど変わらない"


def confirmed(r, base, what, reason) -> bool:
    """選んだときの理由が、選ぶのに使っていない未来でも同じ向きか。"""
    k = {"keep": "broken", "target": what, "yen": "yen", "time": "time"}.get(reason)
    return k is None or r[k] < base[k] - 1e-9


def why(r, base, what, reason) -> str:
    if not confirmed(r, base, what, reason):
        return "選んだときは良くなる見込みだったが、別の未来で確かめると、はっきりした差は出なかった"
    if reason is None:
        m = {"family_time": "子どもと過ごす時間", "enjoy_food": "19:30までの手作りの夕食", "save_money": "お金", "easy_evening": "夜の家事"}[what]
        return f"ほかのやり方も試したが、守る条件と譲れるお金の中で、{m}がはっきり良くなるものはなかった"
    if reason == "keep":
        J = {"v_dinner": "夕食が20:30に間に合わない日", "v_late": "家事が22時を過ぎる日が、週の上限を超える分", "v_stop": "家事が23:30に終わらない日", "v_food": "食費が週の上限を超える割合", "v_easy": "簡単な料理と惣菜の日が、週の上限を超える分"}
        k = max(J, key=lambda k: base[k] - r[k])
        f = (lambda v: f"{v * 100:.0f}%") if k == "v_food" else (lambda v: f"{v:.1f}日")
        return f"今のままだと、会議で決めた「守る条件」を破りそうなため。{J[k]}の見込みが、{f(base[k])}→{f(r[k])}"
    if reason == "target":
        ja, u = TARGET[what]
        f = (lambda v: f"{v:.1f}{u}") if u == "日" else (lambda v: f"{v:,.0f}{u}")
        return f"会議で決めた「{NAME[what]}」にいちばん近いため。{ja}の見込みが、{f(base[what])}→{f(r[what])}（土曜まで）"
    x = _d(r["yen"] - base["yen"], "円") if reason == "yen" else _d(r["time"] - base["time"], "分")
    return f"「{NAME[what]}」は悪くならずに、土曜までの{'お金' if reason == 'yen' else '家事と買い物'}が{x}見込みのため"


def life(r, base, what, day="今日") -> str:
    a = {"family_time": (day + "17〜21時に子どもと過ごす時間", "d_kid", "分"), "easy_evening": (day + "の21時より後の家事", "d_after", "分"),
         "save_money": ("土曜までの電気代と食費（残った食材の分を引く）", "yen", "円"), "enjoy_food": ("土曜まで、19:30までに手作りできない平日", "enjoy_food", "日")}[what]
    f = lambda v: "—" if v is None else f"{v:.1f}{a[2]}" if a[2] == "日" else f"{v:,.0f}{a[2]}"     # noqa: E731
    if r is base:
        return f"「{NAME[what]}」: {a[0]}は{f(base[a[1]])}の見込み"
    return f"「{NAME[what]}」: {a[0]}が{f(base[a[1]])}→{f(r[a[1]])}の見込み"


def worse(r, base) -> list[str]:
    """悪くなる数字。必ず出す。"""
    L = []
    for k, ja, u, th in (("yen", "お金", "円", 1), ("time", "家事と買い物", "分", 1), ("easy_evening", "平日の21時より後の家事", "分", 1)):
        if r[k] - base[k] >= th:
            L.append(f"{ja}が{_d(r[k] - base[k], u)}")
    if base["kid"] - r["kid"] >= 1:
        L.append(f"17〜21時に子どもと過ごす時間が{base['kid'] - r['kid']:.0f}分減る")
    for k, ja in (("enjoy_food", "19:30までに手作りできない日"), ("quick", "惣菜の日"), ("v_dinner", "夕食が20:30に間に合わない日"), ("v_late", "家事が22時を過ぎる日が、上限を超えて")):
        if r[k] - base[k] >= 0.1 - 1e-9:
            L.append(f"{ja}が{r[k] - base[k]:.1f}日増える")
    if r["wet"] - base["wet"] >= 0.1 - 1e-9:
        L.append(f"洗濯物が濡れる見込みが{(r['wet'] - base['wet']) * 100:.0f}ポイント増える")
    return L


def wash_note(r, other) -> str:
    """予報の雨が消えたのに、乾燥機か部屋干しを勧めるときの説明。other: 干し方だけ、いつもどおりにした場合。"""
    dy, dt = round(r["yen"] - other["yen"]), round(r["time"] - other["time"])
    w = {"dryer": "乾燥機", "indoor": "部屋干し"}[r["c"]["laundry"]]
    yen = f"お金は{_d(dy, '円')}" if dy else "お金は変わらない"
    small = f"（増え方は、ほとんど同じとみなす{PLAN['same']['yen']}円より小さい）" if 0 < dy < PLAN["same"]["yen"] else ""
    return f"{w}にするのは、雨のためではない。いつもの干し方と比べて、家事と買い物は{_d(dt, '分', '減り', '増え') if dt else '変わらず'}、{yen}見込み{small}"


def five_of(h, sc, r, base, what, reason, label) -> dict:
    bad = worse(r, base) if r is not base else []
    title = sc.title
    if sc.kind == "rain" and h.wd.rain[sc.minute // 60]:
        title = "予報になかった雨が降り出した" if not said(h.wd.fc[300])["rain"] else "雨が、予報とちがう時刻に降り出した"
    day = "明日" if sc.context.get("next") else "今日"
    if sc.kind == "forecast_change":
        a, b = sc.context["from"], sc.context["to"]
        w = lambda v: "雨" if v["rain"] else "雨なし"     # noqa: E731
        title = f"{day}の予報が「{w(a)}」から「{w(b)}」に変わった（雨の確率 {a['p'] * 100:.0f}%→{b['p'] * 100:.0f}%）"
    return {"what": f"{hm(sc.minute)}、{title}", "do": label if r is not base else "今のままで大丈夫", "why": why(r, base, what, reason),
            "effect": {"yen": round(r["yen"] - base["yen"]), "time_min": round(r["time"] - base["time"]), "plan": schedule(r, base) if r is not base else "変わらない"},
            "life": life(r, base, what, day) + (f"。かわりに、{'、'.join(bad)}" if bad else "")}


# ---------------------------------------------------------------- 入口
def recommend_by_policy(h, scene: Scene, policy: dict, n: int | None = None, seed: int = 0, others: bool = True) -> dict:
    """policy = {"priority": 4つの方針の名前, "extra_yen": 週に増えてよいお金, "keep": {dinner_by, stop_at, late_days, food_week, easy_dinners}}。h も scene も変えない。
    文・差・options の数字は、選ぶのに使った未来とは別の n 通りで計算し直す（たくさんの中から選ぶと、同じ未来の見込みは良いほうへ寄るため）。options の policy だけは、選んだときの見込み。
    others=False なら、ほかの3つの方針の答え・家族に聞く案・比べた案の一覧を出さずに速くする。"""
    t0 = time.perf_counter()
    what = policy["priority"]
    keep = {**PLAN["keep"], **(policy.get("keep") or {})}
    nxt = bool(scene.context.get("next"))
    tb = Table(h, n or PLAN["futures"], seed, keep, nxt)
    n, ok = len(tb.fws), policy.get("others_ok", PLAN["stay_unless"]["others_ok"])
    tf = Table(h, n, seed + 500009, keep, nxt)            # 数字を出すための、別の未来
    left = policy.get("extra_yen", PLAN["extra_week_yen"]) - tb.used["extra"]
    ch = choices_next(h) if nxt else choices(h)
    label = lambda r: label_of(ch, r["c"])               # noqa: E731
    base = tb.get({})
    names = [p for p in NAME if others or p == what]
    try_all(tb, ch)                                      # ほかの3つの方針も、同じ未来・同じ表で選ぶ（どの方針でも同じか）
    by = {p: choose(list(tb.rows.values()), base, p, left, ok) for p in names}
    r = by[what]
    reason = better(r, base, what, ok) if r is not base else None
    # 家族に聞く案: 仕事を早く切り上げる（勝手には選ばない）
    ask, t = [], h.wd
    late = {w: x is not None and x <= h.m for w, x in (("wife", t.wife_late_notice), ("husband", t.late_notice))}     # 「遅くなる」と言った本人には聞かない
    for who, ja in (("wife", "ママ"), ("husband", "パパ")):
        if others and not nxt and who in h.cfg.people and h.wd.workday and not h.home(who, h.m) and (_fever(h) or {}).get("carer") != who and h.m < 1080 and not late[who]:
            q, qf = ({"key": "ask:" + who, **t_.mean([t_.play(lambda x, w=who: (action_of(r["key"]).apply(x), _early(x, w)), fw) for fw in t_.fws])} for t_ in (tb, tf))
            rq = better(q, r, what, ok)
            if rq:
                at = max(h.m + 60, 900 if who == "wife" else 1080)
                ask.append({"who": who, "label": f"{ja}は{hm(at)}に帰れますか", "why": why(qf, tf.get(r["c"]), what, rq), "worse": worse(qf, tf.get(r["c"]))})
    show = [base, r] + [by[p] for p in names]             # 画面に並べる分: 今のまま・選んだもの・ほかの方針・1つだけ変えたもの
    show += [] if not others else sorted((x for x in tb.rows.values() if x["n"] == 1), key=lambda x: (x["broken"], x[what]))[:5]
    show = list({x["key"]: x for x in show}.values())
    S = {id(x): _summ(tf.get(x["c"])["raw"]) for x in show}
    for s in S.values():
        s["days"] = tb.sun - h.d - h.m / 1440
    b, options = S[id(base)], []
    for x in show:
        s, a = S[id(x)], action_of(x["key"], label(x))
        options.append({"key": x["key"], "label": a.label, "default": a.default, **{k: round(v, 2) for k, v in s.items() if isinstance(v, (int, float)) and k != "days"},
                        "period": s["period"], "delta": {k: round(s[k] - b[k], 1) for k in ("elec_yen", "food_yen", "chore_min", "shopping_min", "loss_g", "pref_yen", "score")},
                        "policy": {k: round(x[k], 2) for k in ("broken", "v_dinner", "v_late", "v_stop", "v_food", "v_easy", "easy", "kid", "quick", "wet", "yen", "time", "stock_yen", *NAME)},
                        "text": option_text(scene, a, s, b)})
    k = {"keep": "broken", "target": what, "yen": "yen", "time": "time", None: "yen"}[reason]
    rf, bf = tf.get(r["c"]), tf.get({})
    if r is base:
        rf = bf
    five = five_of(h, scene, rf, bf, what, reason, label(r))
    if r is not base and scene.kind == "forecast_change" and not scene.context["to"]["rain"] and r["c"].get("laundry") in ("dryer", "indoor"):
        five["why"] += "。" + wash_note(rf, tf.get({k: v for k, v in r["c"].items() if k != "laundry"}))
    return {"scene": scene.kind, "no": scene.no, "title": scene.title, "day": scene.day, "minute": scene.minute, "time": hm(scene.minute),
            "context": scene.context, "horizon_days": round(tb.sun - h.d - h.m / 1440, 2), "futures": n,
            "chosen": r["key"], "changed": r is not base, "gain_yen": round(bf["yen"] - rf["yen"]), "reason": reason, "confirmed": confirmed(rf, bf, what, reason),
            "win_rate": round(sum(x[k] < y[k] - 1e-9 for x, y in zip(rf["raw"], bf["raw"])) / n, 2),
            "options": options, "message": f"{five['what']}。{five['do']}。{five['why']}。", "five": five, "ask": ask,
            "what_changed": five["what"], "do": five["do"], "why": five["why"], "d_yen": five["effect"]["yen"], "d_time_min": five["effect"]["time_min"],
            "d_schedule": five["effect"]["plan"], "ideal_link": five["life"],
            "same_for_all": len({x["key"] for x in by.values()}) == 1 if others else None, "by_policy": {p: {"key": x["key"], "label": label(x)} for p, x in by.items()},
            "left_yen": round(left), "tried": len(tb.rows), "compute_s": round(time.perf_counter() - t0, 2)}

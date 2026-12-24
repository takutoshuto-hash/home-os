"""あるあるの5場面。見えていること（予報・連絡・冷蔵庫の見た目・レシート）から場面を見つけ、
取れる行動を2〜4個作る。先頭の行動はいつも「このまま」（今までどおりの家族の動き）。

  1 rain     外干しのあとに雨予報に変わる
  2 fever    子どもの急な発熱でお迎え
  3 late     夫の「今日は遅くなる（夕飯いらない）」
  4 food     野菜が早く傷みかける／特売で買いすぎ
  5 battery  曇りが続いて蓄電池が足りない
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .recipes import pick
from .world import clear_kw, hm, latest_forecast

TITLES = {
    "daily": "今日の段取り（蓄電池の使い方）",
    "forecast_change": "予報が変わった",
    "rain": "外干しのあとに雨予報に変わった",
    "fever": "子どもが熱を出して、学校から「お迎えに来てください」",
    "late": "パパから「今日は遅くなる。夕飯はいらない」",
    "late_mama": "ママから「今日は遅くなる」",
    "food_spoil": "冷蔵庫の野菜が思ったより早く傷みかけている",
    "food_sale": "特売でつい買いすぎた",
    "battery": "曇りが続いて、蓄電池が足りなくなりそう",
    "drink": "急な飲み会・残業で、今日の夕食がいらなくなった",
    "guests": "子や孫が、急に今夜の夕食に来ることになった",
    "cook": "今夜の夕食（冷蔵庫と帰りの時間に合うレシピ）",
    "wet": "帰ったら、洗濯物が雨で濡れていた",
    "dog": "犬が留守番する部屋の冷暖房",
}
NO = {"daily": 0, "rain": 1, "forecast_change": 1, "fever": 2, "late": 3, "late_mama": 3, "food_spoil": 4, "food_sale": 4, "battery": 5,
      "drink": 3, "guests": 3, "wet": 1, "cook": 0, "dog": 0}
CAT_JA = {"veg": "野菜", "meat": "肉・魚", "other": "卵・乳製品など", "leftover": "残り物"}


@dataclass
class Action:
    key: str
    label: str                       # 「〜すると」の前に来る言い方
    apply: Callable                  # apply(house)
    default: bool = False


@dataclass
class Scene:
    kind: str
    day: int
    minute: int
    context: dict
    actions: list = field(default_factory=list)

    @property
    def no(self):
        return NO[self.kind]

    @property
    def title(self):
        return TITLES[self.kind]

    def headline(self):
        if self.no == 0:
            return f"{self.title}（{self.day + 1}日目 {hm(self.minute)}）"
        return f"あるある{self.no}：{self.title}（{self.day + 1}日目 {hm(self.minute)}）"


def noop(h):
    pass


# ---------------------------------------------------------------- 見張り役
class Watcher:
    """観測（見えていること）だけを見て、場面を見つける。同じ変化には1回だけ。"""

    def __init__(self, cfg, daily: bool = True, changed: bool = False):
        self.cfg = cfg
        self.changed = changed       # 方針で選ぶ家（propose.py）。予報が変わった場面を出し、発熱・遅い連絡は夕食の予定に関係なく出す
        self.seen = set()
        self.daily = daily           # 朝5時の予報で「今日の段取り」を出す

    # 0 今日の段取り（あるあるとは別。毎朝1回）
    def _daily(self, h, o):
        d = h.d
        sc = Scene("daily", d, o["minute"], {"soc": round(h.soc, 1)})
        A = sc.actions
        A.append(Action("keep", "このまま（蓄電池はいつでも使う）", noop, True))
        A.append(Action("no_night", "今夜23時以降は蓄電池を使わず、明日の夕方に回す",
                        lambda x: x.no_night_days.add(d)))
        def ev(x):
            x.hold_days.add(d)
            x.no_night_days.add(d)
        A.append(Action("evening", "蓄電池は夕方（17〜23時）だけに使う", ev))
        return sc

    def detect(self, h, obs_list) -> list[Scene]:
        out = []
        for o in obs_list:
            t = o["type"]
            sc = None
            if self.changed and o.get("changed"):
                c = self._change(h, o)
                if c:
                    out.append(c)
            if t == "forecast":
                if o["issued_at"] == 300 and self.daily:
                    out.append(self._daily(h, o))
                if o["issued_at"] == 300 and h.room:
                    dog = self._dog(h, o)
                    if dog:
                        out.append(dog)
                sc = self._rain(h, o)
            elif t in ("school_call", "fever_continues"):
                sc = self._call(h, o, "fever") if self.changed else self._fever(h, o)
            elif t == "late_notice":
                sc = self._call(h, o, "late") if self.changed else self._late(h, o)
            elif t == "late_notice_mama":
                sc = self._call(h, o, "late_mama") if self.changed else self._late_mama(h, o)
            elif t == "food_spoiling":
                sc = self._spoil(h, o)
            elif t == "sale_bought":
                sc = self._sale(h, o)
            elif t == "forecast_tomorrow":
                sc = self._battery(h, o)
            elif t == "drink_notice":
                sc = self._drink(h, o)
            elif t == "guests_notice":
                sc = self._guests(h, o)
            elif t == "heading_home":
                sc = self._cook(h, o)
            elif t == "laundry_wet":
                sc = self._wet(h, o)
            if sc and sc.actions and len(sc.actions) >= 2:
                out.append(sc)
        return out

    # 1 雨の予報に変わった・雨の予報が消えた
    def _change(self, h, o):
        from .propose import actions
        c = o["changed"]
        sc = Scene("forecast_change", h.d, o["minute"], {**c, "next": c["day"] > h.d})
        sc.actions = actions(h, sc)
        return sc if len(sc.actions) >= 2 else None

    # 2・3 方針で選ぶ家の、発熱と遅い連絡。「今のまま」のほかに選べるものが1つでもあれば場面にする（予報が変わったときと同じ）。
    # 本番の1回目のあとに直した（2026-12-16）。前は、夕食が手作りの日だけ出していた
    def _call(self, h, o, kind):
        from .propose import actions
        p = h.plan
        ctx = {"child": o["child"], "carer": o["carer"], "shop_day": p.shop is not None, "dinner": p.dinner, "second_day": o["type"] == "fever_continues"} if kind == "fever" \
            else {"eats_out": bool(o.get("eats_out"))} if kind == "late" else {"who": "wife"}
        sc = Scene(kind, h.d, o["minute"], ctx)
        sc.actions = actions(h, sc)
        return sc if len(sc.actions) >= 2 and self._once((kind, h.d)) else None

    def reopen(self, sc):
        """家族が勧めを断った。同じ日のうちに次の変化（新しい予報など）が来たら、また計算できるようにする。"""
        self.seen.discard((sc.kind, sc.day))

    def _once(self, key):
        if key in self.seen:
            return False
        self.seen.add(key)
        return True

    # 犬のいる家の冷暖房（family_mix.py の家族だけ）。室温は安全な範囲のまま、いつ冷やす（暖める）かだけを選ぶ
    def _dog(self, h, o):
        t = latest_forecast(h.wd, h.m).get("temp")
        if not t:
            return None
        day = sum(t[9:17]) / 8
        mode = "cool" if day >= 24 else "heat" if day <= 17 else None
        if mode is None:
            return None
        ja = "冷やして" if mode == "cool" else "暖めて"
        sc = Scene("dog", h.d, o["minute"], {"mode": mode, "temp_max": max(t), "temp_min": min(t), "soc": round(h.soc, 1)})
        sc.actions.append(Action("keep", "このまま（安全な範囲の端で、ずっと同じ室温に保つ）", noop, True))
        for key, a, b, label in (("early", 310, 420, f"電気の安い朝7時までに、範囲の中でいっぱいに{ja}おく"),
                                 ("noon", 600, 840, f"発電の多い10〜14時に、範囲の中でいっぱいに{ja}おく"),
                                 ("before_eve", 840, 1020, f"電気の高い夕方の前（14〜17時）に、範囲の中でいっぱいに{ja}おく")):
            sc.actions.append(Action(key, label, lambda x, p=(a, b, mode): setattr(x.plan, "dog_pre", p)))
        return sc

    # 1 外干しのあとに雨予報
    def _rain(self, h, o):
        p = h.plan
        if not (h.ls == "out" or (h.ls in ("none", "wash") and p.method == "outdoor")):
            return None
        m = o["minute"]
        rp = o["rain_p"]
        hours = [x for x in range(m // 60, 17) if rp[x] >= 0.5]
        if not hours or not self._once(("rain", h.d)):
            return None
        rain_from = hours[0] * 60
        ctx = {"rain_from": rain_from, "rain_p": max(rp[x] for x in hours),
               "nowcast": bool(o.get("nowcast")), "laundry": h.ls}
        sc = Scene("rain", h.d, m, ctx)
        A = sc.actions
        if h.ls in ("none", "wash"):
            A.append(Action("keep", "このまま外に干す", noop, True))
            A.append(Action("indoor", "部屋干しに切り替える", lambda x: setattr(x.plan, "method", "indoor")))
            if h.has_dryer:
                A.append(Action("dryer", "乾燥機に切り替える", lambda x: setattr(x.plan, "method", "dryer")))
            return sc
        A.append(Action("keep", "このまま（帰ってから取り込む）" if not h.adult_home(m) else "このまま（降ってきたら取り込む）",
                        noop, True))
        if h.adult_home(m):
            def take(at, then):
                def f(x):
                    x.plan.take_in_at = at
                    x.plan.take_in_then = then
                return f
            A.append(Action("now_indoor", "今すぐ取り込んで部屋干しにする", take(m + 5, "indoor")))
            if not h.has_dryer:
                return sc
            A.append(Action("now_dryer", "今すぐ取り込んで乾燥機にかける", take(m + 5, "dryer")))
            before = max(m + 5, rain_from - 45)
            if before > m + 30:
                A.append(Action("before_dryer", f"{hm(before)} まで外で乾かしてから乾燥機にかける", take(before, "dryer")))
            return sc
        if "kids" not in h.cfg.people and "husband" not in h.cfg.people:
            return sc                         # 独身: 家に誰もいないので、打つ手がない（場面にしない）
        kid_ret = h.cfg.people.kids["return"] if "kids" in h.cfg.people else 0
        if "kids" in h.cfg.people and h.wd.workday and m < kid_ret and h.home("kids", kid_ret) is True and h.wd.fever is None:
            def kid(x):
                x.plan.kid_take_in = kid_ret
                x.met["pref_yen"] += x.cfg.prefs_yen.kid_task
            A.append(Action("kid", f"上の子に、帰ったら（{hm(kid_ret)}ごろ）取り込んで部屋干しを頼む", kid))
        if h.wd.workday:
            early = max(m + 60, 900)
            def wife(x):
                x.plan.wife_early = early
                x.plan.take_in_at = early
                x.plan.take_in_then = "dryer"
                x._presence()
                x.met["pref_yen"] += x.cfg.prefs_yen.wife_early
            A.append(Action("wife_early", f"ママが仕事を早めに切り上げて {hm(early)} に帰って取り込む", wife))
        return sc

    # 1' 帰ったら濡れていた（House.wet_choice のときだけ観測が出る）
    def _wet(self, h, o):
        sc = Scene("wet", h.d, o["minute"], {"rain_min": o["rain_min"]})
        for key, then, label in (("keep", "rewash", "このまま（もう一度洗ってから乾燥機にかける）"),
                                 ("dryer_only", "dryer", "洗い直さず、乾燥機だけかける")):
            sc.actions.append(Action(key, label, lambda x, t=then: setattr(x.plan, "wet_then", t), key == "keep"))
        return sc

    # 2 子の発熱
    def _fever(self, h, o):
        if not self._once(("fever", h.d)):
            return None
        p, m = h.plan, o["minute"]
        ctx = {"child": o["child"], "carer": o["carer"], "shop_day": p.shop is not None,
               "dinner": p.dinner, "second_day": o["type"] == "fever_continues"}
        sc = Scene("fever", h.d, m, ctx)
        A = sc.actions
        wife_cares = o["carer"] == "wife"
        A.append(Action("keep", "このまま（買い物はやめて、材料が足りなければ惣菜）" if (p.shop is not None and wife_cares)
                        else "このまま（いつもどおりの段取り）", noop, True))
        if p.dinner not in ("handmade",):
            return sc
        if p.shop is not None and wife_cares:
            def net(x):
                x.plan.netsuper = 1110
                x.plan.shop = None
                x._presence()
            A.append(Action("netsuper", "ネットスーパーで頼んで 18:30 に届けてもらう", net))
            def stock(x):
                x.plan.dinner = "stock"
                x.plan.shop = None
                x._presence()
            A.append(Action("stock", "冷蔵庫の在庫で作れる献立に組み替える（買い物は明日）", stock))
            def hshop(x):
                x.plan.husband_shop_at = -1
                x.plan.husband_list = True
                x.plan.shop = None
                x.plan.shop_by = "husband"
                x._presence()
                x.met["pref_yen"] += x.cfg.prefs_yen.husband_shop
            if "husband" in h.cfg.people:
                A.append(Action("husband_shop", "パパに Home OS の買い物リストを送って、帰りに買ってきてもらう", hshop))
        else:
            def stock2(x):
                x.plan.dinner = "stock"
            A.append(Action("stock", "冷蔵庫の在庫を先に使う献立にする", stock2))
        return sc

    # 3 夫の「遅くなる」
    def _late(self, h, o):
        p = h.plan
        if not o.get("eats_out") or p.dinner not in ("handmade", "stock") or "dinner" in h.done:
            return None
        if not self._once(("late", h.d)):
            return None
        sc = Scene("late", h.d, o["minute"], {"eats_out": True})
        n = h.persons
        A = sc.actions
        A.append(Action("keep", "このまま（いつもどおり{n}人分作る）".format(n=n), noop, True))
        A.append(Action("three", f"{n - 1}人分だけ作って、残りの材料は明日に回す", lambda x: setattr(x.plan, "portions", n - 1)))
        def lunch(x):
            x.carry_leftover_lunch = True
        A.append(Action("bento", f"{n}人分作って、パパの分を明日のママの弁当にする", lunch))
        return sc

    # 3' ママの「遅くなる」（あるある3と同じ形）
    def _late_mama(self, h, o):
        p = h.plan
        if p.dinner not in ("handmade", "stock") or "dinner" in h.done:
            return None
        if not self._once(("late_mama", h.d)):
            return None
        sc = Scene("late_mama", h.d, o["minute"], {"who": "wife"})
        A = sc.actions
        A.append(Action("keep", "このまま（ママが帰ってから。19:30を過ぎたら惣菜）", noop, True))
        def papa(x):
            x.plan.husband_early = 1080
            x._presence()
            x.met["pref_yen"] += x.cfg.prefs_yen.husband_early
        if "husband" in h.cfg.people:
            A.append(Action("papa_cook", "パパに 18:00 に帰ってもらい、冷蔵庫の材料で夕食を作ってもらう", papa))
        def late(x):
            x.plan.late_cook = True
            x.met["pref_yen"] += x.cfg.prefs_yen.late_dinner
        A.append(Action("late_cook", "ママが帰ってから手早く作る（夕食は遅め）", late))
        return sc

    # 4 食材が早く傷みかける
    def _spoil(self, h, o):
        if not self._once(("spoil", o["lot"])):
            return None
        lot = next((l for l in h.inv if l.id == o["lot"]), None)
        if lot is None:
            return None
        sc = Scene("food_spoil", h.d, o["minute"], {"lot": lot.id, "cat": lot.cat, "g": round(lot.g),
                                                    "label_left": lot.label - h.d})
        A = sc.actions
        A.append(Action("keep", "このまま（いつもの順に使う）", noop, True))
        lid = lot.id
        if h.plan.dinner in ("handmade", "stock"):
            A.append(Action("use_tonight", f"今夜の夕食でその{CAT_JA[lot.cat]}を先に使う",
                            lambda x: x.plan.priority.append(lid)))
        A.append(Action("freeze", "今朝のうちに下ごしらえして冷凍する", lambda x: freeze(x, lid, 1.0)))
        return sc

    # 4 特売で買いすぎ
    def _sale(self, h, o):
        if not self._once(("sale", o["lot"])):
            return None
        sc = Scene("food_sale", h.d, o["minute"], {"lot": o["lot"], "cat": o["cat"], "g": o["g"],
                                                   "discount": o["discount"]})
        A = sc.actions
        lid = o["lot"]
        A.append(Action("keep", "このまま（冷蔵庫に入れておく）", noop, True))
        A.append(Action("freeze_half", "半分を小分けして冷凍する", lambda x: freeze(x, lid, 0.5)))
        until = h.d + 4
        A.append(Action("plan_next", "この先4日の買い物は、冷蔵庫の在庫を見て減らす",
                        lambda x: setattr(x, "stock_aware_until", until)))
        def both(x):
            freeze(x, lid, 0.5)
            x.stock_aware_until = until
        A.append(Action("both", "半分を冷凍して、この先4日の買い物も減らす", both))
        return sc

    # 5 曇りが続いて蓄電池が足りない
    def _battery(self, h, o):
        cfg = h.cfg
        nd = h.d + 1
        try:
            month = h.world.day(nd).month
        except (IndexError, KeyError):
            return None
        clear = sum(clear_kw(cfg, month, x * 60 + 30) for x in range(24))
        fc = sum(clear_kw(cfg, month, x * 60 + 30) * (1 - 0.75 * o["cloud"][x]) for x in range(24))
        ratio = fc / clear if clear else 1.0
        # 明日の昼（7〜17時）の家の電気をざっと見積もり、余る発電で蓄電池がどこまで埋まるかを見る
        nd_work = h.world.day(nd).weekday < 5
        day_load = 4.5 if nd_work else 8.5
        solar_fill = min(h.cap, max(0.0, fc - day_load) * h.eta)
        gap = h.cap - solar_fill
        if gap < 2.5 or h.soc >= 0.6 * h.cap:
            return None
        if not self._once(("battery", h.d)):
            return None
        need = min(h.cap, round(gap * 2) / 2)
        sc = Scene("battery", h.d, o["minute"], {"solar_ratio_tomorrow": round(ratio, 2), "soc": round(h.soc, 1),
                                                 "solar_kwh_tomorrow_fc": round(fc, 1), "shortfall_kwh": round(gap, 1)})
        A = sc.actions
        d = h.d
        A.append(Action("keep", "このまま（いつもどおり）", noop, True))
        A.append(Action("night_need", f"今夜23時から安い電気で蓄電池を{need:g}kWhまでためておく",
                        lambda x: x.night_charge.__setitem__(d, need)))
        if need < h.cap:
            A.append(Action("night_full", "今夜23時から安い電気で蓄電池を満タンにしておく",
                            lambda x: x.night_charge.__setitem__(d, x.cap)))
        def all3(x):
            x.night_charge[d] = need
            x.hold_days.add(d + 1)
            x.plan.dish_night = True
        A.append(Action("all", f"今夜{need:g}kWhまでためて、明日は昼に使わず夕方に回し、食洗機も今夜23時に回す", all3))
        return sc


    # 3（独身） 急な飲み会・残業で夕食がいらなくなる
    def _drink(self, h, o):
        if not self._once(("drink", h.d)):
            return None
        meat = [l for l in h.inv if l.cat == "meat" and not l.frozen and l.label <= h.d + 2]
        veg_g = round(sum(l.g for l in h.inv if l.cat == "veg" and not l.frozen))
        meat_g = round(sum(l.g for l in h.inv if l.cat == "meat" and not l.frozen))
        if meat_g + veg_g < 100:
            return None
        sc = Scene("drink", h.d, o["minute"], {"meat_g": meat_g, "veg_g": veg_g, "dinner": h.plan.dinner})
        A = sc.actions
        d = h.d
        A.append(Action("keep", "このまま（材料は冷蔵庫に置いておく）", noop, True))
        if meat:
            ids = [l.id for l in meat]
            def fz(x):
                for i in ids:
                    freeze(x, i, 1.0)
            A.append(Action("freeze", "帰ったら、早く使う予定だった肉・魚を冷凍する", fz))
        def tomorrow(x):
            x.dinner_override[d + 1] = ("stock", True)
            x.met["pref_yen"] += x.cfg.prefs_yen.late_dinner
        A.append(Action("tomorrow", "明日の夕食は、帰りが遅くても冷蔵庫の材料で作る（買わない）", tomorrow))
        A.append(Action("plan_next", "次の買い物は、冷蔵庫の在庫を見て減らす",
                        lambda x: setattr(x, "stock_aware_until", max(x.stock_aware_until, d + 3))))
        return sc

    # 独身の平日の夕食: 「今から帰る」のときに、冷蔵庫と帰りの時間に合うレシピを、弁当・惣菜と比べる（毎日のことなので、あるあるには数えない）
    def _cook(self, h, o):
        eta = o["eta"]
        lots = [l for l in h.inv if not l.frozen and l.cat != "leftover" and l.label >= h.d]
        stock = {c: round(sum(l.g for l in lots if l.cat == c)) for c in ("veg", "meat", "other")}
        soon = {c: sum(l.g for l in lots if l.cat == c and l.label <= h.d + 1) for c in stock}
        ready, buy = pick(stock, soon, h.cook_recent, 12 if eta >= 1260 else 20)       # 21時を過ぎる日は、すぐできるものだけ
        sc = Scene("cook", h.d, o["minute"], {"eta": eta, **{f"{c}_g": g for c, g in stock.items()}, "week": h.cook_week})
        A = sc.actions
        A.append(Action("keep", "このまま（コンビニ弁当か惣菜を買う）", noop, True))

        def cook(rid, cat=None):
            def f(x):
                x.plan.dinner, x.plan.recipe, x.plan.recipe_buy = "recipe", rid, cat
            return f
        for r in ready:
            A.append(Action(f"cook:{r['id']}", f"冷蔵庫のもので「{r['name']}」を作る（約{r['minutes']}分）", cook(r["id"])))
        for r, cat in buy:
            A.append(Action(f"buy:{r['id']}", f"帰りに{CAT_JA[cat]}を1パック買って「{r['name']}」を作る（約{r['minutes']}分）",
                            cook(r["id"], cat)))
        return sc

    # 3（老夫婦） 子や孫が急に夕食に来る
    def _guests(self, h, o):
        p = h.plan
        if p.dinner != "handmade" or "dinner" in h.done or not self._once(("guests", h.d)):
            return None
        veg_g = round(sum(l.g for l in h.inv if l.cat == "veg" and not l.frozen))
        meat_g = round(sum(l.g for l in h.inv if l.cat == "meat" and not l.frozen))
        sc = Scene("guests", h.d, o["minute"], {"n": o["n"], "meat_g": meat_g, "veg_g": veg_g})
        A = sc.actions
        d = h.d
        A.append(Action("keep", "このまま（歩いて買い足しに行き、人数分を手作りする）", noop, True))
        A.append(Action("list", "冷蔵庫の在庫を見て、足りない分だけ買い足しに行く",
                        lambda x: setattr(x, "stock_aware_until", max(x.stock_aware_until, d))))
        def net(x):
            x.plan.extra_shop = None
            x.plan.netsuper = 1020
            x.met["pref_yen"] += x.cfg.prefs_yen.get("netsuper", 0)
        A.append(Action("netsuper", "足りない分をネットスーパーで頼み、17:00 に届けてもらう（歩かない）", net))
        def quick(x):
            x.plan.extra_shop = None
            x.plan.dinner = "quick"
            x.met["pref_yen"] += x.cfg.prefs_yen.quick_instead
        A.append(Action("quick", "夕食は惣菜やお寿司を買ってすませる（作らない）", quick))
        return sc


def freeze(h, lot_id, frac):
    lot = next((l for l in h.inv if l.id == lot_id), None)
    if lot is None:
        return
    days = h.cfg.food.freeze_days
    if frac >= 1.0:
        lot.frozen = True
        lot.label = h.d + days
        lot.true = h.d + days
        lot.seen = False
    else:
        g = lot.g * frac
        lot.g -= g
        nl = h._add_lot(lot.cat, g, lot.ppg, h.d + days)
        nl.frozen = True
    h._chore("freeze", h.cfg.chores.freeze)
